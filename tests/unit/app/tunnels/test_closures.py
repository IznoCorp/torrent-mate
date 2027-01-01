"""Unit tests for a vanished medium's closure (K4b P10, DESIGN § 2.6, BK3, BK5, ruling O-5 A).

A tunnel whose release vanished before its ingest closes: ``torrent_removed`` when its torrent left
the client, ``files_absent`` when its files left a volume still mounted; the volume absent is the
``content_missing`` block. The ingest kernel tells them apart and the rung runner closes the tunnel.
The acquisition's sweep, handed the tunnels (``pipeline.tunnels.enabled``), closes the tunnel first,
then remembers the removed hash as tried and requeues the wanted row; a medium the library owns by
provider id ends its tunnel ``done``, with no closure. A closure is seen per account. Over a
``tmp_path`` ``app.db`` and acquire store, a fake torrent client and the engine's step faked at its
module, as in ``test_blocks.py``.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.obligations import DEFAULT_CONFIRM_ABSENT_AFTER_S
from personalscraper.acquire.reconcile import reconcile_wanted
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent import TorrentUnreachableError
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account
from personalscraper.app.composition import build_ownership_checker
from personalscraper.app.errors import AppForbidden, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger
from personalscraper.app.tunnels.blocks import RungBlocked, RungRefused, RungVanished
from personalscraper.app.tunnels.closures import VanishedTunnels, library_owns
from personalscraper.app.tunnels.events import TunnelClosed, TunnelClosureSeen, TunnelDone
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    IllegalMove,
    Resumes,
    Rung,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.repository import ClosureSight
from personalscraper.app.tunnels.service import TunnelNotFound, TunnelService
from personalscraper.app.tunnels.steps import (
    TunnelRunContext,
    TunnelRunOutcome,
    run_tunnel,
    tunnel_lock_key,
)
from personalscraper.commands.acquisition_surroundings import reconcile_before_run
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.ingest.outcome import DeferralReason, IngestOutcome, OutcomeKind
from personalscraper.lock import acquire_tunnel_lock, any_tunnel_active, release_tunnel_lock, tunnel_locks_dir_for
from tests._follows import follow_of
from tests.fixtures.config import CANONICAL_STAGING_DIRS

#: The tunnel's own torrent.
_HASH = "a" * 40

#: The tunnel's id.
_TUNNEL = TunnelId("tunnel-1")


class _Ownership:
    """The library's ownership port, owning everything or nothing."""

    def __init__(self, *, owns: bool) -> None:
        """Hold the answer.

        Args:
            owns: What every lookup answers.
        """
        self._owns = owns

    def owns(self, media_ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Answer the lookup.

        Args:
            media_ref: The work.
            kind: Its kind.
            season: Its season.
            episode: Its episode.

        Returns:
            The answer held.
        """
        return self._owns


class _Seen:
    """Every tunnel event the bus carries, with the tunnel's state read back from the store as it fired."""

    def __init__(self, bus: EventBus, store: AppStore) -> None:
        """Listen for the closures and the ends.

        Args:
            bus: The bus.
            store: The store read back.
        """
        self.events: list[Event] = []
        self.states: list[TunnelState | None] = []
        self._store = store
        bus.subscribe(TunnelClosed, self._record)
        bus.subscribe(TunnelDone, self._record)

    def _record(self, event: Event) -> None:
        """Keep the event and the tunnel's stored state.

        Args:
            event: A tunnel event.
        """
        self.events.append(event)
        stored = self._store.tunnels.get(_TUNNEL)
        self.states.append(None if stored is None else stored.state)


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose staging and data directory are under ``tmp_path``, the tunnels on.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config, its data directory created.
    """
    cfg = Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
            "pipeline": {"tunnels": {"enabled": True}},
        }
    )
    cfg.paths.data_dir.mkdir(parents=True)
    return cfg


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def acquire(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A fresh acquire store on ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The store.
    """
    acquire_store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield acquire_store
    finally:
        acquire_store.close()


@pytest.fixture
def bus() -> EventBus:
    """The bus the tunnels' moves go to.

    Returns:
        A fresh bus.
    """
    return EventBus()


def _tunnel(*, wanted_id: int | None = None) -> Tunnel:
    """A tunnel on its own torrent, queued, as an arrival opens it.

    Args:
        wanted_id: Its acquisition's wanted row.

    Returns:
        The tunnel.
    """
    return Tunnel(id=_TUNNEL, created_at=900, updated_at=900, info_hash=_HASH, wanted_id=wanted_id)


def _grabbed(acquire: ConcreteAcquireStore) -> int:
    """Store a film grabbed under the tunnel's torrent.

    Args:
        acquire: The acquire store.

    Returns:
        Its wanted row.
    """
    wanted_id = acquire.wanted.add(
        WantedItem(
            media_ref=MediaRef(tmdb_id=27205),
            kind="movie",
            status="pending",
            enqueued_at=1_750_000_000,
            followed_id=follow_of(acquire, MediaRef(tmdb_id=27205), "movie"),
        )
    )
    acquire.wanted.mark_grabbed(wanted_id, _HASH)
    return wanted_id


def _vanished(store: AppStore, config: Config, bus: EventBus) -> VanishedTunnels:
    """The tunnels the acquisition's sweep closes.

    Args:
        store: The store.
        config: The config (its data directory holds the tunnel locks).
        bus: The bus.

    Returns:
        The port.
    """
    return VanishedTunnels(
        tunnels=store.tunnels,
        data_dir=config.paths.data_dir,
        event_bus=bus,
        clock=lambda: 5000.0,
        writer_running=lambda: False,
    )


def _absent_long_ago(acquire: ConcreteAcquireStore) -> None:
    """Record that an earlier sweep, past the confirmation delay, read every hash in flight absent (row 705).

    One reading lacking a torrent is no removal: these tests are about a torrent CONFIRMED gone.

    Args:
        acquire: The acquire store.
    """
    long_ago = time.time() - DEFAULT_CONFIRM_ABSENT_AFTER_S - 60
    acquire.watch.set_marks("absent_since:", dict.fromkeys(acquire.wanted.hashes_in_flight(), long_ago))


def _sweep(acquire: ConcreteAcquireStore, vanished: VanishedTunnels | None, *, owns: bool = False) -> Any:
    """Run the acquisition's sweep with the client holding nothing: every grabbed torrent left it.

    Args:
        acquire: The acquire store.
        vanished: The tunnels, ``None`` with the tunnels off.
        owns: Whether the library owns every work.

    Returns:
        The sweep's summary.
    """
    no_torrent: dict[str, TorrentItem] = {}
    _absent_long_ago(acquire)
    return reconcile_wanted(acquire, _Ownership(owns=owns), no_torrent, event_bus=EventBus(), vanished=vanished)


def _kernels(config: Config, client: object, *, mounted: bool = True, acquire: object = None) -> EngineKernels:
    """The engine's kernels over *config*, a mock registry and a fake mount probe.

    Args:
        config: The config.
        client: The torrent client.
        mounted: What the mount probe answers for every volume.
        acquire: The acquire lobe (its store and ownership port); ``None`` without one.

    Returns:
        The kernels.
    """
    return EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=client,  # type: ignore[arg-type]  # a fake client
        acquire=acquire,  # type: ignore[arg-type]  # the store and the ownership port only
        mounted=lambda volume: mounted,
    )


def _lobe(acquire: ConcreteAcquireStore, *, owns: bool) -> SimpleNamespace:
    """The acquire lobe the ingest kernel reads ownership through.

    Args:
        acquire: The acquire store.
        owns: Whether the library owns every work.

    Returns:
        The lobe.
    """
    return SimpleNamespace(store=acquire, ownership=_Ownership(owns=owns))


def _client(*, completed: bool, present: bool) -> MagicMock:
    """A torrent client holding the tunnel's torrent, or not.

    Args:
        completed: Whether the torrent is among the completed ones.
        present: Whether the client holds it at all.

    Returns:
        The client.
    """
    torrent = SimpleNamespace(hash=_HASH, name="release-aaaa", category=None, tags=[], ratio=2.0)
    client = MagicMock()
    client.get_completed.return_value = [torrent] if completed else []
    client.get_by_hashes.side_effect = lambda hashes: [torrent] if present and _HASH in hashes else []
    return client


def _content_missing(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    """Make the ingest defer on content missing at *path*.

    Args:
        monkeypatch: The test's monkeypatch.
        path: Where the torrent's files were.
    """
    outcome = IngestOutcome(OutcomeKind.DEFERRED, reason=DeferralReason.CONTENT_MISSING, details={"path": path})
    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", lambda torrent, ctx: outcome)


def _run_ingest(store: AppStore, config: Config, bus: EventBus, kernels: EngineKernels) -> TunnelRunOutcome:
    """Run the stored tunnel's ingest alone through the rung runner.

    Args:
        store: The store.
        config: The config.
        bus: The bus.
        kernels: The engine's kernels.

    Returns:
        How the execution ended.
    """
    ctx = TunnelRunContext(
        tunnels=store.tunnels,
        kernels={Rung.INGEST: kernels.ingest},
        data_dir=config.paths.data_dir,
        event_bus=bus,
        clock=lambda: 1000.0,
        writer_running=lambda: False,
    )
    return run_tunnel(_TUNNEL, ctx)


def _stored(store: AppStore) -> Tunnel:
    """Read the test's tunnel back.

    Args:
        store: The store.

    Returns:
        The tunnel.
    """
    tunnel = store.tunnels.get(_TUNNEL)
    assert tunnel is not None
    return tunnel


# ---------------------------------------------------------------------------
# the torrent removed
# ---------------------------------------------------------------------------


def test_a_torrent_gone_from_the_client_closes_its_tunnel_and_its_wanted_seeks_another(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """Hash gone: the tunnel closed ``torrent_removed``, announced once saved; the wanted pending, the hash tried."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    seen = _Seen(bus, store)

    summary = _sweep(acquire, _vanished(store, config, bus))

    tunnel = _stored(store)
    assert (tunnel.state, tunnel.closure_reason, tunnel.closed_at) == (
        TunnelState.CLOSED,
        ClosureReason.TORRENT_REMOVED,
        5000,
    )
    assert [type(event) for event in seen.events] == [TunnelClosed]
    assert isinstance(seen.events[0], TunnelClosed) and seen.events[0].reason is ClosureReason.TORRENT_REMOVED
    assert seen.states == [TunnelState.CLOSED]
    row = acquire.wanted.get(wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("pending", None)
    assert acquire.wanted.list_tried_hashes(wanted_id) == (_HASH,)
    assert summary.requeued_missing == 1


def test_a_torrent_gone_with_no_tunnel_yet_is_tried_and_requeued(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """Removed while it downloaded, before any tunnel: the release is tried all the same, another sought."""
    wanted_id = _grabbed(acquire)

    _sweep(acquire, _vanished(store, config, bus))

    row = acquire.wanted.get(wanted_id)
    assert row is not None and row.status == "pending"
    assert acquire.wanted.list_tried_hashes(wanted_id) == (_HASH,)
    assert store.tunnels.listed() == []


def test_an_intent_whose_add_may_never_have_landed_is_requeued_untried(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """A 'searching' row's hash is the add→confirm crash window: requeued, the release not excluded."""
    wanted_id = _grabbed(acquire)
    acquire.wanted.set_status(wanted_id, "searching")

    _sweep(acquire, _vanished(store, config, bus))

    row = acquire.wanted.get(wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("pending", None)
    assert acquire.wanted.list_tried_hashes(wanted_id) == ()


def test_with_the_tunnels_off_the_sweep_requeues_as_today(acquire: ConcreteAcquireStore) -> None:
    """No tunnels handed: the row requeued, its hash not remembered — today's path."""
    wanted_id = _grabbed(acquire)

    summary = _sweep(acquire, None)

    row = acquire.wanted.get(wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("pending", None)
    assert acquire.wanted.list_tried_hashes(wanted_id) == ()
    assert summary.requeued_missing == 1


def test_a_tunnel_past_its_ingest_carries_its_medium_and_its_wanted_is_left_alone(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """Its medium in the staging, the torrent leaving the client closes nothing: the tunnel will file it."""
    wanted_id = _grabbed(acquire)
    tunnel = _tunnel(wanted_id=wanted_id)
    tunnel.advance(Rung.INGEST, 950)
    tunnel.staging_path = str(config.paths.staging_dir / "097-TEMP" / "release-aaaa")
    tunnel.pass_rung(960)
    store.tunnels.save(tunnel)
    seen = _Seen(bus, store)

    summary = _sweep(acquire, _vanished(store, config, bus))

    assert _stored(store).state is TunnelState.RUNNING
    assert seen.events == []
    row = acquire.wanted.get(wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("grabbed", _HASH)
    assert acquire.wanted.list_tried_hashes(wanted_id) == ()
    assert (summary.requeued_missing, summary.still_in_flight) == (0, 1)


def test_a_tunnel_whose_execution_runs_is_not_closed_under_it(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """Its lock held by its execution: nothing closed nor requeued this pass; the next pass closes it."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    data_dir = config.paths.data_dir
    lock = acquire_tunnel_lock(tunnel_lock_key(_TUNNEL), lambda: False, tunnel_locks_dir_for(data_dir))
    assert lock is not None
    try:
        _sweep(acquire, _vanished(store, config, bus))
    finally:
        release_tunnel_lock(lock)

    assert _stored(store).state is TunnelState.QUEUED
    row = acquire.wanted.get(wanted_id)
    assert row is not None and row.status == "grabbed"

    _sweep(acquire, _vanished(store, config, bus))

    assert _stored(store).closure_reason is ClosureReason.TORRENT_REMOVED


def test_a_tunnel_that_cannot_be_closed_leaves_its_wanted_row_alone(
    acquire: ConcreteAcquireStore,
) -> None:
    """The tunnels failing to answer: the row is not requeued on a blind spot."""
    wanted_id = _grabbed(acquire)
    broken = MagicMock()
    broken.torrent_removed.side_effect = OSError("app.db is locked")
    _absent_long_ago(acquire)

    summary = reconcile_wanted(acquire, _Ownership(owns=False), {}, event_bus=EventBus(), vanished=broken)

    row = acquire.wanted.get(wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("grabbed", _HASH)
    assert summary.requeued_missing == 0


def test_the_ingest_closes_a_tunnel_whose_torrent_left_the_client(
    store: AppStore, config: Config, bus: EventBus
) -> None:
    """The kernel finds no torrent of that hash in the client: the tunnel closes ``torrent_removed``."""
    store.tunnels.save(_tunnel())
    seen = _Seen(bus, store)

    outcome = _run_ingest(store, config, bus, _kernels(config, _client(completed=False, present=False)))

    assert outcome is TunnelRunOutcome.CLOSED
    tunnel = _stored(store)
    assert (tunnel.state, tunnel.closure_reason, tunnel.rung) == (
        TunnelState.CLOSED,
        ClosureReason.TORRENT_REMOVED,
        Rung.INGEST,
    )
    assert seen.states == [TunnelState.CLOSED]


def test_the_sweep_after_the_ingest_closed_the_tunnel_tries_the_hash_and_announces_nothing(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """O-5's main path: the ingest closes first; the next sweep requeues the row, its hash tried, silently."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    assert _run_ingest(store, config, bus, _kernels(config, _client(completed=False, present=False))) is (
        TunnelRunOutcome.CLOSED
    )
    seen = _Seen(bus, store)

    summary = _sweep(acquire, _vanished(store, config, bus))

    assert seen.events == []
    tunnel = _stored(store)
    assert (tunnel.state, tunnel.closure_reason, tunnel.closed_at) == (
        TunnelState.CLOSED,
        ClosureReason.TORRENT_REMOVED,
        1000,
    )
    row = acquire.wanted.get(wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("pending", None)
    assert acquire.wanted.list_tried_hashes(wanted_id) == (_HASH,)
    assert (summary.requeued_missing, summary.still_in_flight) == (1, 0)


def test_the_client_lost_while_the_ingest_asks_after_a_missing_torrent_blocks_client_unreachable(
    store: AppStore, config: Config, bus: EventBus
) -> None:
    """Gone from the completed list, then the client down: the auto ``client_unreachable`` block, no closure."""
    store.tunnels.save(_tunnel())
    client = _client(completed=False, present=False)
    client.get_by_hashes.side_effect = TorrentUnreachableError(
        provider="qbittorrent", http_status=0, message="connection refused"
    )

    outcome = _run_ingest(store, config, bus, _kernels(config, client))

    assert outcome is TunnelRunOutcome.BLOCKED
    tunnel = _stored(store)
    assert (tunnel.state, tunnel.block_reason, tunnel.resumes, tunnel.closure_reason) == (
        TunnelState.BLOCKED,
        BlockReason.CLIENT_UNREACHABLE,
        Resumes.AUTO,
        None,
    )


def test_a_torrent_still_in_the_client_but_not_completed_is_refused_not_closed(config: Config) -> None:
    """The client holds it, not completed: a refusal of the rung, nothing vanished."""
    with pytest.raises(RungRefused) as raised:
        _kernels(config, _client(completed=False, present=True)).ingest(_tunnel(), None)

    assert not isinstance(raised.value, RungVanished)


# ---------------------------------------------------------------------------
# the files absent, the volume absent
# ---------------------------------------------------------------------------


def test_files_gone_from_a_mounted_volume_close_the_tunnel_files_absent(
    store: AppStore, config: Config, bus: EventBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The volume is there and the files are gone: the tunnel closes ``files_absent``, no block."""
    _content_missing(monkeypatch, "/Volumes/Downloads/complete/release-aaaa")
    store.tunnels.save(_tunnel())
    seen = _Seen(bus, store)

    kernels = _kernels(config, _client(completed=True, present=True), mounted=True)
    outcome = _run_ingest(store, config, bus, kernels)

    assert outcome is TunnelRunOutcome.CLOSED
    tunnel = _stored(store)
    assert (tunnel.state, tunnel.closure_reason, tunnel.block_reason) == (
        TunnelState.CLOSED,
        ClosureReason.FILES_ABSENT,
        None,
    )
    assert [(type(event), getattr(event, "reason", None)) for event in seen.events] == [
        (TunnelClosed, ClosureReason.FILES_ABSENT)
    ]


def test_files_gone_from_the_system_disk_close_the_tunnel_files_absent(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The system disk is always there: files gone from it are gone."""
    _content_missing(monkeypatch, "/Users/someone/Downloads/release-aaaa")

    with pytest.raises(RungVanished) as raised:
        _kernels(config, _client(completed=True, present=True), mounted=False).ingest(_tunnel(), None)

    assert raised.value.reason is ClosureReason.FILES_ABSENT


def test_an_absent_volume_blocks_content_missing_and_closes_nothing(
    store: AppStore, config: Config, bus: EventBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The volume itself unmounted: the ``content_missing`` block, which resumes on the remount."""
    _content_missing(monkeypatch, "/Volumes/Downloads/complete/release-aaaa")
    store.tunnels.save(_tunnel())

    kernels = _kernels(config, _client(completed=True, present=True), mounted=False)
    outcome = _run_ingest(store, config, bus, kernels)

    assert outcome is TunnelRunOutcome.BLOCKED
    tunnel = _stored(store)
    assert (tunnel.state, tunnel.block_reason, tunnel.closure_reason) == (
        TunnelState.BLOCKED,
        BlockReason.CONTENT_MISSING,
        None,
    )
    with pytest.raises(RungBlocked):
        kernels.ingest(_tunnel(), None)


# ---------------------------------------------------------------------------
# the files absent, the torrent still held: O-5 A all the same
# ---------------------------------------------------------------------------


def _held() -> dict[str, TorrentItem]:
    """The client's view holding the tunnel's torrent, seeding.

    Returns:
        ``{hash: torrent}``.
    """
    return {_HASH: TorrentItem(hash=_HASH, name="release-aaaa", size_bytes=1, progress=1.0, state="uploading")}


def _closed_files_absent(
    store: AppStore, config: Config, bus: EventBus, monkeypatch: pytest.MonkeyPatch, wanted_id: int
) -> None:
    """Store the wanted row's tunnel and run its ingest to a ``files_absent`` closure, its torrent still held.

    Args:
        store: The store.
        config: The config.
        bus: The bus.
        monkeypatch: The test's monkeypatch.
        wanted_id: The tunnel's wanted row.
    """
    _content_missing(monkeypatch, "/Volumes/Downloads/complete/release-aaaa")
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    kernels = _kernels(config, _client(completed=True, present=True), mounted=True)
    assert _run_ingest(store, config, bus, kernels) is TunnelRunOutcome.CLOSED
    assert _stored(store).closure_reason is ClosureReason.FILES_ABSENT


def test_files_absent_with_the_torrent_held_tries_the_hash_and_requeues_once(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The files gone, the torrent seeding on: the row is requeued with the hash tried, once, not each sweep."""
    wanted_id = _grabbed(acquire)
    _closed_files_absent(store, config, bus, monkeypatch, wanted_id)
    seen = _Seen(bus, store)
    vanished = _vanished(store, config, bus)

    first = reconcile_wanted(acquire, _Ownership(owns=False), _held(), event_bus=EventBus(), vanished=vanished)
    second = reconcile_wanted(acquire, _Ownership(owns=False), _held(), event_bus=EventBus(), vanished=vanished)

    row = acquire.wanted.get(wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("pending", None)
    assert acquire.wanted.list_tried_hashes(wanted_id) == (_HASH,)
    assert (first.requeued_missing, first.still_in_flight) == (1, 0)
    assert second.requeued_missing == 0
    assert seen.events == []
    assert _stored(store).closure_reason is ClosureReason.FILES_ABSENT


def test_a_held_torrent_whose_tunnel_is_on_its_way_stays_in_flight(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """The torrent held and its tunnel open: nothing vanished, the row is left in flight."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))

    summary = reconcile_wanted(
        acquire, _Ownership(owns=False), _held(), event_bus=EventBus(), vanished=_vanished(store, config, bus)
    )

    row = acquire.wanted.get(wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("grabbed", _HASH)
    assert summary.still_in_flight == 1


def test_files_absent_with_the_tunnels_off_or_unanswered_stays_in_flight(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No tunnels handed, or tunnels that cannot answer: the row is not requeued on a blind spot."""
    wanted_id = _grabbed(acquire)
    _closed_files_absent(store, config, bus, monkeypatch, wanted_id)
    broken = MagicMock()
    broken.files_absent.side_effect = OSError("app.db is locked")

    for vanished in (None, broken):
        summary = reconcile_wanted(acquire, _Ownership(owns=False), _held(), event_bus=EventBus(), vanished=vanished)
        assert (summary.requeued_missing, summary.still_in_flight) == (0, 1)

    row = acquire.wanted.get(wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("grabbed", _HASH)
    assert acquire.wanted.list_tried_hashes(wanted_id) == ()


# ---------------------------------------------------------------------------
# owned by provider id: done, no closure
# ---------------------------------------------------------------------------


def test_a_medium_the_library_owns_ends_its_tunnel_done_with_no_closure(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """Filed by hand elsewhere, its torrent gone: the tunnel ends ``done``, no closure; the wanted done."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    seen = _Seen(bus, store)

    _sweep(acquire, _vanished(store, config, bus), owns=True)

    tunnel = _stored(store)
    assert (tunnel.state, tunnel.closure_reason) == (TunnelState.DONE, None)
    assert [type(event) for event in seen.events] == [TunnelDone]
    assert seen.states == [TunnelState.DONE]
    row = acquire.wanted.get(wanted_id)
    assert row is not None and row.status == "done"
    assert acquire.wanted.list_tried_hashes(wanted_id) == ()


def test_an_owned_medium_whose_row_another_sweep_closed_ends_its_tunnel_done_at_its_ingest(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """Detect's sweep (no client view, no tunnels) closes the owned row first: the ingest ends the tunnel done."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    seen = _Seen(bus, store)
    reconcile_wanted(acquire, _Ownership(owns=True), None, event_bus=EventBus())
    row = acquire.wanted.get(wanted_id)
    assert row is not None and row.status == "done"

    kernels = _kernels(config, _client(completed=False, present=False), acquire=_lobe(acquire, owns=True))
    outcome = _run_ingest(store, config, bus, kernels)

    assert outcome is TunnelRunOutcome.DONE
    tunnel = _stored(store)
    assert (tunnel.state, tunnel.closure_reason) == (TunnelState.DONE, None)
    assert [type(event) for event in seen.events] == [TunnelDone]
    assert seen.states == [TunnelState.DONE]


def test_an_unowned_medium_whose_torrent_left_closes_at_its_ingest_even_with_the_lobe(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """Its row read, the library not owning it: ``torrent_removed`` as before."""
    store.tunnels.save(_tunnel(wanted_id=_grabbed(acquire)))

    kernels = _kernels(config, _client(completed=False, present=False), acquire=_lobe(acquire, owns=False))

    assert _run_ingest(store, config, bus, kernels) is TunnelRunOutcome.CLOSED
    assert _stored(store).closure_reason is ClosureReason.TORRENT_REMOVED


def test_a_replacement_whose_torrent_left_is_not_owned_on_the_old_copy(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """Row 1012: the library holds the old copy, the replacement's own release never landed: not owned.

    The one predicate (``owned_for``): the ingest closes the tunnel ``torrent_removed``, never ``done`` on the
    copy the replacement was asked to replace.
    """
    wanted_id = _grabbed(acquire)
    row = acquire.wanted.get(wanted_id)
    assert row is not None
    acquire.follow.set_replace_owned(row.followed_id)
    tunnel = _tunnel(wanted_id=wanted_id)
    store.tunnels.save(tunnel)

    assert library_owns(_lobe(acquire, owns=True), _stored(store)) is False  # type: ignore[arg-type]
    kernels = _kernels(config, _client(completed=False, present=False), acquire=_lobe(acquire, owns=True))
    assert _run_ingest(store, config, bus, kernels) is TunnelRunOutcome.CLOSED
    assert _stored(store).closure_reason is ClosureReason.TORRENT_REMOVED


def test_a_medium_owned_while_its_torrent_seeds_leaves_its_tunnel_on_its_way(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """Owned, its torrent still in the client: nothing vanished, the tunnel is not ended by the sweep."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    present = {_HASH: TorrentItem(hash=_HASH, name="release-aaaa", size_bytes=1, progress=1.0, state="uploading")}

    reconcile_wanted(
        acquire, _Ownership(owns=True), present, event_bus=EventBus(), vanished=_vanished(store, config, bus)
    )

    assert _stored(store).state is TunnelState.QUEUED


# ---------------------------------------------------------------------------
# the environment's tunnels
# ---------------------------------------------------------------------------


def _blind_lobe(acquire: ConcreteAcquireStore, tmp_path: Path) -> SimpleNamespace:
    """The acquire lobe over the engine's production checker and a ``library.db`` that is not a database.

    Args:
        acquire: The acquire store.
        tmp_path: The test's directory.

    Returns:
        The lobe: its ownership answers « unknown » to every lookup.
    """
    library = tmp_path / "library.db"
    library.write_bytes(b"this is not a sqlite database" * 64)
    ownership = build_ownership_checker(
        SimpleNamespace(indexer=SimpleNamespace(db_path=library), paths=SimpleNamespace(data_dir=library.parent))
    )  # type: ignore[arg-type]
    return SimpleNamespace(store=acquire, ownership=ownership)


def test_a_vanished_torrent_with_a_blind_index_leaves_its_tunnel_open(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus, tmp_path: Path
) -> None:
    """The library cannot say whether it owns the medium: the vanish path closes nothing, ends nothing."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    seen = _Seen(bus, store)
    tunnel = _stored(store)

    carried = _vanished(store, config, bus).torrent_removed(
        _HASH,
        owned=library_owns(_blind_lobe(acquire, tmp_path), tunnel),  # type: ignore[arg-type]
    )

    assert carried is True  # a tunnel still carries the release: the wanted row is left to it
    after = _stored(store)
    assert (after.state, after.closure_reason) == (TunnelState.QUEUED, None)
    assert seen.events == []


def test_an_ingest_of_a_vanished_torrent_with_a_blind_index_waits_instead_of_closing(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus, tmp_path: Path
) -> None:
    """The ingest kernel meets a torrent gone from the client and an index it cannot read: no closure."""
    store.tunnels.save(_tunnel(wanted_id=_grabbed(acquire)))
    kernels = _kernels(config, _client(completed=False, present=False), acquire=_blind_lobe(acquire, tmp_path))

    _run_ingest(store, config, bus, kernels)

    tunnel = _stored(store)
    assert tunnel.state is not TunnelState.CLOSED
    assert tunnel.closure_reason is None


def test_the_grab_s_reconcile_hands_the_tunnels_on_to_the_sweep(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """``reconcile_before_run`` given the tunnels: the sweep closes the tunnel, then tries and requeues the row."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    client = MagicMock()
    client.get_by_hashes.return_value = []
    lobe = SimpleNamespace(
        store=acquire, torrent_client=client, delete_authority=None, ownership=_Ownership(owns=False)
    )
    _absent_long_ago(acquire)

    summary = reconcile_before_run(
        lobe,  # type: ignore[arg-type]  # the store, the client and the ownership port only
        bus,
        Console(quiet=True),
        scope=None,
        vanished=_vanished(store, config, bus),
    )

    assert _stored(store).closure_reason is ClosureReason.TORRENT_REMOVED
    row = acquire.wanted.get(wanted_id)
    assert row is not None and row.status == "pending"
    assert acquire.wanted.list_tried_hashes(wanted_id) == (_HASH,)
    assert summary.requeued_missing == 1


def test_the_environment_hands_no_tunnels_while_they_are_off(config: Config, bus: EventBus) -> None:
    """``pipeline.tunnels.enabled`` false: the sweep is handed nothing, and takes today's path."""
    config.pipeline.tunnels.enabled = False

    with VanishedTunnels.for_environment(config, bus) as vanished:
        assert vanished is None


def test_the_environment_hands_its_tunnels_while_they_are_on(
    config: Config, acquire: ConcreteAcquireStore, bus: EventBus
) -> None:
    """The tunnels on: the environment's ``app.db`` tunnels, which the sweep closes."""
    wanted_id = _grabbed(acquire)
    app_store = AppStore(config.paths.data_dir / "app.db")
    try:
        app_store.tunnels.save(_tunnel(wanted_id=wanted_id))
    finally:
        app_store.close()

    with VanishedTunnels.for_environment(config, bus) as vanished:
        assert vanished is not None
        _sweep(acquire, vanished)

    reopened = AppStore(config.paths.data_dir / "app.db")
    try:
        closed = reopened.tunnels.get(_TUNNEL)
        assert closed is not None and closed.closure_reason is ClosureReason.TORRENT_REMOVED
    finally:
        reopened.close()


def test_a_port_built_without_a_writer_read_is_refused(store: AppStore, config: Config, bus: EventBus) -> None:
    """No silent « no writer »: the read of the writer is a required argument."""
    with pytest.raises(TypeError, match="writer_running"):
        VanishedTunnels(tunnels=store.tunnels, data_dir=config.paths.data_dir, event_bus=bus)  # type: ignore[call-arg]


def test_the_environment_s_port_leaves_a_tunnel_while_a_run_is_admitted(
    config: Config, acquire: ConcreteAcquireStore, bus: EventBus
) -> None:
    """The port the environment hands reads its own writer: an admitted run, no lock file, the tunnel stays."""
    wanted_id = _grabbed(acquire)
    app_store = AppStore(config.paths.data_dir / "app.db")
    try:
        app_store.tunnels.save(_tunnel(wanted_id=wanted_id))
        run = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), time.time())
        app_store.runs.insert(run)
        run.admit(None, time.time())
        assert app_store.runs.save(run)
    finally:
        app_store.close()

    with VanishedTunnels.for_environment(config, bus) as vanished:
        assert vanished is not None
        _sweep(acquire, vanished)

    reopened = AppStore(config.paths.data_dir / "app.db")
    try:
        left = reopened.tunnels.get(_TUNNEL)
        assert left is not None and left.state is TunnelState.QUEUED
    finally:
        reopened.close()


# ---------------------------------------------------------------------------
# seen per account (BK5)
# ---------------------------------------------------------------------------


def _account(store: AppStore, account: str, *, read_only: bool = False) -> Actor:
    """Store an account and hand back its actor.

    Args:
        store: The store.
        account: Its id.
        read_only: Whether the instance is read-only.

    Returns:
        The actor.
    """
    store.accounts.insert_account(
        Account(
            id=AccountId(account),
            name=account,
            email=f"{account}@example.org",
            avatar="",
            role_id=RoleId("household"),
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
        )
    )
    return Actor(
        account_id=AccountId(account),
        name=account,
        role_id=RoleId("household"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=read_only),
    )


def _closed(store: AppStore) -> Tunnel:
    """Store the test's tunnel closed ``torrent_removed``.

    Args:
        store: The store.

    Returns:
        The tunnel.
    """
    tunnel = _tunnel()
    tunnel.close(ClosureReason.TORRENT_REMOVED, None, 950)
    store.tunnels.save(tunnel)
    return tunnel


def test_a_closure_seen_by_one_is_seen_for_everybody(store: AppStore, bus: EventBus) -> None:
    """``dismiss_closure``: two requesters at once, the first stays who did it, and it is announced once."""
    _closed(store)
    alice, bob = _account(store, "account-a"), _account(store, "account-b")
    service = TunnelService(store=store, event_bus=bus, clock=lambda: 3000.0)

    told: list[TunnelClosureSeen] = []
    bus.subscribe(TunnelClosureSeen, told.append)
    both = {alice.account_id, bob.account_id}

    service.dismiss_closure(alice, _TUNNEL, both)
    service.dismiss_closure(bob, _TUNNEL, both)

    assert store.tunnels.closure_seen(_TUNNEL) == ClosureSight(alice.account_id, 3000)
    assert [event.tunnel_id for event in told] == [_TUNNEL]


def test_a_mere_reader_settles_no_closure(store: AppStore, bus: EventBus) -> None:
    """An account that neither asked for the medium nor pilots everything is refused, nothing recorded."""
    _closed(store)
    alice, bob = _account(store, "account-a"), _account(store, "account-b")

    with pytest.raises(AppForbidden) as refused:
        TunnelService(store=store, event_bus=bus).dismiss_closure(bob, _TUNNEL, {alice.account_id})

    assert refused.value.code is RefusalCode.RIGHT_MISSING
    assert store.tunnels.closure_seen(_TUNNEL) is None


def test_only_a_closure_is_dismissed(store: AppStore, bus: EventBus) -> None:
    """A tunnel on its way has no closure to see; an unknown one is not found."""
    store.tunnels.save(_tunnel())
    alice = _account(store, "account-a")
    service = TunnelService(store=store, event_bus=bus)

    with pytest.raises(IllegalMove):
        service.dismiss_closure(alice, _TUNNEL, {alice.account_id})
    with pytest.raises(TunnelNotFound):
        service.dismiss_closure(alice, TunnelId("no-such"), {alice.account_id})
    assert store.tunnels.closure_seen(_TUNNEL) is None


def test_a_read_only_instance_records_no_sight(store: AppStore, bus: EventBus) -> None:
    """A session write: refused on a read-only instance, nothing recorded."""
    _closed(store)
    viewer = _account(store, "account-a", read_only=True)

    with pytest.raises(AppForbidden):
        TunnelService(store=store, event_bus=bus).dismiss_closure(viewer, _TUNNEL, {viewer.account_id})
    assert store.tunnels.closure_seen(_TUNNEL) is None


def test_a_tunnel_is_not_closed_while_a_writer_runs(
    store: AppStore, acquire: ConcreteAcquireStore, config: Config, bus: EventBus
) -> None:
    """The closure takes the tunnel's lock against the writer: one runs, so the tunnel is left for the next pass."""
    wanted_id = _grabbed(acquire)
    store.tunnels.save(_tunnel(wanted_id=wanted_id))
    vanished = VanishedTunnels(
        tunnels=store.tunnels,
        data_dir=config.paths.data_dir,
        event_bus=bus,
        clock=lambda: 5000.0,
        writer_running=lambda: True,
    )

    _sweep(acquire, vanished)

    assert _stored(store).state is TunnelState.QUEUED
    assert not any_tunnel_active(tunnel_locks_dir_for(config.paths.data_dir))
