"""``personalscraper web`` — v1's server, in every environment.

The command builds one application context for the process (its bus, its providers), the
standalone v1 application over it, and hands that to uvicorn on the loopback address. Under
``prod`` and ``staging`` it refuses to start without ``web.plex_forward_url``; in every
environment it refuses an index newer than the code.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner, Result

from personalscraper.api.metadata.tmdb import TMDBClient
from personalscraper.app.accounts.model import Account
from personalscraper.app.accounts.passwords import hash_password
from personalscraper.app.build_info import BUILD_INFO
from personalscraper.app.composition import ONE_ATTEMPT, build_app_context
from personalscraper.app.configuration.restart import BootProcess
from personalscraper.app.services import AppServices
from personalscraper.app.store.store import build_app_store
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.cli import app as cli_app
from personalscraper.conf.environment import Environment, StoreName, store_path
from personalscraper.conf.models.config import Config
from personalscraper.core.app_context import AppContext
from personalscraper.core.circuit import CircuitBreakerOpened, CircuitState
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.http_v1.app import V1_PREFIX
from personalscraper.i18n import Language
from personalscraper.indexer.db import IndexerLockError, IndexerMigrationError

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_PATCH_RESOLVE_PATH = "personalscraper.conf.loader.resolve_config_path"
_PATCH_UVICORN_RUN = "personalscraper.commands.web.uvicorn.run"
_CATALOGUES = Path(__file__).resolve().parents[2] / "personalscraper" / "i18n"
_FORWARD = "https://tm.example.org/"


@pytest.fixture
def cli_runner() -> CliRunner:
    """A runner separating stdout from stderr.

    Returns:
        The runner.
    """
    from tests.conftest import make_cli_runner

    return make_cli_runner()


def _invoke(cli_runner: CliRunner, test_config: Config, args: list[str]) -> tuple[object, MagicMock]:
    """Run ``web`` over the synthetic configuration, with uvicorn patched out.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        args: The arguments after ``personalscraper web``.

    Returns:
        The run's result and the patched ``uvicorn.run``.
    """
    with (
        patch(_PATCH_RESOLVE_PATH, return_value=test_config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=test_config),
        patch(_PATCH_UVICORN_RUN) as run,
    ):
        return cli_runner.invoke(cli_app, ["web", *args]), run


def _serve_with(cli_runner: CliRunner, config: Config, serve: Callable[..., None]) -> Result:
    """Run ``web`` with *serve* in uvicorn's place.

    Args:
        cli_runner: The runner.
        config: The configuration the CLI loads.
        serve: Called as ``uvicorn.run`` would be.

    Returns:
        The run's result.
    """
    with (
        patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=config),
        patch(_PATCH_UVICORN_RUN, side_effect=serve),
    ):
        return cli_runner.invoke(cli_app, ["web"])


def _forwarding(config: Config) -> Config:
    """The configuration with the Plex sign-in's return address set, as ``prod`` and ``staging`` require.

    Args:
        config: The synthetic configuration.

    Returns:
        A copy holding ``web.plex_forward_url``.
    """
    return config.model_copy(update={"web": config.web.model_copy(update={"plex_forward_url": _FORWARD})})


def _empty_index(config: Config) -> Path:
    """Create the configuration's index as an empty SQLite file, at no schema version.

    Args:
        config: The synthetic configuration.

    Returns:
        The file.
    """
    db_path = config.indexer.db_path
    assert db_path is not None
    db_path.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(db_path).close()
    return db_path


def _refusal(language: Language) -> str:
    """The missing-setting refusal in a language, read from its catalogue.

    Args:
        language: The language.

    Returns:
        The catalogue's line.
    """
    catalogue = json.loads((_CATALOGUES / language.value / "cli_web.json").read_text(encoding="utf-8"))
    return catalogue["setting_missing"]


@pytest.mark.parametrize("environment", ["prod", "staging"])
def test_prod_and_staging_refuse_a_missing_forward_address(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """Without ``web.plex_forward_url``: exit 1, the key is named, uvicorn never started.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration, which holds no return address.
        monkeypatch: Pytest monkeypatch fixture.
        environment: ``PERSONALSCRAPER_ENV``.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)

    result, run = _invoke(cli_runner, test_config, [])

    assert result.exit_code == 1  # type: ignore[attr-defined]
    # The printed line itself: the log line beside it names the key too, and would hide its loss.
    said = _refusal(Language.EN).replace("{{key}}", "web.plex_forward_url").replace("{{environment}}", environment)
    assert said in result.stderr  # type: ignore[attr-defined]
    run.assert_not_called()


def test_production_serves_on_an_empty_data_folder(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under ``prod`` on an empty data folder: the app store is created and the health read answers.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration, built under ``prod``.
        monkeypatch: Pytest monkeypatch fixture.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    data_dir = test_config.paths.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    assert not list(data_dir.glob("*.db"))
    answers: list[tuple[int, object]] = []

    def _serve(app: FastAPI, **_kwargs: object) -> None:
        """Stand in for uvicorn: serve *app* and read its health.

        Args:
            app: The standalone application.
        """
        with TestClient(app) as client:
            response = client.get("/api/v1/health")
        answers.append((response.status_code, response.json()))

    result = _serve_with(cli_runner, _forwarding(test_config), _serve)

    assert result.exit_code == 0, result.output
    assert answers == [(200, {"status": "ok", "buildCommit": BUILD_INFO.commit})]
    assert store_path(data_dir, StoreName.APP, Environment.PROD).exists()


def test_an_index_newer_than_the_code_refuses_to_start(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An index a newer checkout migrated: the process refuses to start and leaves it as it is.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    db_path = _empty_index(test_config)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA user_version = 999")
    conn.close()

    result, run = _invoke(cli_runner, test_config, [])

    assert result.exit_code == 1  # type: ignore[attr-defined]
    run.assert_not_called()
    conn = sqlite3.connect(db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 999
    conn.close()


def test_an_older_index_is_brought_to_the_codes_schema_at_boot(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deploy ships code, not migrations: the server applies the pending ones before it reads.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    db_path = _empty_index(test_config)

    result, run = _invoke(cli_runner, test_config, [])

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    run.assert_called_once()
    conn = sqlite3.connect(db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] > 0
    conn.close()


@pytest.mark.parametrize(
    "failure",
    [IndexerLockError(4242), IndexerMigrationError(17)],
    ids=["lock held", "migration failed"],
)
def test_a_failed_index_migration_does_not_stop_the_start(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    """The index's writer lock held, or a migration that fails, is logged: v1 still serves.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
        failure: What bringing the index to the code's schema raises.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    _empty_index(test_config)

    with patch("personalscraper.indexer.db.ensure_library_schema", side_effect=failure) as migrate:
        result, run = _invoke(cli_runner, test_config, [])

    migrate.assert_called_once()
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    run.assert_called_once()


def test_two_failed_requests_count_on_the_processs_one_circuit(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two sheets asked of a provider that does not answer open its circuit, in the application context.

    The threshold is two: one opening, and the context's own TMDB breaker open, say both
    requests counted on that one breaker.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    thresholds = test_config.thresholds.model_copy(update={"circuit_breaker_threshold": 2})
    config = test_config.model_copy(update={"thresholds": thresholds})
    store = build_app_store(config)
    store.accounts.insert_account(
        Account(
            id="account-local",
            name="Local",
            email="local@example.org",
            avatar="",
            role_id="admin",
            password_hash=hash_password("a long fallback password"),
            created_at=1.0,
            updated_at=1.0,
        )
    )
    store.close()
    _empty_index(config)  # a sheet reads the index first; the boot brings this one to the schema
    contexts: list[AppContext] = []
    opened: list[CircuitBreakerOpened] = []
    answers: list[tuple[int, object]] = []

    def _context(*args: object, **kwargs: object) -> AppContext:
        """Build the real context, and listen on its bus.

        Args:
            *args: Passed through.
            **kwargs: Passed through.

        Returns:
            The context.
        """
        context = build_app_context(*args, **kwargs)  # type: ignore[arg-type]
        context.event_bus.subscribe(CircuitBreakerOpened, opened.append)
        contexts.append(context)
        return context

    def _serve(app: FastAPI, **_kwargs: object) -> None:
        """Stand in for uvicorn: sign in, ask two sheets while no provider answers.

        Args:
            app: The standalone application.
        """
        with TestClient(app, base_url="https://testserver") as client:
            login = {"email": "local@example.org", "password": "a long fallback password"}
            assert client.post("/api/v1/auth/login", json=login).status_code == 200
            with patch("requests.Session.request", side_effect=requests.ConnectionError("down")):
                for medium in ("949", "950"):
                    response = client.get(f"/api/v1/media/tmdb/{medium}")
                    answers.append((response.status_code, response.json().get("code")))

    with patch("personalscraper.commands.web.build_app_context", side_effect=_context):
        result = _serve_with(cli_runner, config, _serve)

    assert result.exit_code == 0, result.output
    assert len(contexts) == 1
    assert answers == [(503, "provider.unavailable")] * 2
    assert [(event.breaker, event.failure_count) for event in opened] == [("tmdb", 2)]
    tmdb = cast(TMDBClient, contexts[0].provider_registry.get("tmdb"))
    assert tmdb.circuit.state is CircuitState.OPEN


def test_dev_serves_on_the_loopback_port_8713(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under ``dev``, uvicorn runs the standalone app on 127.0.0.1:8713, with its own logging off.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    built = object()

    with patch("personalscraper.http_v1.standalone.build_standalone_v1_app", return_value=built) as build:
        result, run = _invoke(cli_runner, test_config, [])

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    build.assert_called_once()
    assert build.call_args.args[0] is test_config
    run.assert_called_once()
    assert run.call_args.args == (built,)
    kwargs = run.call_args.kwargs
    assert (kwargs["host"], kwargs["port"], kwargs["log_config"]) == ("127.0.0.1", 8713, None)
    # The app's own proxy-headers middleware is the only trust decision.
    assert kwargs["proxy_headers"] is False


def test_the_process_context_makes_one_provider_attempt_and_is_handed_to_the_app(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process's one context is built with ``provider_retry=ONE_ATTEMPT``, and its bus and registry are the app's.

    A request that waits on a provider makes one attempt, never the pipeline's four with backoff.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    context = MagicMock()
    context.acquire = None

    with (
        patch("personalscraper.commands.web.build_app_context", return_value=context) as build_context,
        patch("personalscraper.http_v1.standalone.build_standalone_v1_app") as build_app,
    ):
        result, _ = _invoke(cli_runner, test_config, [])

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    build_context.assert_called_once()
    assert build_context.call_args.kwargs["provider_retry"] is ONE_ATTEMPT
    handed = (*build_app.call_args.args, *build_app.call_args.kwargs.values())
    assert context.event_bus in handed
    assert context.provider_registry in handed


def test_serving_records_what_the_web_process_loaded(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The restart status compares the files with what the process holds: it is written at the start.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)

    with (
        patch("personalscraper.http_v1.standalone.build_standalone_v1_app", return_value=object()),
        patch("personalscraper.commands.web.record_configuration_boot") as record,
    ):
        result, _ = _invoke(cli_runner, test_config, [])

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    record.assert_called_once()
    assert isinstance(record.call_args.kwargs["event_bus"], EventBus)
    assert record.call_args.args == (test_config, BootProcess.WEB)


def test_host_and_port_can_be_chosen(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--host`` and ``--port`` reach uvicorn.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")

    with patch("personalscraper.http_v1.standalone.build_standalone_v1_app"):
        result, run = _invoke(cli_runner, _forwarding(test_config), ["--host", "127.0.0.2", "--port", "9999"])

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert (run.call_args.kwargs["host"], run.call_args.kwargs["port"]) == ("127.0.0.2", 9999)


@pytest.mark.parametrize(
    ("environment", "port"),
    [("dev", 8710), ("staging", 8710), ("dev", 8711), ("prod", 8711)],
)
def test_an_environment_refuses_another_environments_port(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, environment: str, port: int
) -> None:
    """Caddy routes ``tm.`` to 8710 and ``tm-staging.`` to 8711: another environment's server there is refused.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
        environment: ``PERSONALSCRAPER_ENV``.
        port: The port asked for.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)

    result, run = _invoke(cli_runner, _forwarding(test_config), ["--port", str(port)])

    assert result.exit_code == 1  # type: ignore[attr-defined]
    assert str(port) in result.stderr  # type: ignore[attr-defined]
    run.assert_not_called()


@pytest.mark.parametrize(("environment", "port"), [("prod", 8710), ("staging", 8711)])
def test_an_environment_serves_on_its_own_port(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, environment: str, port: int
) -> None:
    """Prod on 8710 and staging on 8711 start: the refusal is only for another environment's port.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
        environment: ``PERSONALSCRAPER_ENV``.
        port: The port asked for.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)

    with patch("personalscraper.http_v1.standalone.build_standalone_v1_app"):
        result, run = _invoke(cli_runner, _forwarding(test_config), ["--port", str(port)])

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert run.call_args.kwargs["port"] == port


def test_the_refusal_is_worded_in_both_languages() -> None:
    """The refusal exists in French and English, they differ, and each names the missing key."""
    assert _refusal(Language.FR) != _refusal(Language.EN)
    assert "{{key}}" in _refusal(Language.FR) and "{{key}}" in _refusal(Language.EN)


def _serve_and_resume_by_hand(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, *emitted: Event
) -> list[tuple[str, dict[str, str]]]:
    """Serve v1 over a fake Redis, resume a blocked tunnel by hand through its services, and stop the server.

    ``uvicorn.run`` is replaced by a function that enters the served application as uvicorn would
    (its lifespan), asks the resume of the process's own services, emits *emitted* on the process's bus,
    then returns: the command then closes its publisher, which drains what was announced.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration, its web relay enabled.
        monkeypatch: Pytest monkeypatch fixture.
        *emitted: Events to emit on the process's bus after the resume.

    Returns:
        The event stream's entries, oldest first, as ``(id, fields)``.
    """
    assert test_config.web.enabled
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    server = fakeredis.FakeServer()

    def _serve(app: FastAPI, **_kwargs: object) -> None:
        """Stand in for uvicorn: serve *app*, act by hand through its services, shut it down.

        Args:
            app: The standalone application.
        """
        with TestClient(app, base_url="https://testserver"):
            v1_app = next(route.app for route in app.routes if getattr(route, "path", None) == V1_PREFIX)
            services: AppServices = v1_app.state.services
            tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash="a" * 40)
            tunnel.advance(Rung.SCRAPE, 1100)
            tunnel.block(BlockReason.PROVIDER_UNREACHABLE, {"provider": "tvdb"}, 1200)
            services.app_store.tunnels.save(tunnel)
            services.tunnels.tunnels.resume(services.credentials.system_actor(), tunnel.id)
            for event in emitted:
                services.event_bus.emit(event)

    with (
        patch("redis.Redis.from_url", side_effect=lambda *_a, **_k: fakeredis.FakeRedis(server=server)),
        patch(_PATCH_RESOLVE_PATH, return_value=test_config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=test_config),
        patch(_PATCH_UVICORN_RUN, side_effect=_serve),
    ):
        result = cli_runner.invoke(cli_app, ["web"])

    assert result.exit_code == 0, result.output
    reader = fakeredis.FakeRedis(server=server, decode_responses=True)
    return reader.xrange(test_config.web.stream_key)  # type: ignore[return-value]


def test_a_resume_by_hand_through_the_web_composition_reaches_the_event_stream(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A resume asked of the served process is announced on the stream, as the supervisor's lift is.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    entries = _serve_and_resume_by_hand(cli_runner, test_config, monkeypatch)

    # The service says its own start first: what it serves may differ from what an open page read.
    assert [fields["type"] for _, fields in entries] == ["ConfigurationChanged", "TunnelResumed"]
    assert json.loads(entries[1][1]["envelope"])["data"]["reason"] == "provider_unreachable"


def test_the_web_publishes_its_own_health_event_once(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The web's own health event is published on the stream once, not once per path.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    opened = CircuitBreakerOpened(breaker="tvdb", failure_count=3, last_error_class="Timeout", last_error_message="t")

    entries = _serve_and_resume_by_hand(cli_runner, test_config, monkeypatch, opened)

    health = [entry for entry in entries if entry[1]["type"] == "CircuitBreakerOpened"]
    assert len(health) == 1  # published once, not once per path


@pytest.mark.parametrize("failure", [None, RuntimeError("uvicorn failed")], ids=["stops", "raises"])
def test_the_publisher_is_closed_when_the_server_stops_or_fails(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, failure: Exception | None
) -> None:
    """The stream publisher built for the served bus is closed once, however ``uvicorn.run`` ends.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
        failure: What ``uvicorn.run`` raises; ``None`` for a normal stop.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    publisher = MagicMock()

    with (
        patch("personalscraper.commands.web.build_redis_publisher", return_value=publisher) as build,
        patch("personalscraper.http_v1.standalone.build_standalone_v1_app") as app,
        patch(_PATCH_RESOLVE_PATH, return_value=test_config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=test_config),
        patch(_PATCH_UVICORN_RUN, side_effect=failure),
    ):
        result = cli_runner.invoke(cli_app, ["web"])

    assert result.exit_code == (0 if failure is None else 1), result.output
    assert app.call_args.kwargs["event_bus"] is build.call_args.args[0]  # the served bus is the streamed one
    publisher.close.assert_called_once_with()


def test_production_refuses_an_unscoped_torrent_client(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under ``prod`` an enabled client with no scope: exit 1, the key is named, uvicorn never started.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig

    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    torrent = TorrentConfig(active="qbittorrent", clients={"qbittorrent": TorrentClientEntry()})
    config = _forwarding(test_config).model_copy(update={"torrent": torrent})

    result, run = _invoke(cli_runner, config, [])

    assert result.exit_code == 1  # type: ignore[attr-defined]
    assert "production_scope" in result.stderr  # type: ignore[attr-defined]
    run.assert_not_called()


@pytest.mark.parametrize(("args", "served"), [([], None), (["--interface", "published"], Path("published"))])
def test_the_interface_option_reaches_the_server(
    cli_runner: CliRunner,
    test_config: Config,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    served: Path | None,
) -> None:
    """``--interface`` names the published build the server puts behind the session; none without it.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
        args: The command's arguments.
        served: What the builder is handed.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")

    with patch("personalscraper.http_v1.standalone.build_standalone_v1_app", return_value=object()) as build:
        result, _run = _invoke(cli_runner, test_config, args)

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert build.call_args.kwargs["interface"] == served
