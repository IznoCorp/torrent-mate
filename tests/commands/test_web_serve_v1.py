"""``personalscraper web serve-v1`` — the standalone v1 server, refused on production stores.

The command builds the standalone v1 application and hands it to uvicorn on the
loopback address; it never starts under production (``PERSONALSCRAPER_ENV=prod``), whose
stores a development server must not open.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from personalscraper.app.configuration.restart import BootProcess
from personalscraper.app.relay import _entry_to_message, _relay_entry
from personalscraper.app.services import AppServices
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.cli import app as cli_app
from personalscraper.conf.models.config import Config
from personalscraper.core.circuit import CircuitBreakerOpened
from personalscraper.core.event_bus import Event
from personalscraper.http_v1.app import V1_PREFIX
from personalscraper.i18n import Language
from personalscraper.web.registry_projection import RegistryHealthProjection

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_PATCH_RESOLVE_PATH = "personalscraper.conf.loader.resolve_config_path"
_PATCH_UVICORN_RUN = "personalscraper.commands.web.uvicorn.run"
_CATALOGUES = Path(__file__).resolve().parents[2] / "personalscraper" / "i18n"


@pytest.fixture
def cli_runner() -> CliRunner:
    """A runner separating stdout from stderr.

    Returns:
        The runner.
    """
    from tests.conftest import make_cli_runner

    return make_cli_runner()


def _invoke(cli_runner: CliRunner, test_config: Config, args: list[str]) -> tuple[object, MagicMock]:
    """Run ``web serve-v1`` over the synthetic configuration, with uvicorn patched out.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        args: The arguments after ``personalscraper web serve-v1``.

    Returns:
        The run's result and the patched ``uvicorn.run``.
    """
    with (
        patch(_PATCH_RESOLVE_PATH, return_value=test_config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=test_config),
        patch(_PATCH_UVICORN_RUN) as run,
    ):
        return cli_runner.invoke(cli_app, ["web", "serve-v1", *args]), run


def _refusal(language: Language) -> str:
    """The refusal line in a language, read from its catalogue.

    Args:
        language: The language.

    Returns:
        The catalogue's line.
    """
    catalogue = json.loads((_CATALOGUES / language.value / "cli_web.json").read_text(encoding="utf-8"))
    return catalogue["serve_v1"]["refused_prod"]


@pytest.mark.parametrize("value", ["prod"])
def test_production_is_refused(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    """Under production: exit 1, the catalogue's refusal, uvicorn never started.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
        value: ``PERSONALSCRAPER_ENV``, ``prod``.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", value)

    result, run = _invoke(cli_runner, test_config, [])

    assert result.exit_code == 1  # type: ignore[attr-defined]
    assert _refusal(Language.EN) in result.stderr  # type: ignore[attr-defined]
    run.assert_not_called()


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

    with patch("personalscraper.commands.web.build_standalone_v1_app", return_value=built) as build:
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
        patch("personalscraper.commands.web.build_standalone_v1_app", return_value=object()),
        patch("personalscraper.commands.web.record_configuration_boot") as record,
    ):
        result, _ = _invoke(cli_runner, test_config, [])

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    record.assert_called_once()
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

    with patch("personalscraper.commands.web.build_standalone_v1_app"):
        result, run = _invoke(cli_runner, test_config, ["--host", "127.0.0.2", "--port", "9999"])

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert (run.call_args.kwargs["host"], run.call_args.kwargs["port"]) == ("127.0.0.2", 9999)


def test_the_refusal_is_worded_in_both_languages() -> None:
    """The refusal exists in French and English, and they differ."""
    assert _refusal(Language.FR) and _refusal(Language.EN)
    assert _refusal(Language.FR) != _refusal(Language.EN)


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
        result = cli_runner.invoke(cli_app, ["web", "serve-v1"])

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

    assert [fields["type"] for _, fields in entries] == ["TunnelResumed"]
    assert json.loads(entries[0][1]["envelope"])["data"]["reason"] == "provider_unreachable"


def test_the_web_applies_its_own_event_read_back_from_the_stream_once(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The web's own health event reads back once from the stream, whichever reader applies it.

    The projection is fed from the stream only, never from the bus, and sets its state from each event:
    the boot replay and the live relay both reading the entry leave it as one reading would.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    opened = CircuitBreakerOpened(breaker="tvdb", failure_count=3, last_error_class="Timeout", last_error_message="t")

    entries = _serve_and_resume_by_hand(cli_runner, test_config, monkeypatch, opened)

    health = [entry for entry in entries if entry[1]["type"] == "CircuitBreakerOpened"]
    assert len(health) == 1  # published once, not once per path
    entry_id, fields = health[0]
    message = _entry_to_message(entry_id, fields)
    once, twice = RegistryHealthProjection(), RegistryHealthProjection()
    once.apply(message["type"], message["data"])
    twice.apply(message["type"], message["data"])  # the boot warm-up read it,
    registry = MagicMock(broadcast=AsyncMock())
    asyncio.run(_relay_entry(registry, twice, entry_id, fields))  # and the live relay reads it again
    assert twice.snapshot() == once.snapshot()
    assert twice.snapshot()["tvdb"]["failure_count_recent"] == 3
    registry.broadcast.assert_awaited_once()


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
        patch("personalscraper.commands.web.build_standalone_v1_app") as app,
        patch(_PATCH_RESOLVE_PATH, return_value=test_config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=test_config),
        patch(_PATCH_UVICORN_RUN, side_effect=failure),
    ):
        result = cli_runner.invoke(cli_app, ["web", "serve-v1"])

    assert result.exit_code == (0 if failure is None else 1), result.output
    assert app.call_args.kwargs["event_bus"] is build.call_args.args[0]  # the served bus is the streamed one
    publisher.close.assert_called_once_with()
