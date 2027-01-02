"""v1's server — ``personalscraper web``.

Serves v1 at ``/api/v1`` and, given a published build, the interface behind the session, for a
reverse proxy on this machine, in any environment. PM2 runs it (``ecosystem.config.js``).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import typer
import uvicorn

from personalscraper.app.composition import (
    ONE_ATTEMPT,
    attach_tracker_health,
    build_app_context,
    follow_provider_settings,
    record_configuration_boot,
)
from personalscraper.app.configuration.restart import BootProcess
from personalscraper.cli_app import command_with_telemetry
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.conf.environment import Environment, current_environment
from personalscraper.conf.isolation import EnvironmentIsolationError, assert_prod_scoped
from personalscraper.conf.loader import resolve_config_path
from personalscraper.config import get_settings
from personalscraper.i18n import t
from personalscraper.logger import get_logger
from personalscraper.subscribers.redis_stream import build_redis_publisher

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger(__name__)

#: The setting ``web`` refuses to start without under ``prod`` and ``staging``.
_FORWARD_URL_KEY = "web.plex_forward_url"

#: The ports Caddy routes to one environment's server (``tm.`` to prod, ``tm-staging.`` to preprod): no other
#: environment's ``web`` may bind them, or its server would answer under that environment's address.
_RESERVED_PORTS = {8710: Environment.PROD, 8711: Environment.STAGING}


@command_with_telemetry("web", help=t("cli_web.help"))
@handle_cli_errors
def web(
    ctx: typer.Context,
    host: str = typer.Option("127.0.0.1", "--host", help=t("cli_web.host_help")),
    port: int = typer.Option(8713, "--port", help=t("cli_web.port_help")),
    interface: Path | None = typer.Option(None, "--interface", help=t("cli_web.interface_help")),
) -> None:
    """Serve v1 at ``/api/v1``, for a reverse proxy on this machine, in any environment.

    The process holds one application context: its bus, streamed and pushed from, its
    providers and its tracker health. It builds no torrent client, and each provider call
    made for a request makes one attempt.

    Args:
        ctx: Typer context carrying the loaded ``Config`` on ``ctx.obj``.
        host: The bind address; loopback by default, the reverse proxy being local.
        port: The bind port.
        interface: A published application build to serve behind the session; none serves
            ``/api/v1`` alone.

    Raises:
        typer.Exit: Code 1 on the port Caddy routes to another environment (8710 is prod's, 8711 staging's),
            under ``prod`` or ``staging`` without ``web.plex_forward_url``, and
            under ``prod`` with a torrent client that has no ``production_scope``.
        SqliteSchemaNewerError: The index's schema is newer than the code's.
        FileNotFoundError: ``--interface`` is no published build.
    """
    config: Config = ctx.obj.config
    assert config is not None

    environment = current_environment()
    owner = _RESERVED_PORTS.get(port)
    if owner is not None and owner is not environment:
        typer.echo(t("cli_web.port_reserved", port=port, owner=owner.value, environment=environment.value), err=True)
        log.error("web_serve_v1_refused", reason="port_reserved", port=port, owner=owner.value)
        raise typer.Exit(code=1)
    # Without it plex.tv leaves the sign-in window on Plex, never back on the public interface.
    if environment is not Environment.DEV and config.web.plex_forward_url is None:
        refusal = t("cli_web.setting_missing", key=_FORWARD_URL_KEY, environment=environment.value)
        typer.echo(refusal, err=True)
        log.error("web_serve_v1_refused", reason="setting_missing", setting=_FORWARD_URL_KEY)
        raise typer.Exit(code=1)
    try:
        assert_prod_scoped(config, environment)
    except EnvironmentIsolationError as exc:
        typer.echo(t("cli_web.unscoped_client", error=str(exc)), err=True)
        log.error("web_serve_v1_refused", reason="unscoped_torrent_client", client=config.torrent.active)
        raise typer.Exit(code=1) from exc

    # Loaded by the server alone: the routes were half of the start of every other command (0.5 s of 1.1).
    from personalscraper.http_v1.standalone import build_standalone_v1_app  # noqa: PLC0415

    log.info("web_serve_v1_starting", host=host, port=port, environment=environment.value)
    settings = get_settings()
    app_context = build_app_context(config, settings, build_torrent_client=False, provider_retry=ONE_ATTEMPT)
    redis_publisher = None
    try:
        # A search made from a request, and the breakers of the trackers it queries, are heard by the
        # process's tracker health (K5). What the bus carries is pushed by the services' own relay.
        attach_tracker_health(app_context.tracker_health, app_context.event_bus)
        # What a person does by hand (a resume, a requeue, an abandon) is announced on the stream like the
        # supervisor's and the workers' moves are (fail-soft: Redis down never blocks the boot).
        redis_publisher = build_redis_publisher(app_context.event_bus, config.web, origin="web")
        follow_provider_settings(
            app_context.provider_registry, config.providers, resolve_config_path(ctx.obj.config_override)
        )
        record_configuration_boot(
            config,
            BootProcess.WEB,
            config_dir=resolve_config_path(ctx.obj.config_override),
            event_bus=app_context.event_bus,
        )
        uvicorn.run(
            build_standalone_v1_app(
                config,
                settings,
                event_bus=app_context.event_bus,
                providers=app_context.provider_registry,
                interface=interface,
            ),
            host=host,
            port=port,
            # ``log_config=None`` keeps uvicorn from installing its own logging config: its default
            # sets ``propagate=False`` on ``uvicorn.access`` / ``uvicorn.error``, which would route
            # those records around our handlers, and therefore around the secret redaction.
            log_config=None,
            # The app trusts its proxy's headers itself (``build_standalone_v1_app``); uvicorn's
            # own middleware, widened by ``FORWARDED_ALLOW_IPS``, must not be a second decision.
            proxy_headers=False,
        )
    finally:
        if redis_publisher is not None:
            redis_publisher.close()
        app_context.provider_registry.close()
        acquire = app_context.acquire
        if acquire is not None:
            acquire.close()
