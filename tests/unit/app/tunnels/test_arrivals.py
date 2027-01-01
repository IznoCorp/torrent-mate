"""Unit tests for :class:`ArrivalWatch` — a tunnel per release, on its own completion (K4b P8, DESIGN § 2.4, row 29).

A fake torrent client (only ``get_completed`` may be read: a client-wide count raises), a fake staging
and a ``tmp_path`` ``app.db``: each tick asks one tunnel per completed torrent of the scope past its own
settle with no tunnel yet and not ingested, and one per staged folder no tunnel carries (dropped by
hand), never twice, never on a client-wide quiescence.
"""

from __future__ import annotations

import dataclasses
import errno
import os
import shutil
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, nullcontext
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire._provenance_store import ProvenanceRow
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import (
    Lane,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    Settlement,
    TunnelAction,
)
from personalscraper.app.tunnels import arrivals
from personalscraper.app.tunnels import staging as staging_module
from personalscraper.app.tunnels.arrivals import ArrivalWatch, Footprint, StagingTree, footprint
from personalscraper.app.tunnels.facts import ProvenanceGrabDates
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    FiledRelease,
    FilingPrecedence,
    FilingUnit,
    Rung,
    RungEntry,
    RungState,
    Tunnel,
    TunnelId,
    TunnelKind,
    TunnelState,
)
from personalscraper.app.tunnels.read_model import (
    Card,
    CardReads,
    CardRequester,
    RequesterVia,
    StagedFolder,
    media_id_for,
    reclassified_places,
    staging_media_id,
)
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.staged_contents import Confirmed, videos_in
from personalscraper.app.tunnels.staging import (
    Copies,
    InTunnel,
    LibraryUnavailable,
    NotReclassified,
    StagedMedia,
    StagingMoveFailed,
)
from personalscraper.app.tunnels.steps import (
    RungSuperseded,
    RungWaiting,
    TunnelRunContext,
    TunnelRunOutcome,
    run_tunnel,
)
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.staging import ensure_staging_tree
from personalscraper.config import Settings
from personalscraper.core import ApiError
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import _fs_probe
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from personalscraper.dispatch import run as dispatch_run
from personalscraper.dispatch._types import DispatchResult
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.ingest.ingest import STAGING_TMP_PREFIX
from personalscraper.lock import (
    acquire_scrape_resolve_lock,
    acquire_tunnel_lock,
    release_scrape_resolve_lock,
    release_tunnel_lock,
    scrape_locks_dir_for,
    tunnel_locks_dir_for,
)
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper.decision_writer import DecisionWriter
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.verify.verifier import VerifyResult
from tests._destruction_journal import RecordingJournal
from tests._follows import follow_of
from tests.conftest import LoggedEvents
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

#: The settle: a release's own completion must be this old before its tunnel is asked.
_SETTLE_S = 60

_STAGING_ROOT = PurePosixPath("/staging")


class _Client:
    """A torrent client whose only readable listing is the completed torrents'.

    Attributes:
        torrents: Every torrent it holds, downloading or completed.
    """

    def __init__(self, *torrents: TorrentItem) -> None:
        """Hold the torrents.

        Args:
            *torrents: The torrents.
        """
        self.torrents = list(torrents)

    def get_completed(self) -> list[TorrentItem]:
        """The torrents whose download is complete.

        Returns:
            Them.
        """
        return [torrent for torrent in self.torrents if torrent.progress >= 1.0]

    @property
    def downloading_count(self) -> int:
        """A client-wide count: an arrival never reads one (DESIGN § 2.4).

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("the arrivals read a client-wide count")

    def get_all_hashes(self) -> set[str]:
        """Every hash: a client-wide read the arrivals never make.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("the arrivals read every hash of the client")


class _Ingested:
    """The ingest tracker's record.

    Attributes:
        hashes: The hashes ingested.
    """

    def __init__(self) -> None:
        """Nothing ingested."""
        self.hashes: set[str] = set()

    def is_ingested(self, torrent_hash: str) -> bool:
        """Whether a torrent was ingested.

        Args:
            torrent_hash: Its hash.

        Returns:
            True once it was.
        """
        return torrent_hash in self.hashes


class _Folders:
    """The staging's folders.

    Attributes:
        held: The folders it holds.
    """

    def __init__(self) -> None:
        """No folder."""
        self.held: list[StagedFolder] = []

    def staged_folders(self) -> Sequence[StagedFolder]:
        """Read them.

        Returns:
            The folders.
        """
        return list(self.held)


class _NoGrabs:
    """No grab on record: every torrent is a direct add, every folder undated."""

    def of_torrent(self, info_hash: str) -> int | None:
        """Read a torrent's grab date.

        Args:
            info_hash: Its hash.

        Returns:
            ``None``.
        """
        return None

    def of_folder(self, folder: str) -> int | None:
        """Read a folder's grab date.

        Args:
            folder: The folder.

        Returns:
            ``None``.
        """
        return None


class _Ids:
    """Tunnel ids in sequence: ``tunnel-1``, ``tunnel-2`` and on."""

    def __init__(self) -> None:
        """Start at one."""
        self._next = 0

    def __call__(self) -> TunnelId:
        """The next id.

        Returns:
            It.
        """
        self._next += 1
        return TunnelId(f"tunnel-{self._next}")


def _torrent(
    letter: str, *, progress: float = 1.0, completed_at: int | None = 0, speed: int = 0, tags: list[str] | None = None
) -> TorrentItem:
    """A torrent of the client.

    Args:
        letter: The hash's letter (40 of it) and the release's name.
        progress: Its progress.
        completed_at: Its completion epoch; ``None`` when never completed.
        speed: Its download speed.
        tags: Its tags.

    Returns:
        The torrent.
    """
    return TorrentItem(
        hash=letter * 40,
        name=f"Release.{letter}",
        size_bytes=1024,
        progress=progress,
        state="uploading" if progress >= 1.0 else "downloading",
        tags=tags or [],
        added_on=datetime.fromtimestamp(500, tz=UTC),
        completion_on=completed_at if progress >= 1.0 else None,
        download_speed=speed,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


class _World:
    """The watch and what it reads.

    Attributes:
        watch: The arrival watch.
        ingested: The ingest record.
        folders: The staging's folders.
        quiet: Whether no worker moves a staged folder now.
        footprints: Each staged folder's footprint by path; one not named reads ``(1, 1)``, still.
    """

    def __init__(self, store: AppStore) -> None:
        """Build the watch over the store and the fakes.

        Args:
            store: The store.
        """
        self.ingested = _Ingested()
        self.folders = _Folders()
        self.quiet = True
        self.footprints: dict[str, Footprint] = {}
        self.watch = ArrivalWatch(
            tunnels=store.tunnels,
            service=TunnelService(store=store, event_bus=EventBus()),
            actor=lambda: _ADMIN,
            folders=self.folders,
            ingested=lambda: self.ingested,
            grabs=_NoGrabs(),
            scope=None,
            settle_s=_SETTLE_S,
            staging_root=_STAGING_ROOT,
            quiet=lambda: self.quiet,
            new_id=_Ids(),
            footprint_of=lambda path: self.footprints.get(path, (1, 1)),
        )


@pytest.fixture
def world(store: AppStore) -> _World:
    """The watch over the test's store.

    Args:
        store: The store.

    Returns:
        The world.
    """
    return _World(store)


def _asked(store: AppStore) -> list[tuple[str | None, TunnelAction]]:
    """The tunnel requests queued, by their tunnel's hash.

    Args:
        store: The store.

    Returns:
        ``(info_hash, action)`` per queued request, oldest first.
    """
    asked = []
    for request in store.runs.queued(Lane.TUNNEL):
        tunnel = store.tunnels.get(TunnelId(request.tunnel_job.tunnel_id))
        assert tunnel is not None
        asked.append((tunnel.info_hash, request.tunnel_job.action))
    return asked


def test_a_stalled_torrent_delays_no_other_release(store: AppStore, world: _World) -> None:
    """Row 29: one torrent downloading for ever never holds back a release that completed beside it."""
    stalled = _torrent("s", progress=0.4, speed=50_000)
    done = _torrent("d", completed_at=1000)
    client = _Client(stalled, done)

    opened = world.watch.tick(client, 1000 + _SETTLE_S)

    assert _asked(store) == [("d" * 40, TunnelAction.START)]
    assert len(opened) == 1
    for tick in range(1, 11):
        world.watch.tick(client, 1000 + _SETTLE_S + tick * 30)
    third = _torrent("t", completed_at=1400)
    client.torrents.append(third)

    world.watch.tick(client, 1400 + _SETTLE_S)

    assert stalled in client.torrents, "the slow torrent left the client: the proof needs it still downloading"
    assert _asked(store) == [("d" * 40, TunnelAction.START), ("t" * 40, TunnelAction.START)]


def test_a_hash_already_tunnelled_is_not_asked_twice(store: AppStore, world: _World) -> None:
    """A second tick, or a tunnel the hash already has whatever its state: no second ask."""
    store.tunnels.save(
        Tunnel(id=TunnelId("old"), created_at=1, updated_at=1, info_hash="o" * 40, state=TunnelState.DONE)
    )
    client = _Client(_torrent("d", completed_at=1000), _torrent("o", completed_at=1000))

    world.watch.tick(client, 2000)
    world.watch.tick(client, 2100)

    assert _asked(store) == [("d" * 40, TunnelAction.START)]


def test_a_torrent_completed_inside_its_settle_waits(store: AppStore, world: _World) -> None:
    """Completed less than the settle ago: no tunnel yet; past it, its tunnel."""
    client = _Client(_torrent("d", completed_at=1000))

    world.watch.tick(client, 1000 + _SETTLE_S - 1)
    assert _asked(store) == []

    world.watch.tick(client, 1000 + _SETTLE_S)
    assert _asked(store) == [("d" * 40, TunnelAction.START)]


def test_an_ingested_or_triage_skipped_torrent_is_not_asked(store: AppStore, world: _World) -> None:
    """Ingested by the batch already, or one the ingest's triage leaves alone (seed-pure): no tunnel."""
    world.ingested.hashes.add("i" * 40)
    client = _Client(_torrent("i", completed_at=1000), _torrent("p", completed_at=1000, tags=[SEED_PURE]))

    world.watch.tick(client, 2000)

    assert _asked(store) == []


def test_under_a_sandbox_scope_a_torrent_marked_seed_only_opens_no_tunnel(store: AppStore, world: _World) -> None:
    """A sandbox's own completed torrent marked ``seed-only`` is left alone: ``seed mark`` writes that tag.

    The unmarked one beside it, carrying ``seed-pure`` as every torrent a sandbox adds may, opens its tunnel:
    under a scope ``seed-pure`` is no mark.
    """
    from tests.fixtures.torrent_scope import SCOPE

    world.watch._scope = SCOPE  # noqa: SLF001 — the world builds its watch unscoped
    own = [*SCOPE.instance_tags, SEED_PURE]
    marked = dataclasses.replace(_torrent("m", completed_at=1000, tags=[*own, SEED_ONLY]), category=SCOPE.category)
    plain = dataclasses.replace(_torrent("d", completed_at=1000, tags=own), category=SCOPE.category)

    world.watch.tick(_Client(marked, plain), 2000)

    assert _asked(store) == [("d" * 40, TunnelAction.START)]


def test_the_tunnel_carries_its_release(store: AppStore, world: _World) -> None:
    """The tunnel opened names its torrent, its release and its choice date (the client's add date)."""
    world.watch.tick(_Client(_torrent("d", completed_at=1000)), 2000)

    tunnel = store.tunnels.by_hash("d" * 40)
    assert tunnel is not None
    assert (tunnel.release_name, tunnel.chosen_at, tunnel.state, tunnel.created_at) == (
        "Release.d",
        500,
        TunnelState.QUEUED,
        2000,
    )
    request = store.runs.queued(Lane.TUNNEL)[0]
    assert request.trigger is RunTrigger.COMPLETION


# ---------------------------------------------------------------------------
# a release back later opens a new tunnel (DESIGN § 2.6)
# ---------------------------------------------------------------------------


def _closed_on(store: AppStore, letter: str, reason: ClosureReason) -> TunnelId:
    """Store a tunnel on a torrent's hash, closed for a vanished release.

    Args:
        store: The store.
        letter: The hash's letter.
        reason: Why it closed.

    Returns:
        Its id.
    """
    tunnel = Tunnel(id=TunnelId(f"closed-{letter}"), created_at=10, updated_at=10, info_hash=letter * 40)
    tunnel.close(reason, "Newer.Release" if reason is ClosureReason.SUPERSEDED else None, 20)
    store.tunnels.save(tunnel)
    return tunnel.id


def _with_content(torrent: TorrentItem, path: Path) -> TorrentItem:
    """A torrent whose content the client says is at *path*.

    Args:
        torrent: The torrent.
        path: Where its content is, or was.

    Returns:
        The torrent with that content path.
    """
    return dataclasses.replace(torrent, content_path=path)


def test_files_absent_then_back_opens_one_new_tunnel(store: AppStore, world: _World, tmp_path: Path) -> None:
    """Files gone: no tunnel while they are; once back, one new tunnel, not one per tick."""
    first = _closed_on(store, "f", ClosureReason.FILES_ABSENT)
    content = tmp_path / "complete" / "Release.f"
    client = _Client(_with_content(_torrent("f", completed_at=1000), content))

    world.watch.tick(client, 2000)
    world.watch.tick(client, 2100)
    assert _asked(store) == []

    content.mkdir(parents=True)
    for tick in range(3):
        world.watch.tick(client, 2200 + tick * 30)

    assert _asked(store) == [("f" * 40, TunnelAction.START)]
    reopened = store.tunnels.by_hash("f" * 40)
    assert reopened is not None and reopened.id != first and reopened.state is TunnelState.QUEUED
    closed = store.tunnels.get(first)
    assert closed is not None and closed.closure_reason is ClosureReason.FILES_ABSENT


def test_files_absent_with_no_content_path_waits(store: AppStore, world: _World) -> None:
    """A client that names no content path: nothing proves the files back, no tunnel."""
    _closed_on(store, "f", ClosureReason.FILES_ABSENT)

    world.watch.tick(_Client(_torrent("f", completed_at=1000)), 2000)

    assert _asked(store) == []


def test_torrent_removed_then_added_back_completed_opens_one_new_tunnel(store: AppStore, world: _World) -> None:
    """Removed, then added again by hand with the same hash: one new tunnel once it is completed, not one per tick."""
    first = _closed_on(store, "r", ClosureReason.TORRENT_REMOVED)
    client = _Client()

    world.watch.tick(client, 2000)
    client.torrents.append(_torrent("r", progress=0.5))
    world.watch.tick(client, 2100)
    assert _asked(store) == []

    client.torrents[0] = _torrent("r", completed_at=2150)
    for tick in range(3):
        world.watch.tick(client, 2150 + _SETTLE_S + tick * 30)

    assert _asked(store) == [("r" * 40, TunnelAction.START)]
    reopened = store.tunnels.by_hash("r" * 40)
    assert reopened is not None and reopened.id != first


def test_a_tunnel_closed_kept_for_seeding_stays_closed_while_marked_and_reopens_once_unmarked(
    store: AppStore, world: _World
) -> None:
    """Row 866: while the torrent stays marked, ticks open nothing (no loop); the mark lifted, exactly one tunnel."""
    first = _closed_on(store, "k", ClosureReason.KEPT_FOR_SEEDING)
    client = _Client(_torrent("k", completed_at=1000, tags=[SEED_PURE]))

    for tick in range(4):
        world.watch.tick(client, 2000 + tick * 30)

    assert _asked(store) == []
    assert [tunnel.id for tunnel in store.tunnels.listed()] == [first]

    client.torrents[0] = _torrent("k", completed_at=1000)  # ``seed unmark``: the triage takes it again
    for tick in range(3):
        world.watch.tick(client, 2200 + tick * 30)

    assert _asked(store) == [("k" * 40, TunnelAction.START)]
    reopened = store.tunnels.by_hash("k" * 40)
    assert reopened is not None and reopened.id != first and reopened.state is TunnelState.QUEUED
    assert len(store.tunnels.listed()) == 2


def test_a_tunnel_closed_not_own_reopens_once_the_torrent_is_the_instances_again(
    store: AppStore, world: _World
) -> None:
    """Row 866: a torrent back under this instance (its category, its tags) opens one new tunnel, not one per tick."""
    first = _closed_on(store, "n", ClosureReason.NOT_OWN)
    client = _Client(_torrent("n", completed_at=1000))

    for tick in range(3):
        world.watch.tick(client, 2000 + tick * 30)

    assert _asked(store) == [("n" * 40, TunnelAction.START)]
    reopened = store.tunnels.by_hash("n" * 40)
    assert reopened is not None and reopened.id != first


def test_a_superseded_hash_opens_no_new_tunnel(store: AppStore, world: _World, tmp_path: Path) -> None:
    """A later choice holds the place: the hash closed ``superseded`` is not back, whatever its content."""
    _closed_on(store, "s", ClosureReason.SUPERSEDED)
    content = tmp_path / "Release.s"
    content.mkdir()

    world.watch.tick(_Client(_with_content(_torrent("s", completed_at=1000), content)), 2000)

    assert _asked(store) == []


def test_a_hash_back_and_already_ingested_opens_no_tunnel(store: AppStore, world: _World, tmp_path: Path) -> None:
    """The batch ingested it meanwhile: no tunnel, as for any ingested torrent."""
    _closed_on(store, "f", ClosureReason.FILES_ABSENT)
    world.ingested.hashes.add("f" * 40)
    content = tmp_path / "Release.f"
    content.mkdir()

    world.watch.tick(_Client(_with_content(_torrent("f", completed_at=1000), content)), 2000)

    assert _asked(store) == []


def test_a_staged_folder_in_no_tunnel_gets_one_dropped_by_hand(store: AppStore, world: _World) -> None:
    """A folder no tunnel carries: one tunnel on it, no torrent; a second tick asks nothing more."""
    world.folders.held.append(StagedFolder("/staging/001-MOVIES/Dropped (2020)", kind=TunnelKind.MOVIE))

    world.watch.tick(None, 2000)
    world.watch.tick(None, 2100)

    assert _asked(store) == [(None, TunnelAction.START)]
    tunnel = store.tunnels.by_staging_path("/staging/001-MOVIES/Dropped (2020)")
    assert tunnel is not None
    assert (tunnel.info_hash, tunnel.wanted_id, tunnel.kind, tunnel.release_name) == (
        None,
        None,
        TunnelKind.MOVIE,
        "Dropped (2020)",
    )
    assert store.runs.queued(Lane.TUNNEL)[0].trigger is RunTrigger.SYSTEM


def test_a_folder_its_tunnel_carries_under_another_spelling_gets_none(store: AppStore, world: _World) -> None:
    """The tunnel's path relative and NFC, the folder's absolute and NFD: the same medium, no second tunnel."""
    store.tunnels.save(
        Tunnel(
            id=TunnelId("carrier"),
            created_at=1,
            updated_at=1,
            info_hash="c" * 40,
            staging_path=unicodedata.normalize("NFC", "002-TVSHOWS/Am\u00e9lie"),
            state=TunnelState.BLOCKED,
        )
    )
    world.folders.held.append(
        StagedFolder(unicodedata.normalize("NFD", "/staging/002-TVSHOWS/Am\u00e9lie"), series=True)
    )

    world.watch.tick(None, 2000)

    assert _asked(store) == []


def test_a_superseded_tunnel_s_folder_gets_no_second_tunnel(store: AppStore, world: _World, tmp_path: Path) -> None:
    """A dispatch outranked by a later choice leaves the folder staged: it is not tunnelled again (BK4).

    A second tunnel would carry no medium key and no choice date, so it would file without
    precedence and the older release could replace the newer one.
    """
    world.folders.held.append(StagedFolder("/staging/001-MOVIES/Old Film (2000)", kind=TunnelKind.MOVIE))
    world.watch.tick(None, 2000)
    (first,) = world.watch.tick(None, 2000 + _SETTLE_S)

    def outranked(tunnel: Tunnel, medium: Path | None) -> Path | None:
        """The dispatch finds a later choice in place.

        Args:
            tunnel: The tunnel.
            medium: Its folder.

        Raises:
            RungSuperseded: Always.
        """
        raise RungSuperseded("Newer.Release")

    kernels = {rung: lambda tunnel, medium: None for rung in Rung if rung is not Rung.PLEX}
    kernels[Rung.DISPATCH] = outranked
    outcome = run_tunnel(
        first, TunnelRunContext(store.tunnels, kernels, tmp_path, EventBus(), writer_running=lambda: False)
    )
    assert outcome is TunnelRunOutcome.CLOSED

    later = [world.watch.tick(None, 2000 + tick * _SETTLE_S) for tick in range(2, 6)]

    assert later == [(), (), (), ()]
    assert [(tunnel.id, tunnel.closure_reason) for tunnel in store.tunnels.listed()] == [
        (first, ClosureReason.SUPERSEDED)
    ]


def test_a_filed_tunnel_waiting_on_plex_holds_its_folder_s_name_no_longer(
    store: AppStore, world: _World, tmp_path: Path
) -> None:
    """Past its dispatch, a tunnel is open on its Plex check but its folder left the staging.

    A folder of that name staged meanwhile is a new release, as it was when the tunnel ended at its
    filing: it gets its own tunnel.
    """
    world.folders.held.append(StagedFolder("/staging/001-MOVIES/Old Film (2000)", kind=TunnelKind.MOVIE))
    world.watch.tick(None, 2000)
    (first,) = world.watch.tick(None, 2000 + _SETTLE_S)

    def unscanned(tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Plex does not know the folder yet.

        Args:
            tunnel: The tunnel.
            medium: Its folder.

        Raises:
            RungWaiting: Always.
        """
        raise RungWaiting("not scanned")

    kernels = {rung: lambda tunnel, medium: None for rung in Rung}
    kernels[Rung.PLEX] = unscanned
    outcome = run_tunnel(
        first, TunnelRunContext(store.tunnels, kernels, tmp_path, EventBus(), writer_running=lambda: False)
    )
    assert outcome is TunnelRunOutcome.WAITING

    later = [asked for tick in range(2, 4) for asked in world.watch.tick(None, 2000 + tick * _SETTLE_S)]

    assert len(later) == 1 and later[0] != first


def _filed_from(store: AppStore, path: Path, *, at: int) -> None:
    """Record the journey that filed a staged folder's medium.

    Args:
        store: The store.
        path: The folder it was filed from.
        at: When its filing passed.
    """
    store.tunnels.save(
        Tunnel(
            id=TunnelId("filed"),
            created_at=1,
            updated_at=at,
            staging_path=str(path),
            filed_path="/disk/series/Silo",
            rung=Rung.PLEX,
            state=TunnelState.DONE,
            rungs=[RungEntry(Rung.DISPATCH, RungState.DONE, at - 1, at)],
        )
    )


@pytest.mark.parametrize("since_filing", [5, -5])
def test_what_a_filing_left_in_the_staging_opens_at_the_first_tick(
    store: AppStore, tmp_path: Path, since_filing: int
) -> None:
    """The rest of a partly placed pack had its card a minute late; what changed after the filing still settles."""
    world = _World(store)
    left = tmp_path / "Silo"
    left.mkdir()
    (left / "Silo.S02E05.mkv").write_bytes(b"episode")
    now = int(left.stat().st_ctime)
    _filed_from(store, left, at=now + since_filing)
    world.folders.held.append(StagedFolder(str(left), kind=TunnelKind.EPISODE))

    first = world.watch.tick(None, now + 10)
    again = world.watch.tick(None, now + 11)
    settled = world.watch.tick(None, now + 11 + _SETTLE_S)

    assert [len(one) for one in (first, again, settled)] == ([1, 0, 0] if since_filing > 0 else [0, 0, 1])


def test_a_file_that_cannot_be_read_proves_nothing_untouched(tmp_path: Path) -> None:
    """A folder gone, or changed, is not what the filing left."""
    folder = tmp_path / "Silo"
    folder.mkdir()
    changed = int(folder.stat().st_ctime)

    assert arrivals.untouched_since(str(folder), changed)
    assert not arrivals.untouched_since(str(folder), changed - 1)
    assert not arrivals.untouched_since(str(tmp_path / "gone"), changed)


def test_a_folder_a_person_left_as_it_is_gets_no_new_tunnel(store: AppStore, world: _World) -> None:
    """« Laisser tel quel » held about two seconds: the journey ran again and asked the same question."""
    path = "/staging/001-MOVIES/Unknown Film (2020)"
    store.tunnels.save(
        Tunnel(
            id=TunnelId("left"),
            created_at=1,
            updated_at=1,
            staging_path=path,
            rung=Rung.SCRAPE,
            state=TunnelState.DONE,
            block_reason=BlockReason.IDENTITY_PENDING,
        )
    )
    world.folders.held.append(StagedFolder(path, kind=TunnelKind.MOVIE))

    opened = [asked for tick in range(5) for asked in world.watch.tick(None, 2000 + tick * _SETTLE_S)]

    assert opened == []


@pytest.mark.parametrize(
    "ended",
    [
        pytest.param([(TunnelState.DONE, None)], id="filed-or-abandoned"),
        pytest.param([(TunnelState.CLOSED, ClosureReason.TORRENT_REMOVED)], id="torrent-removed"),
        pytest.param([(TunnelState.CLOSED, ClosureReason.FILES_ABSENT)], id="files-absent"),
        pytest.param(
            [(TunnelState.CLOSED, ClosureReason.SUPERSEDED), (TunnelState.DONE, None)], id="superseded-then-done"
        ),
    ],
)
def test_a_folder_whose_latest_tunnel_ended_otherwise_gets_a_new_one(
    store: AppStore, world: _World, ended: list[tuple[TunnelState, ClosureReason | None]]
) -> None:
    """Only the latest tunnel's ``superseded`` holds a folder: a medium of that name staged otherwise is new."""
    path = "/staging/001-MOVIES/Back Again (2020)"
    for opened_at, (state, reason) in enumerate(ended, start=1):
        store.tunnels.save(
            Tunnel(
                id=TunnelId(f"ended-{opened_at}"),
                created_at=opened_at,
                updated_at=opened_at,
                staging_path=path,
                state=state,
                closure_reason=reason,
            )
        )
    world.folders.held.append(StagedFolder(path, kind=TunnelKind.MOVIE))

    world.watch.tick(None, 2000)
    opened = world.watch.tick(None, 2000 + _SETTLE_S)

    assert opened == ("tunnel-1",)


def test_no_folder_is_asked_while_a_worker_may_be_moving_one(store: AppStore, world: _World) -> None:
    """A tunnel or a step at work may hold a folder its row does not name yet: the folders wait; the torrents do not."""
    world.folders.held.append(StagedFolder("/staging/001-MOVIES/Dropped (2020)", kind=TunnelKind.MOVIE))
    world.quiet = False

    world.watch.tick(_Client(_torrent("d", completed_at=1000)), 2000)

    assert _asked(store) == [("d" * 40, TunnelAction.START)]


def test_a_refused_ask_stops_the_tick(store: AppStore) -> None:
    """An instance that forbids piloting the pipeline refuses the ask: nothing is opened, nothing raises out."""
    read_only = Actor.system(
        InstanceCeiling(forbidden=frozenset({Right.PIPELINE_CONTROL}), read_only=True),
        account_id=AccountId("account-admin"),
        name="admin",
    )
    watch = ArrivalWatch(
        tunnels=store.tunnels,
        service=TunnelService(store=store, event_bus=EventBus()),
        actor=lambda: read_only,
        folders=_Folders(),
        ingested=_Ingested,
        grabs=_NoGrabs(),
        scope=None,
        settle_s=_SETTLE_S,
        staging_root=_STAGING_ROOT,
        quiet=lambda: True,
    )

    assert watch.tick(_Client(_torrent("d", completed_at=1000), _torrent("e", completed_at=1000)), 2000) == ()
    assert store.tunnels.listed() == []


# ---------------------------------------------------------------------------
# the staging's folders
# ---------------------------------------------------------------------------


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose staging is under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


def _stage(config: Config, category: str, name: str, *, content: bool = True) -> Path:
    """Put one folder in the staging.

    Args:
        config: The config.
        category: Its category folder.
        name: Its name.
        content: Whether it holds a video (else only junk).

    Returns:
        The folder.
    """
    folder = config.paths.staging_dir / category / name
    folder.mkdir(parents=True)
    (folder / (f"{name}.mkv" if content else ".DS_Store")).write_bytes(b"\x00" * 16)
    return folder


def test_the_staging_tree_lists_each_media_folder(config: Config) -> None:
    """Each first-level folder of a media category and of the ingest directory; a film's kind said."""
    movie = _stage(config, "001-MOVIES", "Inception (2010)")
    show = _stage(config, "002-TVSHOWS", "Silo")
    unsorted = _stage(config, "097-TEMP", "Some.Release.1080p")

    folders = {folder.path: folder.kind for folder in StagingTree(config).staged_folders()}

    assert folders == {str(movie): TunnelKind.MOVIE, str(show): None, str(unsorted): None}


def test_the_staging_tree_says_a_show_s_folder_is_a_series(config: Config) -> None:
    """A folder of a show's directory is a series (episode or season unknown); a film's and the ingest's are not."""
    movie = _stage(config, "001-MOVIES", "Inception (2010)")
    show = _stage(config, "002-TVSHOWS", "Silo")
    unsorted = _stage(config, "097-TEMP", "Some.Release.1080p")

    series = {folder.path: folder.series for folder in StagingTree(config).staged_folders()}

    assert series == {str(movie): False, str(show): True, str(unsorted): False}


def test_the_staging_tree_leaves_out_what_is_not_a_medium(config: Config) -> None:
    """A loose file, an empty folder, a hidden one, a parked category's folder: none is a medium on its way."""
    (config.paths.staging_dir / "001-MOVIES").mkdir(parents=True)
    (config.paths.staging_dir / "001-MOVIES" / "loose.mkv").write_bytes(b"\x00")
    _stage(config, "001-MOVIES", "Empty", content=False)
    _stage(config, "001-MOVIES", ".hidden")
    _stage(config, "003-EBOOKS", "A Book")

    assert StagingTree(config).staged_folders() == []


def test_the_staging_tree_of_a_missing_staging_is_empty(config: Config) -> None:
    """No staging directory yet: no folder, no error."""
    assert StagingTree(config).staged_folders() == []


# ---------------------------------------------------------------------------
# a client that cannot be reached, a folder still coming in (review torrent-mate#964, 1 and 7)
# ---------------------------------------------------------------------------


class _DownClient:
    """A torrent client that cannot be reached: every listing raises, as qBittorrent down does.

    Attributes:
        reads: How many times it was read.
    """

    def __init__(self) -> None:
        """Never read yet."""
        self.reads = 0

    def get_completed(self) -> list[TorrentItem]:
        """Fail as an unreachable client fails.

        Raises:
            TorrentUnreachableError: Always.
        """
        self.reads += 1
        raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="connection refused")


def test_an_unreachable_client_skips_the_torrents_never_the_tick(store: AppStore, world: _World) -> None:
    """The client down: the tick raises nothing, asks no torrent's tunnel, and still tunnels a dropped folder."""
    world.folders.held.append(StagedFolder("/staging/001-MOVIES/Dropped (2020)", kind=TunnelKind.MOVIE))
    client = _DownClient()

    world.watch.tick(client, 2000)
    world.watch.tick(client, 2100)

    assert client.reads == 2
    assert _asked(store) == [(None, TunnelAction.START)]


def test_an_unreachable_client_is_said_once_then_when_it_answers(world: _World, logged_events: LoggedEvents) -> None:
    """The ticks of one outage write its start and its end; a refused request keeps its traceback at each."""
    with logged_events() as lines:
        world.watch.tick(_DownClient(), 2000)
        world.watch.tick(_DownClient(), 2060)
    assert [line["event"] for line in lines if line["log_level"] == "warning"] == ["service_outage_started"]

    with logged_events() as lines:
        # The fake names no client of its own: the outage is that of a client that declares none.
        world.watch.tick(_Client(), 2120)
    assert [line["event"] for line in lines if line["log_level"] == "warning"] == ["service_outage_ended"]

    refused = MagicMock()
    refused.get_completed.side_effect = ApiError(provider="qbittorrent", http_status=400, message="bad request")
    with logged_events() as lines:
        world.watch.tick(refused, 2180)
    (fault,) = [line for line in lines if line["event"] == "tunnel.arrivals_client_unreadable"]
    assert "bad request" in fault["error"]
    assert fault["exc_info"] is True


def test_a_folder_still_coming_in_waits_until_it_is_still(store: AppStore, world: _World) -> None:
    """A folder is tunnelled only once its size and newest modification held across two ticks."""
    path = "/staging/001-MOVIES/Copying (2020)"
    world.folders.held.append(StagedFolder(path, kind=TunnelKind.MOVIE))

    world.footprints[path] = (100, 1)
    world.watch.tick(None, 2000)
    assert _asked(store) == [], "a folder seen once is only noted"

    world.footprints[path] = (200, 2)
    world.watch.tick(None, 2060)
    assert _asked(store) == [], "a folder that grew since the last tick is still coming in"

    world.watch.tick(None, 2120)
    assert _asked(store) == [(None, TunnelAction.START)]


def test_a_folder_is_still_by_the_time_it_held_not_by_the_ticks_that_read_it(store: AppStore, world: _World) -> None:
    """Two ticks a second apart (a sweep right after a watcher tick) open nothing; the settle elapsed, one."""
    path = "/staging/001-MOVIES/Stalled Copy (2020)"
    world.folders.held.append(StagedFolder(path, kind=TunnelKind.MOVIE))
    world.footprints[path] = (100, 1)

    world.watch.tick(None, 2000)
    world.watch.tick(None, 2001)
    assert _asked(store) == [], "a footprint unchanged for one second is not still"

    world.watch.tick(None, 2000 + _SETTLE_S - 1)
    assert _asked(store) == [], "nor one unchanged for less than the settle"

    world.watch.tick(None, 2000 + _SETTLE_S)
    assert _asked(store) == [(None, TunnelAction.START)]


def test_a_folder_that_changes_waits_a_whole_settle_again(store: AppStore, world: _World) -> None:
    """A footprint that moves restarts the settle from the tick that saw it move."""
    path = "/staging/001-MOVIES/Resumed Copy (2020)"
    world.folders.held.append(StagedFolder(path, kind=TunnelKind.MOVIE))
    world.footprints[path] = (100, 1)
    world.watch.tick(None, 2000)

    world.footprints[path] = (200, 2)
    world.watch.tick(None, 2000 + _SETTLE_S)
    world.watch.tick(None, 2000 + _SETTLE_S + 1)
    assert _asked(store) == [], "the copy moved at the settle's end: it waits a settle from there"

    world.watch.tick(None, 2000 + 2 * _SETTLE_S)
    assert _asked(store) == [(None, TunnelAction.START)]


def test_a_folder_whose_footprint_cannot_be_read_waits(store: AppStore, world: _World) -> None:
    """An unreadable folder is never taken for still."""
    path = "/staging/001-MOVIES/Unreadable (2020)"
    world.folders.held.append(StagedFolder(path, kind=TunnelKind.MOVIE))
    world.footprints[path] = None

    for tick in range(3):
        world.watch.tick(None, 2000 + tick * 60)

    assert _asked(store) == []


def test_the_footprint_follows_size_and_modification(tmp_path: Path) -> None:
    """The real footprint changes when a file grows or a file is added, and is ``None`` for a missing folder."""
    folder = tmp_path / "Copying"
    folder.mkdir()
    (folder / "part1.mkv").write_bytes(b"\x00" * 10)
    first = footprint(str(folder))
    assert first is not None and first[0] == 10
    assert footprint(str(folder)) == first

    (folder / "part2.mkv").write_bytes(b"\x00" * 5)

    second = footprint(str(folder))
    assert second is not None and second[0] == 15
    assert second != first
    assert footprint(str(tmp_path / "missing")) is None


# ---------------------------------------------------------------------------
# the environment's own quiet: every holder that may move a staged folder (review torrent-mate#964, 2)
# ---------------------------------------------------------------------------


def _hold_running_tunnel(store: AppStore, config: Config) -> Callable[[], None]:
    """A tunnel request running, as a worker on it.

    Args:
        store: The store.
        config: The config.

    Returns:
        What ends it.
    """
    TunnelService(store=store, event_bus=EventBus()).start(
        _ADMIN, Tunnel(id=TunnelId("busy"), created_at=1, updated_at=1, info_hash="b" * 40)
    )
    request = store.runs.queued(Lane.TUNNEL)[0]
    request.admit(4242, 10.0)
    assert store.runs.save(request)

    def release() -> None:
        running = store.runs.get(request.uid)
        assert running is not None
        running.settle(Settlement.SUCCESS, 20.0)
        assert store.runs.save(running)

    return release


def _hold_running_run(store: AppStore, config: Config) -> Callable[[], None]:
    """A pipeline-lane request the supervisor admitted, its worker this live process: the engine at work.

    Args:
        store: The store.
        config: The config.

    Returns:
        What releases it.
    """
    request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), _ADMIN.account_id, 10.0)
    store.runs.insert(request)
    request.admit(os.getpid(), time.time())
    assert store.runs.save(request)

    def release() -> None:
        running = store.runs.get(request.uid)
        assert running is not None
        running.settle(Settlement.SUCCESS, time.time())
        assert store.runs.save(running)

    return release


def _hold_admitted_run(store: AppStore, config: Config) -> Callable[[], None]:
    """A pipeline-lane request the supervisor admitted and whose worker has not started yet.

    Args:
        store: The store.
        config: The config.

    Returns:
        What releases it.
    """
    request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), _ADMIN.account_id, 10.0)
    store.runs.insert(request)
    request.admit(None, time.time())
    assert store.runs.save(request)

    def release() -> None:
        running = store.runs.get(request.uid)
        assert running is not None
        running.settle(Settlement.SUCCESS, time.time())
        assert store.runs.save(running)

    return release


def _hold_tunnel_lock(store: AppStore, config: Config) -> Callable[[], None]:
    """A tunnel's item lock held.

    Args:
        store: The store.
        config: The config.

    Returns:
        What releases it.
    """
    data_dir = config.paths.data_dir
    lock = acquire_tunnel_lock(Path("/elsewhere"), lambda: False, tunnel_locks_dir_for(data_dir))
    assert lock is not None
    return lambda: release_tunnel_lock(lock)


def _hold_scrape_resolve(store: AppStore, config: Config) -> Callable[[], None]:
    """A scrape resolve's lock held (``scrape-resolve``, ``spine``, the decision runner).

    Args:
        store: The store.
        config: The config.

    Returns:
        What releases it.
    """
    data_dir = config.paths.data_dir
    lock = acquire_scrape_resolve_lock(Path("/elsewhere"), lambda: False, scrape_locks_dir_for(data_dir))
    assert lock is not None
    return lambda: release_scrape_resolve_lock(lock)


@pytest.mark.parametrize(
    "hold",
    [_hold_running_tunnel, _hold_running_run, _hold_admitted_run, _hold_tunnel_lock, _hold_scrape_resolve],
    ids=lambda f: f.__name__,
)
def test_the_environment_s_watch_reads_no_folder_while_anything_may_move_one(
    store: AppStore, config: Config, hold: Callable[[AppStore, Config], Callable[[], None]]
) -> None:
    """``for_environment``'s quiet: each holder in turn defers a dropped folder; none left, it is tunnelled."""
    _stage(config, "001-MOVIES", "Dropped (2020)")
    watch = ArrivalWatch.for_environment(
        config, store=store, service=TunnelService(store=store, event_bus=EventBus()), actor=lambda: _ADMIN
    )
    release = hold(store, config)
    try:
        for tick in range(3):
            watch.tick(None, 2000 + tick * 60)
        assert [tunnel.release_name for tunnel in store.tunnels.listed() if tunnel.info_hash is None] == []
    finally:
        release()

    watch.tick(None, 3000)
    watch.tick(None, 3060)

    dropped = [tunnel.release_name for tunnel in store.tunnels.listed() if tunnel.info_hash is None]
    assert dropped == ["Dropped (2020)"]


def test_the_environment_s_watch_settles_on_the_tunnels_own_settle_when_set(store: AppStore, config: Config) -> None:
    """``pipeline.tunnels.settle_s`` set is the settle, ``watch.debounce_s`` (60 s) no longer read."""
    config.pipeline.tunnels.settle_s = 600
    _stage(config, "001-MOVIES", "Dropped (2020)")
    watch = ArrivalWatch.for_environment(
        config, store=store, service=TunnelService(store=store, event_bus=EventBus()), actor=lambda: _ADMIN
    )

    assert watch.tick(None, 2000) == ()
    assert watch.tick(None, 2060) == ()
    assert watch.tick(None, 2599) == ()
    assert len(watch.tick(None, 2600)) == 1


def test_the_environment_s_watch_settles_on_the_watch_debounce_while_its_own_is_unset(
    store: AppStore, config: Config
) -> None:
    """``pipeline.tunnels.settle_s`` unset: ``watch.debounce_s`` (60 s) is the settle, never none at all."""
    config.pipeline.tunnels.settle_s = None
    assert config.watch.debounce_s == 60
    _stage(config, "001-MOVIES", "Dropped (2020)")
    watch = ArrivalWatch.for_environment(
        config, store=store, service=TunnelService(store=store, event_bus=EventBus()), actor=lambda: _ADMIN
    )

    assert watch.tick(None, 2000) == ()
    assert watch.tick(None, 2059) == ()
    assert len(watch.tick(None, 2060)) == 1


# ---------------------------------------------------------------------------
# a superseded folder's hold ends with the folder (real staging, real folders)
# ---------------------------------------------------------------------------


def _environment_watch(config: Config, store: AppStore) -> ArrivalWatch:
    """The environment's own watch, as the supervisor builds it.

    Args:
        config: The config.
        store: The store.

    Returns:
        A new watch, holding nothing from an earlier one.
    """
    return ArrivalWatch.for_environment(
        config, store=store, service=TunnelService(store=store, event_bus=EventBus()), actor=lambda: _ADMIN
    )


def _superseded_in_place(store: AppStore, config: Config, watch: ArrivalWatch) -> tuple[TunnelId, Path]:
    """Stage a folder, tunnel it and close it ``superseded``: it stays staged, held.

    Args:
        store: The store.
        config: The config.
        watch: The watch.

    Returns:
        The closed tunnel and its folder.
    """
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    watch.tick(None, 2000)
    (first,) = watch.tick(None, 3000)

    def outranked(tunnel: Tunnel, medium: Path | None) -> Path | None:
        """The dispatch finds a later choice in place.

        Args:
            tunnel: The tunnel.
            medium: Its folder.

        Raises:
            RungSuperseded: Always.
        """
        raise RungSuperseded("Newer.Release")

    kernels = {rung: lambda tunnel, medium: None for rung in Rung if rung is not Rung.PLEX}
    kernels[Rung.DISPATCH] = outranked
    # Closed between the ticks and the verbs: a move recorded at 4500 comes after the closure.
    context = TunnelRunContext(
        store.tunnels, kernels, config.paths.data_dir, EventBus(), clock=lambda: 3500.0, writer_running=lambda: False
    )
    assert run_tunnel(first, context) is TunnelRunOutcome.CLOSED
    assert watch.tick(None, 4000) == ()
    return first, folder


@pytest.mark.parametrize(
    "leave",
    [
        pytest.param(lambda folder, away: shutil.rmtree(folder), id="deleted"),
        pytest.param(lambda folder, away: folder.rename(away), id="moved-away"),
    ],
)
def test_a_superseded_folder_gone_from_the_staging_holds_its_name_no_longer(
    store: AppStore, config: Config, tmp_path: Path, leave: Callable[[Path, Path], object]
) -> None:
    """The folder deleted or moved out: one of that name dropped later by hand gets its tunnel, even after a restart."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)

    leave(folder, tmp_path / "away")
    assert watch.tick(None, 5000) == ()
    _stage(config, "001-MOVIES", folder.name)
    restarted = _environment_watch(config, store)
    restarted.tick(None, 6000)
    opened = restarted.tick(None, 7000)

    assert len(opened) == 1
    assert opened[0] != first
    closed = store.tunnels.get(first)
    assert closed is not None
    assert (closed.state, closed.closure_reason, closed.staging_path) == (
        TunnelState.CLOSED,
        ClosureReason.SUPERSEDED,
        str(folder),
    )


@pytest.mark.parametrize("unproven", ["category-missing", "engine-at-work"])
def test_an_absence_that_proves_nothing_keeps_a_superseded_folder_held(
    store: AppStore, config: Config, tmp_path: Path, unproven: str
) -> None:
    """Its whole directory missing, or the engine maybe moving it: the folder is back, still held."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    away = tmp_path / "away"
    gone = folder.parent if unproven == "category-missing" else folder
    release = _hold_running_run(store, config) if unproven == "engine-at-work" else None

    gone.rename(away)
    watch.tick(None, 5000)
    away.rename(gone)
    if release is not None:
        release()
    later = [watch.tick(None, at) for at in (6000, 7000, 8000)]

    assert later == [(), (), ()]
    assert [tunnel.id for tunnel in store.tunnels.listed()] == [first]


def _staged_media(config: Config, store: AppStore, *, at: float = 4500.0) -> StagedMedia:
    """The app's own verbs over the staging, its deletion journal a mock.

    Args:
        config: The config.
        store: The store.
        at: The time the verbs read.

    Returns:
        The service.
    """
    return StagedMedia(
        config=config,
        store=store,
        tunnels=TunnelService(store=store, event_bus=EventBus()),
        journal=MagicMock(),
        search=lambda kind, title, year: [],
        client=None,
        tracker_path=config.paths.data_dir / "ingested_torrents.json",
        grabs=ProvenanceGrabDates(lambda: build_acquire_store(config.acquire)),
        bus=EventBus(),
        askers=lambda _folder, _journeys: [],
        clock=lambda: at,
    )


def _removed(media: StagedMedia, config: Config, verb: str, media_id: str) -> None:
    """Remove a staged folder whole, confirmed on every video it holds now.

    Args:
        media: The verbs.
        config: The config.
        verb: ``delete`` or ``discard``.
        media_id: The medium.
    """
    staging = config.paths.staging_dir
    [folder] = [one for one in staging.glob("*/*") if media_id_for(one.relative_to(staging).as_posix()) == media_id]
    getattr(media, verb)(_ADMIN, media_id, Confirmed(videos_in(folder)))


def _whole(folder: Path) -> Confirmed:
    """A removal of a staged folder, confirmed on every video it holds now.

    Args:
        folder: The folder.

    Returns:
        The confirmation.
    """
    return Confirmed(videos_in(folder))


def _media_id_of(config: Config, folder: Path) -> str:
    """A staged folder's ``mediaId``.

    Args:
        config: The config.
        folder: The folder.

    Returns:
        Its id.
    """
    return staging_media_id(str(folder), PurePosixPath(config.paths.staging_dir))


@pytest.mark.parametrize("destination", ["ebooks", "autres"])
def test_a_superseded_folder_reclassified_and_restored_stays_held(
    store: AppStore, config: Config, destination: str
) -> None:
    """The app's own move there and back is no departure: the folder is back on its path, still held (BK4)."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)

    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), destination)
    assert not folder.exists()
    assert watch.tick(None, 5000) == ()
    media.restore(_ADMIN, moved.media_id)
    assert folder.is_dir()
    later = [watch.tick(None, at) for at in (6000, 7000, 8000)]

    assert later == [(), (), ()]
    assert [(tunnel.id, tunnel.folder_left_at) for tunnel in store.tunnels.listed()] == [(first, None)]


def test_a_restore_landing_while_a_tick_reads_releases_nothing(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The web's restore between the folder read missing and its record read forgotten: the folder is back, held."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")
    read = store.tunnels.get

    def restored_first(tunnel_id: TunnelId) -> Tunnel | None:
        """Let the restore land before the held tunnel is read again.

        Args:
            tunnel_id: The tunnel.

        Returns:
            It as the restore leaves it.
        """
        if not folder.exists():
            monkeypatch.setattr(store.tunnels, "get", read)
            media.restore(_ADMIN, moved.media_id)
        return read(tunnel_id)

    monkeypatch.setattr(store.tunnels, "get", restored_first)

    watch.tick(None, 5000)
    assert folder.is_dir(), "the restore lands during the tick"
    held = store.tunnels.get(first)

    assert folder.is_dir()
    assert held is not None
    assert held.folder_left_at is None


@pytest.mark.parametrize(
    "error",
    [PermissionError(errno.EACCES, "refused"), OSError(errno.EIO, "failing disk")],
    ids=["permission-refused", "disk-error"],
)
def test_a_held_folder_whose_read_is_refused_stays_held(
    store: AppStore, config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    """Not listed and its own read failing, its directory there: nothing says it is gone."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    folder.rename(tmp_path / "away")
    real_stat = Path.stat

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        """Fail on the held folder alone.

        Args:
            path: What is read.
            follow_symlinks: As ``Path.stat``.

        Returns:
            The real stat of any other path.

        Raises:
            OSError: The path is the held folder.
        """
        if path == folder:
            raise error
        return real_stat(path, follow_symlinks=follow_symlinks)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "stat", stat)
        assert watch.tick(None, 5000) == ()
    held = store.tunnels.get(first)

    assert held is not None
    assert held.folder_left_at is None


@pytest.fixture
def volume(config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    """The staging as on an external volume (``tmp_path`` standing for ``/Volumes/<name>``).

    Args:
        config: The config.
        tmp_path: The test's directory, the staging's parent.
        monkeypatch: Stands in for the mount table.

    Returns:
        ``{"mounted": True}``: set it to ``False`` to unmount the volume.
    """
    state = {"mounted": True}
    monkeypatch.setattr(arrivals, "volume_of", lambda path: str(tmp_path))
    monkeypatch.setattr(_fs_probe, "_is_mount_root", lambda path: state["mounted"] and path == str(tmp_path))
    return state


def test_a_staging_recreated_empty_off_its_volume_releases_nothing(
    store: AppStore, config: Config, volume: dict[str, bool]
) -> None:
    """The volume gone and the engine creating the tree again on the system disk: the folder is not gone."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    volume["mounted"] = False
    shutil.rmtree(config.paths.staging_dir)
    ensure_staging_tree(config)
    # An ingest writing on the system disk meanwhile: the tree listing a medium proves nothing.
    _stage(config, "001-MOVIES", "Written Off The Volume (2001)")

    watch.tick(None, 5000)
    held = store.tunnels.get(first)
    assert held is not None
    assert held.folder_left_at is None

    volume["mounted"] = True
    shutil.rmtree(config.paths.staging_dir)
    _stage(config, "001-MOVIES", folder.name)
    later = [watch.tick(None, at) for at in (6000, 7000, 8000)]

    assert later == [(), (), ()]
    assert [tunnel.id for tunnel in store.tunnels.listed()] == [first]


def test_a_folder_gone_is_held_no_longer_by_a_journey_left_before_the_latest(
    store: AppStore, config: Config, volume: dict[str, bool]
) -> None:
    """One left as it is, a later one closed on the same folder, then the folder deleted: neither comes back.

    Only the latest tunnel of the name was read: the one left before it came back on the next folder of that name.
    """
    folder = _stage(config, "002-TVSHOWS", "Silo (2023)")
    for at, name in enumerate(("left", "closed"), start=1):
        tunnel = Tunnel(id=TunnelId(name), created_at=at, updated_at=at, staging_path=str(folder))
        tunnel.advance(Rung.SCRAPE, at)
        if name == "left":
            tunnel.block(BlockReason.IDENTITY_PENDING, {}, at)
            tunnel.done(at)
        else:
            tunnel.close(ClosureReason.FILES_ABSENT, None, at)
        store.tunnels.save(tunnel)
    shutil.rmtree(folder)

    _environment_watch(config, store).tick(None, 5000)

    left = store.tunnels.get(TunnelId("left"))
    assert left is not None
    assert (left.set_aside, left.folder_left_at) == (True, 5000)


def test_a_folder_gone_from_a_mounted_volume_is_released(
    store: AppStore, config: Config, volume: dict[str, bool]
) -> None:
    """The volume mounted, the folder deleted: the hold ends as on the system disk."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    shutil.rmtree(folder)

    watch.tick(None, 5000)
    released = store.tunnels.get(first)

    assert released is not None
    assert released.folder_left_at == 5000


def _tunnelled_where_reclassified(store: AppStore, config: Config) -> tuple[StagedMedia, TunnelId, Path, str]:
    """A superseded folder reclassified into ``autres``, a tunnel then opened on it there.

    The arrivals open none on a reclassified folder; one already stored there is started directly.

    Args:
        store: The store.
        config: The config.

    Returns:
        The verbs, the new place's tunnel, the folder there and its ``mediaId``.
    """
    watch = _environment_watch(config, store)
    _, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "autres")
    target = config.paths.staging_dir / "098-AUTRES" / folder.name
    second = TunnelId("tunnel-where-reclassified")
    TunnelService(store=store, event_bus=EventBus()).start(
        _ADMIN,
        Tunnel(id=second, created_at=5000, updated_at=5000, release_name=target.name, staging_path=str(target)),
    )
    return media, second, target, moved.media_id


def test_the_tunnel_of_a_reclassified_superseded_folder_cannot_file_it(store: AppStore, config: Config) -> None:
    """The new place's tunnel knows no medium nor choice date, and the engine files nothing from there.

    With neither, the dispatch is handed no precedence; the folder being under no film's nor show's
    directory is what refuses it: the clean does, before it touches a file, and so does the dispatch's own
    verification.
    """
    _, second, target, _ = _tunnelled_where_reclassified(store, config)
    tunnel = store.tunnels.get(second)
    assert tunnel is not None
    assert (tunnel.info_hash, tunnel.media_key, tunnel.chosen_at, tunnel.staging_path) == (
        None,
        None,
        None,
        str(target),
    )
    kernels = EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=None,
        filings=store.tunnels,
        destruction=RecordingJournal(),  # row 660: the clean and cleanup steps require a journal
    )
    context = TunnelRunContext(
        store.tunnels, kernels.by_rung(), config.paths.data_dir, EventBus(), writer_running=lambda: False
    )

    assert run_tunnel(second, context) is TunnelRunOutcome.BLOCKED
    blocked = store.tunnels.get(second)
    assert blocked is not None
    assert (blocked.rung, blocked.block_reason) == (Rung.CLEAN, BlockReason.STEP_ERROR)
    assert "neither a film nor a show" in str(blocked.block_details["error"])
    with pytest.raises(ValueError, match="not a staged movie or TV medium"):
        kernels.dispatch(blocked, target)
    assert (blocked.staging_path, target.is_dir()) == (str(target), True)


def test_a_reclassified_superseded_folder_is_not_restored_under_its_new_tunnel(store: AppStore, config: Config) -> None:
    """The new place's tunnel is on its way: restoring would take the folder from under it."""
    media, second, target, moved_id = _tunnelled_where_reclassified(store, config)

    with pytest.raises(InTunnel):
        media.restore(_ADMIN, moved_id)

    assert target.is_dir()
    assert store.tunnels.reclassification_to(str(target)) is not None
    carrying = store.tunnels.get(second)
    assert carrying is not None and carrying.state is TunnelState.QUEUED


# ---------------------------------------------------------------------------
# the choice date and the medium of a release (DESIGN § 2.8): real acquire.db, real runner
# ---------------------------------------------------------------------------

_FILM_NFO = '<movie><uniqueid type="tmdb" default="true">438631</uniqueid></movie>'


def _record_grab(config: Config, info_hash: str, grabbed_at: int, *, staged: Path | None = None) -> None:
    """Record an engine grab in ``acquire.db``, as the grab pass does.

    Args:
        config: The config.
        info_hash: The grabbed torrent's hash.
        grabbed_at: When it was grabbed.
        staged: The staging folder the ingest then put it in, if it did.
    """
    with closing(build_acquire_store(config.acquire)) as acquire:
        acquire.provenance.upsert_grab(
            info_hash, followed_id=None, media_ref=MediaRef(tmdb_id=438631), kind="movie", grabbed_at=grabbed_at
        )
        if staged is not None:
            acquire.provenance.set_ingest(info_hash, ingest_path=str(staged), ingested_at=grabbed_at + 1)


def test_an_engine_grab_s_tunnel_is_chosen_when_it_was_grabbed(store: AppStore, config: Config) -> None:
    """The torrent's hash has a grab record: its date is the choice date, not the client's add date (500)."""
    _record_grab(config, "a" * 40, 100)

    (opened,) = _environment_watch(config, store).tick(_Client(_torrent("a", completed_at=1000)), 2000)

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert tunnel.chosen_at == 100


def test_an_engine_grab_s_tunnel_carries_the_acquisition_that_grabbed_it(store: AppStore, config: Config) -> None:
    """Row 100: the wanted row holding the torrent's hash is the tunnel's acquisition, and its follow the tunnel's.

    Its card then names that acquisition and stands in its place in the queue, never as a direct add.
    """
    with closing(build_acquire_store(config.acquire)) as acquire:
        followed = acquire.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=438631), title="Dune", kind="movie", added_at=10)
        )
        wanted = acquire.wanted.add(
            WantedItem(
                media_ref=MediaRef(tmdb_id=438631), kind="movie", status="pending", enqueued_at=20, followed_id=followed
            )
        )
        acquire.wanted.mark_grabbed(wanted, "A" * 40)
    _record_grab(config, "a" * 40, 100)

    (opened,) = _environment_watch(config, store).tick(_Client(_torrent("a", completed_at=1000)), 2000)

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert (tunnel.wanted_id, tunnel.followed_id) == (wanted, followed)


def test_a_closed_acquisition_still_holding_the_hash_names_none(store: AppStore, config: Config) -> None:
    """Row 100: a wanted row closed (done) keeps its grabbed hash, but no longer asks for the torrent."""
    with closing(build_acquire_store(config.acquire)) as acquire:
        wanted = acquire.wanted.add(
            WantedItem(
                media_ref=MediaRef(tmdb_id=438631),
                kind="movie",
                status="pending",
                enqueued_at=20,
                followed_id=follow_of(acquire, MediaRef(tmdb_id=438631), "movie"),
            )
        )
        acquire.wanted.mark_grabbed(wanted, "a" * 40)
        assert acquire.wanted.mark_done(wanted)

    (opened,) = _environment_watch(config, store).tick(_Client(_torrent("a", completed_at=1000)), 2000)

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert (tunnel.wanted_id, tunnel.followed_id) == (None, None)


def test_the_oldest_of_two_open_acquisitions_holding_the_hash_is_the_tunnel_s(store: AppStore, config: Config) -> None:
    """Row 100: two open wanted rows hold one hash — the oldest (lowest id) is the one the tunnel names.

    A season pack's hash lives on its season row alone: an episode the season covers is absorbed only
    while it holds no torrent of its own (``SeasonRecovery.absorb_if_covered``), so it never takes the
    pack's hash. Two open rows on one hash are a release grabbed twice; the first asker keeps it.
    """
    with closing(build_acquire_store(config.acquire)) as acquire:
        first_follow = acquire.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=438631), title="Dune", kind="movie", added_at=10)
        )
        second_follow = acquire.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=693134), title="Dune Part Two", kind="movie", added_at=11)
        )
        first = acquire.wanted.add(
            WantedItem(
                media_ref=MediaRef(tmdb_id=438631),
                kind="movie",
                status="pending",
                enqueued_at=20,
                followed_id=first_follow,
            )
        )
        second = acquire.wanted.add(
            WantedItem(
                media_ref=MediaRef(tmdb_id=693134),
                kind="movie",
                status="pending",
                enqueued_at=21,
                followed_id=second_follow,
            )
        )
        acquire.wanted.mark_grabbed(second, "a" * 40)
        acquire.wanted.mark_grabbed(first, "a" * 40)
    assert first < second

    (opened,) = _environment_watch(config, store).tick(_Client(_torrent("a", completed_at=1000)), 2000)

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert (tunnel.wanted_id, tunnel.followed_id) == (first, first_follow)


def test_a_direct_add_s_tunnel_carries_no_acquisition(store: AppStore, config: Config) -> None:
    """Row 100: no wanted row holds the torrent's hash (another torrent's alone): no acquisition, no follow."""
    with closing(build_acquire_store(config.acquire)) as acquire:
        wanted = acquire.wanted.add(
            WantedItem(
                media_ref=MediaRef(tmdb_id=438631),
                kind="movie",
                status="pending",
                enqueued_at=20,
                followed_id=follow_of(acquire, MediaRef(tmdb_id=438631), "movie"),
            )
        )
        acquire.wanted.mark_grabbed(wanted, "b" * 40)

    (opened,) = _environment_watch(config, store).tick(_Client(_torrent("a", completed_at=1000)), 2000)

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert (tunnel.wanted_id, tunnel.followed_id) == (None, None)


def test_a_direct_add_s_tunnel_is_chosen_when_the_client_added_it(store: AppStore, config: Config) -> None:
    """No grab record for its hash (another release's alone): the client's add date."""
    _record_grab(config, "b" * 40, 100)

    (opened,) = _environment_watch(config, store).tick(_Client(_torrent("a", completed_at=1000)), 2000)

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert tunnel.chosen_at == 500


@pytest.mark.parametrize(
    ("grabs", "expected"),
    [([], None), ([("a", 300)], 300), ([("a", 300), ("b", 200)], 200)],
    ids=["no-record", "one-record", "the-oldest-of-two"],
)
def test_a_staged_folder_s_tunnel_takes_its_choice_date_from_its_grab_records(
    store: AppStore, config: Config, grabs: list[tuple[str, int]], expected: int | None
) -> None:
    """A folder the batch left holds its grabs' records: the oldest dates it, none leaves it undated.

    Args:
        store: The store.
        config: The config.
        grabs: The folder's grabs, ``(hash letter, grabbed_at)``.
        expected: The tunnel's choice date.
    """
    folder = _stage(config, "002-TVSHOWS", "Silo (2023)")
    for letter, grabbed_at in grabs:
        _record_grab(config, letter * 40, grabbed_at, staged=folder / f"release-{letter}")
    watch = _environment_watch(config, store)

    watch.tick(None, 2000)
    (opened,) = watch.tick(None, 3000)

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert (tunnel.info_hash, tunnel.chosen_at) == (None, expected)


@pytest.mark.parametrize("reopened_files_first", [False, True], ids=["new-grab-first", "reopened-first"])
def test_a_reopened_old_hash_and_the_new_grab_are_settled_by_the_last_chosen(
    store: AppStore, config: Config, tmp_path: Path, reopened_files_first: bool
) -> None:
    """O-5 A then « back later »: the old release reopened keeps its grab date, so the new grab wins either way.

    The old hash (grabbed at 100) closed ``files_absent``; its row was requeued and another release
    grabbed (300). The old content back, its new tunnel is dated by its own grab: whichever reaches
    the filing first, the release chosen last is the one in place (P11's precedence, DESIGN § 2.8).

    Args:
        store: The store.
        config: The config.
        tmp_path: The test's directory.
        reopened_files_first: Whether the reopened old release files before the new grab.
    """
    film = FilingUnit("tmdb:438631")
    _record_grab(config, "a" * 40, 100)
    _closed_on(store, "a", ClosureReason.FILES_ABSENT)
    content = tmp_path / "complete" / "Release.a"
    content.mkdir(parents=True)

    (opened,) = _environment_watch(config, store).tick(
        _Client(_with_content(_torrent("a", completed_at=1000), content)), 2000
    )

    reopened = store.tunnels.get(opened)
    assert reopened is not None and reopened.chosen_at == 100
    precedence = FilingPrecedence(store.tunnels)
    new_grab = TunnelId("t-new-grab")
    store.tunnels.save(Tunnel(id=new_grab, created_at=1, updated_at=1, info_hash="n" * 40, state=TunnelState.DONE))
    if reopened_files_first:
        assert precedence.files(film, reopened.chosen_at) is True
        store.tunnels.record_filed(FiledRelease(film, opened, "a" * 40, "Release.a", chosen_at=100, filed_at=2100))
        assert precedence.files(film, 300) is True
    else:
        store.tunnels.record_filed(FiledRelease(film, new_grab, "n" * 40, "Release.n", chosen_at=300, filed_at=2100))
        assert precedence.for_release(film.media_key, reopened.chosen_at).held_by(None, None) == "Release.n"


@pytest.mark.parametrize("identified", [True, False], ids=["identified", "never-identified"])
def test_an_engine_grab_climbing_to_its_dispatch_files_by_the_last_chosen(
    store: AppStore, config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, identified: bool
) -> None:
    """Grabbed (100) before the release in place was chosen (300), though added to the client after it (500).

    The real watch dates the tunnel, the real scrape kernel names its medium from the NFO the scrape
    left, and the real dispatch asks the precedence: ``superseded``, nothing moved. A medium the
    scrape never identified has no key and no id: the identity guard blocks it over the film in place
    (row 645).

    Args:
        store: The store.
        config: The config.
        tmp_path: The test's directory.
        monkeypatch: Stands in for the scrape's providers and the verification.
        identified: Whether the scrape leaves an NFO naming the medium.
    """
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    disk = tmp_path / "disk_a"
    config = config.model_copy(
        update={
            "disks": [DiskConfig(id="disk_a", path=disk, categories=[CID.MOVIES])],
            "thresholds": config.thresholds.model_copy(
                update={"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0.0}
            ),
        }
    )
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    name = "Dune (2021)"
    in_place = disk / config.category(CID.MOVIES).folder_name / name
    in_place.mkdir(parents=True)
    (in_place / f"{name}.mkv").write_bytes(b"in-place")
    # The film in place carries its id: the identity guard proves an identified staged copy the same film (row 645).
    (in_place / f"{name}.nfo").write_text(_FILM_NFO)
    assert config.indexer.db_path is not None
    with closing(MediaIndex(config.indexer.db_path, event_bus=EventBus())) as index:
        index.add(IndexEntry(name=name, disk="disk_a", category=CID.MOVIES, path=str(in_place), media_type="movie"))
    holder = TunnelId("t-in-place")
    store.tunnels.save(Tunnel(id=holder, created_at=1, updated_at=1, state=TunnelState.DONE))
    store.tunnels.record_filed(
        FiledRelease(FilingUnit("tmdb:438631"), holder, "c" * 40, "Dune.2021.2160p.WEB", chosen_at=300, filed_at=310)
    )
    _record_grab(config, "a" * 40, 100)
    (opened,) = _environment_watch(config, store).tick(_Client(_torrent("a", completed_at=1000)), 2000)

    def scrape_item(path: Path, ctx: object) -> ScrapeResult:
        """Stand in for the providers: the scrape leaves the film's NFO, when it identifies it.

        Args:
            path: The staged film.
            ctx: The scrape context.

        Returns:
            The scraped result.
        """
        if identified:
            (path / f"{name}.nfo").write_text(_FILM_NFO)
        return ScrapeResult(media_path=path, media_type="movie", action="scraped")

    monkeypatch.setattr("personalscraper.scraper.run.open_scrape_context", lambda *a, **k: nullcontext(MagicMock()))
    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", scrape_item)
    monkeypatch.setattr(
        "personalscraper.verify.run.verify_one",
        lambda path, *a, **k: VerifyResult(media_path=path, media_type="movie", category=CID.MOVIES, status="valid"),
    )
    engine = EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=None,
        filings=store.tunnels,
        destruction=RecordingJournal(),  # the scrape requires a destructive journal (R-5)
    )
    dispatched: list[DispatchResult] = []
    real_dispatch_one = dispatch_run.dispatch_one

    def dispatch_one(*args: Any, **kwargs: Any) -> DispatchResult:
        """Dispatch, keeping the result.

        Args:
            *args: The dispatch's arguments.
            **kwargs: Its keyword arguments.

        Returns:
            The result.
        """
        dispatched.append(real_dispatch_one(*args, **kwargs))
        return dispatched[-1]

    monkeypatch.setattr(dispatch_run, "dispatch_one", dispatch_one)
    kernels = {
        Rung.INGEST: lambda tunnel, medium: _stage(config, "001-MOVIES", name),
        Rung.SCRAPE: engine.scrape,
        Rung.DISPATCH: engine.dispatch,
    }

    outcome = run_tunnel(
        opened,
        TunnelRunContext(store.tunnels, kernels, config.paths.data_dir, EventBus(), writer_running=lambda: False),
    )

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    if identified:
        assert outcome is TunnelRunOutcome.CLOSED
        assert (tunnel.media_key, tunnel.closure_reason, tunnel.closure_winner) == (
            "tmdb:438631",
            ClosureReason.SUPERSEDED,
            "Dune.2021.2160p.WEB",
        )
        assert (in_place / f"{name}.mkv").read_bytes() == b"in-place"
    else:
        # Row 645 (1c): a staged copy with no id cannot be proven the film in place: blocked, nothing replaced.
        assert outcome is TunnelRunOutcome.BLOCKED
        assert [r.step_reason.code for r in dispatched if r.step_reason is not None] == [
            StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED
        ]
        assert tunnel.media_key is None
        assert (in_place / f"{name}.mkv").read_bytes() == b"in-place"


_SHOW_NFO = '<tvshow><uniqueid type="tvdb" default="true">371572</uniqueid></tvshow>'

#: The episodes' key of the show the shared-folder cases file.
_SHOW_KEY = AcquisitionKey.of(MediaRef(tvdb_id=371572), "show").wire


@dataclasses.dataclass(frozen=True)
class _SharedFolder:
    """One case of two or more tunnels whose releases are sorted into ONE staged show folder.

    Attributes:
        releases: The open tunnels' releases: hash letter, release name, choice date.
        staged: The episodes in the folder (all of season 1).
        files: The letter of the release whose tunnel reaches the dispatch.
        in_place: The episodes already in place, each chosen at 250 by a third release.
        records: Per episode, who it is recorded with after the filing: the letter of its release
            (``c`` for the third release in place) and its choice date.
        kept: The episodes that stay the copy in place.
        ends: The letters of the other open tunnels whose release the filing placed (a record of the
            folder carries them): their medium left the staging with the folder, so they end ``done``.
            The others had every episode held by a later choice.
        superseded: The letters of the other open tunnels whose every episode a later choice held (no
            record carries them), each with the release line in place: they close ``superseded`` with it.
        carried: Per letter, the episodes of season 1 the release's sort read from its files, for a release
            whose name covers none (a season pack).
    """

    releases: tuple[tuple[str, str, int], ...]
    staged: tuple[int, ...]
    files: str
    in_place: tuple[int, ...]
    records: dict[int, tuple[str, int]]
    kept: tuple[int, ...] = ()
    ends: tuple[str, ...] = ()
    superseded: dict[str, str] = dataclasses.field(default_factory=dict)
    carried: dict[str, tuple[int, ...]] = dataclasses.field(default_factory=dict)


#: Spelled-out release names, whose coverage the dispatch reads as unknown.
_SPELLED_1_2 = "Silo Saison 1 Episode 1 & Episode 2"  # french-ok: a spelled-out French release name under test
_SPELLED_3_4 = "Silo Saison 1 Episode 3 & Episode 4"  # french-ok: a spelled-out French release name under test

_A_EPISODE, _B_EPISODE = ("a", "Silo.S01E01.1080p.a", 100), ("b", "Silo.S01E02.1080p.b", 400)

_SHARED_FOLDERS = {
    # The older release's tunnel files the whole folder; each episode keeps the release that brought it.
    "nothing-in-place": _SharedFolder(
        (_A_EPISODE, _B_EPISODE), (1, 2), "a", (), {1: ("a", 100), 2: ("b", 400)}, ends=("b",)
    ),
    # Episode 2 is in place, chosen between the two: its own release (400) replaces it, not the filing one (100).
    "episode-2-chosen-between": _SharedFolder(
        (_A_EPISODE, _B_EPISODE), (1, 2), "a", (2,), {1: ("a", 100), 2: ("b", 400)}, ends=("b",)
    ),
    # The reverse: the later release's tunnel files, and the older episode (100) must not replace the 250 copy.
    "later-tunnel-files": _SharedFolder(
        (_A_EPISODE, _B_EPISODE),
        (1, 2),
        "b",
        (1,),
        {1: ("c", 250), 2: ("b", 400)},
        kept=(1,),
        superseded={"a": "Silo.S01E01.2160p.c"},
    ),
    # Four episodes of one show arriving together: each ends with its own medium and folder.
    "four-episodes-together": _SharedFolder(
        (
            _A_EPISODE,
            _B_EPISODE,
            ("r", "Silo.S01E03.1080p.r", 500),
            ("s", "Silo.S01E04.1080p.s", 600),
        ),
        (1, 2, 3, 4),
        "a",
        (),
        {1: ("a", 100), 2: ("b", 400), 3: ("r", 500), 4: ("s", 600)},
        ends=("b", "r", "s"),
    ),
    # A season pack beside the filing episode (400): its episodes no name claims are judged and recorded at its 100.
    "pack-among-sharing": _SharedFolder(
        (("a", "Silo.S01.1080p.a", 100), _B_EPISODE),
        (2, 5, 6),
        "b",
        (5,),
        {2: ("b", 400), 5: ("c", 250), 6: ("a", 100)},
        kept=(5,),
        ends=("a",),
    ),
    # A season pack beside the filing episode: the one episode no name claims (1) is held by a later choice (250),
    # so the pack's release brought nothing the filing placed, and its tunnel is outranked like a named one.
    "pack-every-episode-held": _SharedFolder(
        (("a", "Silo.S01.1080p.a", 100), _B_EPISODE),
        (1, 2),
        "b",
        (1,),
        {1: ("c", 250), 2: ("b", 400)},
        kept=(1,),
        superseded={"a": "Silo.S01E01.2160p.c"},
        carried={"a": (1,)},
    ),
    # Two season packs, none naming an episode, on one folder the older one's tunnel files: what each pack's sort
    # read from its files (its carried set) says whose episodes are whose, so the newer pack's own are recorded
    # with it and its tunnel ends done, instead of finding no record over the vanished folder.
    "two-packs-on-one-folder": _SharedFolder(
        (("a", "Silo.S01.1080p.a", 100), ("b", "Silo.S01.2160p.b", 400)),
        (1, 2, 3, 4),
        "a",
        (),
        {1: ("a", 100), 2: ("a", 100), 3: ("b", 400), 4: ("b", 400)},
        ends=("b",),
        carried={"a": (1, 2), "b": (3, 4)},
    ),
    # kernels.py `_owners_in_folder`: a spelled-out name's coverage is unknown (None), so the episodes
    # its sort read (carried) say whose they are: episode 4 is the newer release's, not the filing one's.
    "spelled-out-name-falls-back-to-carried": _SharedFolder(
        (
            ("a", "Silo.S01.1080p.a", 100),
            ("b", _SPELLED_3_4, 400),
        ),
        (1, 2, 3, 4),
        "a",
        (),
        {1: ("a", 100), 2: ("a", 100), 3: ("b", 400), 4: ("b", 400)},
        ends=("b",),
        carried={"a": (1, 2), "b": (3, 4)},
    ),
    # Two open releases cover episode 2: the later chosen (500) owns it.
    "later-of-two-open-releases": _SharedFolder(
        (_A_EPISODE, _B_EPISODE, ("r", "Silo.S01E02.REPACK.r", 500)),
        (1, 2),
        "a",
        (),
        {1: ("a", 100), 2: ("r", 500)},
        ends=("r",),
        superseded={"b": "Silo.S01E02.REPACK.r"},
    ),
}


@pytest.mark.parametrize("case", _SHARED_FOLDERS)
def test_tunnels_sharing_a_show_folder_file_and_record_each_episode_with_the_grab_that_brought_it(
    store: AppStore, config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """Releases grabbed at different dates, sorted into ONE staged show folder, which one tunnel files whole.

    Each episode is judged and recorded with the release that brought it, never the filing tunnel's
    own: its tunnel, release name, hash and choice date, whoever files, and whatever copy chosen
    between is in place (DESIGN § 2.8, rulings O-2, O-3). An episode no release name covers is judged
    at the oldest date of the filing tunnel and the releases that name no episode, so it never replaces
    a newer copy. A tunnel that has ended on the folder owns nothing in it, whatever its date.

    Args:
        store: The store.
        config: The config.
        tmp_path: The test's directory.
        monkeypatch: Stands in for the scrape's providers and the verification.
        case: The case's name.
    """
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    shared = _SHARED_FOLDERS[case]
    disk = tmp_path / "disk_a"
    config = config.model_copy(
        update={
            "disks": [DiskConfig(id="disk_a", path=disk, categories=[CID.TV_SHOWS])],
            "thresholds": config.thresholds.model_copy(
                update={"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0.0}
            ),
        }
    )
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    name = "Silo (2023)"
    in_place = disk / config.category(CID.TV_SHOWS).folder_name / name
    (in_place / "Season 01").mkdir(parents=True)
    holder = TunnelId("t-in-place")
    store.tunnels.save(Tunnel(id=holder, created_at=1, updated_at=1, state=TunnelState.DONE))
    # The show folder in place carries its id: the identity guard proves the staged show the same (row 645).
    (in_place / "tvshow.nfo").write_text(_SHOW_NFO)
    if shared.in_place:
        assert config.indexer.db_path is not None
        with closing(MediaIndex(config.indexer.db_path, event_bus=EventBus())) as index:
            index.add(
                IndexEntry(name=name, disk="disk_a", category=CID.TV_SHOWS, path=str(in_place), media_type="tvshow")
            )
    for episode in shared.in_place:
        (in_place / "Season 01" / f"Silo.S01E0{episode}.mkv").write_bytes(b"in-place")
        store.tunnels.record_filed(
            FiledRelease(
                FilingUnit(_SHOW_KEY, 1, episode),
                holder,
                "c" * 40,
                f"Silo.S01E0{episode}.2160p.c",
                chosen_at=250,
                filed_at=260,
            )
        )
    with closing(build_acquire_store(config.acquire)) as acquire:
        for letter, release, grabbed_at in shared.releases:
            acquire.provenance.upsert_grab(
                letter * 40,
                followed_id=None,
                media_ref=MediaRef(tvdb_id=371572),
                kind="episode",
                grabbed_at=grabbed_at,
                season=1,
                episode=None,
                release_name=release,
            )
    named = [
        dataclasses.replace(_torrent(letter, completed_at=1000), name=release) for letter, release, _ in shared.releases
    ]
    opened = _environment_watch(config, store).tick(_Client(*named), 2000)
    by_hash = {tunnel.info_hash: tunnel for tunnel in map(store.tunnels.get, opened) if tunnel is not None}
    assert {tunnel.chosen_at for tunnel in by_hash.values()} == {at for _, _, at in shared.releases}

    show = config.paths.staging_dir / "002-TVSHOWS" / name
    (show / "Season 01").mkdir(parents=True)
    for episode in shared.staged:
        (show / "Season 01" / f"Silo.S01E0{episode}.mkv").write_bytes(b"\x00" * 16)
    # The filing tunnel's own sort read its files too.
    filing_tunnel = by_hash[shared.files * 40]
    filing_tunnel.carried = tuple((1, episode) for episode in shared.carried.get(shared.files, ()))
    store.tunnels.save(filing_tunnel)
    # The other releases are sorted into the same folder and wait there for the filing tunnel's dispatch.
    for letter, tunnel in (
        (letter, by_hash[letter * 40]) for letter, _, _ in shared.releases if letter != shared.files
    ):
        tunnel.advance(Rung.SORT, 1500)
        tunnel.staging_path = str(show)
        tunnel.carried = tuple((1, episode) for episode in shared.carried.get(letter, ()))
        tunnel.pass_rung(1501)
        store.tunnels.save(tunnel)
    # While another works on the show's folder, a release sorted into it does not climb: the folder's own lock.
    locks_dir = tunnel_locks_dir_for(config.paths.data_dir)
    held_lock = acquire_tunnel_lock(show, lambda: False, locks_dir)
    assert held_lock is not None
    for letter, _, _ in shared.releases:
        if letter != shared.files:
            refused = run_tunnel(
                by_hash[letter * 40].id,
                TunnelRunContext(
                    store.tunnels,
                    {Rung.CLEAN: lambda tunnel, medium: None},
                    config.paths.data_dir,
                    EventBus(),
                    writer_running=lambda: False,
                ),
            )
            assert refused is TunnelRunOutcome.LOCKED
    release_tunnel_lock(held_lock)
    # A tunnel that has ended on the folder, its release later than all and covering episode 2: it owns nothing.
    store.tunnels.save(
        Tunnel(
            id=TunnelId("t-ended"),
            created_at=1,
            updated_at=1,
            info_hash="d" * 40,
            release_name="Silo.S01E02.PROPER.d",
            chosen_at=900,
            staging_path=str(show),
            state=TunnelState.DONE,
        )
    )

    def scrape_item(path: Path, ctx: object) -> ScrapeResult:
        """Stand in for the providers: the scrape leaves the show's NFO.

        Args:
            path: The staged show.
            ctx: The scrape context.

        Returns:
            The scraped result.
        """
        (path / "tvshow.nfo").write_text(_SHOW_NFO)
        return ScrapeResult(media_path=path, media_type="tvshow", action="scraped")

    monkeypatch.setattr("personalscraper.scraper.run.open_scrape_context", lambda *a, **k: nullcontext(MagicMock()))
    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", scrape_item)
    monkeypatch.setattr(
        "personalscraper.verify.run.verify_one",
        lambda path, *a, **k: VerifyResult(media_path=path, media_type="tvshow", category=CID.TV_SHOWS, status="valid"),
    )
    engine = EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=None,
        filings=store.tunnels,
        destruction=RecordingJournal(),  # the scrape requires a destructive journal (R-5)
    )
    kernels = {
        Rung.INGEST: lambda tunnel, medium: show,
        Rung.SCRAPE: engine.scrape,
        Rung.DISPATCH: engine.dispatch,
    }

    filing = by_hash[shared.files * 40]
    outcome = run_tunnel(
        filing.id,
        TunnelRunContext(store.tunnels, kernels, config.paths.data_dir, EventBus(), writer_running=lambda: False),
    )

    assert outcome is TunnelRunOutcome.DONE
    for episode in shared.staged:
        expected = b"in-place" if episode in shared.kept else b"\x00" * 16
        assert (in_place / "Season 01" / f"Silo.S01E0{episode}.mkv").read_bytes() == expected
    releases = {letter: (release, at) for letter, release, at in shared.releases} | {"c": (None, 250)}
    ids = {letter: by_hash[letter * 40].id for letter, _, _ in shared.releases} | {"c": holder}
    recorded = {
        unit.unit.episode: (unit.tunnel_id, unit.release_name, unit.info_hash, unit.chosen_at)
        for unit in store.tunnels.filed_of(_SHOW_KEY)
    }
    assert recorded == {
        episode: (
            ids[letter],
            f"Silo.S01E0{episode}.2160p.c" if letter == "c" else releases[letter][0],
            letter * 40,
            chosen_at,
        )
        for episode, (letter, chosen_at) in shared.records.items()
    }

    # A tunnel whose release the filing placed resumes after its sort over a folder that is gone: its
    # medium is in place, so it takes the medium and the folder of that filing, climbs only its Plex check
    # and ends done, holding the episode it brought.
    for letter in shared.ends:
        sibling = by_hash[letter * 40]
        assert not show.exists()
        after_sort = {rung: kernel for rung, kernel in engine.by_rung().items() if rung not in (Rung.INGEST, Rung.SORT)}
        checked: list[str | None] = []
        after_sort[Rung.PLEX] = lambda tunnel, medium, seen=checked: seen.append(tunnel.filed_path)
        ran = run_tunnel(
            sibling.id,
            TunnelRunContext(
                store.tunnels, after_sort, config.paths.data_dir, EventBus(), writer_running=lambda: False
            ),
        )
        ended = store.tunnels.get(sibling.id)
        assert ended is not None
        assert (ran, ended.state, ended.block_reason) == (TunnelRunOutcome.DONE, TunnelState.DONE, None)
        brought = {episode for episode, (owner, _) in shared.records.items() if owner == letter}
        assert {unit.unit.episode for unit in store.tunnels.filed_by(sibling.id)} == brought
        assert (ended.media_key, ended.filed_path, checked) == (_SHOW_KEY, str(in_place), [str(in_place)])
        assert {(1, episode) for episode in brought} <= set(ended.carried)

    # A tunnel every episode of which a later choice held has no record: it closes superseded, the release in
    # place its winner, instead of resuming over the folder the filing took.
    for letter, winner in shared.superseded.items():
        sibling = by_hash[letter * 40]
        assert not show.exists()
        after_sort = {rung: kernel for rung, kernel in engine.by_rung().items() if rung not in (Rung.INGEST, Rung.SORT)}
        ran = run_tunnel(
            sibling.id,
            TunnelRunContext(
                store.tunnels, after_sort, config.paths.data_dir, EventBus(), writer_running=lambda: False
            ),
        )
        closed = store.tunnels.get(sibling.id)
        assert closed is not None
        assert (ran, closed.state, closed.closure_reason, closed.closure_winner) == (
            TunnelRunOutcome.CLOSED,
            TunnelState.CLOSED,
            ClosureReason.SUPERSEDED,
            winner,
        )
        assert not store.tunnels.filed_by(sibling.id)


@pytest.mark.parametrize("case", ["the-file-is-there", "the-file-is-gone", "still-filing"])
def test_a_journey_another_filing_took_ends_on_what_the_library_holds_of_its_own_file(
    store: AppStore, config: Config, tmp_path: Path, case: str
) -> None:
    """« Filed » is proved by the journey's own episode in the library, and never read before the filing ends.

    Args:
        store: The store.
        config: The config.
        tmp_path: The test's directory.
        case: What the library holds of the sibling's episode.
    """
    staged = str(config.paths.staging_dir / "002-TVSHOWS" / "Silo (2023)")
    library = tmp_path / "library" / "Silo (2023)"
    (library / "Season 01").mkdir(parents=True)
    (library / "Season 01" / "S01E01 - Freedom Day.mkv").write_bytes(b"1")
    if case != "the-file-is-gone":
        (library / "Season 01" / "S01E02 - Holston's Pick.mkv").write_bytes(b"2")
    filing, sibling = TunnelId("t-filing"), TunnelId("t-sibling")
    store.tunnels.save(
        Tunnel(
            id=filing,
            created_at=1,
            updated_at=1,
            info_hash="f" * 40,
            media_key=_SHOW_KEY,
            chosen_at=100,
            staging_path=staged,
            filed_path=None if case == "still-filing" else str(library),
            rung=Rung.DISPATCH,
            state=TunnelState.RUNNING if case == "still-filing" else TunnelState.DONE,
        )
    )
    store.tunnels.save(
        Tunnel(
            id=sibling,
            created_at=2,
            updated_at=2,
            info_hash="a" * 40,
            chosen_at=200,
            staging_path=staged,
            state=TunnelState.QUEUED,
        )
    )
    unit = FilingUnit(_SHOW_KEY, 1, 2)
    store.tunnels.record_filed(FiledRelease(unit, sibling, "a" * 40, "Silo.S01E02.a", chosen_at=200, filed_at=300))

    ran = run_tunnel(
        sibling,
        TunnelRunContext(store.tunnels, {}, config.paths.data_dir, EventBus(), writer_running=lambda: False),
    )

    ended = store.tunnels.get(sibling)
    assert ended is not None
    said = (ran, ended.state, ended.closure_reason, ended.media_key, ended.filed_path)
    assert (
        said
        == {
            "the-file-is-there": (TunnelRunOutcome.DONE, TunnelState.DONE, None, _SHOW_KEY, str(library)),
            "the-file-is-gone": (
                TunnelRunOutcome.CLOSED,
                TunnelState.CLOSED,
                ClosureReason.FILES_ABSENT,
                _SHOW_KEY,
                str(library),
            ),
            "still-filing": (TunnelRunOutcome.LOCKED, TunnelState.QUEUED, None, None, None),
        }[case]
    )


def test_a_tunnel_whose_record_a_later_filing_replaced_still_ends_done_over_the_vanished_folder(
    store: AppStore, config: Config
) -> None:
    """The sibling's record moved to the history before it ran again: its release was filed all the same.

    Args:
        store: The store.
        config: The config.
    """
    sibling, later = TunnelId("t-sibling"), TunnelId("t-later")
    vanished = str(config.paths.staging_dir / "002-TVSHOWS" / "Silo (2023)")
    for tunnel_id in (sibling, later):
        store.tunnels.save(
            Tunnel(
                id=tunnel_id,
                created_at=1,
                updated_at=1,
                info_hash=tunnel_id[-1] * 40,
                chosen_at=100,
                staging_path=vanished,
                state=TunnelState.QUEUED,
            )
        )
    unit = FilingUnit(_SHOW_KEY, 1, 1)
    store.tunnels.record_filed(FiledRelease(unit, sibling, "s" * 40, "Silo.S01E01.a", chosen_at=100, filed_at=150))
    store.tunnels.record_filed(FiledRelease(unit, later, "l" * 40, "Silo.S01E01.b", chosen_at=300, filed_at=350))
    assert not store.tunnels.filed_by(sibling)

    def refuse(tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Fail the test when a rung runs over the folder the filing took.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("a rung ran over a folder that is gone")

    kernels = {rung: refuse for rung in (Rung.CLEAN, Rung.ENFORCE, Rung.SCRAPE, Rung.VERIFY, Rung.DISPATCH)}
    ran = run_tunnel(
        sibling,
        TunnelRunContext(store.tunnels, kernels, config.paths.data_dir, EventBus(), writer_running=lambda: False),
    )

    ended = store.tunnels.get(sibling)
    assert ended is not None
    assert (ran, ended.state, ended.block_reason) == (TunnelRunOutcome.DONE, TunnelState.DONE, None)


@dataclasses.dataclass(frozen=True)
class _HeldOnAFiledFolder:
    """One case of a tunnel on a folder another tunnel filed: what the records in place hold of its episodes.

    Attributes:
        release: The tunnel's release name (the episodes it covers).
        chosen_at: The tunnel's choice date.
        in_place: Per episode of season 1 with a record in place, its choice date.
        closes: Whether every covered episode is held by a later choice, so the tunnel closes.
        folder_back: Whether the staging folder exists again (a new release took the filed tunnel's path).
        carried: The episodes of season 1 its sort read from its files, for a release whose name covers none.
    """

    release: str
    chosen_at: int
    in_place: dict[int, int]
    closes: bool
    folder_back: bool = False
    carried: tuple[int, ...] = ()


_HELD_ON_A_FILED_FOLDER = {
    # The control: the one episode the name covers is held by a later choice.
    "held-by-a-later-choice": _HeldOnAFiledFolder("Silo.S01E01.1080p.a", 100, {1: 250}, closes=True),
    # Two episodes covered, one held later and the other with no record: it still has an episode to file.
    "a-covered-episode-has-no-record": _HeldOnAFiledFolder("Silo.S01E01E02.1080p.a", 100, {1: 250}, closes=False),
    # The copy in place was chosen before this release: this release replaces it, it is not outranked.
    "the-record-is-older": _HeldOnAFiledFolder("Silo.S01E01.1080p.a", 100, {1: 50}, closes=False),
    # The same date: the later filing wins a tie (FilingPrecedence), so nothing holds it.
    "the-record-has-the-same-date": _HeldOnAFiledFolder("Silo.S01E01.1080p.a", 100, {1: 100}, closes=False),
    # A fresh tunnel on a folder re-created under the path an old filed tunnel keeps: that copy is older.
    "a-fresh-release-on-a-re-created-folder": _HeldOnAFiledFolder(
        "Silo.S01E01.1080p.a", 100, {1: 30}, closes=False, folder_back=True
    ),
    # A season pack: its name covers no episode, its sort read the ones it carries. Held by a later choice: it closes.
    "a-pack-held-by-a-later-choice": _HeldOnAFiledFolder("Silo.S01.1080p.a", 100, {1: 250}, closes=True, carried=(1,)),
    # The pack carries an episode no record holds: it still has one to file.
    "a-pack-with-an-episode-no-record-holds": _HeldOnAFiledFolder(
        "Silo.S01.1080p.a", 100, {1: 250}, closes=False, carried=(1, 2)
    ),
    # A pack sorted again into a folder re-created under the path of a filed tunnel: the copy in place is older.
    "a-fresh-pack-on-a-re-created-folder": _HeldOnAFiledFolder(
        "Silo.S01.1080p.a", 100, {1: 30}, closes=False, folder_back=True, carried=(1,)
    ),
    # steps.py `_held_by_sibling_filing`: a spelled-out name's coverage is unknown (None), so its carried
    # episodes judge it: episode 2 has no record, it still has one to file.
    "a-spelled-out-name-falls-back-to-carried": _HeldOnAFiledFolder(
        _SPELLED_1_2,
        100,
        {1: 250},
        closes=False,
        carried=(1, 2),
    ),
    # A pack whose sort read no episode (none learned yet): nothing to judge it by, it runs on as before.
    "a-pack-that-carries-nothing-known": _HeldOnAFiledFolder("Silo.S01.1080p.a", 100, {1: 250}, closes=False),
}


@pytest.mark.parametrize("case", _HELD_ON_A_FILED_FOLDER)
def test_a_tunnel_closes_superseded_on_a_filed_folder_only_when_a_later_choice_holds_every_episode_it_covers(
    store: AppStore, config: Config, case: str
) -> None:
    """The closure of a sibling the filing outranked leaves running any tunnel with an episode left to file.

    Args:
        store: The store.
        config: The config.
        case: The case's name.
    """
    held = _HELD_ON_A_FILED_FOLDER[case]
    folder = config.paths.staging_dir / "002-TVSHOWS" / "Silo (2023)"
    if held.folder_back:
        folder.mkdir(parents=True)
    filing = TunnelId("t-filing")
    store.tunnels.save(
        Tunnel(
            id=filing,
            created_at=1,
            updated_at=1,
            info_hash="f" * 40,
            release_name="Silo.S01.1080p.f",
            chosen_at=30,
            media_key=_SHOW_KEY,
            staging_path=str(folder),
            filed_path=str(config.paths.data_dir / "filed"),
            state=TunnelState.DONE,
        )
    )
    for episode, chosen_at in held.in_place.items():
        store.tunnels.record_filed(
            FiledRelease(
                FilingUnit(_SHOW_KEY, 1, episode), filing, "f" * 40, f"Silo.S01E0{episode}.c", chosen_at, filed_at=400
            )
        )
    sibling = TunnelId("t-sibling")
    store.tunnels.save(
        Tunnel(
            id=sibling,
            created_at=1,
            updated_at=1,
            info_hash="a" * 40,
            release_name=held.release,
            chosen_at=held.chosen_at,
            carried=tuple((1, episode) for episode in held.carried),
            staging_path=str(folder),
            state=TunnelState.QUEUED,
        )
    )
    reached: list[Rung] = []

    def wait(rung: Rung) -> Callable[[Tunnel, Path | None], Path | None]:
        """Stand in for a rung: note it was reached and wait, so the tunnel is left where it stands.

        Args:
            rung: The rung.

        Returns:
            The kernel.
        """

        def kernel(tunnel: Tunnel, medium: Path | None) -> Path | None:
            """Wait inside the rung.

            Args:
                tunnel: The tunnel.
                medium: Where the medium is.

            Raises:
                RungWaiting: Always.
            """
            reached.append(rung)
            raise RungWaiting("left to run")

        return kernel

    kernels = {rung: wait(rung) for rung in Rung}
    ran = run_tunnel(
        sibling,
        TunnelRunContext(store.tunnels, kernels, config.paths.data_dir, EventBus(), writer_running=lambda: False),
    )

    ended = store.tunnels.get(sibling)
    assert ended is not None
    if held.closes:
        assert (ran, ended.state, ended.closure_winner, reached) == (
            TunnelRunOutcome.CLOSED,
            TunnelState.CLOSED,
            "Silo.S01E01.c",
            [],
        )
    else:
        assert (ran, ended.state, ended.closure_reason, len(reached)) == (
            TunnelRunOutcome.WAITING,
            TunnelState.QUEUED,
            None,
            1,
        )


# ---------------------------------------------------------------------------
# a reclassified folder is not re-tunnelled (real staging, real verbs)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("superseded", [False, True], ids=["never-tunnelled", "superseded"])
def test_a_reclassified_folder_gets_no_tunnel_and_can_be_restored(
    store: AppStore, config: Config, superseded: bool
) -> None:
    """Left in ``autres`` past the settle, the watch opens nothing on it, so the restore goes through.

    Args:
        store: The store.
        config: The config.
        superseded: Whether a ``superseded`` tunnel holds it in its first place.
    """
    watch = _environment_watch(config, store)
    if superseded:
        _, folder = _superseded_in_place(store, config, watch)
    else:
        folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    media = _staged_media(config, store)
    before = [tunnel.id for tunnel in store.tunnels.listed()]
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "autres")

    ticks = [watch.tick(None, at) for at in (5000, 6000, 7000)]

    assert ticks == [(), (), ()]
    assert [tunnel.id for tunnel in store.tunnels.listed()] == before
    media.restore(_ADMIN, moved.media_id)
    assert folder.is_dir()


def test_a_restored_folder_is_tunnelled_where_it_was(store: AppStore, config: Config) -> None:
    """The record gone with the restore, the folder back in its place is tunnelled by the usual rules."""
    watch = _environment_watch(config, store)
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "autres")
    watch.tick(None, 5000)
    watch.tick(None, 6000)
    media.restore(_ADMIN, moved.media_id)

    watch.tick(None, 7000)
    (opened,) = watch.tick(None, 8000)

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert tunnel.staging_path == str(folder)


def _staging_cards(config: Config, store: AppStore, media_id: str) -> list[Card]:
    """The staging read's cards under one ``mediaId``, over the real staging tree.

    Args:
        config: The config.
        store: The store.
        media_id: The ``mediaId``.

    Returns:
        Them, whatever their bucket.
    """
    reads = CardReads(
        store.tunnels,
        MagicMock(),
        MagicMock(),
        StagingTree(config),
        owner=CardRequester(AccountId("account-owner"), "Owner", RequesterVia.QBITTORRENT),
        staging_root=PurePosixPath(config.paths.staging_dir),
    )
    staging = reads.staging(_ADMIN)
    return [card for card in (*staging.stuck, *staging.moving, *staging.settled) if card.media_id == media_id]


def _assert_a_card_of_its_own(config: Config, store: AppStore, first: TunnelId, folder: Path) -> None:
    """The folder at that name has its own card, even for the account that saw the old closure.

    Args:
        config: The config.
        store: The store.
        first: The tunnel closed ``superseded``.
        folder: The other folder, at the name that tunnel's folder had.
    """
    media_id = _media_id_of(config, folder)
    unseen = _staging_cards(config, store, media_id)
    # A closure is marked seen only for an account the store holds.
    store.accounts.insert_account(
        Account(
            id=_ADMIN.account_id,
            name=_ADMIN.name,
            email="admin@example.org",
            avatar="",
            role_id=RoleId("household"),
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
        )
    )
    store.tunnels.mark_seen(first, _ADMIN.account_id, now=4600)
    seen = _staging_cards(config, store, media_id)

    for cards in (seen, unseen):
        assert [(card.journey_id, card.closure, card.dropped_by_hand) for card in cards] == [(None, None, True)]


def test_another_folder_at_the_name_a_reclassified_superseded_folder_left_is_its_own_card(
    store: AppStore, config: Config
) -> None:
    """The held folder is in ``ebooks``: the one staged at its old name takes neither its closure nor its card."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")
    assert watch.tick(None, 5000) == ()
    _stage(config, "001-MOVIES", folder.name)

    _assert_a_card_of_its_own(config, store, first, folder)


@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_a_superseded_folder_removed_by_the_app_holds_its_name_no_longer(
    store: AppStore, config: Config, verb: str
) -> None:
    """Removed, then one of that name staged before any tick: its own card, and its own tunnel."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    _removed(_staged_media(config, store), config, verb, _media_id_of(config, folder))
    _stage(config, "001-MOVIES", folder.name)

    _assert_a_card_of_its_own(config, store, first, folder)

    released = store.tunnels.get(first)
    assert released is not None
    assert released.folder_left_at == 4500
    watch.tick(None, 5000)
    assert len(watch.tick(None, 6000)) == 1


@pytest.mark.parametrize("moves", [("ebooks",), ("ebooks", "audio")], ids=["moved-once", "moved-twice"])
@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_a_superseded_folder_removed_where_it_was_reclassified_releases_its_old_name(
    store: AppStore, config: Config, verb: str, moves: tuple[str, ...]
) -> None:
    """The folder removed is the held one, wherever it was put: the one staged at its old name is its own release."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    media_id = _media_id_of(config, folder)
    for destination in moves:
        media_id = media.reclassify(_ADMIN, media_id, destination).media_id
    _stage(config, "001-MOVIES", folder.name)

    _removed(media, config, verb, media_id)

    _assert_a_card_of_its_own(config, store, first, folder)
    later = [watch.tick(None, at) for at in (5000, 6000, 7000)]
    held = store.tunnels.get(first)
    assert held is not None
    assert held.folder_left_at == 4500
    assert [len(opened) for opened in later] == [0, 1, 0]


def _other_removed_at_the_old_name(config: Config, media: StagedMedia, folder: Path, verb: str) -> None:
    """Another folder staged at the old name, removed there.

    Args:
        config: The config.
        media: The verbs.
        folder: The held folder's old place.
        verb: ``delete`` or ``discard``.
    """
    _stage(config, "001-MOVIES", folder.name)
    _removed(media, config, verb, _media_id_of(config, folder))


def _other_reclassified_then_removed(config: Config, media: StagedMedia, folder: Path, verb: str) -> None:
    """Another folder staged at the old name, reclassified elsewhere, removed there.

    Args:
        config: The config.
        media: The verbs.
        folder: The held folder's old place.
        verb: ``delete`` or ``discard``.
    """
    _stage(config, "001-MOVIES", folder.name)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "audio")
    _removed(media, config, verb, moved.media_id)


def _other_removed_where_the_held_one_passed(config: Config, media: StagedMedia, folder: Path, verb: str) -> None:
    """The held folder moved on from ``ebooks``; another put there by hand, removed there.

    Args:
        config: The config.
        media: The verbs.
        folder: The held folder's old place.
        verb: ``delete`` or ``discard``.
    """
    passed = _media_id_of(config, config.paths.staging_dir / "003-EBOOKS" / folder.name)
    media.reclassify(_ADMIN, passed, "audio")
    _stage(config, "003-EBOOKS", folder.name)
    _removed(media, config, verb, passed)


@pytest.mark.parametrize(
    "removal",
    [_other_removed_at_the_old_name, _other_reclassified_then_removed, _other_removed_where_the_held_one_passed],
    ids=["at-the-old-name", "reclassified-then-removed", "where-the-held-one-passed"],
)
@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_removing_another_folder_of_a_held_name_keeps_the_hold(
    store: AppStore, config: Config, verb: str, removal: Callable[[Config, StagedMedia, Path, str], None]
) -> None:
    """The held folder is still staged elsewhere and can be put back: its tunnel holds its name (BK4)."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")

    removal(config, media, folder, verb)
    later = [watch.tick(None, at) for at in (5000, 6000, 7000)]

    held = store.tunnels.get(first)
    assert held is not None
    assert held.folder_left_at is None
    assert later == [(), (), ()]


def test_a_folder_put_where_a_reclassified_medium_only_passed_is_a_person_s(store: AppStore, config: Config) -> None:
    """Moved on from ``autres`` to ``ebooks``: ``autres`` is no longer its place, and another folder there is no medium.

    A person who moves a medium there says it is none; a folder put there by hand is never taken for a release.
    """
    watch = _environment_watch(config, store)
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    media = _staged_media(config, store)
    first_move = media.reclassify(_ADMIN, _media_id_of(config, folder), "autres")
    media.reclassify(_ADMIN, first_move.media_id, "ebooks")
    other = _stage(config, "098-AUTRES", folder.name)

    cards = _staging_cards(config, store, _media_id_of(config, other))
    watch.tick(None, 5000)

    assert reclassified_places(store.tunnels.reclassifications(), PurePosixPath(config.paths.staging_dir)) == {
        staging_media_id(str(config.paths.staging_dir / "003-EBOOKS" / folder.name), config.paths.staging_dir)
    }
    assert cards == []
    assert watch.tick(None, 6000) == ()
    assert other.is_dir()


def test_a_medium_restored_to_where_it_passed_is_reclassified_there_again(store: AppStore, config: Config) -> None:
    """The last move undone, ``autres`` is the medium's place again: no tunnel, and it can be put back further."""
    watch = _environment_watch(config, store)
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    media = _staged_media(config, store)
    first_move = media.reclassify(_ADMIN, _media_id_of(config, folder), "autres")
    second_move = media.reclassify(_ADMIN, first_move.media_id, "ebooks")
    media.restore(_ADMIN, second_move.media_id)

    ticks = [watch.tick(None, at) for at in (5000, 6000, 7000)]
    media.restore(_ADMIN, first_move.media_id)

    assert ticks == [(), (), ()]
    assert folder.is_dir()


def test_a_medium_restored_where_another_folder_has_since_left_has_its_place_there(
    store: AppStore, config: Config
) -> None:
    """B left ``autres`` after the medium passed it: B's move frees nothing of the place the restore puts it back in."""
    watch = _environment_watch(config, store)
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    media = _staged_media(config, store)
    first_move = media.reclassify(_ADMIN, _media_id_of(config, folder), "autres")
    second_move = media.reclassify(_ADMIN, first_move.media_id, "ebooks")
    _stage(config, "098-AUTRES", folder.name)
    media.reclassify(_ADMIN, first_move.media_id, "audio")
    media.restore(_ADMIN, second_move.media_id)

    cards = _staging_cards(config, store, first_move.media_id)
    ticks = [watch.tick(None, at) for at in (5000, 6000, 7000)]

    assert cards == []
    assert ticks == [(), (), ()]


@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_removing_a_folder_that_passed_the_held_one_s_destination_keeps_the_hold(
    store: AppStore, config: Config, verb: str
) -> None:
    """B left ``ebooks`` before A came there: no record of A's is a step of B's way."""
    watch = _environment_watch(config, store)
    media = _staged_media(config, store)
    earlier = _staged_media(config, store, at=1000.0)
    other = _stage(config, "001-MOVIES", "Old Film (2000)")
    other_id = _media_id_of(config, other)
    for destination in ("ebooks", "audio"):
        other_id = earlier.reclassify(_ADMIN, other_id, destination).media_id
    first, folder = _superseded_in_place(store, config, watch)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")

    _removed(media, config, verb, other_id)

    held = store.tunnels.get(first)
    assert held is not None
    assert held.folder_left_at is None
    media.restore(_ADMIN, moved.media_id)
    assert folder.is_dir()
    assert [watch.tick(None, at) for at in (5000, 6000, 7000)] == [(), (), ()]


def _with_library(config: Config, tmp_path: Path) -> Config:
    """The config whose ``app.db`` is migrated: an enqueue files its decision there (k9 P17a).

    Args:
        config: The config.
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(config.app_db_path)
    return config


def _enqueued_back(config: Config, store: AppStore, watch: ArrivalWatch) -> tuple[TunnelId, Path, Path, StagedMedia]:
    """A superseded folder reclassified into ``autres``, then enqueued as a film: back on its path.

    Args:
        config: The config, with a library.
        store: The store.
        watch: The watch.

    Returns:
        The closed tunnel, its folder, the place it passed through in ``autres``, and the verbs.
    """
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "autres")
    media.enqueue(_ADMIN, moved.media_id, media_kind="movie")
    assert folder.is_dir()
    return first, folder, config.paths.staging_dir / "098-AUTRES" / folder.name, media


def test_a_superseded_folder_enqueued_back_is_carded_with_its_closure(
    store: AppStore, config: Config, tmp_path: Path
) -> None:
    """The enqueue moved it back on its name: no record says it is elsewhere."""
    config = _with_library(config, tmp_path)
    first, folder, passed, _ = _enqueued_back(config, store, _environment_watch(config, store))

    cards = _staging_cards(config, store, _media_id_of(config, folder))

    assert [(card.journey_id, card.closure and card.closure.reason) for card in cards] == [
        (first, ClosureReason.SUPERSEDED)
    ]
    assert store.tunnels.reclassification_to(str(passed)) is None


def test_a_folder_removed_from_where_an_enqueue_took_the_held_one_keeps_the_hold(
    store: AppStore, config: Config, tmp_path: Path
) -> None:
    """Another folder of that name put in ``autres`` and deleted: the held one is back on its path, still held."""
    config = _with_library(config, tmp_path)
    watch = _environment_watch(config, store)
    first, folder, passed, media = _enqueued_back(config, store, watch)
    other = _stage(config, "098-AUTRES", passed.name)

    media.delete(_ADMIN, _media_id_of(config, other), _whole(other))

    held = store.tunnels.get(first)
    assert held is not None
    assert held.folder_left_at is None
    assert [watch.tick(None, at) for at in (5000, 6000, 7000)] == [(), (), ()]


def _held_moved_twice(store: AppStore, config: Config, watch: ArrivalWatch) -> tuple[TunnelId, Path, StagedMedia, str]:
    """A superseded folder reclassified into ``autres``, then on into ``ebooks``: ``autres`` is free again.

    Args:
        store: The store.
        config: The config.
        watch: The watch.

    Returns:
        The closed tunnel, the folder's old place, the verbs, and the held medium's id in ``ebooks``.
    """
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    media_id = _media_id_of(config, folder)
    for destination in ("autres", "ebooks"):
        media_id = media.reclassify(_ADMIN, media_id, destination).media_id
    return first, folder, media, media_id


def _assert_held_after_three_ticks(store: AppStore, watch: ArrivalWatch, first: TunnelId) -> None:
    """Three quiet ticks record no departure: the tunnel still holds its folder's name.

    Args:
        store: The store.
        watch: The watch.
        first: The tunnel closed ``superseded``.
    """
    for at in (5000, 6000, 7000):
        watch.tick(None, at)
    held = store.tunnels.get(first)
    assert held is not None
    assert held.folder_left_at is None


@pytest.mark.parametrize("kind", ["tvshow", "movie"], ids=["enqueued-as-show", "enqueued-as-film-then-deleted"])
def test_enqueuing_another_folder_where_the_held_one_passed_keeps_the_hold(
    store: AppStore, config: Config, tmp_path: Path, kind: str
) -> None:
    """The record into ``autres`` is the held medium's step: another folder's enqueue forgets none of it."""
    config = _with_library(config, tmp_path)
    watch = _environment_watch(config, store)
    first, folder, media, _ = _held_moved_twice(store, config, watch)
    other = _stage(config, "098-AUTRES", folder.name)

    media.enqueue(_ADMIN, _media_id_of(config, other), media_kind=kind)
    if kind == "movie":
        # Filed as a film, the other folder lands on the held name: removed there, it is still not the held one.
        media.delete(_ADMIN, _media_id_of(config, folder), _whole(folder))

    _assert_held_after_three_ticks(store, watch, first)


@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_removing_a_folder_put_where_the_held_one_passed_through_keeps_the_hold(
    store: AppStore, config: Config, verb: str
) -> None:
    """Put in ``autres`` by hand after the held medium left it: its removal forgets no move of the held one."""
    watch = _environment_watch(config, store)
    first, folder, media, _ = _held_moved_twice(store, config, watch)
    other = _stage(config, "098-AUTRES", folder.name)

    _removed(media, config, verb, _media_id_of(config, other))

    _assert_held_after_three_ticks(store, watch, first)


def test_reclassifying_another_folder_where_the_held_one_passed_through_keeps_the_hold(
    store: AppStore, config: Config
) -> None:
    """Another folder filed into ``autres`` after the held one left it: its record replaces none."""
    watch = _environment_watch(config, store)
    first, folder, media, _ = _held_moved_twice(store, config, watch)
    other = _stage(config, "097-TEMP", folder.name)

    media.reclassify(_ADMIN, _media_id_of(config, other), "autres")

    _assert_held_after_three_ticks(store, watch, first)


def test_two_media_through_one_place_each_go_back_where_they_came_from(store: AppStore, config: Config) -> None:
    """Another folder reclassified into ``autres`` after the held one left it: neither move replaces the other."""
    watch = _environment_watch(config, store)
    first, folder, media, held_id = _held_moved_twice(store, config, watch)
    other = _stage(config, "097-TEMP", folder.name)
    moved = media.reclassify(_ADMIN, _media_id_of(config, other), "autres")

    media.restore(_ADMIN, moved.media_id)
    assert other.is_dir()
    back = media.restore(_ADMIN, held_id)
    media.restore(_ADMIN, back.media_id)

    assert folder.is_dir()
    _assert_held_after_three_ticks(store, watch, first)


def test_a_folder_put_where_the_held_one_passed_through_was_never_reclassified(store: AppStore, config: Config) -> None:
    """The record into ``autres`` is not this folder's: a restore does not send it to the held name."""
    watch = _environment_watch(config, store)
    first, folder, media, _ = _held_moved_twice(store, config, watch)
    other = _stage(config, "098-AUTRES", folder.name)

    with pytest.raises(NotReclassified):
        media.restore(_ADMIN, _media_id_of(config, other))

    assert other.is_dir() and not folder.exists()
    _assert_held_after_three_ticks(store, watch, first)


def test_a_superseded_folder_moved_twice_then_enqueued_back_is_carded_with_its_closure(
    store: AppStore, config: Config, tmp_path: Path
) -> None:
    """Back on its name for good, none of its moves says it is elsewhere: not only the last one's record goes."""
    config = _with_library(config, tmp_path)
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    media_id = _media_id_of(config, folder)
    for destination in ("ebooks", "autres"):
        media_id = media.reclassify(_ADMIN, media_id, destination).media_id

    media.enqueue(_ADMIN, media_id, media_kind="movie")

    assert folder.is_dir()
    cards = _staging_cards(config, store, _media_id_of(config, folder))
    assert [(card.journey_id, card.closure and card.closure.reason) for card in cards] == [
        (first, ClosureReason.SUPERSEDED)
    ]


@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_a_removed_medium_leaves_no_move_to_undo_where_it_was(store: AppStore, config: Config, verb: str) -> None:
    """Moved twice then removed: another folder put where it was holds no record, and cannot be restored."""
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    media = _staged_media(config, store)
    media_id = _media_id_of(config, folder)
    for destination in ("autres", "ebooks"):
        media_id = media.reclassify(_ADMIN, media_id, destination).media_id

    _removed(media, config, verb, media_id)
    other = _stage(config, "003-EBOOKS", folder.name)

    with pytest.raises(NotReclassified):
        media.restore(_ADMIN, _media_id_of(config, other))
    assert other.is_dir()


def test_a_failed_second_move_keeps_the_first_one_to_undo(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The move into ``ebooks`` refused: the medium is still in ``autres``, and goes back where it came from."""
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "autres")

    def refused(source: object, target: object) -> None:
        raise OSError(errno.EACCES, "Permission denied")

    with monkeypatch.context() as patched:
        patched.setattr(staging_module.os, "rename", refused)
        with pytest.raises(StagingMoveFailed):
            media.reclassify(_ADMIN, moved.media_id, "ebooks")

    media.restore(_ADMIN, moved.media_id)

    assert folder.is_dir()


def test_the_latest_of_two_media_recorded_in_one_place_answers_for_it(store: AppStore, config: Config) -> None:
    """The first removed by hand, a second filed into its place: a restore sends the second back where it came from."""
    media = _staged_media(config, store)
    first = _stage(config, "001-MOVIES", "Old Film (2000)")
    gone = media.reclassify(_ADMIN, _media_id_of(config, first), "ebooks")
    shutil.rmtree(config.paths.staging_dir / "003-EBOOKS" / first.name)
    second = _stage(config, "097-TEMP", first.name)
    assert media.reclassify(_ADMIN, _media_id_of(config, second), "ebooks").media_id == gone.media_id

    media.restore(_ADMIN, gone.media_id)

    assert second.is_dir() and not first.exists()


class _WithoutReclassifiedPlaces:
    """A staging without the places a reader replaying the records, oldest first, puts a medium in.

    A move frees the place it left and takes the one it goes to. A reader skipping those places
    neither tunnels nor cards a folder there, so a removed medium's records must leave none behind.
    """

    def __init__(self, config: Config, app_db: Path) -> None:
        """Bind the stand-in to the staging and the records.

        Args:
            config: The config.
            app_db: The store's file.
        """
        self._tree = StagingTree(config)
        self._root = PurePosixPath(config.paths.staging_dir)
        self._app_db = app_db

    def staged_folders(self) -> Sequence[StagedFolder]:
        """Read the staging's folders, those in a reclassified medium's place left out.

        Returns:
            Them.
        """
        conn = sqlite3.connect(str(self._app_db))
        try:
            moves = conn.execute("SELECT from_path, to_path FROM reclassification ORDER BY at, rowid").fetchall()
        finally:
            conn.close()
        places: set[str] = set()
        for from_path, to_path in moves:
            places.discard(staging_media_id(from_path, self._root))
            places.add(staging_media_id(to_path, self._root))
        return [one for one in self._tree.staged_folders() if staging_media_id(one.path, self._root) not in places]


@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_a_medium_moved_twice_then_removed_leaves_no_place_it_passed_to_another_folder(
    store: AppStore, config: Config, tmp_path: Path, verb: str
) -> None:
    """Removed, the medium is nowhere: a folder put where it passed is its own, and no medium, like any other there."""
    film = _stage(config, "001-MOVIES", "Old Film (2000)")
    media = _staged_media(config, store)
    media_id = _media_id_of(config, film)
    for destination in ("autres", "ebooks"):
        media_id = media.reclassify(_ADMIN, media_id, destination).media_id

    _removed(media, config, verb, media_id)
    other = _stage(config, "098-AUTRES", film.name)

    staging = _WithoutReclassifiedPlaces(config, tmp_path / "app.db")
    assert [one.path for one in staging.staged_folders()] == [str(other)]
    watch = ArrivalWatch(
        tunnels=store.tunnels,
        service=TunnelService(store=store, event_bus=EventBus()),
        actor=lambda: _ADMIN,
        folders=staging,
        ingested=_Ingested,
        grabs=_NoGrabs(),
        scope=None,
        settle_s=_SETTLE_S,
        staging_root=PurePosixPath(config.paths.staging_dir),
        quiet=lambda: True,
    )
    watch.tick(None, 5000)
    assert watch.tick(None, 6000) == ()
    with pytest.raises(NotReclassified):
        media.restore(_ADMIN, _media_id_of(config, other))


#: When the engine grabbed the release the next tests move by hand.
_GRABBED_AT = 1234


def _grabbed_in(config: Config, folder: Path) -> None:
    """Record in ``acquire.db`` the engine's grab of the release now in a folder.

    Args:
        config: The config.
        folder: The folder the ingest put the release in.
    """
    with closing(build_acquire_store(config.acquire)) as acquire:
        acquire.provenance.upsert_grab(
            "a" * 40, followed_id=None, media_ref=MediaRef(tmdb_id=438631), kind="movie", grabbed_at=_GRABBED_AT
        )
        acquire.provenance.set_ingest("a" * 40, ingest_path=str(folder), ingested_at=_GRABBED_AT + 1)


def _grab_path(config: Config) -> str | None:
    """Where the grab record says its release is.

    Args:
        config: The config.

    Returns:
        Its ``current_path``.
    """
    with closing(build_acquire_store(config.acquire)) as acquire:
        row = acquire.provenance.by_hash("a" * 40)
    assert row is not None
    return row.current_path


def test_a_folder_enqueued_under_another_name_keeps_its_grab_date(
    store: AppStore, config: Config, tmp_path: Path
) -> None:
    """From ``autres`` to the films under its cleaned name: the tunnel opened on it is dated by its grab (§ 2.8)."""
    config = _with_library(config, tmp_path)
    folder = _stage(config, "098-AUTRES", "Dune.2021.1080p.WEB.x264-GRP")
    _grabbed_in(config, folder)

    _staged_media(config, store).enqueue(_ADMIN, _media_id_of(config, folder), media_kind="movie")
    (filed,) = (config.paths.staging_dir / "001-MOVIES").iterdir()
    watch = _environment_watch(config, store)
    watch.tick(None, 5000)
    (opened,) = watch.tick(None, 6000)

    assert filed.name != folder.name
    assert _grab_path(config) == str(filed)
    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert (tunnel.staging_path, tunnel.chosen_at) == (str(filed), _GRABBED_AT)


def test_reclassify_and_restore_repoint_the_grab_records(store: AppStore, config: Config) -> None:
    """The record goes where the folder goes, and comes back with it."""
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    _grabbed_in(config, folder)
    media = _staged_media(config, store)

    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")
    away = _grab_path(config)
    media.restore(_ADMIN, moved.media_id)

    assert away == str(config.paths.staging_dir / "003-EBOOKS" / folder.name)
    assert _grab_path(config) == str(folder)


def test_a_reclassified_item_moved_back_takes_its_grab_records_back_alone(
    store: AppStore, config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The decision refused: only the moved folder's record returns, not the show's other release's."""
    config = _with_library(config, tmp_path)
    folder = _stage(config, "098-AUTRES", "Silo.S01E02.1080p.WEB.x264-GRP")
    _grabbed_in(config, folder)
    other = _stage(config, "002-TVSHOWS", "Silo") / "Silo.S01E01.mkv"
    with closing(build_acquire_store(config.acquire)) as acquire:
        acquire.provenance.upsert_grab(
            "b" * 40, followed_id=None, media_ref=MediaRef(tvdb_id=403245), kind="episode", grabbed_at=900
        )
        acquire.provenance.set_ingest("b" * 40, ingest_path=str(other), ingested_at=901)
    monkeypatch.setattr(DecisionWriter, "upsert", lambda self, **kwargs: None)

    with pytest.raises(LibraryUnavailable):
        _staged_media(config, store).enqueue(_ADMIN, _media_id_of(config, folder), media_kind="tvshow")

    assert folder.is_dir()
    assert _grab_path(config) == str(folder)
    with closing(build_acquire_store(config.acquire)) as acquire:
        untouched = acquire.provenance.by_hash("b" * 40)
    assert untouched is not None
    assert untouched.current_path == str(other)


@pytest.mark.parametrize("refusal", ["rename-refused", "source-kept"])
def test_the_grab_records_follow_a_failed_reclassify_only_to_a_whole_copy(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    """Nothing moved, the record stays; the whole copy at the target, the source not removed, it follows."""
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    _grabbed_in(config, folder)
    target = config.paths.staging_dir / "003-EBOOKS" / folder.name

    real_rename = os.rename

    def refused(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EACCES if refusal == "rename-refused" else errno.EXDEV, "refused")

    def rename(source: object, target: object) -> None:
        # The verified copy's own rename, from its temporary sibling onto the target, stays on one filesystem.
        if Path(str(source)).name.startswith(STAGING_TMP_PREFIX):
            real_rename(source, target)  # type: ignore[arg-type]
            return
        refused()

    monkeypatch.setattr(staging_module.os, "rename", rename)
    if refusal == "source-kept":
        monkeypatch.setattr(staging_module.shutil, "rmtree", refused)

    with pytest.raises(StagingMoveFailed):
        _staged_media(config, store).reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")

    assert _grab_path(config) == str(folder if refusal == "rename-refused" else target)


def test_a_restore_the_store_cannot_record_still_takes_the_grab_records_back(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder is back, the write refused: the grab record comes back with it, so it stays dated."""
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    _grabbed_in(config, folder)
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")

    def locked(*args: object, **kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.tunnels, "undo_reclassification", locked)
    with pytest.raises(sqlite3.OperationalError):
        media.restore(_ADMIN, moved.media_id)

    assert folder.is_dir()
    assert _grab_path(config) == str(folder)


def test_a_refused_restore_leaves_the_grab_records_where_the_folder_is(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing moved: the grab record stays on the folder, still where it was reclassified to."""
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    _grabbed_in(config, folder)
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")

    def refused(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EACCES, "refused")

    monkeypatch.setattr(staging_module.os, "rename", refused)
    with pytest.raises(StagingMoveFailed):
        media.restore(_ADMIN, moved.media_id)

    assert _grab_path(config) == str(config.paths.staging_dir / "003-EBOOKS" / folder.name)


@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_removing_a_second_folder_of_a_held_name_after_the_held_one_is_restored_keeps_the_hold(
    store: AppStore, config: Config, verb: str
) -> None:
    """A away, B put at its name and filed elsewhere, A restored, B removed: A is still held (BK4)."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")
    _stage(config, "001-MOVIES", folder.name)
    other = media.reclassify(_ADMIN, _media_id_of(config, folder), "audio")
    media.restore(_ADMIN, moved.media_id)

    _removed(media, config, verb, other.media_id)
    later = [watch.tick(None, at) for at in (5000, 6000, 7000)]

    held = store.tunnels.get(first)
    assert held is not None
    assert held.folder_left_at is None
    assert later == [(), (), ()]
    assert [tunnel.id for tunnel in store.tunnels.listed()] == [first]


@pytest.mark.parametrize("act", ["restore", "delete"])
@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_the_held_folder_still_releases_its_name_after_a_second_one_is_restored_or_removed(
    store: AppStore, config: Config, verb: str, act: str
) -> None:
    """A away, B put at its name and filed elsewhere, then restored or removed: A still releases the name."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")
    _stage(config, "001-MOVIES", folder.name)
    other = media.reclassify(_ADMIN, _media_id_of(config, folder), "audio")
    if act == "restore":
        media.restore(_ADMIN, other.media_id)
    else:
        _removed(media, config, act, other.media_id)

    _removed(media, config, verb, moved.media_id)

    held = store.tunnels.get(first)
    assert held is not None
    assert held.folder_left_at == 4500


def _restored_then_away_again(media: StagedMedia, media_id: str) -> str:
    """The held folder reclassified, restored, then filed elsewhere.

    Args:
        media: The verbs.
        media_id: The held folder, at its name.

    Returns:
        Its id where it is now.
    """
    media.restore(_ADMIN, media.reclassify(_ADMIN, media_id, "ebooks").media_id)
    return media.reclassify(_ADMIN, media_id, "audio").media_id


def _enqueued_back_then_away_again(media: StagedMedia, media_id: str) -> str:
    """The held folder reclassified into ``autres``, enqueued back on its name, then filed elsewhere.

    Args:
        media: The verbs.
        media_id: The held folder, at its name.

    Returns:
        Its id where it is now.
    """
    media.enqueue(_ADMIN, media.reclassify(_ADMIN, media_id, "autres").media_id, media_kind="movie")
    return media.reclassify(_ADMIN, media_id, "audio").media_id


def _restored_one_step_of_two(media: StagedMedia, media_id: str) -> str:
    """The held folder moved twice and restored one step: still away from its name.

    Args:
        media: The verbs.
        media_id: The held folder, at its name.

    Returns:
        Its id where it is now.
    """
    passed = media.reclassify(_ADMIN, media_id, "autres").media_id
    media.restore(_ADMIN, media.reclassify(_ADMIN, passed, "ebooks").media_id)
    return passed


def _away_after_a_refused_move(media: StagedMedia, media_id: str) -> str:
    """A first reclassify the disk refused, then one that moves the held folder.

    Args:
        media: The verbs.
        media_id: The held folder, at its name.

    Returns:
        Its id where it is now.
    """

    def refused(source: object, target: object) -> None:
        raise OSError(errno.EACCES, "Permission denied")

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(staging_module.os, "rename", refused)
        with pytest.raises(StagingMoveFailed):
            media.reclassify(_ADMIN, media_id, "ebooks")
    return media.reclassify(_ADMIN, media_id, "ebooks").media_id


@pytest.mark.parametrize(
    "journey",
    [_restored_then_away_again, _enqueued_back_then_away_again, _restored_one_step_of_two, _away_after_a_refused_move],
    ids=["restored-then-away", "enqueued-back-then-away", "restored-one-step", "refused-then-away"],
)
@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_the_held_folder_removed_where_it_is_now_releases_its_name(
    store: AppStore, config: Config, tmp_path: Path, verb: str, journey: Callable[[StagedMedia, str], str]
) -> None:
    """Whatever way it went there, the medium removed is the one that took the held folder away."""
    config = _with_library(config, tmp_path)
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)

    _removed(media, config, verb, journey(media, _media_id_of(config, folder)))

    held = store.tunnels.get(first)
    assert held is not None
    assert held.folder_left_at == 4500


# ---------------------------------------------------------------------------
# the held folder back on its name is the held one, whatever other records name it
# ---------------------------------------------------------------------------


def _restored_over_a_second_one_s_move(
    store: AppStore, config: Config, watch: ArrivalWatch
) -> tuple[TunnelId, Path, StagedMedia]:
    """A held folder away, another put at its name and filed elsewhere, then the held one restored.

    The other one's record still names the held folder's place as one a medium was moved from.

    Args:
        store: The store.
        config: The config.
        watch: The watch.

    Returns:
        The closed tunnel, its folder back on its name, and the verbs.
    """
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    moved = media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")
    _stage(config, "001-MOVIES", folder.name)
    media.reclassify(_ADMIN, _media_id_of(config, folder), "audio")
    media.restore(_ADMIN, moved.media_id)
    assert str(folder) in [record.from_path for record in store.tunnels.reclassifications()]
    return first, folder, media


@pytest.mark.parametrize("removal", ["delete", "discard", "by-hand"])
def test_the_held_folder_removed_after_a_second_one_s_move_releases_its_name(
    store: AppStore, config: Config, removal: str
) -> None:
    """The held one removed at its name, by the app or by hand: a new folder of that name gets its tunnel."""
    watch = _environment_watch(config, store)
    first, folder, media = _restored_over_a_second_one_s_move(store, config, watch)

    if removal == "by-hand":
        shutil.rmtree(folder)
    else:
        _removed(media, config, removal, _media_id_of(config, folder))
    watch.tick(None, 5000)
    held = store.tunnels.get(first)
    _stage(config, "001-MOVIES", folder.name)
    later = [watch.tick(None, at) for at in (6000, 7000, 8000)]

    assert held is not None
    assert held.folder_left_at == (5000 if removal == "by-hand" else 4500)
    assert [len(opened) for opened in later] == [0, 1, 0]


def test_the_held_folder_restored_after_a_second_one_s_move_is_carded_with_its_closure(
    store: AppStore, config: Config
) -> None:
    """Back on its name, the folder there is the held one: the staging read shows its closure."""
    first, folder, _ = _restored_over_a_second_one_s_move(store, config, _environment_watch(config, store))

    cards = _staging_cards(config, store, _media_id_of(config, folder))

    assert [(card.journey_id, card.closure and card.closure.reason) for card in cards] == [
        (first, ClosureReason.SUPERSEDED)
    ]


def test_the_held_folder_restored_after_a_second_one_s_move_is_spoken_for_by_its_tunnel(
    store: AppStore, config: Config
) -> None:
    """Dropped by hand and held: its tunnel says it is the only copy."""
    _, folder, media = _restored_over_a_second_one_s_move(store, config, _environment_watch(config, store))

    assert media.contents(_ADMIN, _media_id_of(config, folder)).copies is Copies.ONLY_COPY


def test_another_folder_at_the_name_of_a_held_one_taken_away_is_not_spoken_for_by_its_tunnel(
    store: AppStore, config: Config
) -> None:
    """The held folder is in ``ebooks``: its tunnel says nothing of the one staged at its old name."""
    watch = _environment_watch(config, store)
    _, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")
    _stage(config, "001-MOVIES", folder.name)

    assert media.contents(_ADMIN, _media_id_of(config, folder)).copies is Copies.UNKNOWN


def test_a_reclassify_landing_after_a_tick_read_the_tunnels_releases_nothing(
    store: AppStore, config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder comes back and is reclassified once the tick has read its tunnel: it is not gone, still held."""
    watch = _environment_watch(config, store)
    first, folder = _superseded_in_place(store, config, watch)
    media = _staged_media(config, store)
    away = tmp_path / "away"
    folder.rename(away)
    listed = store.tunnels.listed

    def reclassified_after_the_read() -> list[Tunnel]:
        """Let the folder come back and be reclassified right after the tunnels are read.

        Returns:
            The tunnels as read before.
        """
        before = listed()
        monkeypatch.setattr(store.tunnels, "listed", listed)
        away.rename(folder)
        media.reclassify(_ADMIN, _media_id_of(config, folder), "ebooks")
        return before

    monkeypatch.setattr(store.tunnels, "listed", reclassified_after_the_read)

    watch.tick(None, 5000)
    held = store.tunnels.get(first)

    assert not folder.exists()
    assert held is not None
    assert held.folder_left_at is None
    assert held.folder_taken_by is not None


# ---------------------------------------------------------------------------
# a removed folder's grab records leave with it (DESIGN § 2.8)
# ---------------------------------------------------------------------------


def _grab_row(config: Config) -> ProvenanceRow:
    """The grab record of the release :func:`_grabbed_in` records.

    Args:
        config: The config.

    Returns:
        It.
    """
    with closing(build_acquire_store(config.acquire)) as acquire:
        row = acquire.provenance.by_hash("a" * 40)
    assert row is not None
    return row


@pytest.mark.parametrize("verb", ["delete", "discard"])
def test_a_folder_put_by_hand_where_a_grabbed_one_was_removed_takes_no_grab_date(
    store: AppStore, config: Config, verb: str
) -> None:
    """The removed release's record is in no folder any more, and still says when its torrent was grabbed."""
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    _grabbed_in(config, folder)

    _removed(_staged_media(config, store), config, verb, _media_id_of(config, folder))
    _stage(config, "001-MOVIES", folder.name)
    watch = _environment_watch(config, store)
    watch.tick(None, 5000)
    (opened,) = watch.tick(None, 6000)

    tunnel = store.tunnels.get(opened)
    assert tunnel is not None
    assert (tunnel.staging_path, tunnel.chosen_at) == (str(folder), None)
    assert (_grab_row(config).current_path, _grab_row(config).grabbed_at) == (None, _GRABBED_AT)


@pytest.mark.parametrize("refusal", ["rename-refused", "source-kept"])
def test_the_grab_records_close_on_a_failed_discard_only_with_a_whole_copy(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    """Nothing moved, the record stays; the whole copy in the quarantine, the source not removed, it closes."""
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    _grabbed_in(config, folder)

    real_rename = os.rename

    def refused(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EACCES if refusal == "rename-refused" else errno.EXDEV, "refused")

    def rename(source: object, target: object) -> None:
        # The verified copy's own rename, from its temporary sibling onto the target, stays on one filesystem.
        if Path(str(source)).name.startswith(STAGING_TMP_PREFIX):
            real_rename(source, target)  # type: ignore[arg-type]
            return
        refused()

    monkeypatch.setattr(staging_module.os, "rename", rename)
    if refusal == "source-kept":
        monkeypatch.setattr(staging_module.shutil, "rmtree", refused)

    with pytest.raises(StagingMoveFailed):
        _staged_media(config, store).discard(_ADMIN, _media_id_of(config, folder), _whole(folder))

    assert _grab_row(config).current_path == (str(folder) if refusal == "rename-refused" else None)


def test_a_delete_that_fails_keeps_the_grab_records_on_the_folder(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder still there, wholly or in part: it stays dated."""
    folder = _stage(config, "001-MOVIES", "Old Film (2000)")
    _grabbed_in(config, folder)

    def refused(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EACCES, "refused")

    monkeypatch.setattr(staging_module.shutil, "rmtree", refused)

    with pytest.raises(StagingMoveFailed):
        _staged_media(config, store).delete(_ADMIN, _media_id_of(config, folder), _whole(folder))

    assert _grab_row(config).current_path == str(folder)


# ---------------------------------------------------------------------------
# a film the sorter parked and that is still beside its place (row 694)
# ---------------------------------------------------------------------------


def test_the_staging_tree_names_a_film_the_sorter_parked_beside_a_taken_place(config: Config) -> None:
    """The hidden folder no staging reader lists is read, under both of the sorter's names, with the film's own."""
    _stage(config, "001-MOVIES", "Dune (2021)")
    parked = _stage(config, "001-MOVIES", ".tmp_sort_old_Dune (2021)")
    _stage(config, "001-MOVIES", "Heat (1995)")
    legacy = _stage(config, "001-MOVIES", "Heat (1995).old.tmp")
    tree = StagingTree(config)

    read = [(one.path, one.name) for one in tree.parked_folders(now=time.time() + 3600)]

    assert read == [(str(parked), "Dune (2021)"), (str(legacy), "Heat (1995)")]
    # The hidden one is still no medium on its way; the legacy name was listed as one and stays so.
    assert str(parked) not in {folder.path for folder in tree.staged_folders()}


def test_a_parked_film_whose_place_is_free_is_not_said(config: Config) -> None:
    """The crash-recovery sweep puts it back by itself: nothing is asked of a hand."""
    _stage(config, "001-MOVIES", ".tmp_sort_old_Dune (2021)")

    assert StagingTree(config).parked_folders(now=time.time() + 3600) == []


def test_a_film_parked_a_moment_ago_is_not_said_yet(config: Config) -> None:
    """A replacement at work parks the old film for the time of its move."""
    _stage(config, "001-MOVIES", "Dune (2021)")
    _stage(config, "001-MOVIES", ".tmp_sort_old_Dune (2021)")

    assert StagingTree(config).parked_folders() == []


def test_a_hidden_folder_of_another_name_or_of_a_show_is_not_a_parked_film(config: Config) -> None:
    """Only the sorter's two names, in a film directory."""
    _stage(config, "001-MOVIES", "Dune (2021)")
    _stage(config, "001-MOVIES", ".Dune (2021)")
    _stage(config, "002-TVSHOWS", "Silo")
    _stage(config, "002-TVSHOWS", ".tmp_sort_old_Silo")

    assert StagingTree(config).parked_folders(now=time.time() + 3600) == []


def test_a_removal_the_sorter_could_not_finish_is_what_the_staging_tree_names(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end: the sorter replaces a staged film, the removal of the old one fails, the tree names it."""
    from personalscraper.sorter.sorter import Sorter  # noqa: PLC0415

    place = _stage(config, "001-MOVIES", "Dune (2021)")
    incoming = _stage(config, "097-TEMP", "Dune (2021)")
    parked = place.parent / ".tmp_sort_old_Dune (2021)"
    real_rmtree = shutil.rmtree

    def rmtree(path: object, *args: object, **kwargs: object) -> None:
        if Path(str(path)) == parked:
            raise OSError(errno.EACCES, "denied")
        real_rmtree(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    Sorter(config)._replace(incoming, place)

    assert [(one.path, one.name) for one in StagingTree(config).parked_folders(now=time.time() + 3600)] == [
        (str(parked), "Dune (2021)")
    ]
