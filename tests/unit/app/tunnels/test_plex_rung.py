"""The Plex rung, a tunnel's last (K4b P14, DESIGN § 2.11, ruling O-4 A).

Over a fake Plex server and a filed folder whose NFO names the identity held: an agreeing match closes
the tunnel done alone; a disagreement, a suspect title or a folder Plex still does not know after the
wait blocks it ``plex_match``; Plex unreachable blocks it ``plex_unreachable`` (lifting on its own).
A folder not scanned yet leaves the tunnel waiting, which the lift watch asks to run again. The
operator confirms the match, or corrects it with the identity held.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from personalscraper.api.plex import PlexItem, PlexMatchCandidate, PlexSection
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import RequestState, Settlement
from personalscraper.app.tunnels.events import TunnelAdmitted, TunnelDone, TunnelProgressed
from personalscraper.app.tunnels.lifts import LiftWatch
from personalscraper.app.tunnels.model import (
    BlockReason,
    IllegalMove,
    Resumes,
    Rung,
    RungState,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.plex import PLEX_WAIT_S, PlexMatchRung
from personalscraper.app.tunnels.service import PlexCorrectionRefused, TunnelService
from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

_ID = TunnelId("tunnel-1")
_HELD = "tmdb://27205"
_WRONG = "tmdb://999"
_CANDIDATE = PlexMatchCandidate("plex://movie/5d7768", "Inception", 2010)


class _Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        """Start at epoch 1000."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Read it.

        Returns:
            The epoch.
        """
        return self.now


class _Plex:
    """A Plex server of one section: what it holds, and what was asked of it.

    Attributes:
        reachable: Whether it answers.
        items: Its items by rating key; one unrelated item keeps the section's listing non-empty.
        candidates: What a ``matches`` search answers.
        applied: The guids an applied match gives the item; ``None`` leaves them as they were (the
            match not visible yet).
        accepts: Whether it takes a ``match``.
        refreshed: The folders it was asked to scan.
        searched: The ``matches`` searches, ``(rating_key, hint)``.
        matched: The matches applied, ``(rating_key, guid)``.
    """

    def __init__(self, root: Path) -> None:
        """Hold a section over *root*.

        Args:
            root: The section's folder.
        """
        self.root = root
        self.reachable = True
        other = str(root / "Other (2000)" / "Other.mkv")
        self.items: dict[str, PlexItem] = {"1": PlexItem("1", "Other", ["tmdb://1"], [other], [])}
        self.candidates = [_CANDIDATE]
        self.applied: list[str] | None = [_HELD]
        self.accepts = True
        self.refreshed: list[Path] = []
        self.searched: list[tuple[str, str]] = []
        self.matched: list[tuple[str, str]] = []

    def scan(self, folder: Path, *guids: str, title: str = "Inception") -> None:
        """Make the server hold the film in *folder*.

        Args:
            folder: The filed folder.
            *guids: The provider guids of its match.
            title: The title it displays.
        """
        self.items["42"] = PlexItem("42", title, list(guids), [str(folder / "Inception.mkv")], [])

    def sections(self) -> list[PlexSection]:
        """List the sections.

        Returns:
            The one section; none when unreachable.
        """
        return [PlexSection("4", "Films", [str(self.root)])] if self.reachable else []

    def section_for(self, target: Path) -> PlexSection | None:
        """Find the section indexing *target*.

        Args:
            target: A folder.

        Returns:
            The section, when it holds it.
        """
        return next((s for s in self.sections() if str(target).startswith(s.locations[0])), None)

    def refresh(self, target: Path) -> bool:
        """Record the scan asked.

        Args:
            target: The folder.

        Returns:
            Whether the server answered.
        """
        self.refreshed.append(target)
        return self.reachable

    def section_items(self, section: PlexSection) -> list[PlexItem]:
        """List the section's films, without guids as the real listing.

        Args:
            section: The section.

        Returns:
            Them; none when unreachable.
        """
        if not self.reachable:
            return []
        return [PlexItem(i.rating_key, i.title, [], list(i.files), []) for i in self.items.values()]

    def section_show_items(self, section: PlexSection) -> list[PlexItem]:
        """List the section's shows, as the films.

        Args:
            section: The section.

        Returns:
            Them.
        """
        return self.section_items(section)

    def item(self, rating_key: str) -> PlexItem | None:
        """Read one item, guids included.

        Args:
            rating_key: Its key.

        Returns:
            It, or ``None`` when unreachable.
        """
        return self.items.get(rating_key) if self.reachable else None

    def matches(self, rating_key: str, hint: str) -> tuple[bool, list[PlexMatchCandidate]]:
        """Search the matches of a provider id.

        Args:
            rating_key: The item.
            hint: ``provider-id``.

        Returns:
            Whether the server answered, and the candidates.
        """
        self.searched.append((rating_key, hint))
        return (True, list(self.candidates)) if self.reachable else (False, [])

    def match(self, rating_key: str, candidate: PlexMatchCandidate) -> bool:
        """Apply a candidate.

        Args:
            rating_key: The item.
            candidate: The match.

        Returns:
            Whether it was taken.
        """
        if not self.reachable or not self.accepts:
            return False
        self.matched.append((rating_key, candidate.guid))
        if self.applied is not None:
            item = self.items[rating_key]
            self.items[rating_key] = PlexItem(rating_key, item.title, list(self.applied), list(item.files), [])
        return True


def _movie_folder(root: Path, *, uniqueid: str = '<uniqueid type="tmdb" default="true">27205</uniqueid>') -> Path:
    """A filed film's folder with its NFO.

    Args:
        root: The disk's films folder.
        uniqueid: The NFO's provider id rows.

    Returns:
        The folder.
    """
    folder = root / "Inception (2010)"
    folder.mkdir(parents=True)
    (folder / "Inception.nfo").write_text(
        f"<movie><title>Inception</title><originaltitle>Inception</originaltitle>{uniqueid}</movie>",
        encoding="utf-8",
    )
    (folder / "Inception.mkv").write_bytes(b"x")
    return folder


@dataclass
class _World:
    """A tunnel at its last rung, the Plex server it is checked on, and the services around it.

    Attributes:
        store: The ``app.db``.
        plex: The fake server.
        folder: The filed folder the dispatch put the film in.
        clock: The test's clock.
        data_dir: Where the locks live.
        bus: Where the tunnel's moves are announced.
        events: What was announced.
    """

    store: AppStore
    plex: _Plex
    folder: Path
    clock: _Clock
    data_dir: Path
    bus: EventBus = field(default_factory=EventBus)
    events: list[Event] = field(default_factory=list)

    @property
    def service(self) -> TunnelService:
        """The tunnel service over the store, correcting on the fake server."""
        return TunnelService(store=self.store, event_bus=self.bus, clock=self.clock, plex=self.plex)

    def run(self) -> TunnelRunOutcome:
        """Run the tunnel: every engine rung passes, the dispatch records the folder, Plex is checked.

        Returns:
            How the execution ended.
        """

        def dispatch(tunnel: Tunnel, medium: Path | None) -> None:
            """File: record the folder the film went to.

            Args:
                tunnel: The tunnel.
                medium: Unused.
            """
            tunnel.filed_path = str(self.folder)

        kernels = {rung: lambda tunnel, medium: None for rung in Rung}
        kernels[Rung.DISPATCH] = dispatch
        kernels[Rung.PLEX] = PlexMatchRung(self.plex, clock=self.clock)
        return run_tunnel(_ID, TunnelRunContext(self.store.tunnels, kernels, self.data_dir, self.bus, self.clock))

    def tunnel(self) -> Tunnel:
        """Read the tunnel back.

        Returns:
            It.
        """
        tunnel = self.store.tunnels.get(_ID)
        assert tunnel is not None
        return tunnel

    def verified(self) -> list[RungState]:
        """The states of the stays on the Plex rung.

        Returns:
            Them, oldest first.
        """
        return [entry.state for entry in self.tunnel().rungs if entry.rung is Rung.PLEX]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    """A queued tunnel, a filed film and a Plex server that has not scanned it yet.

    Args:
        tmp_path: The test's directory.

    Yields:
        The world.
    """
    root = tmp_path / "disk" / "films"
    folder = _movie_folder(root)
    store = AppStore(tmp_path / "app.db")
    clock = _Clock()
    built = _World(store, _Plex(root), folder, clock, tmp_path / "data")
    built.data_dir.mkdir()
    built.bus.subscribe(Event, built.events.append)
    store.tunnels.save(Tunnel(id=_ID, created_at=900, updated_at=900))
    try:
        yield built
    finally:
        store.close()


def test_an_agreeing_match_closes_the_tunnel_done(world: _World) -> None:
    """The guid Plex holds is the identity filed: done, no one asked (O-4 A); the folder was scanned."""
    world.plex.scan(world.folder, _HELD, "imdb://tt1375666")

    assert world.run() is TunnelRunOutcome.DONE
    assert world.tunnel().state is TunnelState.DONE
    assert world.verified() == [RungState.DONE]
    assert world.plex.refreshed == [world.folder]
    assert world.plex.matched == []


def test_a_mismatched_match_blocks_with_the_held_identity(world: _World) -> None:
    """Another guid: blocked ``plex_match``, lifted by hand, naming what Plex matched and what is held."""
    world.plex.scan(world.folder, _WRONG, title="Interception")

    assert world.run() is TunnelRunOutcome.BLOCKED

    tunnel = world.tunnel()
    assert (tunnel.rung, tunnel.block_reason, tunnel.resumes) == (Rung.PLEX, BlockReason.PLEX_MATCH, Resumes.HAND)
    assert tunnel.block_details == {
        "cause": "guid_mismatch",
        "rating_key": "42",
        "match_title": "Interception",
        "match_key": "tmdb:999",
        "held_title": "Inception",
        "held_key": "tmdb:27205",
    }
    assert world.plex.matched == []


def test_a_right_guid_under_another_title_blocks(world: _World) -> None:
    """The right guid displayed under another entry's title (``title_suspect``) waits for the operator."""
    world.plex.scan(world.folder, _HELD, title="Something Else")

    assert world.run() is TunnelRunOutcome.BLOCKED
    details = world.tunnel().block_details
    assert (world.tunnel().block_reason, details["cause"], details["match_title"]) == (
        BlockReason.PLEX_MATCH,
        "title_suspect",
        "Something Else",
    )


def test_a_show_is_compared_on_its_tvdb_id(world: _World) -> None:
    """A show's identity is its ``tvshow.nfo``'s TVDB id; its Plex item is found by its folder."""
    (world.folder / "Inception.nfo").unlink()
    (world.folder / "tvshow.nfo").write_text(
        '<tvshow><title>Inception</title><uniqueid type="tvdb">81189</uniqueid>'
        '<uniqueid type="tmdb">27205</uniqueid></tvshow>',
        encoding="utf-8",
    )
    world.plex.scan(world.folder, _HELD, "tvdb://81189")

    assert world.run() is TunnelRunOutcome.DONE


@pytest.mark.parametrize("uniqueid", ["", '<uniqueid type="imdb">tt1375666</uniqueid>'])
def test_a_filed_folder_without_its_identity_is_a_step_error(world: _World, uniqueid: str) -> None:
    """No NFO id of the compared provider: nothing to compare with, the rung failed."""
    (world.folder / "Inception.nfo").write_text(f"<movie><title>Inception</title>{uniqueid}</movie>", encoding="utf-8")
    world.plex.scan(world.folder, _HELD)

    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_reason is BlockReason.STEP_ERROR


def test_a_tunnel_that_does_not_know_its_filed_folder_is_a_step_error(world: _World) -> None:
    """A tunnel filed before the folder was kept has nothing to check."""
    rung = PlexMatchRung(world.plex, clock=world.clock)
    tunnel = Tunnel(id=_ID, created_at=900, updated_at=900)

    with pytest.raises(Exception, match="filed folder"):
        rung(tunnel, None)


def test_plex_unreachable_blocks_on_a_cause_that_lifts(world: _World) -> None:
    """No answer from Plex: ``plex_unreachable``, resumed on its own once it answers."""
    world.plex.reachable = False

    assert world.run() is TunnelRunOutcome.BLOCKED
    tunnel = world.tunnel()
    assert (tunnel.block_reason, tunnel.resumes) == (BlockReason.PLEX_UNREACHABLE, Resumes.AUTO)


def test_a_folder_not_scanned_yet_waits_then_passes(world: _World) -> None:
    """Plex does not know the folder yet: the tunnel waits on the rung, and a later check closes it.

    The wait is one stay on the rung: a check entering it again announces neither an admission nor
    a rung entered.
    """
    assert world.run() is TunnelRunOutcome.WAITING

    tunnel = world.tunnel()
    assert (tunnel.state, tunnel.rung, tunnel.block_reason) == (TunnelState.QUEUED, Rung.PLEX, None)
    assert world.verified() == [RungState.RUNNING]
    entered = tunnel.rungs[-1].entered_at

    world.clock.now += 60
    world.events.clear()
    assert world.run() is TunnelRunOutcome.WAITING
    assert [entry.entered_at for entry in world.tunnel().rungs if entry.rung is Rung.PLEX] == [entered]
    assert [e for e in world.events if isinstance(e, (TunnelAdmitted, TunnelProgressed))] == []

    world.plex.scan(world.folder, _HELD)
    assert world.run() is TunnelRunOutcome.DONE
    assert world.verified() == [RungState.DONE]
    assert len(world.plex.refreshed) == 3


def test_a_folder_still_unknown_after_the_wait_blocks_on_the_match(world: _World) -> None:
    """Past the bound, a folder Plex does not know waits for the operator, with no match to name."""
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += PLEX_WAIT_S - 1
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += 1
    assert world.run() is TunnelRunOutcome.BLOCKED
    tunnel = world.tunnel()
    assert tunnel.block_reason is BlockReason.PLEX_MATCH
    assert tunnel.block_details == {"cause": "not_found", "held_title": "Inception", "held_key": "tmdb:27205"}


def test_the_lift_watch_asks_a_waiting_tunnel_once(world: _World) -> None:
    """The lift watch asks a waiting tunnel's run when no request of it is open, and only then."""
    assert world.run() is TunnelRunOutcome.WAITING
    service = world.service
    watch = LiftWatch(
        world.store.tunnels,
        resume=lambda tunnel: service.lift(_ADMIN, tunnel),
        recheck=lambda tunnel: service.recheck(_ADMIN, tunnel),
    )
    probes = object()  # no tunnel is blocked: nothing is probed

    watch.tick(probes, 1060)  # type: ignore[arg-type]
    watch.tick(probes, 1120)  # type: ignore[arg-type]

    (request,) = world.store.runs.open_for_tunnel(_ID)
    assert request.state is RequestState.QUEUED
    request.admit(None, 1130.0)
    request.settle(Settlement.SUCCESS, 1140.0)
    world.store.runs.save(request)
    watch.tick(probes, 1180)  # type: ignore[arg-type]
    assert len(world.store.runs.open_for_tunnel(_ID)) == 1


def test_the_lift_watch_asks_nothing_for_a_tunnel_waiting_its_first_turn(world: _World) -> None:
    """A queued tunnel on no Plex wait is not the lift watch's."""
    service = world.service
    watch = LiftWatch(
        world.store.tunnels,
        resume=lambda tunnel: service.lift(_ADMIN, tunnel),
        recheck=lambda tunnel: service.recheck(_ADMIN, tunnel),
    )

    watch.tick(object(), 1060)  # type: ignore[arg-type]

    assert world.store.runs.open_for_tunnel(_ID) == ()


def test_abandoning_a_waiting_tunnel_leaves_its_check_unpassed(world: _World) -> None:
    """A tunnel abandoned while it waits on Plex is done with its check never passed."""
    assert world.run() is TunnelRunOutcome.WAITING

    world.service.abandon(_ADMIN, _ID)

    assert world.verified() == [RungState.RUNNING]


def _blocked_on_a_mismatch(world: _World) -> None:
    """Leave the tunnel blocked on a mismatched match.

    Args:
        world: The world.
    """
    world.plex.scan(world.folder, _WRONG)
    assert world.run() is TunnelRunOutcome.BLOCKED
    world.events.clear()
    world.plex.searched.clear()
    world.clock.now += 3600


def test_confirming_the_match_closes_the_tunnel_done(world: _World) -> None:
    """« Confirmer »: the match is the medium — done, the check passed, nothing sent to Plex."""
    _blocked_on_a_mismatch(world)

    assert world.service.resolve_plex(_ADMIN, _ID) is None

    tunnel = world.tunnel()
    assert tunnel.state is TunnelState.DONE
    assert world.verified() == [RungState.BLOCKED, RungState.DONE]
    assert [block.reason for block in tunnel.blocks] == [BlockReason.PLEX_MATCH]
    assert any(isinstance(event, TunnelDone) for event in world.events)
    assert world.plex.matched == []


def test_correcting_the_match_sends_one_match_then_the_check_passes(world: _World) -> None:
    """« Corriger »: one ``match`` of the identity's one candidate, the check run again, done."""
    _blocked_on_a_mismatch(world)

    asked = world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie"))

    assert asked is not None
    assert world.plex.searched == [("42", "tmdb-27205")]
    assert world.plex.matched == [("42", _CANDIDATE.guid)]
    assert world.tunnel().state is TunnelState.QUEUED
    assert world.run() is TunnelRunOutcome.DONE
    assert world.plex.matched == [("42", _CANDIDATE.guid)]


def test_a_correction_not_visible_yet_waits_then_blocks(world: _World) -> None:
    """Plex applies a match late: the corrected check waits the same bound before it blocks again."""
    _blocked_on_a_mismatch(world)
    world.plex.applied = None
    world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie"))

    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_reason is BlockReason.PLEX_MATCH


@pytest.mark.parametrize(
    ("spoil", "reason"),
    [
        ("unreachable", "plex_unreachable"),
        ("ambiguous", "ambiguous"),
        ("none", "no_candidate"),
        ("refused", "match_refused"),
        ("no_server", "plex_unreachable"),
    ],
)
def test_a_correction_plex_cannot_take_leaves_the_tunnel_blocked(world: _World, spoil: str, reason: str) -> None:
    """No server, no one candidate, a refused match: nothing applied, the block kept."""
    _blocked_on_a_mismatch(world)
    service = world.service
    if spoil == "unreachable":
        world.plex.reachable = False
    elif spoil == "ambiguous":
        world.plex.candidates = [_CANDIDATE, PlexMatchCandidate("plex://movie/other", "Inception", 2010)]
    elif spoil == "none":
        world.plex.candidates = []
    elif spoil == "refused":
        world.plex.accepts = False
    else:
        service = TunnelService(store=world.store, event_bus=world.bus, clock=world.clock)

    with pytest.raises(PlexCorrectionRefused) as refused:
        service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie"))

    assert refused.value.reason == reason
    assert world.tunnel().block_reason is BlockReason.PLEX_MATCH
    assert world.plex.matched == []
    assert world.store.runs.open_for_tunnel(_ID) == ()


def test_a_folder_plex_does_not_know_cannot_be_corrected(world: _World) -> None:
    """With no match, there is no item to correct."""
    assert world.run() is TunnelRunOutcome.WAITING
    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED

    with pytest.raises(PlexCorrectionRefused) as refused:
        world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie"))

    assert refused.value.reason == "no_match"


def test_only_a_plex_match_is_resolved(world: _World) -> None:
    """A tunnel not blocked on its match has nothing to confirm."""
    world.plex.reachable = False
    assert world.run() is TunnelRunOutcome.BLOCKED

    with pytest.raises(IllegalMove):
        world.service.resolve_plex(_ADMIN, _ID)
    assert world.tunnel().block_reason is BlockReason.PLEX_UNREACHABLE
