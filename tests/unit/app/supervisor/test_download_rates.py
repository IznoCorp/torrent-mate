"""E10 — the batched ``DownloadRates`` event of the supervisor's watcher poll (K5 P15, DESIGN O-16 A).

The poll already lists the client's completed torrents and the not-yet-completed ones it counts for the
quiescence gate. One batched event per poll carries the entries moving bytes, built from those same
reads: nothing for a poll that saw none, and no client call the poll did not already make.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.events import DownloadRate, DownloadRates
from personalscraper.acquire.watcher import WatcherDecision, WatcherInput, WatcherOutput, WatcherState
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.app.supervisor.watching import _poll
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import Event, EventBus
from tests.fixtures.event_decoder import event_from_envelope
from tests.fixtures.torrent_scope import SCOPED_TORRENT_CONFIG, UNSCOPED_TORRENT_CONFIG, torrent
from tests.unit.app.supervisor.fakes import FakeWatcherHalf, FakeWorkerLauncher
from tests.unit.app.supervisor.test_supervisor import _ADMIN, _HOST, _Clock, _input


def _item(
    hash_: str,
    *,
    progress: float,
    download_speed: int | None = None,
    upload_speed: int | None = None,
    category: str | None = None,
) -> TorrentItem:
    """A client torrent with the given rates.

    Args:
        hash_: Info hash.
        progress: Download progress; ``1.0`` is completed.
        download_speed: Download rate in bytes per second, ``None`` when the client does not say.
        upload_speed: Upload rate in bytes per second, ``None`` when the client does not say.
        category: Client category.

    Returns:
        The torrent.
    """
    return TorrentItem(
        hash=hash_,
        name=f"Name.{hash_}",
        size_bytes=1_000,
        progress=progress,
        state="uploading" if progress >= 1.0 else "downloading",
        category=category,
        download_speed=download_speed,
        upload_speed=upload_speed,
    )


class _CountingClient:
    """A fake torrent client over a catalogue that counts every call the poll makes.

    Attributes:
        items: The whole catalogue.
        calls: How many times each client method was called.
    """

    def __init__(self, items: list[TorrentItem]) -> None:
        """Serve *items*.

        Args:
            items: The catalogue.
        """
        self.items = items
        self.calls: dict[str, int] = {"get_completed": 0, "get_all_hashes": 0, "get_by_hashes": 0}

    def get_completed(self) -> list[TorrentItem]:
        """The completed torrents.

        Returns:
            Them.
        """
        self.calls["get_completed"] += 1
        return [i for i in self.items if i.progress >= 1.0]

    def get_all_hashes(self) -> set[str]:
        """Every hash.

        Returns:
            The set.
        """
        self.calls["get_all_hashes"] += 1
        return {i.hash for i in self.items}

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """The torrents of *hashes*.

        Args:
            hashes: The hashes asked.

        Returns:
            The matching torrents.
        """
        self.calls["get_by_hashes"] += 1
        return [i for i in self.items if i.hash in hashes]


def _poll_once(tmp_path: Path, client: object, torrent_config: object = UNSCOPED_TORRENT_CONFIG) -> WatcherInput:
    """Run the watch module's poll once over *client*.

    Args:
        tmp_path: The daemon data dir (no ingest tracker file).
        client: The torrent client.
        torrent_config: The ``config.torrent`` section the poll reads its scope from.

    Returns:
        The cycle's input.
    """
    config = MagicMock()
    config.torrent = torrent_config
    inp, _ = _poll(client, config, tmp_path, [], None, {})  # type: ignore[arg-type]
    assert inp is not None
    return inp


def _two_active_one_idle() -> list[TorrentItem]:
    """A downloading torrent, a seeding one, and an idle one (complete, not uploading).

    Returns:
        The catalogue.
    """
    return [
        _item("downloading", progress=0.4, download_speed=2_000_000, upload_speed=10),
        _item("seeding", progress=1.0, download_speed=0, upload_speed=500),
        _item("idle", progress=1.0, download_speed=0, upload_speed=0),
    ]


class TestThePollCarriesTheRates:
    """``_poll`` builds the entries from the reads it already makes."""

    def test_two_active_entries_and_one_idle_give_two_entries(self, tmp_path: Path) -> None:
        """The idle torrent has no rate: it is not carried; the other two are, with both rates."""
        inp = _poll_once(tmp_path, _CountingClient(_two_active_one_idle()))

        assert sorted(inp.download_rates, key=lambda e: e.info_hash) == [
            DownloadRate(info_hash="downloading", download_rate=2_000_000, upload_rate=10),
            DownloadRate(info_hash="seeding", download_rate=0, upload_rate=500),
        ]

    def test_an_unreported_rate_is_zero_and_no_active_entry_gives_none(self, tmp_path: Path) -> None:
        """A client that serves no rate (``None``) moves nothing as far as the event knows."""
        client = _CountingClient([_item("a", progress=0.5), _item("b", progress=1.0, upload_speed=0)])

        assert _poll_once(tmp_path, client).download_rates == ()

    def test_a_rate_the_client_leaves_out_reads_zero_on_a_moving_torrent(self, tmp_path: Path) -> None:
        """One rate served and the other ``None``: the entry is there and the missing rate is the int ``0``."""
        client = _CountingClient(
            [
                _item("down-only", progress=0.5, download_speed=5, upload_speed=None),
                _item("up-only", progress=1.0, download_speed=None, upload_speed=9),
            ]
        )

        rates = {e.info_hash: e for e in _poll_once(tmp_path, client).download_rates}

        assert rates == {
            "down-only": DownloadRate(info_hash="down-only", download_rate=5, upload_rate=0),
            "up-only": DownloadRate(info_hash="up-only", download_rate=0, upload_rate=9),
        }
        assert type(rates["down-only"].upload_rate) is int
        assert type(rates["up-only"].download_rate) is int

    def test_a_sandbox_torrent_is_not_carried(self, tmp_path: Path) -> None:
        """An unscoped instance leaves the sandboxes' moving torrents out, a subcategory included."""
        sandboxed = TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(sandbox_categories=("tm-dev",))})
        client = _CountingClient(
            [
                _item("sandbox", progress=1.0, upload_speed=4, category="tm-dev"),
                _item("sandbox-sub", progress=0.5, download_speed=4, category="tm-dev/x"),
                _item("prod", progress=1.0, upload_speed=4, category="tv"),
                _item("plain", progress=0.5, download_speed=4, category=None),
            ]
        )

        inp = _poll_once(tmp_path, client, sandboxed)

        assert sorted(e.info_hash for e in inp.download_rates) == ["plain", "prod"]

    def test_a_counting_fake_client_sees_no_extra_call(self, tmp_path: Path) -> None:
        """One poll lists the completed torrents once, the hashes once and the pending ones once: as before E10."""
        client = _CountingClient(_two_active_one_idle())

        _poll_once(tmp_path, client)

        assert client.calls == {"get_completed": 1, "get_all_hashes": 1, "get_by_hashes": 1}

    def test_another_instances_torrent_is_not_carried(self, tmp_path: Path) -> None:
        """Under a scope the other instance's moving torrent is not this instance's entry."""
        own = torrent("b" * 40, "tm-preprod", progress=1.0)
        own.upload_speed = 7
        other = torrent("c" * 40, "prod", progress=1.0)
        other.upload_speed = 9
        client = _CountingClient([own, other])

        inp = _poll_once(tmp_path, client, SCOPED_TORRENT_CONFIG)

        assert [e.info_hash for e in inp.download_rates] == [own.hash]


def _supervisor(
    tmp_path: Path, config: Config, bus: EventBus, watcher: FakeWatcherHalf, arrivals: _NoArrivals | None = None
) -> Supervisor:
    """A supervisor over a fake watcher half, holding the lease.

    Args:
        tmp_path: The test's temporary directory (the ``app.db``).
        config: The configuration, watcher enabled.
        bus: The event bus the supervisor emits on.
        watcher: The fake watcher half.
        arrivals: The arrival watch, or ``None`` (the batch trigger stays).

    Returns:
        The supervisor.
    """
    from personalscraper.app.store.store import AppStore  # noqa: PLC0415

    store = AppStore(tmp_path / "app.db")
    clock = _Clock()
    supervisor = Supervisor(
        store=store,
        runs=RunService(store=store, data_dir=config.paths.data_dir, clock=clock),
        system_actor=lambda: _ADMIN,
        event_bus=bus,
        config=config,
        launcher=FakeWorkerLauncher(),
        watcher=watcher,
        watcher_service=_IdleEngine(),
        arrivals=arrivals,
        clock=clock,
        pid=100,
        host=_HOST,
        pid_alive=lambda _pid: True,
    )
    supervisor.tick_admission()
    return supervisor


class _NoArrivals:
    """An arrival watch that opens no tunnel; it counts its ticks.

    Attributes:
        ticks: How many times it was ticked.
    """

    def __init__(self) -> None:
        """Start with no tick."""
        self.ticks = 0

    def tick(self, client: object, now: float) -> tuple[()]:
        """Open nothing.

        Args:
            client: The torrent client (unused).
            now: The tick's epoch (unused).

        Returns:
            No tunnel.
        """
        self.ticks += 1
        return ()


class _IdleEngine:
    """A decision engine that always idles."""

    def evaluate(self, inp: WatcherInput, state: WatcherState) -> WatcherOutput:
        """Decide nothing.

        Args:
            inp: The cycle's input.
            state: The state.

        Returns:
            An ``IDLE`` decision.
        """
        return WatcherOutput(decision=WatcherDecision.IDLE, new_state=state)


@pytest.fixture
def watching(test_config: Config) -> Config:
    """The synthetic configuration with the watcher enabled.

    Args:
        test_config: The synthetic configuration.

    Returns:
        A copy with ``watch.enabled``.
    """
    return test_config.model_copy(update={"watch": test_config.watch.model_copy(update={"enabled": True})})


def test_the_event_round_trips_through_the_stream_envelope() -> None:
    """The Redis stream carries it: the nested entries decode back to ``DownloadRate`` values."""
    from personalscraper.core.event_bus import event_to_envelope  # noqa: PLC0415

    event = DownloadRates(entries=(DownloadRate(info_hash="a", download_rate=5, upload_rate=9),))

    decoded = event_from_envelope(event_to_envelope(event))

    assert isinstance(decoded, DownloadRates)
    assert decoded.entries == event.entries


class TestTheSupervisorEmitsOneEventPerPoll:
    """``Supervisor.tick_watcher`` publishes what its poll carried."""

    @staticmethod
    def _seen(bus: EventBus) -> list[Event]:
        """Record every ``DownloadRates`` published on *bus*.

        Args:
            bus: The bus.

        Returns:
            The list the subscription appends to.
        """
        seen: list[Event] = []
        bus.subscribe(DownloadRates, seen.append)
        return seen

    def test_one_poll_with_two_active_entries_is_one_event_with_two_entries(
        self, tmp_path: Path, watching: Config
    ) -> None:
        """The two entries travel in a single batched event, not one event each."""
        import dataclasses  # noqa: PLC0415

        bus = EventBus()
        seen = self._seen(bus)
        entries = (
            DownloadRate(info_hash="a", download_rate=5, upload_rate=0),
            DownloadRate(info_hash="b", download_rate=0, upload_rate=9),
        )
        watcher = FakeWatcherHalf()
        watcher.inputs = [dataclasses.replace(_input(), download_rates=entries)]

        _supervisor(tmp_path, watching, bus, watcher).tick_watcher()

        assert len(seen) == 1
        assert isinstance(seen[0], DownloadRates)
        assert seen[0].entries == entries

    def test_the_first_poll_with_nothing_moving_says_so_and_the_next_are_silent(
        self, tmp_path: Path, watching: Config
    ) -> None:
        """The last speed said stood on the rows of torrents that had stopped: one empty event takes it off."""
        import dataclasses  # noqa: PLC0415

        bus = EventBus()
        seen = self._seen(bus)
        entries = (DownloadRate(info_hash="a", download_rate=5, upload_rate=0),)
        moving = dataclasses.replace(_input(), download_rates=entries)
        watcher = FakeWatcherHalf()
        watcher.inputs = [moving, _input(), _input(), _input(), moving]
        supervisor = _supervisor(tmp_path, watching, bus, watcher)

        for _ in range(5):
            supervisor.tick_watcher()

        assert watcher.polls == 5
        assert [e.entries for e in seen if isinstance(e, DownloadRates)] == [entries, (), entries]

    def test_a_supervisor_that_starts_over_nothing_moving_says_it_once(self, tmp_path: Path, watching: Config) -> None:
        """What the process before it said may stand on a screen."""
        bus = EventBus()
        seen = self._seen(bus)
        watcher = FakeWatcherHalf()
        watcher.inputs = [_input(), _input()]
        supervisor = _supervisor(tmp_path, watching, bus, watcher)

        supervisor.tick_watcher()
        supervisor.tick_watcher()

        assert [e.entries for e in seen if isinstance(e, DownloadRates)] == [()]

    def test_a_skipped_poll_is_no_event(self, tmp_path: Path, watching: Config) -> None:
        """A poll the client failed (``None``) has nothing to say."""
        bus = EventBus()
        seen = self._seen(bus)

        _supervisor(tmp_path, watching, bus, FakeWatcherHalf()).tick_watcher()

        assert seen == []

    def test_the_event_flows_with_the_tunnels_on_too(self, tmp_path: Path, watching: Config) -> None:
        """With ``pipeline.tunnels.enabled`` the arrivals replace only the batch trigger: the rates still go out."""
        import dataclasses  # noqa: PLC0415

        from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig  # noqa: PLC0415

        config = watching.model_copy(update={"pipeline": PipelineConfig(tunnels=TunnelsConfig(enabled=True))})
        bus = EventBus()
        seen = self._seen(bus)
        entries = (DownloadRate(info_hash="a", download_rate=5, upload_rate=0),)
        watcher = FakeWatcherHalf()
        watcher.inputs = [dataclasses.replace(_input(), download_rates=entries)]
        arrivals = _NoArrivals()

        _supervisor(tmp_path, config, bus, watcher, arrivals).tick_watcher()

        assert arrivals.ticks == 1  # the batch=False path ran
        assert [e.entries for e in seen if isinstance(e, DownloadRates)] == [entries]
