"""The Plex rung, a tunnel's last (K4b, DESIGN § 2.11, ruling O-4 A).

Over a fake Plex server and a filed folder whose NFO names the identity held: an agreeing match closes
the tunnel done alone; a disagreement or a folder Plex still does not know after the
wait blocks it ``plex_match``; Plex unreachable blocks it ``plex_unreachable`` (lifting on its own).
A folder not scanned yet leaves the tunnel waiting, which the lift watch asks to run again. The
operator confirms the match, or corrects it with the identity held.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from personalscraper.api.plex import PlexItem, PlexMatchCandidate, PlexSection, _parse_items
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppForbidden
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import RequestState, Settlement, TunnelAction
from personalscraper.app.tunnels.blocks import RungBlocked
from personalscraper.app.tunnels.events import TunnelAdmitted, TunnelDone, TunnelProgressed, TunnelResumed
from personalscraper.app.tunnels.lifts import LiftWatch
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    IllegalMove,
    MediumFiled,
    Resumes,
    Rung,
    RungState,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.plex import PLEX_WAIT_S, ConfirmedMatches, PlexMatchRung, held_title
from personalscraper.app.tunnels.service import NothingToConfirm, PlexCorrectionRefused, TunnelService
from personalscraper.app.tunnels.steps import (
    RungWaiting,
    TunnelRunContext,
    TunnelRunOutcome,
    block_failed_execution,
    run_tunnel,
    tunnel_lock_key,
)
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.external_ids import ExternalIds, ProviderIds
from personalscraper.lock import acquire_tunnel_lock, release_tunnel_lock, tunnel_locks_dir_for
from personalscraper.maintenance.plex_guard import check_folder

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
        items: Its items by rating key; one unrelated item to begin with.
        candidates: What a ``matches`` search answers.
        applied: The guids an applied match gives the item; ``None`` leaves them as they were (the
            match not visible yet).
        accepts: Whether it takes a ``match``.
        searchable: Whether it answers a ``matches`` search while reachable.
        unread: Whether its item endpoint fails while the listing answers.
        on_match: Run inside ``match``, as what happens while the call is on the wire.
        refreshed: The folders it was asked to scan.
        images_read: The folders whose images it was asked to read again.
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
        self.searchable = True
        self.unread = False
        self.on_match: Callable[[], object] | None = None
        self.refreshed: list[Path] = []
        self.images_read: list[Path] = []
        self.searched: list[tuple[str, str]] = []
        self.matched: list[tuple[str, str]] = []

    def scan(
        self,
        folder: Path,
        *guids: str,
        title: str = "Inception",
        own: str = "",
        key: str = "42",
        updated: int = 0,
        added: int | None = None,
    ) -> None:
        """Make the server hold the film in *folder*.

        Args:
            folder: The filed folder.
            *guids: The provider guids of its match.
            title: The title it displays.
            own: The item's own guid, as Plex answers it.
            key: Its rating key.
            updated: When Plex last changed it, epoch seconds.
            added: When it entered the library, epoch seconds.
        """
        [item] = _parse_items(
            {
                "MediaContainer": {
                    "Metadata": [
                        {
                            "ratingKey": key,
                            "title": title,
                            "guid": own,
                            "updatedAt": updated,
                            "addedAt": added,
                            "Guid": [{"id": guid} for guid in guids],
                            "Media": [{"Part": [{"file": str(folder / "Inception.mkv")}]}],
                        }
                    ]
                }
            }
        )
        self.items[key] = item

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

    def read_again(self, folder: Path) -> bool:
        """Record that a folder's images were asked to be read again.

        Args:
            folder: The folder.

        Returns:
            Whether the server answered.
        """
        self.images_read.append(folder)
        return self.reachable

    def section_items(self, section: PlexSection) -> list[PlexItem] | None:
        """List the section's films, without guids as the real listing.

        Args:
            section: The section.

        Returns:
            Them; ``None`` when unreachable.
        """
        if not self.reachable:
            return None
        return [PlexItem(i.rating_key, i.title, [], list(i.files), []) for i in self.items.values()]

    def section_show_items(self, section: PlexSection) -> list[PlexItem] | None:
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
        return self.items.get(rating_key) if self.reachable and not self.unread else None

    def matches(self, rating_key: str, hint: str) -> tuple[bool, list[PlexMatchCandidate]]:
        """Search the matches of a provider id.

        Args:
            rating_key: The item.
            hint: ``provider-id``.

        Returns:
            Whether the server answered, and the candidates.
        """
        self.searched.append((rating_key, hint))
        answers = self.reachable and self.searchable and rating_key in self.items
        return (True, list(self.candidates)) if answers else (False, [])

    def lists_item(self, rating_key: str) -> bool | None:
        """Say whether an item still exists.

        Args:
            rating_key: Its key.

        Returns:
            Whether it does; ``None`` when unreachable.
        """
        return rating_key in self.items if self.reachable else None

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
        if self.on_match is not None:
            self.on_match()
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

    def run(self, action: TunnelAction = TunnelAction.START, tunnel_id: TunnelId = _ID) -> TunnelRunOutcome:
        """Run the tunnel: every engine rung passes, the dispatch records the folder, Plex is checked.

        Args:
            action: What the request asks.
            tunnel_id: The tunnel.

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
        kernels[Rung.PLEX] = PlexMatchRung(self.plex, clock=self.clock, filed_into=self.store.tunnels.filed_into)
        return run_tunnel(tunnel_id, self.context(kernels), action=action)

    def context(self, kernels: dict[Rung, Callable[..., None]]) -> TunnelRunContext:
        """The runner's context over the world.

        Args:
            kernels: The kernel of each rung.

        Returns:
            The context.
        """
        return TunnelRunContext(
            self.store.tunnels, kernels, self.data_dir, self.bus, self.clock, writer_running=lambda: False
        )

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
    assert world.plex.images_read == [world.folder], "a scan reads no image of a film Plex already knew"
    assert world.plex.matched == []


def test_a_mismatched_match_blocks_with_the_held_identity(world: _World) -> None:
    """Another guid and no medium of Plex's for the held id: ``plex_match``, naming what it matched and what is held."""
    world.plex.candidates = []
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


def test_a_film_plex_took_for_its_namesake_is_put_right_without_asking(world: _World) -> None:
    """Two films of one title: Plex is given the one the held id names, then checked; no card, no one asked."""
    world.plex.scan(world.folder, _WRONG)

    assert world.run() is TunnelRunOutcome.WAITING
    assert world.plex.searched == [("42", "tmdb-27205")]
    assert world.plex.matched == [("42", _CANDIDATE.guid)]

    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.DONE
    assert world.tunnel().blocks == []
    assert len(world.plex.matched) == 1


@pytest.mark.parametrize("guids", [(), ("local://5521",)], ids=["none", "local"])
def test_an_item_plex_recognised_as_nothing_is_given_the_held_medium(world: _World, guids: tuple[str, ...]) -> None:
    """Listed under no medium: the held one is given at once, never waited for."""
    world.plex.scan(world.folder, *guids)

    assert world.run() is TunnelRunOutcome.WAITING
    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.DONE
    assert world.plex.matched == [("42", _CANDIDATE.guid)]


def test_a_match_plex_undoes_or_refuses_is_sent_again_then_asked(world: _World) -> None:
    """A scan still matching may undo it, a busy server refuse it: sent again at each look, a person past the wait."""
    world.plex.scan(world.folder, _WRONG)
    world.plex.accepts = False
    assert world.run() is TunnelRunOutcome.WAITING

    world.plex.accepts, world.plex.applied = True, None
    for _look in range(2):
        world.clock.now += 60
        assert world.run() is TunnelRunOutcome.WAITING
    assert len(world.plex.matched) == 2

    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_details["cause"] == "guid_mismatch"
    assert len(world.plex.matched) == 2


def test_a_match_a_person_made_during_the_check_is_never_undone(world: _World) -> None:
    """Plex's own match, then another nobody here sent: a person's. The card names both; one tap keeps it."""
    world.plex.applied = None  # Plex does not show the match sent yet
    world.plex.scan(world.folder, _WRONG, own="plex://movie/plex-s-own")
    assert world.run() is TunnelRunOutcome.WAITING
    assert len(world.plex.matched) == 1

    world.plex.scan(world.folder, "tmdb://555", title="Inception, the making of", own="plex://movie/by-hand")
    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.BLOCKED

    assert len(world.plex.matched) == 1, "nothing is sent over a person's choice"
    details = world.tunnel().block_details
    assert (details["match_title"], details["held_title"]) == ("Inception, the making of", "Inception")

    world.service.resolve_plex(_ADMIN, _ID)
    assert world.tunnel().state is TunnelState.DONE
    assert len(world.plex.matched) == 1


def test_a_match_a_person_made_on_an_item_first_listed_unmatched_is_never_undone(world: _World) -> None:
    """Matched to nothing at the first look, the application sends its match; another medium after it is a person's."""
    world.plex.applied = None
    world.plex.scan(world.folder, own="local://5521")
    assert world.run() is TunnelRunOutcome.WAITING
    assert len(world.plex.matched) == 1

    world.plex.scan(world.folder, "tmdb://555", title="Inception, the making of", own="plex://movie/by-hand")
    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.BLOCKED
    assert len(world.plex.matched) == 1, "nothing is sent over a person's choice"

    world.service.resolve_plex(_ADMIN, _ID)
    assert world.tunnel().state is TunnelState.DONE


def test_an_item_still_matched_to_nothing_is_sent_its_match_again(world: _World) -> None:
    """Nobody chose anything: the match is sent until Plex shows it."""
    world.plex.applied = None
    world.plex.scan(world.folder, own="local://5521")
    world.run()
    world.clock.now += 60
    world.plex.applied = [_HELD]
    world.run()
    world.clock.now += 60

    assert world.run() is TunnelRunOutcome.DONE
    assert len(world.plex.matched) == 2


def test_a_correction_asked_on_the_card_is_sent_over_the_match_made_before_it(world: _World) -> None:
    """The later choice wins: slow to show, it is sent again at the next look as any other."""
    world.plex.applied = None
    world.plex.scan(world.folder, _WRONG, own="plex://movie/plex-s-own")
    world.run()
    world.plex.scan(world.folder, "tmdb://555", own="plex://movie/by-hand")
    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.BLOCKED

    world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie"))
    world.plex.applied = [_HELD]
    assert world.run() is TunnelRunOutcome.WAITING
    assert len(world.plex.matched) == 3
    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.DONE


def test_a_held_id_plex_resolves_to_several_media_is_never_guessed(world: _World) -> None:
    """No first candidate taken on faith: the person is asked at once."""
    world.plex.scan(world.folder, _WRONG)
    world.plex.candidates = [_CANDIDATE, PlexMatchCandidate("plex://movie/other", "Inception", 2010)]

    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.plex.matched == []


def test_a_medium_plex_holds_without_the_id_compared_is_recognised_by_its_own(world: _World) -> None:
    """Plex resolves the held id to the very medium it matched, for which it lists no provider id: they agree."""
    world.plex.scan(world.folder, own=_CANDIDATE.guid)

    assert world.run() is TunnelRunOutcome.DONE
    assert world.plex.matched == []


def test_an_item_still_showing_another_id_under_the_right_guid_is_waited_for(world: _World) -> None:
    """Its provider ids read back after its own guid: nothing is sent again meanwhile, nothing passes either."""
    world.plex.scan(world.folder, _WRONG, own=_CANDIDATE.guid)

    assert world.run() is TunnelRunOutcome.WAITING
    assert world.plex.matched == []


def _filed_again(world: _World) -> TunnelRunOutcome:
    """File a new release of the same film into the same folder, the former journey ended, and check it.

    Args:
        world: The world.

    Returns:
        How the new journey's execution ended.
    """
    world.clock.now += 100
    now = int(world.clock.now)
    world.store.tunnels.save(Tunnel(id=TunnelId("tunnel-2"), created_at=now, updated_at=now))
    return world.run(tunnel_id=TunnelId("tunnel-2"))


@pytest.mark.parametrize("wrong", [_WRONG, None], ids=["another_id", "no_id"])
def test_a_match_a_person_confirmed_stands_at_the_next_filing(world: _World, wrong: str | None) -> None:
    """« Plex has it right »: a new release of the film neither sends another match nor asks again."""
    guids = () if wrong is None else (wrong,)
    world.plex.scan(world.folder, *guids, own="plex://movie/chosen", added=1000)
    world.plex.candidates = []
    if wrong is None:
        assert world.run() is TunnelRunOutcome.WAITING
        world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    world.clock.now += 60
    world.service.resolve_plex(_ADMIN, _ID)
    world.plex.candidates = [_CANDIDATE]

    assert _filed_again(world) is TunnelRunOutcome.DONE
    assert world.plex.matched == []


def test_another_medium_of_the_confirmed_title_is_not_what_was_confirmed(world: _World) -> None:
    """Neither has an id of the provider compared: Plex's own guid tells the two apart, the title does not."""
    world.plex.candidates = []
    world.plex.scan(world.folder, title="Amber Tide", own="plex://movie/chosen", added=1000)
    assert world.run() is TunnelRunOutcome.WAITING
    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    world.clock.now += 60
    world.service.resolve_plex(_ADMIN, _ID)
    world.plex.scan(world.folder, title="Amber Tide", own="plex://movie/namesake", added=1000)

    assert _filed_again(world) is not TunnelRunOutcome.DONE


def test_one_medium_plex_renamed_since_is_still_what_was_confirmed(world: _World) -> None:
    """Two titles of one medium: the guid is the same, so nobody is asked again."""
    world.plex.candidates = []
    world.plex.scan(world.folder, title="Amber Tide", own="plex://movie/chosen", added=1000)
    assert world.run() is TunnelRunOutcome.WAITING
    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    world.clock.now += 60
    world.service.resolve_plex(_ADMIN, _ID)
    world.plex.scan(world.folder, title="The Amber Tide", own="plex://movie/chosen", added=1000)

    assert _filed_again(world) is TunnelRunOutcome.DONE


def test_the_confirmed_matches_read_for_a_dispatch_by_hand(world: _World, tmp_path: Path) -> None:
    """The confirmation of the card stands for a dispatch outside the journeys, for that folder and match alone."""
    world.plex.scan(world.folder, _WRONG, added=1000)
    world.plex.candidates = []
    assert world.run() is TunnelRunOutcome.BLOCKED
    confirmed = ConfirmedMatches(tmp_path / "app.db")
    shown = check_folder(
        world.plex,  # type: ignore[arg-type]
        folder=world.folder,
        kind="movie",
        title=world.folder.name,
        original_title=None,
        external_ids=ExternalIds(tmdb=ProviderIds(series_id=_HELD.removeprefix("tmdb://"))),
    )
    assert not confirmed(world.folder, shown)
    world.clock.now += 60
    world.service.resolve_plex(_ADMIN, _ID)

    assert confirmed(world.folder, shown)
    assert not confirmed(world.folder.parent / "Another (2010)", shown)
    assert not confirmed(world.folder, replace(shown, plex_guids=["tmdb://555"]))
    assert not ConfirmedMatches(tmp_path / "absent.db")(world.folder, shown)


def test_a_confirmed_match_plex_shows_no_longer_is_not_what_was_confirmed(world: _World) -> None:
    """Another medium than the one confirmed: the item was there before, so a person is asked again."""
    world.plex.scan(world.folder, _WRONG, added=1000)
    world.plex.candidates = []
    assert world.run() is TunnelRunOutcome.BLOCKED
    world.clock.now += 60
    world.service.resolve_plex(_ADMIN, _ID)
    world.plex.candidates = [_CANDIDATE]
    world.plex.scan(world.folder, "tmdb://555", added=1000)

    assert _filed_again(world) is TunnelRunOutcome.BLOCKED
    assert world.plex.matched == []


def test_a_match_that_was_in_plex_before_the_filing_is_asked_about_never_overwritten(world: _World) -> None:
    """It may have been made by hand in Plex, which does not say so: the person chooses."""
    world.plex.scan(world.folder, _WRONG, added=500)

    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.plex.matched == []


def test_a_new_item_dated_by_its_file_is_put_right(world: _World) -> None:
    """Plex may give a new item its file's date: that says nothing of an older item."""
    os.utime(world.folder / "Inception.mkv", (500, 500))
    world.plex.scan(world.folder, _WRONG, added=500)

    assert world.run() is TunnelRunOutcome.WAITING
    assert world.plex.matched == [("42", _CANDIDATE.guid)]


def test_a_match_made_in_plex_after_the_card_is_not_overwritten_by_the_recheck(world: _World) -> None:
    """The person matched the item in Plex, then « Revérifier »: read again, never sent over."""
    _blocked_on_a_mismatch(world)
    world.plex.scan(world.folder, "tmdb://555", updated=int(world.clock.now))
    world.service.requeue(_ADMIN, _ID)

    assert world.run() is TunnelRunOutcome.WAITING
    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.plex.matched == []


@pytest.mark.parametrize("environment", ["staging", "dev"])
def test_a_sandbox_s_check_never_matches_an_item_outside_its_own_roots(
    world: _World, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """The server is production's too: a folder under no marked root is read, never re-matched."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)
    world.plex.scan(world.folder, _WRONG)

    assert world.run() is TunnelRunOutcome.BLOCKED
    assert (world.plex.searched, world.plex.matched) == ([], [])


def test_a_right_guid_under_another_title_passes(world: _World) -> None:
    """One medium named two ways is one medium: its id says so, and nobody is asked."""
    world.plex.scan(world.folder, _HELD, title="Something Else")

    assert world.run() is TunnelRunOutcome.DONE


def test_a_right_guid_under_our_title_and_its_year_passes(world: _World) -> None:
    """Plex adds the year to a title several media bear: the id settles it, no one is asked."""
    world.plex.scan(world.folder, _HELD, title="Inception (2010)")

    assert world.run() is TunnelRunOutcome.DONE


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


def test_a_show_known_by_tmdb_only_is_compared_on_it(world: _World) -> None:
    """No TVDB id to compare: the check read « no id » and failed a show rightly filed (replay of 2026-12-28, D3)."""
    (world.folder / "Inception.nfo").unlink()
    (world.folder / "tvshow.nfo").write_text(
        '<tvshow><title>Inception</title><uniqueid type="tmdb">27205</uniqueid></tvshow>', encoding="utf-8"
    )
    world.plex.scan(world.folder, _HELD)

    assert world.run() is TunnelRunOutcome.DONE


def test_a_film_known_by_tvdb_only_is_compared_on_it(world: _World) -> None:
    """The film's half of the same rule: another TVDB id is a disagreement, never a missing id."""
    (world.folder / "Inception.nfo").write_text(
        '<movie><title>Inception</title><uniqueid type="tvdb">113</uniqueid></movie>', encoding="utf-8"
    )
    world.plex.scan(world.folder, "tvdb://999")
    world.plex.candidates = []

    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_details["held_key"] == "tvdb:113"


def test_a_folder_no_plex_section_covers_says_so_at_once(world: _World) -> None:
    """No scan will ever show it: the cause is the missing section, never a match still awaited."""
    world.plex.root = world.folder.parent.parent / "elsewhere"

    assert world.run() is TunnelRunOutcome.BLOCKED

    tunnel = world.tunnel()
    assert tunnel.block_reason is BlockReason.PLEX_MATCH
    assert tunnel.block_details == {"cause": "no_section", "held_title": "Inception", "held_key": "tmdb:27205"}
    with pytest.raises(NothingToConfirm):
        world.service.resolve_plex(_ADMIN, _ID)
    # A section made since covers it: the relaunch checks again.
    world.plex.root = world.folder.parent
    world.plex.scan(world.folder, _HELD)
    world.service.requeue(_ADMIN, _ID)
    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.DONE


def _filed_episode(world: _World, *, in_plex: tuple[str, ...]) -> None:
    """File S01E13 of a show Plex already knows by an earlier episode.

    Args:
        world: The world.
        in_plex: The names of the episode files Plex lists.
    """
    (world.folder / "Inception.nfo").unlink()
    (world.folder / "tvshow.nfo").write_text(
        '<tvshow><title>Inception</title><uniqueid type="tvdb">81189</uniqueid></tvshow>', encoding="utf-8"
    )
    season = world.folder / "Saison 01"
    season.mkdir()
    for name in ("S01E12 - Before.mkv", "S01E13 - Filed.mkv"):
        (season / name).write_bytes(b"x")
    files = [str(season / name) for name in in_plex]
    world.plex.items["42"] = PlexItem("42", "Inception", ["tvdb://81189"], files, [str(world.folder)])
    world.store.tunnels.save(Tunnel(id=_ID, created_at=900, updated_at=900, season=1, episode=13, carried=((1, 13),)))


def test_an_episode_plex_has_not_scanned_is_not_verified_by_its_show(world: _World) -> None:
    """The show was known before the filing: the episode itself is waited for, then said not found."""
    _filed_episode(world, in_plex=("S01E12 - Before.mkv",))

    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    details = world.tunnel().block_details
    assert (details["cause"], details["held_title"]) == ("not_found", "Inception S01E13")


def test_an_episode_plex_lists_is_verified_whatever_its_title_there(world: _World) -> None:
    """Plex may show another title for the episode: its file is there, it is verified."""
    _filed_episode(world, in_plex=("S01E12 - Before.mkv", "S01E13 - Filed.mkv"))

    assert world.run() is TunnelRunOutcome.DONE


@pytest.mark.parametrize(
    "listed", ["Saison 01/S01E13 - Old.avi", "../../Other disk/Inception/Saison 01/S01E13 - Copy.mkv"]
)
def test_another_file_of_the_same_episode_does_not_verify_the_one_filed(world: _World, listed: str) -> None:
    """Plex still lists the file replaced, or a copy in another folder: the file filed is waited for."""
    _filed_episode(world, in_plex=("S01E12 - Before.mkv",))
    files = [*world.plex.items["42"].files, str((world.folder / listed).resolve())]
    world.plex.items["42"] = PlexItem("42", "Inception", ["tvdb://81189"], files, [str(world.folder)])

    assert world.run() is TunnelRunOutcome.WAITING


def test_an_episode_deleted_before_its_check_is_not_waited_for(world: _World) -> None:
    """Nothing of it is left in the library: there is nothing Plex could show."""
    _filed_episode(world, in_plex=("S01E12 - Before.mkv",))
    (world.folder / "Saison 01" / "S01E13 - Filed.mkv").unlink()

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


def test_a_filed_folder_deleted_since_closes_the_tunnel(world: _World) -> None:
    """Row 588 (I-10): the filed medium left the library before its check: closed ``files_absent``, no block."""
    shutil.rmtree(world.folder)

    assert world.run() is TunnelRunOutcome.CLOSED

    tunnel = world.tunnel()
    assert (tunnel.state, tunnel.closure_reason, tunnel.block_reason) == (
        TunnelState.CLOSED,
        ClosureReason.FILES_ABSENT,
        None,
    )
    assert world.plex.refreshed == []


def test_a_filed_folder_on_an_unmounted_volume_waits_for_the_remount(world: _World) -> None:
    """The volume gone, the folder is not deleted: ``content_missing``, lifted on its own at the remount."""
    shutil.rmtree(world.folder)
    world.folder = Path("/Volumes/Gone/films") / world.folder.name
    rung = PlexMatchRung(world.plex, clock=world.clock, mounted=lambda volume: False)
    tunnel = Tunnel(id=_ID, created_at=900, updated_at=900, filed_path=str(world.folder))

    with pytest.raises(RungBlocked) as blocked:
        rung(tunnel, None)

    assert blocked.value.reason is BlockReason.CONTENT_MISSING


def test_plex_unreachable_blocks_on_a_cause_that_lifts(world: _World) -> None:
    """No answer from Plex: ``plex_unreachable``, resumed on its own once it answers."""
    world.plex.reachable = False

    assert world.run() is TunnelRunOutcome.BLOCKED
    tunnel = world.tunnel()
    assert (tunnel.block_reason, tunnel.resumes) == (BlockReason.PLEX_UNREACHABLE, Resumes.AUTO)


def test_the_first_medium_of_an_empty_section_waits_then_passes(world: _World) -> None:
    """Plex answers and its section holds nothing yet: a folder it has not read is a wait, never an outage."""
    world.plex.items.clear()

    assert world.run() is TunnelRunOutcome.WAITING
    assert world.tunnel().block_reason is None

    world.clock.now += 60
    world.plex.scan(world.folder, _HELD)
    assert world.run() is TunnelRunOutcome.DONE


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
    """Leave the tunnel blocked on a mismatched match: Plex held no medium of the id then, and holds it since.

    Args:
        world: The world.
    """
    world.plex.scan(world.folder, _WRONG)
    world.plex.candidates = []
    assert world.run() is TunnelRunOutcome.BLOCKED
    world.plex.candidates = [_CANDIDATE]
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


@pytest.mark.parametrize("environment", ["staging", "dev"])
def test_a_sandbox_never_corrects_an_item_outside_its_own_roots(
    world: _World, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """A sandbox shares prod's Plex server: a folder under none of its marked roots is never re-matched."""
    _blocked_on_a_mismatch(world)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)

    with pytest.raises(PlexCorrectionRefused) as refused:
        world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie"))

    assert refused.value.reason == "no_match"
    assert world.plex.searched == []
    assert world.plex.matched == []


def test_a_sandbox_corrects_an_item_under_its_own_root(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Under its own marked, mounted root, the sandbox re-matches its own item."""
    from personalscraper.conf import sandbox_guard
    from personalscraper.conf.environment import Environment

    _blocked_on_a_mismatch(world)
    disk = world.folder.parent.parent
    (disk / sandbox_guard.root_marker(Environment.DEV)).write_bytes(b"")
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")

    world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie"))

    assert world.plex.matched == [("42", _CANDIDATE.guid)]


def test_a_correction_not_visible_yet_waits_then_blocks(world: _World) -> None:
    """Plex applies a match late: the corrected check waits the same bound before it blocks again."""
    _blocked_on_a_mismatch(world)
    world.plex.applied = None
    world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie"))

    assert world.run() is TunnelRunOutcome.WAITING
    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_reason is BlockReason.PLEX_MATCH


@pytest.mark.parametrize("in_place", [False, True], ids=["filed", "corrected_in_place"])
def test_a_check_asked_again_of_an_unchanged_item_reads_it_once_more(world: _World, in_place: bool) -> None:
    """« Revérifier » alone, on the item it was blocked on: one more look, not the wait of a correction."""
    world.plex.candidates = []
    if in_place:
        _corrected_in_place(world)
        world.plex.scan(world.folder, _WRONG)
        assert _check_correction(world) is TunnelRunOutcome.WAITING
        world.clock.now += PLEX_WAIT_S
        assert _check_correction(world) is TunnelRunOutcome.BLOCKED
    else:
        _blocked_on_a_mismatch(world)
    world.plex.candidates = []
    world.service.requeue(_ADMIN, _ID)

    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_details["cause"] == "guid_mismatch"


def test_a_check_asked_again_of_an_item_plex_is_changing_waits_for_it_to_settle(world: _World) -> None:
    """Changed a moment ago, the item is not its answer yet: the check waits past the short bound."""
    _blocked_on_a_mismatch(world)
    world.plex.candidates = []
    world.service.requeue(_ADMIN, _ID)
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += 60
    world.plex.items["42"].updated_at = int(world.clock.now) - 10
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.BLOCKED


def test_a_check_asked_again_of_another_item_waits_for_plex(world: _World) -> None:
    """The item Plex shows now is another than the one blocked on: Plex read the folder again, and it waits."""
    _blocked_on_a_mismatch(world)
    world.plex.candidates = []
    del world.plex.items["42"]
    world.plex.scan(world.folder, _WRONG, key="43")
    world.service.requeue(_ADMIN, _ID)
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.WAITING


def test_a_medium_scraped_again_since_the_block_waits_as_a_correction(world: _World) -> None:
    """Its scrape ran since: Plex is asked to read a folder that changed, never a check asked again alone."""
    world.plex.candidates = []
    _corrected_in_place(world)
    world.plex.scan(world.folder, _WRONG)
    assert _check_correction(world) is TunnelRunOutcome.WAITING
    world.clock.now += PLEX_WAIT_S
    assert _check_correction(world) is TunnelRunOutcome.BLOCKED
    tunnel = world.tunnel()
    tunnel.resume(int(world.clock.now) + 5)
    tunnel.advance(Rung.SCRAPE, int(world.clock.now) + 5)
    world.store.tunnels.save(tunnel)
    world.clock.now += 10
    assert _check_correction(world) is TunnelRunOutcome.WAITING

    world.clock.now += 60
    assert _check_correction(world) is TunnelRunOutcome.WAITING


def test_a_mismatch_names_the_years_that_tell_two_films_of_one_title_apart(world: _World) -> None:
    """The year Plex displays and the year held, beside the two titles."""
    world.plex.candidates = []
    nfo = world.folder / "Inception.nfo"
    nfo.write_text(nfo.read_text(encoding="utf-8").replace("<movie>", "<movie><year>2010</year>"), encoding="utf-8")
    world.plex.scan(world.folder, _WRONG)
    [world.plex.items["42"]] = _parse_items(
        {
            "MediaContainer": {
                "Metadata": [
                    {
                        "ratingKey": "42",
                        "title": "Inception",
                        "year": 1998,
                        "Guid": [{"id": _WRONG}],
                        "Media": [{"Part": [{"file": str(world.folder / "Inception.mkv")}]}],
                    }
                ]
            }
        }
    )

    assert world.run() is TunnelRunOutcome.BLOCKED

    details = world.tunnel().block_details
    assert (details["match_year"], details["held_year"]) == (1998, 2010)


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


_HELD_KEY = AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie")


def test_a_candidate_search_that_fails_is_tried_again_then_the_disagreement_is_asked(world: _World) -> None:
    """The item's guids were read and disagree: never an outage, searched again at each look, asked past the wait."""
    world.plex.searchable = False
    world.plex.scan(world.folder, _WRONG, title="Interception")

    assert world.run() is TunnelRunOutcome.WAITING
    world.clock.now += 60
    assert world.run() is TunnelRunOutcome.WAITING
    assert world.plex.searched == [("42", "tmdb-27205")] * 2

    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    tunnel = world.tunnel()
    assert (tunnel.block_reason, tunnel.block_details["cause"]) == (BlockReason.PLEX_MATCH, "guid_mismatch")


def test_an_item_that_cannot_be_read_is_plex_unreachable(world: _World) -> None:
    """Listed but not readable: nothing was compared, so Plex did not answer."""
    world.plex.scan(world.folder, _HELD)
    world.plex.unread = True

    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_reason is BlockReason.PLEX_UNREACHABLE


@pytest.mark.parametrize("guids", [(), ("local://5521",)], ids=["none", "local"])
def test_an_item_with_no_provider_guid_yet_waits(world: _World, guids: tuple[str, ...]) -> None:
    """Listed before Plex matched it: within the bound the rung waits, then reads the match."""
    world.plex.scan(world.folder, *guids)

    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += 60
    world.plex.scan(world.folder, _HELD)
    assert world.run() is TunnelRunOutcome.DONE


@pytest.mark.parametrize("own", ["", "local://5521"], ids=["none", "local"])
def test_an_item_plex_did_not_recognise_blocks_past_the_wait(world: _World, own: str) -> None:
    """Past the bound, an item Plex matched to nothing is said unrecognised: its item to correct, nothing to confirm."""
    world.plex.candidates = []
    world.plex.scan(world.folder, title="Paris Jamais Vu", own=own)
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    details = world.tunnel().block_details
    assert (world.tunnel().block_reason, details["cause"], details["rating_key"]) == (
        BlockReason.PLEX_MATCH,
        "unrecognised",
        "42",
    )

    with pytest.raises(NothingToConfirm):
        world.service.resolve_plex(_ADMIN, _ID)
    assert world.tunnel().state is TunnelState.BLOCKED
    world.plex.candidates = [_CANDIDATE]
    world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=27205), "movie"))
    assert world.plex.matched == [("42", _CANDIDATE.guid)]


def test_an_item_matched_with_no_provider_guid_is_a_match_to_confirm(world: _World) -> None:
    """Plex holds some of its own films with no TMDB nor TVDB id: it named the medium, so its title can be confirmed."""
    world.plex.candidates = []
    world.plex.scan(world.folder, title="Paris Jamais Vu", own="plex://movie/5d77682a6f4521001ea9b1c2")
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    details = world.tunnel().block_details
    assert (details["cause"], details["match_title"]) == ("guid_mismatch", "Paris Jamais Vu")

    world.service.resolve_plex(_ADMIN, _ID)
    assert world.tunnel().state is TunnelState.DONE


def test_one_plex_blip_keeps_the_grace_of_a_corrected_match(world: _World) -> None:
    """Corrected, then Plex unreachable and back: the correction not visible yet still waits."""
    _blocked_on_a_mismatch(world)
    world.plex.applied = None
    world.service.resolve_plex(_ADMIN, _ID, correction=_HELD_KEY)
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += 60
    world.plex.reachable = False
    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_reason is BlockReason.PLEX_UNREACHABLE
    world.clock.now += 60
    world.plex.reachable = True
    world.service.lift(_ADMIN, world.tunnel())

    assert world.run() is TunnelRunOutcome.WAITING


def _blocked_not_found(world: _World) -> None:
    """Leave the tunnel blocked on a folder Plex still does not know after the wait.

    Args:
        world: The world.
    """
    assert world.run() is TunnelRunOutcome.WAITING
    world.clock.now += PLEX_WAIT_S
    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_details["cause"] == "not_found"
    world.events.clear()


def test_a_folder_plex_did_not_find_cannot_be_confirmed(world: _World) -> None:
    """Plex matched nothing: there is no match to confirm, the block is kept."""
    _blocked_not_found(world)

    with pytest.raises(IllegalMove):
        world.service.resolve_plex(_ADMIN, _ID)

    assert (world.tunnel().state, world.tunnel().block_reason) == (TunnelState.BLOCKED, BlockReason.PLEX_MATCH)


def test_a_folder_plex_did_not_find_is_checked_again_by_a_relaunch(world: _World) -> None:
    """« Revérifier » is the journey's relaunch: the check runs again from the Plex rung."""
    _blocked_not_found(world)

    world.clock.now += 60
    world.service.requeue(_ADMIN, _ID)
    world.plex.scan(world.folder, _HELD)

    assert world.run() is TunnelRunOutcome.DONE


def test_correcting_a_folder_plex_found_since_matches_its_item(world: _World) -> None:
    """« Corriger » after a not-found block looks the folder up again and matches the item found."""
    _blocked_not_found(world)
    world.clock.now += 60
    world.plex.scan(world.folder, _WRONG)

    assert world.service.resolve_plex(_ADMIN, _ID, correction=_HELD_KEY) is not None

    assert world.plex.matched == [("42", _CANDIDATE.guid)]
    assert world.run() is TunnelRunOutcome.DONE


def test_correcting_a_not_found_folder_with_plex_unreachable_is_refused(world: _World) -> None:
    """The look-up has no answer: refused ``plex_unreachable``, the block kept."""
    _blocked_not_found(world)
    world.plex.reachable = False

    with pytest.raises(PlexCorrectionRefused) as refused:
        world.service.resolve_plex(_ADMIN, _ID, correction=_HELD_KEY)

    assert refused.value.reason == "plex_unreachable"
    assert world.tunnel().block_reason is BlockReason.PLEX_MATCH


def test_a_correction_to_another_identity_is_refused_before_plex_is_asked(world: _World) -> None:
    """Only the identity held is sent: another one could never pass the check."""
    _blocked_on_a_mismatch(world)

    with pytest.raises(PlexCorrectionRefused) as refused:
        world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.of(MediaRef(tmdb_id=550), "movie"))

    assert refused.value.reason == "identity_not_held"
    assert (world.plex.searched, world.plex.matched) == ([], [])
    assert world.tunnel().block_reason is BlockReason.PLEX_MATCH
    assert world.store.runs.open_for_tunnel(_ID) == ()


def test_a_correction_may_name_the_held_medium_by_another_of_its_nfo_ids(world: _World) -> None:
    """The NFO names the held medium at several providers: each of its ids is that identity."""
    (world.folder / "Inception.nfo").write_text(
        '<movie><title>Inception</title><uniqueid type="tmdb">27205</uniqueid>'
        '<uniqueid type="imdb">tt1375666</uniqueid></movie>',
        encoding="utf-8",
    )
    _blocked_on_a_mismatch(world)

    world.service.resolve_plex(_ADMIN, _ID, correction=AcquisitionKey.parse("imdb:tt1375666"))

    assert world.plex.searched == [("42", "imdb-tt1375666")]


@pytest.mark.parametrize("cause", ["waiting", "blocked"])
def test_a_filed_tunnel_is_not_rescraped(world: _World, cause: str) -> None:
    """A filed medium left the staging: the service refuses to climb back to its scrape."""
    if cause == "waiting":
        assert world.run() is TunnelRunOutcome.WAITING
    else:
        _blocked_on_a_mismatch(world)
    before = (world.tunnel().state, world.tunnel().block_reason)

    with pytest.raises(IllegalMove):
        world.service.rescrape(_ADMIN, _ID)

    assert (world.tunnel().state, world.tunnel().block_reason) == before
    assert world.store.runs.open_for_tunnel(_ID) == ()


@pytest.mark.parametrize("reason", [BlockReason.PLEX_MATCH, BlockReason.PLEX_UNREACHABLE])
def test_row_119_a_rescrape_of_a_tunnel_blocked_on_plex_is_refused_as_a_filed_medium(
    world: _World, reason: BlockReason
) -> None:
    """Row 119: the Plex block is kept and the refusal is its own type, which the route layer can map.

    A plain ``IllegalMove`` is also what a running tunnel's refusal is (answered ``library.locked``):
    the route layer must tell « its medium is filed » from it.

    Args:
        world: The Plex rung's world.
        reason: The Plex rung's block.
    """
    if reason is BlockReason.PLEX_MATCH:
        _blocked_on_a_mismatch(world)
    else:
        world.plex.reachable = False
        assert world.run() is TunnelRunOutcome.BLOCKED
    before = world.tunnel()
    assert (before.state, before.block_reason) == (TunnelState.BLOCKED, reason)

    with pytest.raises(MediumFiled):
        world.service.rescrape(_ADMIN, _ID)

    after = world.tunnel()
    assert (after.state, after.rung, after.block_reason, after.blocked_since) == (
        TunnelState.BLOCKED,
        Rung.PLEX,
        reason,
        before.blocked_since,
    )
    assert after.failed_step is None
    assert world.store.runs.open_for_tunnel(_ID) == ()


@pytest.mark.parametrize("cause", ["waiting", "blocked"])
def test_a_rescrape_queued_behind_a_filing_does_not_run(world: _World, cause: str) -> None:
    """Asked while the dispatch ran: the filed tunnel runs no rung, and the request is not run."""
    if cause == "waiting":
        assert world.run() is TunnelRunOutcome.WAITING
    else:
        _blocked_on_a_mismatch(world)
    before = world.tunnel()
    ran: list[Rung] = []
    kernels = {rung: lambda tunnel, medium, rung=rung: ran.append(rung) for rung in Rung}
    world.clock.now += 60

    outcome = run_tunnel(_ID, world.context(kernels), action=TunnelAction.RESCRAPE)

    assert (outcome, ran) == (TunnelRunOutcome.NOT_RUN, [])
    after = world.tunnel()
    assert (after.state, after.rung, after.block_reason) == (before.state, before.rung, before.block_reason)


def test_a_rescrape_that_failed_before_running_blocks_a_filed_tunnel_on_plex(world: _World) -> None:
    """A rescrape's worker failed to start: the filed tunnel is blocked on its own rung, never the scrape."""
    assert world.run() is TunnelRunOutcome.WAITING

    world.clock.now += 60
    kernels: dict[Rung, Callable[..., None]] = {}
    assert block_failed_execution(_ID, world.context(kernels), action=TunnelAction.RESCRAPE, error=OSError("boom"))

    assert (world.tunnel().rung, world.tunnel().block_reason) == (Rung.PLEX, BlockReason.STEP_ERROR)


@pytest.mark.parametrize(
    ("guids", "outcome"),
    [
        (("tmdb://999", "tvdb://81189"), TunnelRunOutcome.DONE),
        (("tmdb://27205", "tvdb://999"), TunnelRunOutcome.BLOCKED),
    ],
)
def test_a_show_agrees_on_its_tvdb_id_alone(world: _World, guids: tuple[str, str], outcome: TunnelRunOutcome) -> None:
    """A show's TVDB id decides: its TMDB id neither passes nor fails the check."""
    world.plex.candidates = []
    (world.folder / "Inception.nfo").unlink()
    (world.folder / "tvshow.nfo").write_text(
        '<tvshow><title>Inception</title><uniqueid type="tvdb">81189</uniqueid>'
        '<uniqueid type="tmdb">27205</uniqueid></tvshow>',
        encoding="utf-8",
    )
    world.plex.scan(world.folder, *guids)

    assert world.run() is outcome
    if outcome is TunnelRunOutcome.BLOCKED:
        assert world.tunnel().block_details["held_key"] == "tvdb:81189"


def test_the_original_title_is_not_a_suspect_title(world: _World) -> None:
    """The right guid displayed under the original title agrees."""
    (world.folder / "Inception.nfo").write_text(
        "<movie><title>Origine</title><originaltitle>Inception</originaltitle>"
        '<uniqueid type="tmdb">27205</uniqueid></movie>',
        encoding="utf-8",
    )
    world.plex.scan(world.folder, _HELD, title="Inception")

    assert world.run() is TunnelRunOutcome.DONE


def test_the_match_key_is_the_guid_of_the_provider_compared(world: _World) -> None:
    """The block names what Plex matched at the compared provider, whatever its guids' order."""
    world.plex.candidates = []
    world.plex.scan(world.folder, "imdb://tt1", _WRONG, "tvdb://5")

    assert world.run() is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_details["match_key"] == "tmdb:999"


def _without_the_right() -> Actor:
    """An account holding no right on the pipeline.

    Returns:
        The actor.
    """
    return Actor(
        account_id=AccountId("account-reader"),
        name="reader",
        role_id=RoleId("reader"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset({Right.ACQUISITION_SEE_OTHERS}),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )


def _read_only() -> Actor:
    """The admin under a read-only instance's ceiling.

    Returns:
        The actor.
    """
    return Actor.system(
        InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True), account_id=AccountId("account-admin"), name="admin"
    )


@pytest.mark.parametrize("actor", [_without_the_right(), _read_only()], ids=["no_right", "read_only"])
@pytest.mark.parametrize("correction", [None, _HELD_KEY], ids=["confirm", "correct"])
def test_only_who_may_resolve_a_match_answers_it(
    world: _World, actor: Actor, correction: AcquisitionKey | None
) -> None:
    """Refused before anything: nothing sent to Plex, the block kept."""
    _blocked_on_a_mismatch(world)

    with pytest.raises(AppForbidden):
        world.service.resolve_plex(actor, _ID, correction=correction)

    assert (world.plex.searched, world.plex.matched) == ([], [])
    assert world.tunnel().block_reason is BlockReason.PLEX_MATCH


@pytest.mark.parametrize("actor", [_without_the_right(), _read_only()], ids=["no_right", "read_only"])
def test_only_who_may_run_the_pipeline_rechecks(world: _World, actor: Actor) -> None:
    """Refused: no request queued."""
    assert world.run() is TunnelRunOutcome.WAITING

    with pytest.raises(AppForbidden):
        world.service.recheck(actor, world.tunnel())

    assert world.store.runs.open_for_tunnel(_ID) == ()


def test_a_tunnel_ended_while_plex_was_matching_stays_ended(world: _World) -> None:
    """The tunnel is read again after the Plex call: one abandoned meanwhile is not queued again."""
    _blocked_on_a_mismatch(world)
    world.plex.on_match = lambda: world.service.abandon(_ADMIN, _ID)

    with pytest.raises(IllegalMove):
        world.service.resolve_plex(_ADMIN, _ID, correction=_HELD_KEY)

    assert world.tunnel().state is TunnelState.DONE
    assert world.store.runs.open_for_tunnel(_ID) == ()


@pytest.mark.parametrize("correction", [None, _HELD_KEY], ids=["confirm", "correct"])
def test_answering_a_match_announces_the_block_lifted(world: _World, correction: AcquisitionKey | None) -> None:
    """Either answer lifts the Plex block, announced."""
    _blocked_on_a_mismatch(world)

    world.service.resolve_plex(_ADMIN, _ID, correction=correction)

    assert [e.reason for e in world.events if isinstance(e, TunnelResumed)] == [BlockReason.PLEX_MATCH]


def test_the_plex_check_holds_no_staging_folder_lock(world: _World, tmp_path: Path) -> None:
    """The medium left the staging: a new release working on the old folder's name does not stop the check."""
    old_folder = tmp_path / "staging" / "movies" / "Inception (2010)"
    assert world.run() is TunnelRunOutcome.WAITING
    tunnel = world.tunnel()
    tunnel.staging_path = str(old_folder)
    world.store.tunnels.save(tunnel)
    world.plex.scan(world.folder, _HELD)
    held = acquire_tunnel_lock(old_folder, lambda: False, tunnel_locks_dir_for(world.data_dir))
    assert held is not None and held != tunnel_lock_key(_ID)

    try:
        assert world.run() is TunnelRunOutcome.DONE
    finally:
        release_tunnel_lock(held)


def test_a_wait_left_for_an_earlier_rung_is_not_recorded_done(world: _World) -> None:
    """A rung that waited, climbed back over by a rescrape: its stay ends unfinished, never done."""

    def waits(tunnel: Tunnel, medium: Path | None) -> None:
        """Wait on the rung.

        Args:
            tunnel: The tunnel.
            medium: Unused.

        Raises:
            RungWaiting: Always.
        """
        raise RungWaiting("not here yet")

    kernels: dict[Rung, Callable[..., None]] = {rung: lambda tunnel, medium: None for rung in Rung}
    kernels[Rung.VERIFY] = waits
    del kernels[Rung.PLEX]
    assert run_tunnel(_ID, world.context(kernels)) is TunnelRunOutcome.WAITING

    kernels[Rung.VERIFY] = lambda tunnel, medium: None
    world.clock.now += 60
    assert run_tunnel(_ID, world.context(kernels), action=TunnelAction.RESCRAPE) is TunnelRunOutcome.DONE

    assert [e.state for e in world.tunnel().rungs if e.rung is Rung.VERIFY] == [RungState.RUNNING, RungState.DONE]


def test_a_kill_after_the_filing_blocks_the_check_which_a_relaunch_runs(world: _World) -> None:
    """A kill asked once the medium is filed stops before the check, blocked on it; a relaunch checks Plex."""
    filed: list[bool] = []

    def dispatch(tunnel: Tunnel, medium: Path | None) -> None:
        """File, the kill asked meanwhile.

        Args:
            tunnel: The tunnel.
            medium: Unused.
        """
        tunnel.filed_path = str(world.folder)
        filed.append(True)

    kernels: dict[Rung, Callable[..., None]] = {rung: lambda tunnel, medium: None for rung in Rung}
    kernels[Rung.DISPATCH] = dispatch
    context = TunnelRunContext(
        world.store.tunnels,
        kernels,
        world.data_dir,
        world.bus,
        world.clock,
        killed=lambda: bool(filed),
        writer_running=lambda: False,
    )

    assert run_tunnel(_ID, context) is TunnelRunOutcome.KILLED
    assert block_failed_execution(_ID, context, action=TunnelAction.START, error=OSError("killed"))
    assert (world.tunnel().rung, world.tunnel().block_reason) == (Rung.PLEX, BlockReason.STEP_ERROR)

    world.clock.now += 60
    world.service.requeue(_ADMIN, _ID)
    world.plex.scan(world.folder, _HELD)
    assert world.run() is TunnelRunOutcome.DONE


def _corrected_in_place(world: _World) -> None:
    """Queue the tunnel of a filed film's correction, its new sheet written: only its Plex check is left.

    Args:
        world: The world.
    """
    folder = str(world.folder)
    tunnel = Tunnel(id=_ID, created_at=900, updated_at=900, staging_path=folder, filed_path=folder)
    tunnel.advance(Rung.SCRAPE, 950)
    world.store.tunnels.save(tunnel)


def _check_correction(world: _World) -> TunnelRunOutcome:
    """Run the correction's Plex check: its scrape passes, then Plex is read.

    Args:
        world: The world.

    Returns:
        How the execution ended.
    """
    kernels: dict[Rung, Callable[..., None]] = {rung: lambda tunnel, medium: None for rung in Rung}
    kernels[Rung.PLEX] = PlexMatchRung(world.plex, clock=world.clock)
    return run_tunnel(_ID, world.context(kernels), action=TunnelAction.RESUME)


def test_a_correction_waits_while_plex_still_shows_the_former_medium(world: _World) -> None:
    """The check runs as soon as the scan is asked: Plex's former item is no answer to it."""
    _corrected_in_place(world)
    world.plex.scan(world.folder, _WRONG, title="Paprika", updated=500)

    assert _check_correction(world) is TunnelRunOutcome.WAITING

    world.clock.now += 60
    del world.plex.items["42"]
    world.plex.scan(world.folder, _HELD, key="43", updated=1010)
    assert _check_correction(world) is TunnelRunOutcome.DONE


def test_a_film_corrected_to_its_namesake_is_put_right_at_once(world: _World) -> None:
    """Same title, same year, same folder: Plex has nothing to read again, so its match is given, not waited for."""
    _corrected_in_place(world)
    world.plex.scan(world.folder, _WRONG, updated=500)

    assert _check_correction(world) is TunnelRunOutcome.WAITING
    assert world.plex.matched == [("42", _CANDIDATE.guid)]

    world.clock.now += 60
    assert _check_correction(world) is TunnelRunOutcome.DONE


def test_a_namesake_plex_cannot_name_is_asked_about_at_the_second_look(world: _World) -> None:
    """Nothing in the folder to read and no medium for the id: the wait of a quarter of an hour would change nothing."""
    _corrected_in_place(world)
    world.plex.scan(world.folder, _WRONG, updated=500)
    world.plex.candidates = []
    assert _check_correction(world) is TunnelRunOutcome.WAITING

    world.clock.now += 60
    assert _check_correction(world) is TunnelRunOutcome.BLOCKED


def test_a_correction_blocks_once_plex_has_read_the_folder_and_still_disagrees(world: _World) -> None:
    """Changed since the check began and left alone since, the item is Plex's answer: no need to wait the bound out."""
    world.plex.candidates = []
    _corrected_in_place(world)
    world.plex.scan(world.folder, _WRONG, title="Paprika", updated=1005)
    world.clock.now = 1010
    assert _check_correction(world) is TunnelRunOutcome.WAITING

    world.plex.items["42"].updated_at = 1015
    world.clock.now = 1020
    assert _check_correction(world) is TunnelRunOutcome.WAITING

    world.clock.now = 1060
    assert _check_correction(world) is TunnelRunOutcome.BLOCKED
    assert world.tunnel().block_details["cause"] == "guid_mismatch"


def test_an_item_listing_a_file_renamed_since_is_not_an_answer(world: _World) -> None:
    """A show keeps its folder and its episodes change name: an item listing the former names was not read again."""
    _corrected_in_place(world)
    world.plex.scan(world.folder, _WRONG, title="Paprika", updated=1005)
    world.plex.items["42"].files.append(str(world.folder / "Renamed since.mkv"))
    assert _check_correction(world) is TunnelRunOutcome.WAITING

    world.clock.now = 1100
    assert _check_correction(world) is TunnelRunOutcome.WAITING


def test_a_correction_plex_never_reads_again_ends_past_the_wait(world: _World) -> None:
    """Bounded: an item of the id held, which Plex never touched, is that medium: nobody is asked."""
    _corrected_in_place(world)
    world.plex.scan(world.folder, _WRONG, title="Paprika", updated=500)
    assert _check_correction(world) is TunnelRunOutcome.WAITING

    world.clock.now += PLEX_WAIT_S
    assert _check_correction(world) is TunnelRunOutcome.DONE


def test_correcting_an_item_plex_replaced_finds_the_new_one_by_its_folder(world: _World) -> None:
    """The block's item is gone: Plex answered, so its folder's item of now is the one corrected."""
    _blocked_on_a_mismatch(world)
    del world.plex.items["42"]
    world.plex.scan(world.folder, _WRONG, key="43")

    world.service.resolve_plex(_ADMIN, _ID, correction=_HELD_KEY)

    assert world.plex.matched == [("43", _CANDIDATE.guid)]


def test_correcting_an_item_gone_with_none_in_its_place_is_no_outage(world: _World) -> None:
    """The item is gone and Plex shows nothing for the folder: said so, never « Plex does not answer »."""
    _blocked_on_a_mismatch(world)
    del world.plex.items["42"]

    with pytest.raises(PlexCorrectionRefused) as refused:
        world.service.resolve_plex(_ADMIN, _ID, correction=_HELD_KEY)

    assert refused.value.reason == "no_match"
    assert world.tunnel().block_reason is BlockReason.PLEX_MATCH


def test_a_folder_s_sheet_names_only_the_medium_it_is_of(world: _World) -> None:
    """The title of the medium asked for, never that of another the sheet names."""
    assert held_title(world.folder, "tmdb:27205") == "Inception"
    assert held_title(world.folder, "tmdb:999") is None
    assert held_title(world.folder / "gone", "tmdb:27205") is None
