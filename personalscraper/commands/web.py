"""Web daemon command group — ``personalscraper web``.

Hosts the TorrentMate web UI (FastAPI + SPA) on the configured host and
port, alongside the REST API (health, version, auth) and WebSocket event
relay.  Designed to be managed by PM2 via ``ecosystem.config.js``.

This module exposes a Typer sub-app (``web_app``) so that ``personalscraper
web`` (bare) boots the daemon via the group callback, while nested commands
such as ``personalscraper web set-password`` hang off the same group.

Uvicorn installs its own SIGINT/SIGTERM handlers for graceful shutdown
of the async event loop and open WebSocket connections.  The app context
(provider registry, acquire context) is closed in a finally block after
uvicorn exits.
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import TYPE_CHECKING

import typer
import uvicorn

from personalscraper.app.accounts.passwords import hash_password
from personalscraper.app.composition import (
    ONE_ATTEMPT,
    attach_tracker_health,
    build_app_context,
    record_configuration_boot,
)
from personalscraper.app.configuration.restart import BootProcess
from personalscraper.app.notifications.wiring import attach_push_relay
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.cli_telemetry import cli_telemetry
from personalscraper.conf.envfile import write_env_keys
from personalscraper.conf.environment import Environment, current_environment
from personalscraper.conf.isolation import EnvironmentIsolationError, assert_prod_scoped
from personalscraper.conf.loader import resolve_config_path
from personalscraper.config import env_file_path, get_settings
from personalscraper.http_v1.standalone import build_standalone_v1_app
from personalscraper.i18n import t
from personalscraper.logger import get_logger
from personalscraper.subscribers.redis_stream import build_redis_publisher
from personalscraper.web.app import create_app

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger(__name__)

# Repo-root ``.env`` — the default target when ``PERSONALSCRAPER_ENV_FILE`` is unset
# (``env_file_path`` picks the explicit file otherwise). It is the LOCAL layer of
# the credential overlay pydantic-settings reads (see ``personalscraper.config._resolve_env_files`` / ``_ENV_FILES``: a
# canonical `.env` may be layered UNDER this one, but the local file wins, so
# ``web.py set-keys`` correctly writes the authoritative layer). web.py lives two
# package levels deep (personalscraper/commands/web.py), so the repo root is
# three parents up.
_ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"

#: The setting ``serve-v1`` refuses to start without under ``prod`` and ``staging``.
_FORWARD_URL_KEY = "web.plex_forward_url"

web_app = typer.Typer(
    name="web",
    invoke_without_command=True,
    help=t("cli_web.app_help"),
)


@web_app.callback(invoke_without_command=True, help=t("cli_web.app_help"))
@cli_telemetry("web")
@handle_cli_errors
def web(
    ctx: typer.Context,
    host: str | None = typer.Option(
        None,
        "--host",
        help=t("cli_web.host_help"),
    ),
    port: int | None = typer.Option(
        None,
        "--port",
        help=t("cli_web.port_help"),
    ),
) -> None:
    """Start the TorrentMate web UI daemon (FastAPI + uvicorn).

    Serves the built SPA from ``personalscraper/web/static/``, the REST API
    (health, version, auth), and the WebSocket event relay.  Refuses to boot
    if the SPA has not been built and ``config.web.dev_mode`` is False.

    The optional ``--host`` / ``--port`` overrides let a second clone serve on a
    different address without editing the shared config dir: the staging clone
    (``~/staging/torrentmate``) runs ``web --port 8711`` under PM2 while
    ``config.web.port`` stays ``8710`` for prod.  When an override is omitted the
    corresponding ``config.web`` value is used.

    When a sub-command is invoked (e.g. ``web set-password``) the callback
    returns immediately without booting the daemon.

    Uvicorn installs its own SIGINT/SIGTERM handlers for graceful shutdown
    of the async event loop and open WebSocket connections.  The app context
    (provider registry, acquire context) is closed in a finally block after
    uvicorn exits.

    Args:
        ctx: Typer context carrying the loaded ``Config`` on ``ctx.obj``.
        host: Optional bind-address override for ``config.web.host``. ``None``
            falls back to the configured host.
        port: Optional port override for ``config.web.port`` (e.g. ``8711`` on
            the staging clone). ``None`` falls back to the configured port.
    """
    # Sub-commands (e.g. ``web set-password``) must not boot the daemon.
    if ctx.invoked_subcommand is not None:
        return

    config: Config = ctx.obj.config
    assert config is not None

    if not config.web.enabled:
        typer.echo(t("cli_web.disabled"))
        log.info("web_disabled")
        raise typer.Exit(code=1)

    # Resolve the static dir the same way web/app.py does — module-relative,
    # no hardcoded absolute path.
    static_dir = Path(__file__).resolve().parent.parent / "web" / "static"
    index_html = static_dir / "index.html"

    if not index_html.exists() and not config.web.dev_mode:
        typer.echo(t("cli_web.spa_missing"), err=True)
        log.error("web_boot_refused", reason="spa_missing", static_dir=str(static_dir))
        raise typer.Exit(code=1)

    settings = get_settings()

    # CLI overrides win over config; None → the configured value. Lets the
    # staging clone bind 8711 (PM2 args "web --port 8711") while sharing the
    # single config dir where web.port stays 8710 for prod.
    bind_host = config.web.host if host is None else host
    bind_port = config.web.port if port is None else port

    # Build the AppContext once for process lifetime — no torrent client
    # (the web process never contacts a torrent daemon). Its bus and its
    # registry are the process's: v1 is handed them, so its provider calls
    # make one attempt (D1).
    app_context = build_app_context(config, settings, build_torrent_client=False, provider_retry=ONE_ATTEMPT)
    # A search made from a request, and the breakers of the trackers it queries, are real calls into a tracker:
    # the process's tracker health hears of them (K5), so a tracker that keeps failing is switched off here too.
    attach_tracker_health(app_context.tracker_health, app_context.event_bus)
    # What a person does by hand (a resume, a requeue, an abandon) is announced on the stream like the
    # supervisor's and the workers' moves are (fail-soft: Redis down never blocks the boot).
    redis_publisher = build_redis_publisher(app_context.event_bus, config.web, origin="web")
    # What the process's bus carries is pushed (K5). With v1 mounted, its services' relay takes this one's
    # place on the same bus (``create_app``): a bus carries one.
    push_relay = attach_push_relay(config, settings, app_context.event_bus)

    try:
        log.info("web_starting", host=bind_host, port=bind_port)
        # Only v1 reads the restart status: without it, this process writes nothing in ``app.db``.
        if config.web.v1_enabled:
            record_configuration_boot(config, BootProcess.WEB, config_dir=resolve_config_path(ctx.obj.config_override))
        uvicorn.run(
            create_app(config, settings, app_context=app_context),
            host=bind_host,
            port=bind_port,
            # ``log_config=None`` keeps uvicorn from installing its OWN logging
            # config: its default sets ``propagate=False`` on ``uvicorn.access``
            # / ``uvicorn.error``, which would route those records around our
            # handlers — and therefore around the secret redaction.
            log_config=None,
        )
    finally:
        push_relay.close()
        if redis_publisher is not None:
            redis_publisher.close()
        app_context.provider_registry.close()
        acquire = app_context.acquire
        if acquire is not None:
            acquire.close()
        log.info("web_shutdown_complete")


@web_app.command("serve-v1", help=t("cli_web.serve_v1.help"))
@handle_cli_errors
def serve_v1(
    ctx: typer.Context,
    host: str = typer.Option("127.0.0.1", "--host", help=t("cli_web.serve_v1.host_help")),
    port: int = typer.Option(8713, "--port", help=t("cli_web.serve_v1.port_help")),
    interface: Path | None = typer.Option(None, "--interface", help=t("cli_web.serve_v1.interface_help")),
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
        typer.Exit: Code 1 under ``prod`` or ``staging`` without ``web.plex_forward_url``, and
            under ``prod`` with a torrent client that has no ``production_scope``.
        SqliteSchemaNewerError: The index's schema is newer than the code's.
        FileNotFoundError: ``--interface`` is no published build.
    """
    config: Config = ctx.obj.config
    assert config is not None

    environment = current_environment()
    # Without it plex.tv leaves the sign-in window on Plex, never back on the public interface.
    if environment is not Environment.DEV and config.web.plex_forward_url is None:
        refusal = t("cli_web.serve_v1.setting_missing", key=_FORWARD_URL_KEY, environment=environment.value)
        typer.echo(refusal, err=True)
        log.error("web_serve_v1_refused", reason="setting_missing", setting=_FORWARD_URL_KEY)
        raise typer.Exit(code=1)
    try:
        assert_prod_scoped(config, environment)
    except EnvironmentIsolationError as exc:
        typer.echo(t("cli_web.serve_v1.unscoped_client", error=str(exc)), err=True)
        log.error("web_serve_v1_refused", reason="unscoped_torrent_client", client=config.torrent.active)
        raise typer.Exit(code=1) from exc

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
        record_configuration_boot(config, BootProcess.WEB, config_dir=resolve_config_path(ctx.obj.config_override))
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
            # Same reason as the daemon's: uvicorn's own logging config would route its
            # records around our handlers, and therefore around the secret redaction.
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


@web_app.command("set-password", help=t("cli_web.set_password.help"))
@handle_cli_errors
def set_password(
    ctx: typer.Context,
    write: bool = typer.Option(
        False,
        "--write",
        help=t("cli_web.set_password.write_help"),
    ),
) -> None:
    """Generate the web UI password hash (and a JWT secret) for ``.env``.

    Prompts for a username (default: ``config.web.username``) and a password
    (entered twice, hidden), then produces the ``WEB_PASSWORD_HASH`` line the
    login route expects.  When ``WEB_JWT_SECRET`` is absent/empty in the
    current environment, a fresh ``secrets.token_urlsafe(32)`` value is
    generated and included.

    By default the ``.env`` lines are printed for the operator to paste; the
    file is never touched.  With ``--write`` the keys are upserted into the
    repo-root ``.env`` in place (existing lines replaced, everything else
    preserved) after an interactive confirmation.  Secret values are never
    logged.

    Args:
        ctx: Typer context carrying the loaded ``Config`` on ``ctx.obj``.
        write: When True, atomically update the repo-root ``.env`` after
            confirmation instead of printing the lines.
    """
    config: Config = ctx.obj.config
    assert config is not None

    default_username = config.web.username
    username = typer.prompt(t("cli_web.set_password.username_prompt"), default=default_username)
    password = typer.prompt(t("cli_web.set_password.password_prompt"), hide_input=True, confirmation_prompt=True)

    password_hash = hash_password(password)

    settings = get_settings()
    keys = {"WEB_PASSWORD_HASH": password_hash}
    jwt_secret_generated = not settings.web_jwt_secret
    if jwt_secret_generated:
        keys["WEB_JWT_SECRET"] = secrets.token_urlsafe(32)

    username_matches_config = username == default_username

    if write:
        env_path = env_file_path(_ENV_PATH)
        confirmed = typer.confirm(t("cli_web.set_password.confirm_write", path=str(env_path)))
        if not confirmed:
            typer.echo(t("cli_web.set_password.aborted"))
            raise typer.Exit(code=0)
        write_env_keys(keys, env_path)
        typer.echo(t("cli_web.set_password.updated", path=str(env_path)))
        if not username_matches_config:
            typer.echo(t("cli_web.set_password.reminder", username=username, configured=default_username))
        # Never log secret values — only booleans about what changed.
        log.info(
            "web_set_password_written",
            username_matches_config=username_matches_config,
            jwt_secret_generated=jwt_secret_generated,
        )
        return

    typer.echo(t("cli_web.set_password.add_lines"))
    for key, value in keys.items():
        typer.echo(f"{key}={value}")  # french-ok: layout only, a .env line
    if not username_matches_config:
        typer.echo(t("cli_web.set_password.note", username=username, configured=default_username))
    log.info("web_set_password_printed", jwt_secret_generated=jwt_secret_generated)
