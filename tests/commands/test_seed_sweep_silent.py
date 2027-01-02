"""``seed sweep --silent`` settles what v0 never closed and tells nobody (K9 P13, DESIGN § 3.7).

The command runs over the real step boundary, push relay and stream publisher; the push channel and the
Redis connection are recorders, the torrent client and the tracker are fakes, and the media are invented.
"""

from __future__ import annotations

import dataclasses
import json
import os
import socket
import sqlite3
import time
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner, Result

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.tracker._base import TrackerAccountStats
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.jobs import seed_sweep as seed_sweep_job
from personalscraper.app.notifications import wiring
from personalscraper.app.store.store import build_app_store
from personalscraper.cli_state import AppCtx
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.units import ByteSize
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport
from personalscraper.subscribers.redis_stream import RedisEventPublisher
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db
from tests.fixtures.torrent_scope import PRODUCTION_TORRENT_CONFIG

runner = CliRunner()

_FLOOR_S = 259_200  # 72 h, C411's seed-time floor
_START = 2_000_000_000
_HALF_HOUR = 1800


def _hashes(first: int, count: int) -> list[str]:
    """Invent ``count`` info hashes from ``first``.

    Args:
        first: The number of the first one.
        count: How many.

    Returns:
        Forty-character lower-case hashes.
    """
    return [f"{number:040x}" for number in range(first, first + count)]


# The 124 obligations of the day, by what the client says of their torrent.
_MET = _hashes(1000, 60)
_RUNNING = _hashes(2000, 34)
_GONE = _hashes(3000, 26)
_SANDBOX = _hashes(4000, 4)


def _held(info_hash: str, *, seeding_time_s: int, category: str | None = None) -> TorrentItem:
    """Build a torrent the client holds.

    Args:
        info_hash: Its hash.
        seeding_time_s: How long it has seeded.
        category: Its category; ``None`` is production's.

    Returns:
        The torrent.
    """
    return TorrentItem(
        hash=info_hash,
        name=f"Invented.Medium.{info_hash[-4:]}",
        size_bytes=1_000,
        progress=1.0,
        state="uploading",
        category=category,
        tags=[],
        ratio=0.0,
        seeding_time_s=seeding_time_s,
    )


class _Client:
    """A torrent client holding a mutable set of torrents.

    Attributes:
        items: The torrents it holds, by hash.
        calls: How many times it was asked.
    """

    def __init__(self, items: list[TorrentItem]) -> None:
        """Hold the torrents.

        Args:
            items: What the client holds.
        """
        self.items = {item.hash: item for item in items}
        self.calls = 0

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Answer the held torrents of those hashes.

        Args:
            hashes: The hashes asked for.

        Returns:
            The torrents.
        """
        self.calls += 1
        return [self.items[h] for h in sorted(hashes) if h in self.items]

    def get_completed(self) -> list[TorrentItem]:
        """Answer the complete torrents, as the upload sample asks them.

        Returns:
            The torrents.
        """
        return [item for item in self.items.values() if item.progress >= 1.0]


class _Tracker:
    """A tracker publishing a ratio under the default alert threshold.

    Attributes:
        calls: How many times its statistics were read.
    """

    def __init__(self) -> None:
        """Start never called."""
        self.calls = 0

    def search(self, query: str, media_type: object = None, year: int | None = None) -> list[Any]:
        """Find nothing.

        Args:
            query: Ignored.
            media_type: Ignored.
            year: Ignored.

        Returns:
            No result.
        """
        return []

    def account_stats(self) -> TrackerAccountStats:
        """Answer one statistics call.

        Returns:
            Invented figures.
        """
        self.calls += 1
        return TrackerAccountStats(
            provider="v3x",
            uploaded=ByteSize(1_000),
            downloaded=ByteSize(2_000),
            ratio=0.5,
            bonus=None,
            observed_at=float(_START),
        )


class _Heard:
    """Everything a sweep can say outward.

    Attributes:
        pushes: The push codes, one per device fan-out.
        stream: The live stream's entries.
    """

    def __init__(self) -> None:
        """Start with nothing heard."""
        self.pushes: list[str] = []
        self.stream: list[dict[str, str]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record one push.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            An empty report.
        """
        self.pushes.append(message.code)
        return DispatchReport()

    def xadd(self, stream: str, fields: dict[str, str], **options: Any) -> None:
        """Record one stream entry.

        Args:
            stream: Ignored.
            fields: The entry's fields.
            **options: Ignored.
        """
        self.stream.append(fields)

    def obligation_events(self) -> list[tuple[str, str]]:
        """Say which obligation events reached the stream.

        Returns:
            ``(event type, info hash)`` per entry.
        """
        return [
            (entry["type"], json.loads(entry["envelope"])["data"]["info_hash"])
            for entry in self.stream
            if entry["type"].startswith("SeedObligation")
        ]


class _World:
    """One production's stores, client and listeners, and the command over them.

    Attributes:
        config: The configuration, under production's scope.
        client: The torrent client.
        tracker: The one tracker.
        probe_client: Builds the client the health probe calls.
        heard: The push channel and the stream.
        store: The acquire store.
        now: The sweep's clock.
    """

    def __init__(self, config: Config, client: _Client, db_path: Path) -> None:
        """Hold the pieces.

        Args:
            config: The configuration.
            client: The torrent client.
            db_path: ``acquire.db``.
        """
        self.config = config
        self.client = client
        self.tracker = _Tracker()
        self.probe_client = MagicMock()
        self.heard = _Heard()
        self.store: ConcreteAcquireStore = build_acquire_store(AcquireConfig(db_path=db_path))
        self.now = _START

    def _context(self, *args: object, **kwargs: object) -> SimpleNamespace:
        """Stand in for the composition root: a fresh bus per command, the fakes behind it.

        Args:
            *args: Ignored.
            **kwargs: Ignored.

        Returns:
            The invocation's context.
        """
        registry = TrackerRegistry(trackers={"v3x": self.tracker}, priority=["v3x"], ranking=RankingConfig())
        return SimpleNamespace(
            torrent_client=self.client,
            acquire=SimpleNamespace(store=self.store, tracker_registry=registry, close=lambda: None),
            event_bus=EventBus(),
            tracker_health=MagicMock(),
            provider_registry=MagicMock(),
        )

    def sweep(self, *args: str) -> Result:
        """Run ``seed sweep``.

        Args:
            *args: Its options.

        Returns:
            The command's result.
        """
        import personalscraper.cli as _cli  # noqa: F401 — registers the command groups
        from personalscraper.cli_app import app

        settings = Settings(_env_file=None, fcm_service_account_file="/k/sa.json")  # type: ignore[call-arg]
        with ExitStack() as stack:
            stack.enter_context(patch("personalscraper.conf.loader.load_config", return_value=self.config))
            stack.enter_context(patch("personalscraper.commands.seed.cli_helpers.get_settings", return_value=settings))
            stack.enter_context(patch("personalscraper.app.composition.build_app_context", self._context))
            stack.enter_context(patch("personalscraper.commands.seed.build_tracker_client", self.probe_client))
            stack.enter_context(patch.object(RedisEventPublisher, "_get_redis", return_value=self.heard))
            return runner.invoke(app, ["seed", "sweep", *args], obj=AppCtx(config=self.config, config_override=None))

    def rows(self) -> dict[str, sqlite3.Row]:
        """Read every obligation back.

        Returns:
            The rows by info hash.
        """
        conn = sqlite3.connect(self.config.acquire.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return {row["info_hash"]: row for row in conn.execute("SELECT * FROM seed_obligation")}
        finally:
            conn.close()


@pytest.fixture
def world(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    """Yield a production holding the 124 obligations, one admin to push to and a fake clock."""
    db_path = tmp_path / "acquire.db"
    config = make_test_config_with_db(test_config, make_synthetic_db(tmp_path)).model_copy(
        update={
            "acquire": test_config.acquire.model_copy(update={"db_path": db_path}),
            "torrent": PRODUCTION_TORRENT_CONFIG,
            # c411 declares its economy (disabled: no client is built for it): the rows it is owed
            # record no rule (written before migration 041), so the job must hand the sweep the
            # trackers' economies to meet them (round 1, finding 1).
            "tracker": TrackerConfig(
                providers={
                    "v3x": TrackerProviderConfig(enabled=True),
                    "c411": TrackerProviderConfig(
                        enabled=False,
                        economy=TrackerEconomyConfig(target_ratio=2.0, min_seed_time=_FLOOR_S, min_ratio=1.0),
                    ),
                },
                priority=["v3x"],
            ),
            "web": test_config.web.model_copy(update={"enabled": True}),
        }
    )
    monkeypatch.setenv("V3X_API_KEY", "fake-key")
    app_store = build_app_store(config)
    app_store.accounts.insert_account(
        Account(
            id="account-admin",
            name="admin",
            email="admin@example.org",
            avatar="",
            role_id=SYSTEM_ROLE_ID,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.FR,
        )
    )
    app_store.close()
    client = _Client(
        [_held(h, seeding_time_s=_FLOOR_S) for h in _MET]
        + [_held(h, seeding_time_s=60) for h in _RUNNING]
        # Met by its own figures, so a sweep that judged it would say so.
        + [_held(h, seeding_time_s=_FLOOR_S, category="tm-preprod") for h in _SANDBOX]
    )
    made = _World(config, client, db_path)
    for info_hash in _MET + _RUNNING + _GONE + _SANDBOX:
        made.store.seed.add(SeedObligation(info_hash, "c411", _FLOOR_S, 1.0, 5))
    monkeypatch.setattr(wiring, "build_push_channel", lambda subscriptions, service_account_file: made.heard)
    monkeypatch.setattr(seed_sweep_job, "time", SimpleNamespace(time=lambda: float(made.now)))
    try:
        yield made
    finally:
        made.store.close()


def _two_silent_passes(world: _World) -> None:
    """Run the day's two silent passes, 30 minutes apart.

    Args:
        world: The production.
    """
    for _pass in range(2):
        result = world.sweep("--silent")
        assert result.exit_code == 0, result.output
        world.now += _HALF_HOUR


def test_two_silent_passes_close_the_right_obligations_and_announce_nothing(world: _World) -> None:
    """Met ones are stamped, gone ones released, none breached, a sandbox's left alone, nothing said."""
    _two_silent_passes(world)

    rows = world.rows()
    assert len(rows) == 124
    assert {h for h, row in rows.items() if row["satisfied_at"] is not None} == set(_MET)
    assert {h for h, row in rows.items() if row["released_at"] is not None} == set(_GONE)
    assert {rows[h]["released_by"] for h in _GONE} == {"goneFromClient"}
    assert {row["breached_at"] for row in rows.values()} == {None}
    for info_hash in _SANDBOX:
        judged = ("satisfied_at", "released_at", "absent_since", "observed_at")
        assert [rows[info_hash][column] for column in judged] == [None] * len(judged)
    assert world.heard.pushes == []
    assert world.heard.stream == []


def test_the_normal_sweep_after_them_announces_only_what_changed_since(world: _World) -> None:
    """One torrent reaches its floor and one leaves after the silent passes: those two are all it says."""
    _two_silent_passes(world)
    reached, left = _RUNNING[0], _RUNNING[1]
    world.client.items[reached] = _held(reached, seeding_time_s=_FLOOR_S)
    del world.client.items[left]

    for _pass in range(2):
        result = world.sweep()
        assert result.exit_code == 0, result.output
        world.now += _HALF_HOUR

    assert world.heard.obligation_events() == [("SeedObligationSatisfied", reached), ("SeedObligationReleased", left)]
    assert [code for code in world.heard.pushes if code.startswith("obligation.")] == [
        "obligation.met.seed_time",
        "obligation.released.gone_from_client",
    ]


def test_a_silent_pass_reads_no_tracker_so_the_normal_sweep_still_raises_the_ratio_alert(world: _World) -> None:
    """A ratio alert marks itself told when raised: raised on a deaf bus, it would be lost."""
    _two_silent_passes(world)
    assert world.tracker.calls == 0

    result = world.sweep()

    assert result.exit_code == 0, result.output
    assert world.tracker.calls == 1
    assert "tracker.ratio_low" in world.heard.pushes


def test_a_silent_pass_probes_no_tracker(world: _World) -> None:
    """The probe builds a client of its own: a switch-off raised on a deaf bus would be lost."""
    _two_silent_passes(world)

    world.probe_client.assert_not_called()


def _hold_lease(config: Config, *, expires_in: float) -> None:
    """Write a supervisor's lease held by this very process.

    Args:
        config: The configuration.
        expires_in: Seconds from now until it lapses; negative for a lapsed one.
    """
    app_store = build_app_store(config)
    taken = app_store.lease.claim(os.getpid(), socket.gethostname(), time.time(), expires_in, lambda pid: True)
    assert taken is not None
    app_store.close()


def _assert_refused(world: _World, result: Result, *, journal_readable: bool = True) -> None:
    """Assert a refusal: exit 2, the client never asked, no obligation written, no run row.

    Args:
        world: The production.
        result: The command's result.
        journal_readable: ``False`` when ``app.db``, which holds the run rows, is itself the unreadable
            file: no row can be counted in it.
    """
    assert result.exit_code == 2, result.output
    assert world.client.calls == 0
    assert {row["satisfied_at"] for row in world.rows().values()} == {None}
    if not journal_readable:
        return
    conn = sqlite3.connect(world.config.app_db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM pipeline_run").fetchone() == (0,)
    finally:
        conn.close()


def test_a_silent_sweep_is_refused_while_a_supervisor_holds_its_lease(world: _World) -> None:
    """The supervisor's own sweep would speak over the same obligations."""
    _hold_lease(world.config, expires_in=600)

    result = world.sweep("--silent")

    _assert_refused(world, result)
    assert "supervisor" in result.output


def test_a_silent_sweep_is_refused_when_the_lease_cannot_be_read(world: _World) -> None:
    """An unreadable ``app.db`` answers neither way, so nothing is swept."""
    app_db = store_path(world.config.paths.data_dir, StoreName.APP)
    for sidecar in (app_db.with_name(app_db.name + "-wal"), app_db.with_name(app_db.name + "-shm")):
        sidecar.unlink(missing_ok=True)
    app_db.write_bytes(b"not a database" * 100)

    result = world.sweep("--silent")

    _assert_refused(world, result, journal_readable=False)


def test_a_lapsed_lease_does_not_refuse_a_silent_sweep(world: _World) -> None:
    """A supervisor that stopped renewing no longer holds it."""
    _hold_lease(world.config, expires_in=-1)

    result = world.sweep("--silent")

    assert result.exit_code == 0, result.output
    # Once to know whether a store never swept can trust the client, once to sweep.
    assert world.client.calls == 2


def test_the_normal_sweep_is_not_refused_by_a_live_lease(world: _World) -> None:
    """Only the silent one asks: the hourly sweep is unchanged."""
    _hold_lease(world.config, expires_in=600)

    result = world.sweep()

    assert result.exit_code == 0, result.output
    assert {h for h, row in world.rows().items() if row["satisfied_at"] is not None} == set(_MET)


def test_the_option_is_in_the_help(monkeypatch: pytest.MonkeyPatch) -> None:
    """``seed sweep --help`` names ``--silent``."""
    import personalscraper.cli as _cli  # noqa: F401 — registers the command groups
    from personalscraper.cli_app import app

    monkeypatch.setenv("COLUMNS", "200")

    result = runner.invoke(app, ["seed", "sweep", "--help"], color=False)

    assert result.exit_code == 0, result.output
    assert "--silent" in result.output


def test_every_pass_keeps_what_each_torrent_sent_and_touches_no_obligation(world: _World) -> None:
    """The yield's sample: this environment's complete torrents alone, a silent pass included (ratio module)."""
    sent, unsaid, partial, sandbox = _RUNNING[0], _RUNNING[1], _RUNNING[2], _SANDBOX[0]
    items = world.client.items
    items[sent] = dataclasses.replace(items[sent], uploaded_bytes=700)
    items[partial] = dataclasses.replace(items[partial], uploaded_bytes=5, progress=0.5)
    items[sandbox] = dataclasses.replace(items[sandbox], uploaded_bytes=9)
    before = {h: dict(row) for h, row in world.rows().items()}

    assert world.sweep("--silent").exit_code == 0

    # ``unsaid`` states no counter: no row, never a zero.
    assert items[unsaid].uploaded_bytes is None
    [(kept, days)] = world.store.torrent_uploads.all()
    assert (kept.reading.info_hash, kept.uploaded_bytes, len(days)) == (sent, 700, 1)
    after = {h: dict(row) for h, row in world.rows().items()}
    judged = ("satisfied_at", "breached_at", "released_at")
    assert [after[sent][one] for one in judged] == [before[sent][one] for one in judged]


def test_a_sample_that_cannot_be_kept_leaves_the_sweep_as_it_is(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The sample is a side job: the obligations are settled and the pass succeeds."""
    monkeypatch.setattr(world.store.torrent_uploads, "sample", MagicMock(side_effect=sqlite3.OperationalError("full")))

    result = world.sweep("--silent")

    assert result.exit_code == 0, result.output
    assert {h for h, row in world.rows().items() if row["satisfied_at"] is not None} == set(_MET)
