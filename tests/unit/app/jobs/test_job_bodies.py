"""The eight job bodies of ``app/jobs``, each called without Typer: its code and its counts.

No test here reaches a real PM2, provider, torrent client or push channel: the boundary, the
clients and ``subprocess.run`` are fakes, and every store lives under ``tmp_path``.
"""

from __future__ import annotations

import ast
import json
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.catalogue import CatalogueRefreshReport
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.preprod_purge import PurgeDecision, PurgeVerdict
from personalscraper.acquire.store import build_acquire_store
from personalscraper.acquire.suggestions_refresh import SuggestionsRefreshReport
from personalscraper.app.accounts.model import Account
from personalscraper.app.jobs import backfill_ids, catalogue, health_check, index, seed_purge, seed_sweep, suggestions
from personalscraper.app.notifications.wiring import AttachedRelay
from personalscraper.app.store.store import build_app_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import Event, EventBus, current_correlation_id
from personalscraper.indexer.events import DiskFullWarning
from personalscraper.indexer.scanner._modes.backfill_ids import BackfillStats
from personalscraper.push.store import STALE_AFTER_SECONDS

_JOBS_DIR = Path(health_check.__file__).parent


class _Row:
    """Records what a body writes on its run row."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.counts: list[dict[str, int]] = []

    def record_counts(self, counts: dict[str, int]) -> None:
        """Keep one recorded result.

        Args:
            counts: The counters.
        """
        self.counts.append(counts)


def _boundary(context: SimpleNamespace, asked: list[bool] | None = None) -> Callable[..., Any]:
    """A step boundary yielding *context*.

    Args:
        context: What the boundary yields.
        asked: Collects each ``build_torrent_client`` asked for.

    Returns:
        The boundary.
    """

    @contextmanager
    def boundary(
        _config: object, _settings: object, *, build_torrent_client: bool = False, trial: bool = False
    ) -> Iterator[Any]:
        if asked is not None:
            asked.append(build_torrent_client)
        yield context

    return boundary


def _warning() -> DiskFullWarning:
    """Any event, to see which bus it reaches."""
    return DiskFullWarning(disk_path=Path("/disk"), free_bytes=1, threshold_bytes=2)


def test_app_jobs_imports_nothing_from_commands() -> None:
    """A job body is the command's callee, never its caller."""
    imported: list[str] = []
    for module in sorted(_JOBS_DIR.glob("*.py")):
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
                imported.extend(f"{node.module}.{alias.name}" for alias in node.names)
            elif isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
    assert imported
    assert [name for name in imported if name.startswith("personalscraper.commands")] == []


@pytest.mark.parametrize(("mode", "code"), [("full", 0), ("enrich", 3)])
def test_index_gives_the_scans_code_and_no_counts(test_config: Config, mode: str, code: int) -> None:
    """The two index jobs run the scan on the caller's bus, a correlation id bound for its length."""
    bus = EventBus()
    seen: dict[str, Any] = {}

    def scan(**kwargs: Any) -> int:
        seen.update(kwargs, correlation_id=current_correlation_id.get())
        return code

    row = _Row()
    with (
        patch("personalscraper.indexer.cli.library_index_command", scan),
        patch("personalscraper.app.notifications.wiring.attach_push_relay", return_value=AttachedRelay(None)),
    ):
        result = index.run(test_config, MagicMock(), event_bus=bus, row=row, mode=mode)

    assert (result.code, result.counts) == (code, {})
    assert (seen["mode"], seen["event_bus"]) == (mode, bus)
    assert seen["correlation_id"] is not None
    assert current_correlation_id.get() is None
    assert row.counts == []


def test_a_stop_while_the_pushes_of_a_scan_are_sent_resets_its_id(test_config: Config) -> None:
    """The next work of the process would else carry the id of a scan that is over."""
    relay = MagicMock()
    relay.close.side_effect = KeyboardInterrupt
    try:
        with (
            patch("personalscraper.indexer.cli.library_index_command", return_value=0),
            patch("personalscraper.app.notifications.wiring.attach_push_relay", return_value=relay),
            pytest.raises(KeyboardInterrupt),
        ):
            index.run(test_config, MagicMock(), event_bus=EventBus(), row=_Row())

        assert current_correlation_id.get() is None
    finally:
        current_correlation_id.set(None)


def test_backfill_ids_gives_its_counts(test_config: Config, tmp_path: Path) -> None:
    """The pass's figures come back, and go on the row the caller passes."""
    test_config.indexer.db_path = tmp_path / "library.db"
    context = SimpleNamespace(event_bus=EventBus(), provider_registry=MagicMock())
    stats = BackfillStats(items_scanned=5, items_updated=2, items_skipped=3, ids_added_count=4)
    row = _Row()
    heard: list[Event] = []
    bus = EventBus()
    bus.subscribe(Event, heard.append)

    def driver(_conn: object, **kwargs: Any) -> BackfillStats:
        kwargs["event_bus"].emit(_warning())
        return stats

    with (
        patch("personalscraper.app.composition.build_app_context", return_value=context),
        patch("personalscraper.indexer.db.open_db"),
        patch("personalscraper.indexer.db.apply_migrations"),
        patch("personalscraper.indexer.scanner._modes.backfill_ids.run_backfill_ids", driver),
        patch("personalscraper.app.notifications.wiring.attach_push_relay", return_value=AttachedRelay(None)),
    ):
        result = backfill_ids.run(test_config, MagicMock(), event_bus=bus, row=row)

    counts = {
        "items_scanned": 5,
        "items_updated": 2,
        "items_skipped": 3,
        "items_failed": 0,
        "ids_added_count": 4,
        "ratings_added_count": 0,
    }
    assert (result.code, result.counts) == (0, counts)
    assert row.counts == [counts]
    assert [type(event) for event in heard] == [DiskFullWarning]


def test_a_stop_while_the_pushes_of_a_backfill_are_sent_closes_its_index(test_config: Config, tmp_path: Path) -> None:
    """A connection left open keeps the index's write lock from the next writer of the process."""
    test_config.indexer.db_path = tmp_path / "library.db"
    relay = MagicMock()
    relay.close.side_effect = KeyboardInterrupt
    context = SimpleNamespace(event_bus=EventBus(), provider_registry=MagicMock())
    with (
        patch("personalscraper.app.composition.build_app_context", return_value=context),
        patch("personalscraper.indexer.db.open_db") as opened,
        patch("personalscraper.indexer.db.apply_migrations"),
        patch("personalscraper.indexer.scanner._modes.backfill_ids.run_backfill_ids", return_value=BackfillStats()),
        patch("personalscraper.app.notifications.wiring.attach_push_relay", return_value=relay),
        pytest.raises(KeyboardInterrupt),
    ):
        backfill_ids.run(test_config, MagicMock(), event_bus=EventBus(), row=None)

    opened.return_value.close.assert_called_once()


def test_backfill_ids_without_an_index_gives_1(test_config: Config) -> None:
    """No ``indexer.db_path``: nothing is built."""
    test_config.indexer.db_path = None
    with patch("personalscraper.app.composition.build_app_context") as build:
        result = backfill_ids.run(test_config, MagicMock(), event_bus=EventBus(), row=None)
    assert (result.code, result.counts) == (1, {})
    build.assert_not_called()


def test_suggestions_gives_its_counts(test_config: Config, tmp_path: Path) -> None:
    """The refresh's report comes back as counts, with no provider said once; no provider listed still succeeds."""
    test_config.acquire.db_path = tmp_path / "acquire.db"
    test_config.indexer.db_path = tmp_path / "library.db"
    registry = MagicMock()
    registry.providers_for.return_value = []
    index_reader = MagicMock()
    index_reader.reader.return_value = nullcontext(SimpleNamespace(live_items=lambda: []))
    row, warnings, reports = _Row(), [], []

    result = suggestions.run(
        test_config,
        MagicMock(),
        event_bus=EventBus(),
        row=row,
        step_boundary=_boundary(SimpleNamespace(provider_registry=registry, event_bus=EventBus())),
        index_factory=lambda _path: index_reader,
        on_warning=warnings.append,
        on_report=reports.append,
    )

    counts = {"asked": 0, "failed": 0, "stored": 0, "remaining": 0, "fresh": 0, "details_remaining": 0}
    counts |= {"withdrawn": 0, "synopses_stored": 0, "synopses_remaining": 0}
    assert (result.code, result.counts) == (0, counts)
    assert row.counts == [counts]
    assert len(warnings) == 1
    assert reports == [{**counts, "fresh": False}]
    # Every figure the run gives has its word on the page, in both languages.
    for language in ("fr", "en"):
        words = json.loads(Path(f"webui/design/src/i18n/{language}.json").read_text(encoding="utf-8"))
        told = words["screens"]["run"]["count"]
        assert [key for key in ("withdrawn",) if key not in told and f"{key}_other" not in told] == []


@pytest.mark.parametrize(
    ("report", "code"),
    [
        (SuggestionsRefreshReport(failed=4), 1),
        (SuggestionsRefreshReport(fresh=True), 0),
        (SuggestionsRefreshReport(asked=1, failed=3, stored=2), 0),
    ],
    ids=["every-call-failed", "deck-fresh", "one-call-answered"],
)
def test_suggestions_fails_only_when_no_call_answered(
    test_config: Config, tmp_path: Path, report: SuggestionsRefreshReport, code: int
) -> None:
    """Every call refused or unreachable settles the run failed, its counts kept; a fresh deck or one answer does not.

    Args:
        test_config: The suite's configuration.
        tmp_path: The test's directory.
        report: What the refresh came to.
        code: The job's code for it.
    """
    test_config.acquire.db_path = tmp_path / "acquire.db"
    test_config.indexer.db_path = tmp_path / "library.db"
    registry = MagicMock()
    registry.providers_for.return_value = [MagicMock()]
    index_reader = MagicMock()
    index_reader.reader.return_value = nullcontext(SimpleNamespace(live_items=lambda: []))

    with patch.object(suggestions, "refresh_suggestions", return_value=report):
        result = suggestions.run(
            test_config,
            MagicMock(),
            event_bus=EventBus(),
            row=None,
            step_boundary=_boundary(SimpleNamespace(provider_registry=registry, event_bus=EventBus())),
            index_factory=lambda _path: index_reader,
        )

    assert result.code == code
    assert result.counts["failed"] == report.failed


def test_catalogue_gives_its_counts(test_config: Config, tmp_path: Path) -> None:
    """The refresh's report comes back as counts; the bound reaches it."""
    test_config.acquire.db_path = tmp_path / "acquire.db"
    test_config.indexer.db_path = tmp_path / "library.db"
    (tmp_path / "library.db").touch()
    refresh = MagicMock(return_value=CatalogueRefreshReport(refreshed=2, failed=1, skipped=0, remaining=4))
    row = _Row()

    result = catalogue.run(
        test_config,
        MagicMock(),
        event_bus=EventBus(),
        row=row,
        max_shows=7,
        step_boundary=_boundary(SimpleNamespace(provider_registry=MagicMock(), event_bus=EventBus())),
        refresh=refresh,
    )

    counts = {"refreshed": 2, "failed": 1, "skipped": 0, "remaining": 4}
    assert (result.code, result.counts) == (0, counts)
    assert row.counts == [counts]
    assert refresh.call_args.kwargs["max_shows"] == 7


@pytest.mark.parametrize("job", [suggestions, catalogue])
def test_a_job_without_its_stores_gives_1(test_config: Config, job: Any) -> None:
    """No ``acquire.db_path``: code 1, no boundary opened."""
    test_config.acquire.db_path = None
    asked: list[bool] = []

    result = job.run(
        test_config,
        MagicMock(),
        event_bus=EventBus(),
        row=None,
        step_boundary=_boundary(SimpleNamespace(), asked),
    )

    assert (result.code, result.counts, asked) == (1, {}, [])


@pytest.mark.usefixtures("library_disks_mounted")
def test_health_check_healthy_gives_0(test_config: Config, tmp_path: Path) -> None:
    """Nothing found: code 0, no anomaly counted."""
    supervisor = {"name": "torrentmate-supervisor", "pid": 1, "pm2_env": {"status": "online"}}
    jlist = MagicMock(stdout=json.dumps([supervisor]))
    row, reports = _Row(), []
    with patch("subprocess.run", return_value=jlist), patch.object(health_check, "LOGS_DIR", tmp_path):
        result = health_check.run(
            test_config, None, event_bus=EventBus(), row=row, no_alert=True, on_report=reports.append
        )
    assert (result.code, result.counts) == (0, {"anomalies": 0})
    assert row.counts == [{"anomalies": 0}]
    assert reports == [[]]


@pytest.mark.usefixtures("library_disks_mounted")
def test_health_check_revokes_the_devices_unseen_for_270_days(test_config: Config, tmp_path: Path) -> None:
    """The scheduled job retires the expired token, keeps the live one, and calls neither an anomaly."""
    now = time.time()
    store = build_app_store(test_config)
    try:
        store.accounts.insert_account(
            Account(
                id="alice",
                name="alice",
                email="alice@example.org",
                avatar="",
                role_id="local-guest",
                password_hash=None,
                created_at=0.0,
                updated_at=0.0,
            )
        )
        for token, seen in (("expired", now - STALE_AFTER_SECONDS - 60), ("fresh", now - STALE_AFTER_SECONDS + 3600)):
            store.push.upsert(account_id="alice", token=token, platform="android", user_agent=None, now=seen)
    finally:
        store.close()

    supervisor = {"name": "torrentmate-supervisor", "pid": 1, "pm2_env": {"status": "online"}}
    with (
        patch("subprocess.run", return_value=MagicMock(stdout=json.dumps([supervisor]))),
        patch.object(health_check, "LOGS_DIR", tmp_path),
    ):
        result = health_check.run(test_config, None, event_bus=EventBus(), row=None, no_alert=True)

    assert (result.code, result.counts) == (0, {"anomalies": 0})
    store = build_app_store(test_config)
    try:
        assert [device.token for device in store.push.live_for("alice")] == ["fresh"]
    finally:
        store.close()


@pytest.mark.usefixtures("library_disks_mounted")
def test_health_check_with_a_dead_daemon_gives_1(test_config: Config, tmp_path: Path) -> None:
    """One finding: code 1, one anomaly counted, its line reported."""
    reports: list[list[str]] = []
    with patch("subprocess.run", return_value=MagicMock(stdout="[]")), patch.object(health_check, "LOGS_DIR", tmp_path):
        result = health_check.run(
            test_config, None, event_bus=EventBus(), row=None, no_alert=True, on_report=reports.append
        )
    assert (result.code, result.counts) == (1, {"anomalies": 1})
    assert "not known to the service manager" in reports[0][0]


def _sweep_context(tmp_path: Path, client: object) -> SimpleNamespace:
    """A sweep's context over a real tmp ``acquire.db`` holding one obligation.

    Args:
        tmp_path: Where the store lives.
        client: The torrent client, or ``None``.

    Returns:
        The context.
    """
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    store.seed.add(SeedObligation("aaaa", "c411", 3600, 1.0, 5))
    return SimpleNamespace(torrent_client=client, acquire=SimpleNamespace(store=store), event_bus=EventBus())


def test_seed_sweep_gives_its_counts_and_its_events_reach_the_callers_bus(test_config: Config, tmp_path: Path) -> None:
    """The sweep's four figures come back; what its bus carries is heard on the caller's."""
    client = MagicMock()
    client.get_by_hashes.return_value = []
    context = _sweep_context(tmp_path, client)
    context.acquire.store.mark_compared()  # a store swept before, as on any day but the first
    asked: list[bool] = []
    heard: list[Event] = []
    bus = EventBus()
    bus.subscribe(Event, heard.append)
    row, reports = _Row(), []
    try:
        result = seed_sweep.run(
            test_config,
            MagicMock(),
            event_bus=bus,
            row=row,
            step_boundary=_boundary(context, asked),
            attach_relay=lambda *_a, **_k: AttachedRelay(None),
            poll=lambda *_a: {"observed": 1},
            probe=lambda _config, _store, source: source.emit(_warning()),
            on_report=reports.append,
        )
    finally:
        context.acquire.store.close()

    counts = {
        "open": 1,
        "satisfied": 0,
        "marked_absent": 1,
        "released": 0,
        "backfilled": 0,
        "written_absent": 0,
        "backfill_skipped": 0,
        "backfill_error": 0,
        "files_unknown": 0,
    }
    assert (result.code, result.counts) == (0, counts)
    assert row.counts == [counts]
    assert reports == [{**counts, "client_error": False, "observed": 1}]
    assert asked == [True]
    assert [type(event) for event in heard] == [DiskFullWarning]


def test_seed_sweep_without_a_client_gives_1(test_config: Config, tmp_path: Path) -> None:
    """Not configured: code 1, the refusal said, nothing recorded."""
    context = _sweep_context(tmp_path, None)
    row, refusals = _Row(), []
    try:
        result = seed_sweep.run(
            test_config,
            MagicMock(),
            event_bus=EventBus(),
            row=row,
            step_boundary=_boundary(context),
            attach_relay=lambda *_a, **_k: AttachedRelay(None),
            on_refusal=refusals.append,
        )
    finally:
        context.acquire.store.close()
    assert (result.code, result.counts, row.counts, len(refusals)) == (1, {}, [], 1)


def test_a_boundary_job_called_bare_opens_the_commands_boundary(test_config: Config, tmp_path: Path) -> None:
    """The contract's four arguments are enough: the boundary defaults to ``per_step_boundary``."""
    context = _sweep_context(tmp_path, None)
    try:
        with patch("personalscraper.cli_helpers.per_step_boundary", _boundary(context)):
            result = seed_sweep.run(test_config, MagicMock(), event_bus=EventBus(), row=None)
    finally:
        context.acquire.store.close()
    assert result.code == 1


def test_seed_purge_gives_its_counts(test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On the preprod the purged and kept figures come back."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    journal = tmp_path / "app-staging.db"
    ensure_app_schema(journal)
    decisions = [
        PurgeDecision("aaaa", "Release.A", PurgeVerdict.PURGED, 1),
        PurgeDecision("bbbb", "Release.B", PurgeVerdict.KEPT_UNKNOWN, None),
    ]
    context = SimpleNamespace(
        torrent_client=MagicMock(), acquire=SimpleNamespace(store=MagicMock()), event_bus=EventBus()
    )
    row = _Row()

    result = seed_purge.run(
        test_config,
        MagicMock(),
        event_bus=EventBus(),
        row=row,
        step_boundary=_boundary(context),
        purge=MagicMock(return_value=decisions),
        resolve_store=lambda *_a: journal,
    )

    assert (result.code, result.counts) == (0, {"purged": 1, "kept": 1})
    assert row.counts == [{"purged": 1, "kept": 1}]


def test_seed_purge_outside_the_preprod_gives_2(
    test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refused before any client, its journal present: no boundary opened, nothing purged."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    journal = tmp_path / "app.db"
    ensure_app_schema(journal)
    asked: list[bool] = []
    purge, refusals = MagicMock(), []

    result = seed_purge.run(
        test_config,
        MagicMock(),
        event_bus=EventBus(),
        row=None,
        step_boundary=_boundary(SimpleNamespace(), asked),
        purge=purge,
        resolve_store=lambda *_a: journal,
        on_refusal=refusals.append,
    )

    assert (result.code, result.counts, asked, len(refusals)) == (2, {}, [], 1)
    purge.assert_not_called()


@pytest.mark.usefixtures("library_disks_mounted")
def test_a_health_check_that_found_something_says_what(test_config: Config, tmp_path: Path) -> None:
    """A dead daemon and error lines in the log: the result carries the code, the facts and the anomaly lines."""
    stamp = datetime.now().isoformat()
    (tmp_path / "personalscraper.json").write_text(
        "".join(json.dumps({"level": "error", "event": f"boom_{n}", "timestamp": stamp}) + "\n" for n in range(3))
    )
    with patch("subprocess.run", return_value=MagicMock(stdout="[]")), patch.object(health_check, "LOGS_DIR", tmp_path):
        result = health_check.run(test_config, None, event_bus=EventBus(), row=None, no_alert=True)

    assert result.code == 1
    assert result.error_code == "health_anomalies"
    assert result.error_params == {"count": 2, "services": "torrentmate-supervisor", "log_errors": 3}
    assert result.error is not None
    assert "torrentmate-supervisor: not known to the service manager" in result.error
    assert "3 error log line(s)" in result.error


def test_an_index_scan_that_did_not_read_everything_is_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scan's exit 4 is its word for « incomplete », which the job hands on."""
    from personalscraper.indexer import cli as indexer_cli

    monkeypatch.setattr(indexer_cli, "library_index_command", lambda **_kwargs: 4)

    result = index.run(None, None, event_bus=EventBus(), row=None)

    assert (result.code, result.incomplete) == (4, True)
