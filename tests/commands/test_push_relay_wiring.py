"""Each process whose bus carries a system event has one push relay on it, never two (K5 P22a).

Every test runs one process's entry point over a context of its own, has a service's breaker open on the context's
bus while the process works, and reads what the channel was asked to send: one push where the process attaches a
relay, none after the process is done (the relay was closed).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.composition import build_app_services
from personalscraper.app.notifications import wiring
from personalscraper.app.store.store import build_app_store
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind
from personalscraper.app.tunnels.kernels import open_engine_kernels
from personalscraper.cli import app as cli_app
from personalscraper.cli_helpers import per_step_boundary
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.circuit import CircuitBreakerOpened
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport

_BUILD = "personalscraper.app.composition.build_app_context"


class _OpenedError(Exception):
    """A process was opened: the test read what it came for."""


class _Push:
    """Records the code of each fan-out.

    Attributes:
        codes: One code per call.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.codes: list[str] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            An empty report.
        """
        self.codes.append(message.code)
        return DispatchReport()


@pytest.fixture
def push(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> _Push:
    """Give the environment one Admin account, and a fake channel where every relay takes its own.

    Args:
        test_config: The synthetic configuration.
        monkeypatch: To replace the channel.

    Returns:
        The fake.
    """
    store = build_app_store(test_config)
    store.accounts.insert_account(
        Account(
            id="account-admin",
            name="admin",
            email="admin@example.org",
            avatar="",
            role_id=SYSTEM_ROLE_ID,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.EN,
        )
    )
    store.close()
    fake = _Push()
    monkeypatch.setattr(wiring, "push_channel_of", lambda store, service_account_file, memory: fake)
    return fake


def _context() -> MagicMock:
    """An application context with a bus of its own and no torrent client.

    Returns:
        The context.
    """
    return MagicMock(event_bus=EventBus(), torrent_client=None)


def _trip(bus: EventBus, service: str = "tmdb") -> None:
    """Open a service's breaker on a bus.

    Args:
        bus: The bus.
        service: The breaker's name.
    """
    bus.emit(
        CircuitBreakerOpened(breaker=service, failure_count=5, last_error_class="Timeout", last_error_message="none")
    )


@pytest.fixture
def loaded(test_config: Config) -> Iterator[Config]:
    """Have the CLI load the synthetic configuration.

    Args:
        test_config: The synthetic configuration.

    Yields:
        It.
    """
    with (
        patch("personalscraper.conf.loader.resolve_config_path", return_value=test_config.paths.data_dir / "c.json5"),
        patch("personalscraper.conf.loader.load_config", return_value=test_config),
        patch("personalscraper.cli.configure_logging"),
    ):
        yield test_config


def _invoke(args: list[str]) -> None:
    """Run the CLI and require its success.

    Args:
        args: The command line.
    """
    from tests.conftest import make_cli_runner

    runner: CliRunner = make_cli_runner()
    result = runner.invoke(cli_app, args)
    assert result.exit_code == 0, result.output


def test_a_one_shot_commands_boundary_pushes_what_its_bus_carries(test_config: Config, push: _Push) -> None:
    """``per_step_boundary`` (grab, search, follow, the step commands, rescrape…): attached, then closed."""
    context = _context()
    with patch(_BUILD, return_value=context), per_step_boundary(test_config, Settings()):
        _trip(context.event_bus)
    _trip(context.event_bus, "after")

    assert push.codes == ["system.service_down"]


def test_a_dry_run_pushes_nothing(test_config: Config, push: _Push) -> None:
    """The rehearsal of the switchover ran ``grab --dry-run``: a tracker that did not answer was pushed to phones."""
    from personalscraper.trailers.cli import _trailers_boundary

    context = _context()
    with patch(_BUILD, return_value=context), per_step_boundary(test_config, Settings(), trial=True):
        _trip(context.event_bus)
    with (
        patch("personalscraper.trailers.cli.build_app_context", return_value=context),
        _trailers_boundary(test_config, trial=True),
    ):
        _trip(context.event_bus, "trailers_youtube")

    assert push.codes == []


@pytest.mark.parametrize(
    "args",
    [
        ["grab", "--dry-run"],
        ["search", "--dry-run"],
        ["follow", "detect", "--dry-run"],
        ["follow", "backfill-metadata", "--dry-run"],
        ["library-clean"],
        ["library-rescrape", "--dry-run"],
        ["ingest", "--dry-run"],
        ["library-repair", "--dry-run"],
        ["trailers", "download", "--dry-run"],
        ["trailers", "purge", "--dry-run"],
    ],
    ids=" ".join,
)
def test_every_dry_run_opens_its_process_as_a_trial(loaded: Config, args: list[str]) -> None:
    """Each command that can be tried says so to the boundary, which then attaches no push."""
    seen: list[object] = []

    def boundary(*_args: object, **kwargs: object) -> object:
        """Note how the process is opened, and stop there."""
        seen.append(kwargs.get("trial"))
        raise _OpenedError

    names = [
        "personalscraper.cli_helpers.per_step_boundary",
        "personalscraper.cli_helpers.boundary.per_step_boundary",
        *(f"personalscraper.commands.{one}.per_step_boundary" for one in ("grab", "search", "follow")),
        "personalscraper.trailers.cli._trailers_boundary",
    ]
    with ExitStack() as stack:
        for name in names:
            stack.enter_context(patch(name, boundary))
        CliRunner().invoke(cli_app, args)

    assert seen == [True]


def test_the_acquisition_worker_pushes_once(test_config: Config, push: _Push) -> None:
    """``open_engine`` attaches its own relay over the boundary's: one listens, not two."""
    context = _context()
    with (
        patch(_BUILD, return_value=context),
        worker.open_engine(test_config, Settings(), AcquisitionJob(JobKind.DETECT)),
    ):
        _trip(context.event_bus)

    assert push.codes == ["system.service_down"]


def test_the_tunnel_kernels_push_once(test_config: Config, push: _Push) -> None:
    """``open_engine_kernels`` attaches its own relay over the boundary's: one listens, not two."""
    context = _context()
    with patch(_BUILD, return_value=context), open_engine_kernels(test_config, Settings()):
        _trip(context.event_bus)

    assert push.codes == ["system.service_down"]


def test_a_filing_cut_before_its_notice_was_sent_is_said_by_the_next_worker(
    test_config: Config, push: _Push, tmp_path: Any
) -> None:
    """The journey had saved its filed folder: its dispatch never runs again, and nobody was told. Once, no more."""
    from personalscraper.dispatch.commit_record import Commit, Filing

    dest = tmp_path / "disk" / "shows" / "Silo (2023)"
    dest.mkdir(parents=True)
    cut = Filing(test_config.paths.data_dir, "tunnel-1")
    cut.say(is_show=True, action="merged", adds_media=True, arriving=((1, 2),), category="tv_shows")
    cut.write(Commit("merge", tmp_path / "staging" / dest.name, dest, tmp_path / "disk" / ".stage", None, {}))
    cut.ending()
    cut.close()  # as its worker's death does
    saved: dict[str, str] = {}
    tunnels: Any = SimpleNamespace(get=lambda one: SimpleNamespace(filed_path=saved.get(one)))
    told: list[list[str]] = []
    for _ in range(3):
        with (
            patch(_BUILD, return_value=_context()),
            patch("personalscraper.dispatch.commit_record.is_mounted", return_value=True),
            open_engine_kernels(test_config, Settings(), filings=tunnels),
        ):
            pass
        told.append(list(push.codes))
        saved["tunnel-1"] = str(dest)  # left to its own dispatch until then

    assert told == [[], ["acquisition.arrived.filed_episode"], ["acquisition.arrived.filed_episode"]]


def test_a_journey_killed_after_its_filing_gives_exactly_one_notice(
    test_config: Config, push: _Push, tmp_path: Any
) -> None:
    """Its film was in the library, its staged folder gone, nothing saved nor said: said once, by whoever comes back."""
    from personalscraper.app.tunnels.model import Rung
    from personalscraper.dispatch.commit_record import Commit, Filing
    from tests.unit.app.tunnels.test_kernels import _tunnel

    disk = test_config.disks[0]
    dest = disk.path / "films" / "Inception (2010)"
    dest.mkdir(parents=True)
    (dest / "movie.mkv").write_bytes(b"film")
    medium = test_config.paths.staging_dir / "001-MOVIES" / dest.name
    cut = Filing(test_config.paths.data_dir, "tunnel-1")
    cut.say(is_show=False, disk=disk.id, category="movies", action="moved", adds_media=True, arriving=())
    cut.say(episodes_filed=(), kept_newer=(), specials_kept=(), supersedes=False)
    cut.write(Commit("new", medium, dest, disk.path / ".stage", None, {"movie.mkv": 4}))
    cut.close()  # as its worker's death does
    tunnel = _tunnel(None)
    tunnels: Any = SimpleNamespace(get=lambda _one: tunnel)
    told: list[list[str]] = []
    for execution in range(2):
        context = _context()
        context.config, context.settings = test_config, Settings()
        with (
            patch(_BUILD, return_value=context),
            patch("personalscraper.dispatch.commit_record.is_mounted", return_value=True),
            patch("personalscraper.app.tunnels.filed_index.settle_filing"),
            open_engine_kernels(test_config, Settings(), filings=tunnels) as kernels,
        ):
            if execution == 0:
                kernels[Rung.DISPATCH](tunnel, medium)
        told.append(list(push.codes))

    assert tunnel.filed_path == str(dest)
    assert told == [["acquisition.arrived.filed"], ["acquisition.arrived.filed"]]


@pytest.mark.parametrize(
    ("body", "closing", "saved", "left"),
    [
        (SystemExit, None, True, 0),
        (SystemExit, None, False, 1),
        (RuntimeError, None, False, 1),
        (None, KeyboardInterrupt, True, 1),
        (SystemExit, KeyboardInterrupt, True, 1),
        (None, RuntimeError, True, 1),
        (None, None, False, 1),
        (None, None, True, 0),
    ],
)
def test_the_record_of_a_filing_goes_only_once_it_was_told_and_saved(
    test_config: Config,
    tmp_path: Any,
    body: type[BaseException] | None,
    closing: type[BaseException] | None,
    saved: bool,
    left: int,
) -> None:
    """A stop held until the save is told on the way out; one that comes while the pushes are sent leaves the record."""
    from personalscraper.dispatch.commit_record import Commit, filing_for_journey, following_commit

    dest = tmp_path / "disk" / "films" / "Silo (2023)"
    dest.mkdir(parents=True)
    data_dir = test_config.paths.data_dir
    tunnels: Any = SimpleNamespace(get=lambda _one: SimpleNamespace(filed_path=str(dest) if saved else None))

    def close() -> None:
        """Send the pushes, or be stopped there."""
        if closing is not None:
            raise closing

    expected = closing or body
    with (
        patch(_BUILD, return_value=_context()),
        patch("personalscraper.dispatch.commit_record.is_mounted", return_value=True),
        patch("personalscraper.app.notifications.wiring.attach_push_relay", return_value=SimpleNamespace(close=close)),
        nullcontext() if expected is None else pytest.raises(expected),
        open_engine_kernels(test_config, Settings(), filings=tunnels),
    ):
        with filing_for_journey("tunnel-1"), following_commit(data_dir) as filing:
            filing.write(Commit("new", tmp_path / "staging" / dest.name, dest, tmp_path / ".stage", None, {}))
            filing.ending()
            filing.known()
        if body is not None:
            raise body

    assert len(list((data_dir / "filings").iterdir())) == left


def test_the_seed_sweep_pushes_once(tmp_path: Any, test_config: Config, push: _Push) -> None:
    """``seed sweep`` attaches its own relay over the boundary's: one listens, not two."""
    from personalscraper.acquire.store import build_acquire_store
    from personalscraper.cli_state import AppCtx
    from personalscraper.conf.models.acquire import AcquireConfig
    from tests.commands.test_seed import _make_app

    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    context = _context()
    context.torrent_client = MagicMock()
    context.acquire = SimpleNamespace(store=store, close=store.close)
    with (
        patch(_BUILD, return_value=context),
        patch("personalscraper.conf.loader.load_config", return_value=test_config),
        patch("personalscraper.commands.seed._poll_account_stats", return_value={}),
        patch("personalscraper.commands.seed._probe_trackers", lambda config, store, bus: _trip(bus)),
    ):
        from tests.conftest import make_cli_runner

        result = make_cli_runner().invoke(
            _make_app(), ["seed", "sweep"], obj=AppCtx(config=test_config, config_override=None)
        )

    assert result.exit_code == 0, result.output
    assert push.codes == ["system.service_down"]


@pytest.mark.parametrize("command", ["library-index", "library-scan"])
def test_an_index_command_pushes_what_its_scan_trips(loaded: Config, push: _Push, command: str) -> None:
    """``library-index`` (the PM2 cron) and ``library-scan``: the disks' breakers are on their bus."""
    context = _context()

    def _scan(**kwargs: Any) -> int:
        """Trip a disk's breaker on the scan's bus."""
        _trip(kwargs["event_bus"], "disk:1")
        return 0

    with patch(_BUILD, return_value=context), patch("personalscraper.indexer.cli.library_index_command", _scan):
        _invoke([command, "--dry-run"])
        assert push.codes == [], "a dry run tells nobody"
        _invoke([command])
    _trip(context.event_bus, "after")

    assert push.codes == ["system.service_down"]


def test_the_id_backfill_pushes_what_its_provider_calls_trip(loaded: Config, push: _Push) -> None:
    """``library-backfill-ids``: the providers' breakers are on its bus."""
    from personalscraper.indexer.scanner._modes.backfill_ids import BackfillStats

    context = _context()

    def _backfill(conn: object, **kwargs: Any) -> BackfillStats:
        """Trip a provider's breaker on the pass's bus."""
        _trip(kwargs["event_bus"])
        return BackfillStats()

    with (
        patch(_BUILD, return_value=context),
        patch("personalscraper.indexer.db.open_db"),
        patch("personalscraper.indexer.db.apply_migrations"),
        patch("personalscraper.indexer.scanner._modes.backfill_ids.run_backfill_ids", _backfill),
    ):
        _invoke(["library-backfill-ids", "--dry-run"])
        assert push.codes == [], "a dry run tells nobody"
        _invoke(["library-backfill-ids"])
    _trip(context.event_bus, "after")

    assert push.codes == ["system.service_down"]


def test_a_trailers_command_pushes_what_its_bus_carries(test_config: Config, push: _Push) -> None:
    """The four ``trailers`` commands share one boundary: attached, then closed."""
    from personalscraper.trailers.cli import _trailers_boundary

    context = _context()
    with (
        patch("personalscraper.trailers.cli.build_app_context", return_value=context),
        _trailers_boundary(test_config),
    ):
        _trip(context.event_bus, "trailers_youtube")
    _trip(context.event_bus, "after")

    assert push.codes == ["system.service_down"]


def test_web_pushes_what_its_contexts_bus_carries(loaded: Config, push: _Push) -> None:
    """``web``: its services' relay listens on the application context's bus, and stops with them."""
    config = loaded.model_copy(
        update={"web": loaded.web.model_copy(update={"plex_forward_url": "https://tm.example.org/"})}
    )
    context = _context()

    def _serve(app: FastAPI, **_kwargs: object) -> None:
        """Trip a breaker while serving; the lifespan's exit drains the relay."""
        with TestClient(app):
            _trip(context.event_bus)

    with (
        patch("personalscraper.conf.loader.load_config", return_value=config),
        patch("personalscraper.commands.web.build_app_context", return_value=context),
        patch("personalscraper.app.composition.push_channel_of", lambda store, service_account_file, memory: push),
        patch("personalscraper.commands.web.uvicorn.run", _serve),
        patch("personalscraper.commands.web.build_redis_publisher", return_value=None),
    ):
        _invoke(["web"])
    _trip(context.event_bus, "after")

    assert push.codes == ["system.service_down"]


def test_services_built_over_an_attached_bus_push_once(test_config: Config, push: _Push) -> None:
    """The web daemon with v1 mounted: the services' relay takes the attached one's place."""
    bus = EventBus()
    attached = wiring.attach_push_relay(test_config, Settings(), bus)
    with patch("personalscraper.app.composition.push_channel_of", lambda store, service_account_file, memory: push):
        services = build_app_services(test_config, Settings(), event_bus=bus)
    _trip(bus)
    services.close()
    attached.close()

    assert push.codes == ["system.service_down"]
