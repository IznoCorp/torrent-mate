"""Unit tests for the lift watch, :class:`LiftWatch` (K4b P9, DESIGN § 2.5, BK2).

ONE probe per cause per cycle, whatever the number of tunnels it blocks (NE-DOIT-PAS-8): a counting
fake probe. A lifted cause resumes every tunnel it held — a ``TunnelJob(resume)`` asked, the block
moved among the lifted ones with its ``resumed_at`` — and none held by another cause; a probe that
fails keeps its blocks; a block that waits on a judgement is never probed. Over a ``tmp_path``
``app.db`` and the real :class:`TunnelService`.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import RequestState, TunnelAction
from personalscraper.app.tunnels.closures import VanishedTunnels
from personalscraper.app.tunnels.events import TunnelClosed, TunnelResumed
from personalscraper.app.tunnels.lifts import LiftWatch, SpaceReading
from personalscraper.app.tunnels.model import (
    BlockDetails,
    BlockReason,
    ClosureReason,
    LiftedBlock,
    Rung,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.core.event_bus import EventBus

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

#: When the tunnels were blocked, and when the watch ticks.
_BLOCKED_AT = 1000
_NOW = 2000

_GIB = 1024**3


class _Probes:
    """A counting fake of every probe: each call is recorded, each answer set by the test.

    Attributes:
        calls: Every probe call, in order, with what it was asked.
        answering_: The services that answer, by ``(reason, subject)``.
        mounted_: The volumes mounted.
        reading: What the space probe reads.
        ratios_: The live ratio of each torrent.
        ratio_floors_: The ratio floor now in force, by tracker (``None``: no tracker's own).
        held_: The torrents the client holds, whatever their category.
        failing: The probes that raise, by name.
    """

    def __init__(self) -> None:
        """Answer nothing, read no room, mount nothing."""
        self.calls: list[tuple[str, object]] = []
        self.answering_: set[tuple[BlockReason, str | None]] = set()
        self.mounted_: set[str] = set()
        self.receiving_: set[str] = set()
        self.reading = SpaceReading(staging_free_bytes=0, disk_free_gb={}, category_disks={})
        self.ratios_: dict[str, float] = {}
        self.ratio_floors_: dict[str | None, float] = {}
        self.held_: set[str] = set()
        self.failing: set[str] = set()

    def _call(self, name: str, asked: object) -> None:
        """Record a call, and raise if that probe fails.

        Args:
            name: The probe.
            asked: What it was asked.

        Raises:
            OSError: The probe is set to fail.
        """
        self.calls.append((name, asked))
        if name in self.failing:
            raise OSError(f"the {name} probe broke")

    def answering(self, reason: BlockReason, subject: str | None) -> bool:
        """Say whether a service answers.

        Args:
            reason: The cause, naming the kind of service.
            subject: Which one.

        Returns:
            Whether it answers.
        """
        self._call("answering", (reason, subject))
        return (reason, subject) in self.answering_

    def mounted(self, volume: str) -> bool:
        """Say whether a volume is mounted.

        Args:
            volume: The volume.

        Returns:
            Whether it is.
        """
        self._call("mounted", volume)
        return volume in self.mounted_

    def receives(self, disk: str) -> bool:
        """Say whether a library disk can receive a filing.

        Args:
            disk: Its id.

        Returns:
            Whether it can.
        """
        self._call("receives", disk)
        return disk in self.receiving_

    def space(self) -> SpaceReading:
        """Read the room in the staging and on the disks.

        Returns:
            The reading.
        """
        self._call("space", None)
        return self.reading

    def ratios(self, hashes: frozenset[str]) -> Mapping[str, float]:
        """Read the live ratio of some torrents.

        Args:
            hashes: The torrents.

        Returns:
            The ratio of each one the client knows.
        """
        self._call("ratios", hashes)
        return {h: r for h, r in self.ratios_.items() if h in hashes}

    def held(self, hashes: frozenset[str]) -> frozenset[str]:
        """Read which of some torrents the client still holds.

        Args:
            hashes: The torrents.

        Returns:
            Those the test set as held.
        """
        self._call("held", hashes)
        return frozenset(hashes & self.held_)

    def ratio_floor(self, tracker: str | None) -> float | None:
        """Read the ratio floor now in force for a torrent of a tracker.

        Args:
            tracker: The tracker; ``None`` for a torrent under no tracker's own floor.

        Returns:
            The floor the test set for it; ``None`` when it set none.
        """
        return self.ratio_floors_.get(tracker)

    def count(self, name: str) -> int:
        """Count the calls of one probe.

        Args:
            name: The probe.

        Returns:
            How many times it was called.
        """
        return sum(1 for called, _ in self.calls if called == name)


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


@pytest.fixture
def watch(store: AppStore) -> LiftWatch:
    """The lift watch over the store, resuming through the real tunnel service as the system.

    Args:
        store: The store.

    Returns:
        The watch.
    """
    service = TunnelService(store=store, event_bus=EventBus(), clock=lambda: float(_NOW))
    return LiftWatch(store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel))


def _blocked(
    store: AppStore,
    tunnel_id: str,
    reason: BlockReason,
    details: BlockDetails | None = None,
    *,
    rung: Rung = Rung.INGEST,
    info_hash: str | None = None,
    blocked_at: int = _BLOCKED_AT,
) -> Tunnel:
    """Store a tunnel blocked on *rung* for *reason*.

    Args:
        store: The store.
        tunnel_id: Its id.
        reason: Why it is blocked.
        details: What the block names.
        rung: The rung it is blocked on.
        info_hash: Its torrent; derived from its id when ``None``.
        blocked_at: When it was blocked.

    Returns:
        The stored tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId(tunnel_id),
        created_at=900,
        updated_at=900,
        info_hash=info_hash if info_hash is not None else tunnel_id.ljust(40, "0"),
    )
    tunnel.advance(rung, blocked_at)
    tunnel.block(reason, details or {}, blocked_at)
    store.tunnels.save(tunnel)
    return tunnel


def _state(store: AppStore, tunnel_id: str) -> TunnelState:
    """Read a tunnel's state back.

    Args:
        store: The store.
        tunnel_id: Its id.

    Returns:
        Its state.
    """
    tunnel = store.tunnels.get(TunnelId(tunnel_id))
    assert tunnel is not None
    return tunnel.state


def _resume_asks(store: AppStore, tunnel_id: str) -> list[TunnelAction]:
    """The open requests of a tunnel, by the action each asks.

    Args:
        store: The store.
        tunnel_id: The tunnel.

    Returns:
        Their actions.
    """
    return [
        request.tunnel_job.action
        for request in store.runs.open_for_tunnel(TunnelId(tunnel_id))
        if request.tunnel_job is not None and request.state is RequestState.QUEUED
    ]


def test_the_client_back_resumes_its_six_tunnels_on_one_probe_call(store: AppStore, watch: LiftWatch) -> None:
    """Six tunnels held by the client, one by the staging's room: the client back resumes the six alone."""
    held_by_client = [f"client-{n}" for n in range(6)]
    for tunnel_id in held_by_client:
        _blocked(store, tunnel_id, BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"})
    _blocked(store, "space-1", BlockReason.INSUFFICIENT_SPACE, {"size_bytes": 10 * _GIB, "min_free_gb": 50})
    probes = _Probes()
    probes.answering_.add((BlockReason.CLIENT_UNREACHABLE, None))

    resumed = watch.tick(probes, _NOW)

    assert sorted(resumed) == held_by_client
    assert probes.count("answering") == 1
    assert probes.count("space") == 1
    for tunnel_id in held_by_client:
        assert _state(store, tunnel_id) is TunnelState.QUEUED
        assert _resume_asks(store, tunnel_id) == [TunnelAction.RESUME]
    assert _state(store, "space-1") is TunnelState.BLOCKED
    assert _resume_asks(store, "space-1") == []


def test_a_lifted_block_moves_among_the_lifted_with_its_resume_time(store: AppStore, watch: LiftWatch) -> None:
    """The block the client held is kept on the tunnel's trace (``tunnel_block``), resumed at the tick."""
    _blocked(store, "client-1", BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"})
    probes = _Probes()
    probes.answering_.add((BlockReason.CLIENT_UNREACHABLE, None))

    watch.tick(probes, _NOW)

    tunnel = store.tunnels.get(TunnelId("client-1"))
    assert tunnel is not None
    assert tunnel.block_reason is None
    assert tunnel.blocks == [
        LiftedBlock(Rung.INGEST, BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"}, _BLOCKED_AT, _NOW)
    ]


def test_a_probe_failing_keeps_its_blocks(store: AppStore, watch: LiftWatch) -> None:
    """The client probe raises: the tunnels it holds stay blocked, nothing is asked."""
    for n in range(3):
        _blocked(store, f"client-{n}", BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"})
    probes = _Probes()
    probes.answering_.add((BlockReason.CLIENT_UNREACHABLE, None))
    probes.failing.add("answering")

    assert watch.tick(probes, _NOW) == []
    assert probes.count("answering") == 1
    for n in range(3):
        assert _state(store, f"client-{n}") is TunnelState.BLOCKED
        assert _resume_asks(store, f"client-{n}") == []


def test_a_cause_still_there_keeps_its_blocks(store: AppStore, watch: LiftWatch) -> None:
    """The client still does not answer: nothing is resumed."""
    _blocked(store, "client-1", BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"})

    assert watch.tick(_Probes(), _NOW) == []
    assert _state(store, "client-1") is TunnelState.BLOCKED


def test_each_provider_is_probed_once_and_resumes_its_own(store: AppStore, watch: LiftWatch) -> None:
    """Two tunnels wait on TMDB, one on TVDB: one probe each; TMDB back resumes its two."""
    _blocked(store, "tmdb-1", BlockReason.PROVIDER_UNREACHABLE, {"provider": "tmdb"}, rung=Rung.SCRAPE)
    _blocked(store, "tmdb-2", BlockReason.PROVIDER_UNREACHABLE, {"provider": "tmdb"}, rung=Rung.SCRAPE)
    _blocked(store, "tvdb-1", BlockReason.PROVIDER_UNREACHABLE, {"provider": "tvdb"}, rung=Rung.SCRAPE)
    probes = _Probes()
    probes.answering_.add((BlockReason.PROVIDER_UNREACHABLE, "tmdb"))

    assert sorted(watch.tick(probes, _NOW)) == ["tmdb-1", "tmdb-2"]
    assert sorted(asked for name, asked in probes.calls if name == "answering") == [
        (BlockReason.PROVIDER_UNREACHABLE, "tmdb"),
        (BlockReason.PROVIDER_UNREACHABLE, "tvdb"),
    ]
    assert _state(store, "tvdb-1") is TunnelState.BLOCKED


def test_the_ratios_are_read_in_one_call_each_against_its_own_threshold(store: AppStore, watch: LiftWatch) -> None:
    """Two torrents at ratio 1.5: the one under its tracker's 2.0 waits, the one under 1.0 resumes."""
    _blocked(store, "strict", BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "c411", "threshold": 2.0, "ratio": 1.0})
    _blocked(store, "lenient", BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": None, "threshold": 1.0, "ratio": 0.5})
    probes = _Probes()
    probes.ratios_ = {"strict".ljust(40, "0"): 1.5, "lenient".ljust(40, "0"): 1.5}

    assert watch.tick(probes, _NOW) == ["lenient"]
    assert probes.calls == [("ratios", frozenset({"strict".ljust(40, "0"), "lenient".ljust(40, "0")}))]
    assert _state(store, "strict") is TunnelState.BLOCKED


def test_a_ratio_block_lifts_on_the_floor_in_force_not_the_one_recorded_at_block_time(
    store: AppStore, watch: LiftWatch
) -> None:
    """Blocked while ``ingest.min_ratio`` was 1.0, put back to 0.0: a ratio of 0.0 lifts it."""
    _blocked(store, "no-tracker", BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": None, "threshold": 1.0, "ratio": 0.0})
    probes = _Probes()
    probes.ratios_ = {"no-tracker".ljust(40, "0"): 0.0}
    probes.ratio_floors_ = {None: 0.0}

    assert watch.tick(probes, _NOW) == ["no-tracker"]


def test_a_ratio_block_lifts_on_its_trackers_floor_now_and_holds_when_it_was_raised(
    store: AppStore, watch: LiftWatch
) -> None:
    """Two torrents at 1.5, recorded floor 2.0: the tracker's floor lowered to 1.0 lifts one, raised to 3.0 holds."""
    _blocked(store, "lowered", BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "c411", "threshold": 2.0, "ratio": 1.0})
    _blocked(
        store, "raised", BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "draupnirr", "threshold": 1.0, "ratio": 0.5}
    )
    probes = _Probes()
    probes.ratios_ = {"lowered".ljust(40, "0"): 1.5, "raised".ljust(40, "0"): 1.5}
    probes.ratio_floors_ = {"c411": 1.0, "draupnirr": 3.0}

    assert watch.tick(probes, _NOW) == ["lowered"]
    assert _state(store, "raised") is TunnelState.BLOCKED


def test_a_torrent_the_ratio_read_no_longer_finds_is_resumed_for_its_ingest_to_close(
    store: AppStore, watch: LiftWatch
) -> None:
    """Removed while it waited on its floor: resumed, so its ingest closes it, never left blocked for good."""
    _blocked(store, "gone", BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "c411", "threshold": 1.0, "ratio": 0.5})
    _blocked(store, "held", BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "c411", "threshold": 1.0, "ratio": 0.5})
    probes = _Probes()
    probes.ratios_ = {"held".ljust(40, "0"): 0.6}

    assert watch.tick(probes, _NOW) == ["gone"]
    assert probes.count("ratios") == 1
    assert _resume_asks(store, "gone") == [TunnelAction.RESUME]
    assert _state(store, "held") is TunnelState.BLOCKED


def test_each_volume_is_probed_once_and_resumes_its_own(store: AppStore, watch: LiftWatch) -> None:
    """Two tunnels wait on one volume, one on another: the first mounted resumes its two."""
    for tunnel_id, volume in (("a-1", "/Volumes/A"), ("a-2", "/Volumes/A"), ("b-1", "/Volumes/B")):
        _blocked(store, tunnel_id, BlockReason.CONTENT_MISSING, {"path": f"{volume}/x", "volume": volume})
    probes = _Probes()
    probes.mounted_.add("/Volumes/A")

    assert sorted(watch.tick(probes, _NOW)) == ["a-1", "a-2"]
    assert sorted(asked for name, asked in probes.calls if name == "mounted") == ["/Volumes/A", "/Volumes/B"]
    assert _state(store, "b-1") is TunnelState.BLOCKED


def test_the_staging_room_resumes_only_the_needs_it_holds(store: AppStore, watch: LiftWatch) -> None:
    """Room for one 10 GiB release over the floor, two waiting: one resumes, the other keeps waiting."""
    _blocked(store, "space-1", BlockReason.INSUFFICIENT_SPACE, {"size_bytes": 10 * _GIB, "min_free_gb": 5})
    _blocked(store, "space-2", BlockReason.INSUFFICIENT_SPACE, {"size_bytes": 10 * _GIB, "min_free_gb": 5})
    probes = _Probes()
    probes.reading = SpaceReading(staging_free_bytes=20 * _GIB, disk_free_gb={}, category_disks={})

    assert watch.tick(probes, _NOW) == ["space-1"]
    assert probes.count("space") == 1
    assert _state(store, "space-2") is TunnelState.BLOCKED


def test_a_clone_blocked_on_the_floor_resumes_once_the_floor_is_free(store: AppStore, watch: LiftWatch) -> None:
    """A 162 GB clone takes no room: 21 GiB free over a 20 GB floor resumes it, its size notwithstanding."""
    details: BlockDetails = {"size_bytes": 162 * 10**9, "min_free_gb": 20, "required_bytes": 0}
    _blocked(store, "clone-1", BlockReason.INSUFFICIENT_SPACE, details)
    probes = _Probes()
    probes.reading = SpaceReading(staging_free_bytes=21 * _GIB, disk_free_gb={}, category_disks={})

    assert watch.tick(probes, _NOW) == ["clone-1"]


def test_the_staging_room_goes_to_the_longest_blocked_first(store: AppStore, watch: LiftWatch) -> None:
    """Room for one: space-2, blocked earlier though stored after space-1, takes it."""
    details: BlockDetails = {"size_bytes": 10 * _GIB, "min_free_gb": 5}
    _blocked(store, "space-1", BlockReason.INSUFFICIENT_SPACE, details, blocked_at=_BLOCKED_AT + 100)
    _blocked(store, "space-2", BlockReason.INSUFFICIENT_SPACE, details, blocked_at=_BLOCKED_AT)
    probes = _Probes()
    probes.reading = SpaceReading(staging_free_bytes=20 * _GIB, disk_free_gb={}, category_disks={})

    assert watch.tick(probes, _NOW) == ["space-2"]
    assert _state(store, "space-1") is TunnelState.BLOCKED


class _Unordered:
    """Blocked tunnels handed in the order given, whatever their block's time."""

    def __init__(self, tunnels: list[Tunnel]) -> None:
        """Hold the tunnels.

        Args:
            tunnels: In the order they are handed.
        """
        self._tunnels = tunnels

    def blocked_on_their_own(self) -> list[Tunnel]:
        """Hand the tunnels as held.

        Returns:
            The tunnels.
        """
        return list(self._tunnels)

    def blocked_by_hand(self) -> list[Tunnel]:
        """None waits for a hand.

        Returns:
            Nothing.
        """
        return []


def test_the_room_is_shared_by_block_time_whatever_order_the_tunnels_are_read_in(store: AppStore) -> None:
    """The newer block read first: the watch still hands the room to the older one."""
    details: BlockDetails = {"size_bytes": 10 * _GIB, "min_free_gb": 5}
    newer = _blocked(store, "space-1", BlockReason.INSUFFICIENT_SPACE, details, blocked_at=_BLOCKED_AT + 100)
    older = _blocked(store, "space-2", BlockReason.INSUFFICIENT_SPACE, details, blocked_at=_BLOCKED_AT)
    service = TunnelService(store=store, event_bus=EventBus(), clock=lambda: float(_NOW))
    watch = LiftWatch(_Unordered([newer, older]), resume=lambda tunnel: service.lift(_ADMIN, tunnel))
    probes = _Probes()
    probes.reading = SpaceReading(staging_free_bytes=20 * _GIB, disk_free_gb={}, category_disks={})

    assert watch.tick(probes, _NOW) == ["space-2"]


def test_the_library_room_is_taken_by_each_tunnel_it_lifts(store: AppStore, watch: LiftWatch) -> None:
    """One disk with 20 GB, two movies needing 15 to file 10: the older resumes, the room left holds no other."""
    details: BlockDetails = {"size_gb": 10.0, "needed_gb": 15.0, "disk": None, "category": "movies"}
    _blocked(store, "movie-1", BlockReason.LIBRARY_FULL, details, rung=Rung.DISPATCH, blocked_at=_BLOCKED_AT + 100)
    _blocked(store, "movie-2", BlockReason.LIBRARY_FULL, details, rung=Rung.DISPATCH, blocked_at=_BLOCKED_AT)
    probes = _Probes()
    probes.reading = SpaceReading(
        staging_free_bytes=0, disk_free_gb={"disk_a": 20.0}, category_disks={"movies": ("disk_a",)}
    )

    assert watch.tick(probes, _NOW) == ["movie-2"]
    assert probes.count("space") == 1
    assert _state(store, "movie-1") is TunnelState.BLOCKED


def test_a_library_full_block_lifts_on_the_current_floor_not_the_one_recorded_at_block_time(
    store: AppStore, watch: LiftWatch
) -> None:
    """P22: blocked while the floor was 5000 GB, the floor put back to 100 GB: 3328 GB free lifts it."""
    details: BlockDetails = {"size_gb": 0.281, "needed_gb": 5000.0, "disk": None, "category": "movies"}
    _blocked(store, "movie-1", BlockReason.LIBRARY_FULL, details, rung=Rung.DISPATCH)
    probes = _Probes()
    probes.reading = SpaceReading(
        staging_free_bytes=0,
        disk_free_gb={"disk_a": 3328.0},
        category_disks={"movies": ("disk_a",)},
        min_free_disk_gb=100.0,
    )

    assert watch.tick(probes, _NOW) == ["movie-1"]


def test_a_wait_for_room_counts_what_is_copied_already(store: AppStore, watch: LiftWatch) -> None:
    """150 GB needed, 90 copied: 60 GB free lets the filing go on, where 160 was asked again before."""
    details: BlockDetails = {
        **{"size_gb": 100.0, "needed_gb": 150.0, "disk": None, "category": "movies"},
        **{"copied_gb": 90.0, "copied_disk": "disk_a"},
    }
    _blocked(store, "movie-1", BlockReason.LIBRARY_FULL, details, rung=Rung.DISPATCH)
    probes = _Probes()
    disks = ("disk_a", "disk_b")
    for free, lifted in (({"disk_a": 50.0, "disk_b": 60.0}, []), ({"disk_a": 60.0, "disk_b": 0.0}, ["movie-1"])):
        probes.reading = SpaceReading(
            staging_free_bytes=0, disk_free_gb=free, category_disks={"movies": disks}, min_free_disk_gb=10.0
        )
        assert watch.tick(probes, _NOW) == lifted


def test_a_library_full_block_holds_while_the_current_floor_is_still_above_the_room(
    store: AppStore, watch: LiftWatch
) -> None:
    """The floor raised since the block: the room the old need was met by no longer lifts it."""
    details: BlockDetails = {"size_gb": 10.0, "needed_gb": 15.0, "disk": None, "category": "movies"}
    _blocked(store, "movie-1", BlockReason.LIBRARY_FULL, details, rung=Rung.DISPATCH)
    probes = _Probes()
    probes.reading = SpaceReading(
        staging_free_bytes=0,
        disk_free_gb={"disk_a": 200.0},
        category_disks={"movies": ("disk_a",)},
        min_free_disk_gb=500.0,
    )

    assert watch.tick(probes, _NOW) == []
    assert _state(store, "movie-1") is TunnelState.BLOCKED


def test_a_library_full_block_needs_one_and_a_half_times_its_size_when_that_exceeds_the_floor(
    store: AppStore, watch: LiftWatch
) -> None:
    """A 100 GB release over a 10 GB floor needs 150 GB: 120 GB free does not lift it, 160 GB does."""
    details: BlockDetails = {"size_gb": 100.0, "needed_gb": 5000.0, "disk": None, "category": "movies"}
    _blocked(store, "movie-1", BlockReason.LIBRARY_FULL, details, rung=Rung.DISPATCH)
    probes = _Probes()
    probes.reading = SpaceReading(
        staging_free_bytes=0,
        disk_free_gb={"disk_a": 120.0},
        category_disks={"movies": ("disk_a",)},
        min_free_disk_gb=10.0,
    )

    assert watch.tick(probes, _NOW) == []

    probes.reading = SpaceReading(
        staging_free_bytes=0,
        disk_free_gb={"disk_a": 160.0},
        category_disks={"movies": ("disk_a",)},
        min_free_disk_gb=10.0,
    )

    assert watch.tick(probes, _NOW) == ["movie-1"]


def test_an_insufficient_space_block_lifts_on_the_current_staging_floor(store: AppStore, watch: LiftWatch) -> None:
    """Blocked while the staging floor was 500 GB, put back to 5 GB: 20 GiB free for 10 GiB lifts it."""
    _blocked(store, "space-1", BlockReason.INSUFFICIENT_SPACE, {"size_bytes": 10 * _GIB, "min_free_gb": 500})
    probes = _Probes()
    probes.reading = SpaceReading(staging_free_bytes=20 * _GIB, min_free_staging_gb=5.0)

    assert watch.tick(probes, _NOW) == ["space-1"]


def test_a_raising_ratio_probe_keeps_its_blocks(store: AppStore, watch: LiftWatch) -> None:
    """The ratio read raises (no client): the torrents waiting on their floor stay blocked."""
    _blocked(store, "ratio-1", BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "c411", "threshold": 1.0, "ratio": 0.5})
    probes = _Probes()
    probes.ratios_["ratio-1".ljust(40, "0")] = 2.0
    probes.failing.add("ratios")

    assert watch.tick(probes, _NOW) == []
    assert probes.count("ratios") == 1
    assert _state(store, "ratio-1") is TunnelState.BLOCKED
    assert _resume_asks(store, "ratio-1") == []


def test_a_raising_space_probe_keeps_its_blocks(store: AppStore, watch: LiftWatch) -> None:
    """The space read raises: the staging and the library waits stay blocked."""
    _blocked(store, "space-1", BlockReason.INSUFFICIENT_SPACE, {"size_bytes": 10 * _GIB, "min_free_gb": 5})
    _blocked(
        store,
        "movie-1",
        BlockReason.LIBRARY_FULL,
        {"size_gb": 10.0, "needed_gb": 15.0, "disk": None, "category": "movies"},
        rung=Rung.DISPATCH,
    )
    probes = _Probes()
    probes.reading = SpaceReading(
        staging_free_bytes=100 * _GIB, disk_free_gb={"disk_a": 100.0}, category_disks={"movies": ("disk_a",)}
    )
    probes.failing.add("space")

    assert watch.tick(probes, _NOW) == []
    assert probes.count("space") == 1
    assert _state(store, "space-1") is TunnelState.BLOCKED
    assert _state(store, "movie-1") is TunnelState.BLOCKED


def test_the_library_room_is_read_on_the_disks_that_may_take_the_medium(store: AppStore, watch: LiftWatch) -> None:
    """A supersede waits on its own disk; a new medium on any disk of its category; one space read."""
    _blocked(
        store,
        "replace",
        BlockReason.LIBRARY_FULL,
        {"size_gb": 10.0, "needed_gb": 15.0, "disk": "disk_a", "category": "movies"},
        rung=Rung.DISPATCH,
    )
    _blocked(
        store,
        "new",
        BlockReason.LIBRARY_FULL,
        {"size_gb": 10.0, "needed_gb": 15.0, "disk": None, "category": "movies"},
        rung=Rung.DISPATCH,
    )
    _blocked(
        store,
        "show",
        BlockReason.LIBRARY_FULL,
        {"size_gb": 10.0, "needed_gb": 15.0, "disk": None, "category": "tv_shows"},
        rung=Rung.DISPATCH,
    )
    probes = _Probes()
    probes.reading = SpaceReading(
        staging_free_bytes=0,
        disk_free_gb={"disk_a": 1.0, "disk_b": 100.0, "disk_c": 2.0},
        category_disks={"movies": ("disk_a", "disk_b"), "tv_shows": ("disk_c",)},
    )

    assert watch.tick(probes, _NOW) == ["new"]
    assert probes.count("space") == 1
    assert _state(store, "replace") is TunnelState.BLOCKED
    assert _state(store, "show") is TunnelState.BLOCKED


def test_a_block_waiting_on_a_judgement_is_never_probed(store: AppStore, watch: LiftWatch) -> None:
    """A ``step_error`` or a pending identity is lifted by hand alone: no probe, no resume."""
    _blocked(store, "error", BlockReason.STEP_ERROR, {"error": "boom"}, rung=Rung.CLEAN)
    _blocked(store, "identity", BlockReason.IDENTITY_PENDING, rung=Rung.SCRAPE)
    probes = _Probes()

    assert watch.tick(probes, _NOW) == []
    assert probes.calls == []
    assert _state(store, "error") is TunnelState.BLOCKED


def test_a_block_whose_details_name_no_subject_is_kept(store: AppStore, watch: LiftWatch) -> None:
    """A provider block naming no provider has nothing to probe: it is kept, never resumed blind."""
    _blocked(store, "nameless", BlockReason.PROVIDER_UNREACHABLE, {}, rung=Rung.SCRAPE)
    probes = _Probes()

    assert watch.tick(probes, _NOW) == []
    assert probes.calls == []


def test_a_resume_refused_for_one_tunnel_resumes_the_others(store: AppStore) -> None:
    """One resume raising (the tunnel ended meanwhile) is logged; the others of its cause resume."""
    for n in range(3):
        _blocked(store, f"client-{n}", BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"})
    service = TunnelService(store=store, event_bus=EventBus(), clock=lambda: float(_NOW))

    def _resume(tunnel: Tunnel) -> object:
        if tunnel.id == "client-1":
            raise RuntimeError("refused")
        return service.lift(_ADMIN, tunnel)

    probes = _Probes()
    probes.answering_.add((BlockReason.CLIENT_UNREACHABLE, None))

    assert sorted(LiftWatch(store.tunnels, resume=_resume).tick(probes, _NOW)) == ["client-0", "client-2"]
    assert _state(store, "client-1") is TunnelState.BLOCKED


class _Reblocking(_Probes):
    """Probes that, while the client probe waits, see the tunnel resumed by hand, run and blocked again."""

    def __init__(self, store: AppStore, tunnel_id: str, reason: BlockReason, at: int) -> None:
        """Re-block *tunnel_id* on *reason* at *at* during the client probe.

        Args:
            store: The store.
            tunnel_id: The tunnel.
            reason: Its new block.
            at: When it is blocked again.
        """
        super().__init__()
        self._store = store
        self._tunnel_id = TunnelId(tunnel_id)
        self._reason = reason
        self._at = at

    def answering(self, reason: BlockReason, subject: str | None) -> bool:
        """Re-block the tunnel, then answer as the client back.

        Args:
            reason: The cause, naming the kind of service.
            subject: Which one.

        Returns:
            ``True``: the client answers.
        """
        tunnel = self._store.tunnels.get(self._tunnel_id)
        assert tunnel is not None
        tunnel.resume(self._at - 2)
        tunnel.advance(Rung.SORT, self._at - 1)
        tunnel.block(self._reason, {"error": "boom"} if self._reason is BlockReason.STEP_ERROR else {}, self._at)
        self._store.tunnels.save(tunnel)
        super().answering(reason, subject)
        return True


def test_a_block_changed_to_one_waiting_on_a_person_is_not_lifted(store: AppStore, watch: LiftWatch) -> None:
    """Read on ``client_unreachable``, blocked ``step_error`` meanwhile: the client back resumes nothing."""
    _blocked(store, "client-1", BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"})
    probes = _Reblocking(store, "client-1", BlockReason.STEP_ERROR, _BLOCKED_AT + 500)

    assert watch.tick(probes, _NOW) == []
    tunnel = store.tunnels.get(TunnelId("client-1"))
    assert tunnel is not None
    assert tunnel.state is TunnelState.BLOCKED
    assert tunnel.block_reason is BlockReason.STEP_ERROR
    assert _resume_asks(store, "client-1") == []


def test_a_block_posed_again_on_the_same_cause_is_not_the_one_probed(store: AppStore, watch: LiftWatch) -> None:
    """Read on ``client_unreachable``, blocked again on it later: not the block probed, nothing resumed."""
    _blocked(store, "client-1", BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"})
    probes = _Reblocking(store, "client-1", BlockReason.CLIENT_UNREACHABLE, _BLOCKED_AT + 500)

    assert watch.tick(probes, _NOW) == []
    tunnel = store.tunnels.get(TunnelId("client-1"))
    assert tunnel is not None
    assert tunnel.blocked_since == _BLOCKED_AT + 500
    assert _resume_asks(store, "client-1") == []


def test_a_lift_announces_the_block_it_lifted(store: AppStore) -> None:
    """The client back: the tunnel's ``TunnelResumed`` names the cause lifted; a stale one announces nothing."""
    _blocked(store, "client-1", BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"})
    _blocked(store, "client-2", BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"})
    bus = EventBus()
    resumed: list[TunnelResumed] = []
    bus.subscribe(TunnelResumed, resumed.append)
    service = TunnelService(store=store, event_bus=bus, clock=lambda: float(_NOW))
    probes = _Reblocking(store, "client-2", BlockReason.STEP_ERROR, _BLOCKED_AT + 500)

    assert LiftWatch(store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel)).tick(probes, _NOW) == [
        "client-1"
    ]
    assert [(event.tunnel_id, event.reason) for event in resumed] == [("client-1", BlockReason.CLIENT_UNREACHABLE)]


def test_a_refused_recheck_leaves_the_other_waiting_tunnels_asked(store: AppStore) -> None:
    """One waiting tunnel refused: the next is asked all the same, and the cycle ends."""
    for index, tunnel_id in enumerate(("wait-1", "wait-2")):
        tunnel = Tunnel(id=TunnelId(tunnel_id), created_at=900, updated_at=900, info_hash=tunnel_id.ljust(40, "0"))
        tunnel.advance(Rung.PLEX, _BLOCKED_AT + index)
        tunnel.wait(_BLOCKED_AT + index)
        store.tunnels.save(tunnel)
    asked: list[str] = []

    def recheck(tunnel: Tunnel) -> None:
        """Refuse the first waiting tunnel.

        Args:
            tunnel: The tunnel asked.

        Raises:
            RuntimeError: For ``wait-1``.
        """
        asked.append(tunnel.id)
        if tunnel.id == "wait-1":
            raise RuntimeError("refused")

    watch = LiftWatch(store.tunnels, resume=lambda tunnel: None, recheck=recheck)

    assert watch.tick(_Probes(), _NOW) == []
    assert asked == ["wait-1", "wait-2"]


def _vanishing_watch(
    store: AppStore, data_dir: Path, *, bus: EventBus | None = None, owned: frozenset[str] = frozenset()
) -> LiftWatch:
    """The lift watch with the closures of a vanished torrent: the supervisor's wiring.

    Args:
        store: The store.
        data_dir: The pipeline data directory (the tunnel locks under it).
        bus: Where the closures are announced; a fresh bus when ``None``.
        owned: The tunnels whose medium the library owns, by id.

    Returns:
        The watch.
    """
    service = TunnelService(store=store, event_bus=EventBus(), clock=lambda: float(_NOW))
    vanished = VanishedTunnels(
        tunnels=store.tunnels,
        data_dir=data_dir,
        event_bus=bus or EventBus(),
        clock=lambda: float(_NOW),
        writer_running=lambda: False,
    )

    def vanish(tunnel: Tunnel) -> bool:
        """Close the tunnel of a torrent gone, done when the test says the library owns it.

        Args:
            tunnel: The tunnel.

        Returns:
            Whether a tunnel still carries the release.
        """
        assert tunnel.info_hash is not None
        return vanished.torrent_removed(tunnel.info_hash, owned=tunnel.id in owned)

    return LiftWatch(store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel), vanish=vanish)


def _closure(store: AppStore, tunnel_id: str) -> ClosureReason | None:
    """Read a tunnel's closure back.

    Args:
        store: The store.
        tunnel_id: Its id.

    Returns:
        Why it closed; ``None`` while it has not.
    """
    tunnel = store.tunnels.get(TunnelId(tunnel_id))
    assert tunnel is not None
    return tunnel.closure_reason


def test_a_step_error_at_ingest_closes_once_its_torrent_left_the_client(store: AppStore, tmp_path: Path) -> None:
    """P25 D-2: the failed ingest's torrent removed from the client, its tunnel closes ``torrent_removed``.

    A direct add has no wanted row, so the acquisition's sweep never sees it; the hand block outlived
    its torrent. The one whose torrent is still held stays blocked, for a person to judge.
    """
    error: BlockDetails = {"error": "ingest failed: transfer failed"}
    _blocked(store, "orphan", BlockReason.STEP_ERROR, error)
    _blocked(store, "held", BlockReason.STEP_ERROR, error)
    bus = EventBus()
    closed: list[TunnelClosed] = []
    bus.subscribe(TunnelClosed, closed.append)
    probes = _Probes()
    probes.held_ = {"held".ljust(40, "0")}
    watch = _vanishing_watch(store, tmp_path, bus=bus)

    assert watch.tick(probes, _NOW) == []
    # One read that does not list the torrent is not its removal (row 928).
    assert _state(store, "orphan") is TunnelState.BLOCKED
    assert watch.tick(probes, _NOW) == []

    assert probes.count("held") == 2
    assert _state(store, "orphan") is TunnelState.CLOSED
    assert _closure(store, "orphan") is ClosureReason.TORRENT_REMOVED
    assert [(event.tunnel_id, event.reason) for event in closed] == [("orphan", ClosureReason.TORRENT_REMOVED)]
    assert _state(store, "held") is TunnelState.BLOCKED
    assert _resume_asks(store, "orphan") == []
    assert _resume_asks(store, "held") == []


def test_a_hand_block_whose_medium_the_library_owns_ends_done_once_its_torrent_left(
    store: AppStore, tmp_path: Path
) -> None:
    """Its torrent gone and its medium owned (filed by hand elsewhere): done, with no closure (DESIGN § 2.6)."""
    _blocked(store, "owned", BlockReason.STEP_ERROR, {"error": "boom"})
    watch = _vanishing_watch(store, tmp_path, owned=frozenset({"owned"}))

    watch.tick(_Probes(), _NOW)
    watch.tick(_Probes(), _NOW)

    assert _state(store, "owned") is TunnelState.DONE
    assert _closure(store, "owned") is None


def test_a_hand_block_carrying_its_staged_medium_is_never_closed_by_its_torrent(
    store: AppStore, tmp_path: Path
) -> None:
    """A step error past the ingest: its medium is in the staging, its torrent is not even read."""
    tunnel = _blocked(store, "staged", BlockReason.STEP_ERROR, {"error": "boom"}, rung=Rung.CLEAN)
    tunnel.staging_path = "complete/Staged.Release"
    store.tunnels.save(tunnel)
    probes = _Probes()

    assert _vanishing_watch(store, tmp_path).tick(probes, _NOW) == []

    assert probes.calls == []
    assert _state(store, "staged") is TunnelState.BLOCKED


def test_a_failing_read_of_the_client_closes_no_hand_block(store: AppStore, tmp_path: Path) -> None:
    """The client cannot be read: nothing is known gone, the hand block is kept."""
    _blocked(store, "orphan", BlockReason.STEP_ERROR, {"error": "boom"})
    probes = _Probes()
    probes.failing.add("held")

    _vanishing_watch(store, tmp_path).tick(probes, _NOW)

    assert probes.count("held") == 1
    assert _state(store, "orphan") is TunnelState.BLOCKED


def test_a_torrent_listed_again_starts_the_hand_block_s_count_again(store: AppStore, tmp_path: Path) -> None:
    """A read that lists the torrent, or a read that fails, between two that do not: the tunnel is kept (row 928)."""
    _blocked(store, "flapping", BlockReason.STEP_ERROR, {"error": "boom"})
    watch = _vanishing_watch(store, tmp_path)
    probes = _Probes()

    watch.tick(probes, _NOW)
    probes.held_ = {"flapping".ljust(40, "0")}
    watch.tick(probes, _NOW)
    probes.held_ = set()
    watch.tick(probes, _NOW)
    probes.failing.add("held")
    watch.tick(probes, _NOW)
    probes.failing.clear()
    watch.tick(probes, _NOW)

    assert _state(store, "flapping") is TunnelState.BLOCKED

    watch.tick(probes, _NOW)

    assert _state(store, "flapping") is TunnelState.CLOSED


def _gone_watch(store: AppStore, data_dir: Path, *, mounted: bool = True) -> LiftWatch:
    """The lift watch with the closure of a tunnel whose folder is gone: the supervisor's wiring.

    Args:
        store: The store.
        data_dir: The pipeline data directory (the tunnel locks under it).
        mounted: Whether every volume is mounted.

    Returns:
        The watch.
    """
    service = TunnelService(store=store, event_bus=EventBus(), clock=lambda: float(_NOW))
    vanished = VanishedTunnels(
        tunnels=store.tunnels,
        data_dir=data_dir,
        event_bus=EventBus(),
        clock=lambda: float(_NOW),
        writer_running=lambda: False,
        mounted=lambda volume: mounted,
    )
    return LiftWatch(store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel), gone=vanished.folder_gone)


def _identity_pending(store: AppStore, tunnel_id: str, folder: Path | str) -> None:
    """Store a tunnel waiting on a decision for the folder it holds in the staging.

    Args:
        store: The store.
        tunnel_id: Its id.
        folder: Its staged folder.
    """
    tunnel = _blocked(store, tunnel_id, BlockReason.IDENTITY_PENDING, rung=Rung.SCRAPE)
    tunnel.staging_path = str(folder)
    store.tunnels.save(tunnel)


def test_an_identity_pending_tunnel_whose_folder_is_gone_closes_files_absent(store: AppStore, tmp_path: Path) -> None:
    """Row 588 (I-15): the decision was superseded with its folder; nobody can answer it, the tunnel closes.

    The folder still there keeps its block, for the person to decide.
    """
    (tmp_path / "kept").mkdir()
    _identity_pending(store, "gone", tmp_path / "left")
    _identity_pending(store, "kept", tmp_path / "kept")

    assert _gone_watch(store, tmp_path).tick(_Probes(), _NOW) == []

    assert _state(store, "gone") is TunnelState.CLOSED
    assert _closure(store, "gone") is ClosureReason.FILES_ABSENT
    assert _state(store, "kept") is TunnelState.BLOCKED


@pytest.mark.parametrize("reason", [BlockReason.PLEX_MATCH, BlockReason.PLEX_UNREACHABLE, BlockReason.STEP_ERROR])
def test_a_tunnel_blocked_at_plex_whose_filed_folder_is_gone_closes_files_absent(
    store: AppStore, tmp_path: Path, reason: BlockReason
) -> None:
    """Row 588 (I-10): a medium deleted from the library after its tunnel blocked at Plex: closed, never re-run.

    Plex down included: its card would stay until Plex answers, for a medium that is no longer there.
    """
    tunnel = _blocked(store, "filed", reason, rung=Rung.PLEX)
    tunnel.filed_path = str(tmp_path / "deleted")
    store.tunnels.save(tunnel)

    _gone_watch(store, tmp_path).tick(_Probes(), _NOW)

    assert _state(store, "filed") is TunnelState.CLOSED
    assert _closure(store, "filed") is ClosureReason.FILES_ABSENT


def test_a_folder_on_an_unmounted_volume_is_not_gone(store: AppStore, tmp_path: Path) -> None:
    """The volume absent, the folder is only out of sight: the block stays."""
    _identity_pending(store, "away", "/Volumes/Away/staging/Film (2001)")

    _gone_watch(store, tmp_path, mounted=False).tick(_Probes(), _NOW)

    assert _state(store, "away") is TunnelState.BLOCKED


def test_a_folder_named_by_a_relative_path_is_never_read_gone(store: AppStore, tmp_path: Path) -> None:
    """A relative path is looked for from nowhere in particular: the block stays."""
    _identity_pending(store, "relative", "complete/Staged.Release")

    _gone_watch(store, tmp_path).tick(_Probes(), _NOW)

    assert _state(store, "relative") is TunnelState.BLOCKED


def test_the_tick_sweeps_the_decisions_whose_folder_is_gone(store: AppStore) -> None:
    """Row 588: a decision pending on a folder that left staging is superseded by the watch, not only by a scrape.

    A failing sweep is logged and leaves the cycle whole.
    """
    swept: list[int] = []
    service = TunnelService(store=store, event_bus=EventBus(), clock=lambda: float(_NOW))
    watch = LiftWatch(store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel), sweep=lambda: swept.append(1))

    assert watch.tick(_Probes(), _NOW) == []
    assert swept == [1]

    def failing() -> None:
        raise RuntimeError("the queue is locked")

    LiftWatch(store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel), sweep=failing).tick(_Probes(), _NOW)


def test_a_filing_resumes_once_every_library_disk_it_names_receives(store: AppStore, watch: LiftWatch) -> None:
    """Two disks named, one back: the journey waits; both back, it resumes. Each disk is probed once a cycle."""
    details: BlockDetails = {"disk": "disk_a, disk_b", "disk_state": "absent"}
    _blocked(store, "movie-1", BlockReason.CONTENT_MISSING, details, rung=Rung.DISPATCH)
    _blocked(store, "movie-2", BlockReason.CONTENT_MISSING, details, rung=Rung.DISPATCH)
    probes = _Probes()
    probes.receiving_ = {"disk_a"}

    assert watch.tick(probes, _NOW) == []

    probes.calls.clear()
    probes.receiving_ = {"disk_a", "disk_b"}
    assert sorted(watch.tick(probes, _NOW)) == ["movie-1", "movie-2"]
    assert probes.count("receives") == 2
