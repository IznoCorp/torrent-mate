"""Shared helpers used by Typer command modules."""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import typer
from pydantic import ValidationError
from rich.text import Text

from personalscraper.api.metadata.registry._errors import RegistryConfigError
from personalscraper.api.tracker._errors import TrackerConfigError
from personalscraper.cli_state import AppCtx, state
from personalscraper.conf.staging import ensure_staging_tree as _ensure_staging_tree
from personalscraper.config import get_settings
from personalscraper.core._contracts import ApiError
from personalscraper.core.app_context import AppContext
from personalscraper.core.closing import close_each
from personalscraper.core.event_bus import current_correlation_id
from personalscraper.i18n import t
from personalscraper.ingest.ingest import run_ingest
from personalscraper.logger import get_logger
from personalscraper.subscribers.redis_stream import build_redis_publisher

log = get_logger("cli_helpers")

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.subscribers.redis_stream import RedisEventPublisher


@contextmanager
def per_step_boundary(
    config: Config,
    settings: Settings,
    *,
    build_torrent_client: bool = False,
    torrent_client_awaited: bool = False,
    stream_events: bool = False,
    trial: bool = False,
) -> Iterator[AppContext]:
    """Context manager wrapping the per-step CLI boundary.

    Builds an :class:`AppContext`, binds ``current_correlation_id`` for the
    duration of the block, and yields the context. On exit the ContextVar
    is reset and every resource closed, whether the body or one of the
    closings raised or not. Used by the per-step
    Typer subcommands (``ingest``, ``sort``, ``scrape``, ``verify``,
    ``enforce``, ``dispatch``, ``process``) so every event emitted during
    a standalone subcommand carries a correlation_id and lands on a bus
    consistent with ``personalscraper run``.

    Args:
        config: Loaded JSON5 configuration.
        settings: Loaded env-var settings.
        build_torrent_client: Forwarded to :func:`~personalscraper.app.composition.build_app_context`. Only
            the torrent-consuming subcommands (``ingest``, ``torrents_list``)
            pass True; the rest leave it False so they never contact the
            torrent daemon at boot (review #1/#2/#5).
        torrent_client_awaited: The boundary opens while the torrent client does not answer
            (:func:`~personalscraper.app.composition.build_app_context`).
        stream_events: When ``True``, wire the fail-soft Redis event
            publisher on the step bus so the run feeds the web UI live log
            feed (universal run journal). Only the pipeline step commands
            opt in; other consumers keep a publisher-free boundary.
        trial: A dry run: what it meets (a service that stops answering) is pushed to nobody.

    Yields:
        The fresh :class:`AppContext` bound for this invocation.
    """
    # Imported at call time so a patch of ``personalscraper.app.composition.build_app_context``
    # intercepts it (and so the CLI seam keeps no eager edge into the application layer).
    from personalscraper.app.composition import attach_tracker_health, build_app_context  # noqa: PLC0415
    from personalscraper.app.notifications.wiring import AttachedRelay, attach_push_relay  # noqa: PLC0415 — likewise

    app_context = build_app_context(
        config,
        settings,
        build_torrent_client=build_torrent_client,
        torrent_client_awaited=torrent_client_awaited,
    )
    # Every short-lived process passes here (the supervised acquisition worker, ``grab``, ``search``, ``seed``,
    # ``cross-seed``, the tunnel kernels): a refused download and the trackers' breakers on this bus are real
    # calls, and the tracker health hears of them (K5).
    attach_tracker_health(app_context.tracker_health, app_context.event_bus)
    # What the step bus carries (a service's breaker opening) is pushed to the accounts that receive it (K5).
    # A caller that attaches a relay of its own takes this one's place: a bus carries one.
    push_relay = (
        AttachedRelay(None)
        if trial
        else attach_push_relay(
            config, settings, app_context.event_bus, torrent_client=getattr(app_context, "torrent_client", None)
        )
    )
    redis_publisher: RedisEventPublisher | None = None

    def close_publisher() -> None:
        """Stop the live feed; its failure never masks the step's outcome."""
        if redis_publisher is None:
            return
        try:
            redis_publisher.close()
        except Exception:
            log.warning("per_step_boundary_publisher_close_failed", exc_info=True)

    def close_acquire() -> None:
        """Close the acquisition store, when the context holds one."""
        if app_context.acquire is not None:
            app_context.acquire.close()

    token = current_correlation_id.set(str(uuid4()))
    # Stream step events to the web UI live feed exactly like a full
    # ``personalscraper run`` (universal run journal, 2026-07-08). Opt-in:
    # only the pipeline step commands pass ``stream_events=True`` — the many
    # other boundary consumers (library-*, grab, seed, …) keep a clean stdout
    # (several of their tests parse strict JSON output, and the publisher's
    # fail-soft warnings would pollute it when Redis is absent). The builder
    # is gated on ``web.enabled`` and fail-soft — Redis down never blocks a
    # step command.
    try:
        if stream_events:
            redis_publisher = build_redis_publisher(app_context.event_bus, config.web, origin="cli")
        yield app_context
    finally:
        # The pushes first: they are sent while everything they may read is still open.
        close_each(
            push_relay.close,
            close_publisher,
            lambda: current_correlation_id.reset(token),
            app_context.provider_registry.close,
            close_acquire,
        )


def _format_validation(exc: ValidationError) -> str:
    """Format pydantic ValidationError as a user-friendly one-liner."""
    parts: list[str] = []
    for err in exc.errors():
        field = " → ".join(str(loc) for loc in err["loc"])
        parts.append(f"{field}: {err['msg']}")
    return "; ".join(parts)


def _told(label_key: str, event: str, message: str) -> typer.Exit:
    """Say on the console why a command stops, and keep it in the log.

    Args:
        label_key: The key of the words before the reason.
        event: The log's event.
        message: The reason.

    Returns:
        The exit to raise, code 1.
    """
    get_logger("cli").error(event, message=message)
    # The reason is text, never markup: « [missing_credentials] » would vanish as a style.
    state["console"].print(Text.assemble((t(label_key), "red"), " ", message))
    return typer.Exit(1)


def handle_cli_errors(func: Callable[..., Any]) -> Callable[..., Any]:
    """Say in words what a person can correct: a setting, a missing key, a service that does not answer.

    Args:
        func: The command.

    Returns:
        It, which exits 1 with the reason instead of a traceback.
    """

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except ValidationError as exc:
            raise _told("cli_core.helpers.config_error_label", "config_error", _format_validation(exc)) from exc
        except (RegistryConfigError, TrackerConfigError) as exc:
            reason = "; ".join(f"{one.provider}: {one.message}" for one in exc.issues)
            raise _told("cli_core.helpers.config_error_label", "config_error", reason) from exc
        except ApiError as exc:
            raise _told("cli_core.helpers.service_error_label", "service_error", str(exc)) from exc

    return wrapper


def _bootstrap_staging(ctx: typer.Context) -> None:
    """Call ensure_staging_tree if config is available on the legacy ``AppCtx``."""
    legacy: AppCtx = ctx.obj
    if legacy is not None and legacy.config is not None:
        _ensure_staging_tree(legacy.config)


def _resolve_category(ctx: typer.Context, category: str | None) -> str | None:
    """Resolve a --category CLI value to a canonical category_id."""
    if category is None:
        return None
    legacy: AppCtx = ctx.obj
    resolved: str | None = legacy.config.resolve_category_alias(category)  # type: ignore[union-attr]
    if resolved is None:
        conf = legacy.config
        alias_map = {cid: ccfg.aliases for cid, ccfg in conf.categories.items() if ccfg.aliases}  # type: ignore[union-attr]
        alias_hint = ", ".join(f"{cid}: {aliases}" for cid, aliases in sorted(alias_map.items()))
        valid_ids = ", ".join(sorted(conf.all_category_ids))  # type: ignore[union-attr]
        if alias_hint:
            msg = t(
                "cli_core.helpers.unknown_category_with_aliases",
                category=category,
                valid_ids=valid_ids,
                aliases=alias_hint,
            )
        else:
            msg = t("cli_core.helpers.unknown_category", category=category, valid_ids=valid_ids)
        typer.echo(t("cli_core.helpers.error_line", message=msg), err=True)
        raise typer.Exit(code=2)
    return resolved


# Re-export the generalised boundary() decorator + its bundle. Imported LAST so
# the helpers it depends on (``per_step_boundary``,
# ``_bootstrap_staging``) are already bound in this module's namespace when
# ``boundary`` imports them back from the package (no circular-import gap).
from personalscraper.cli_helpers.boundary import CommandContext, boundary  # noqa: E402

# ``get_settings`` / ``run_ingest`` / the four ``lock`` helpers above are
# re-exported here as the single shared seam for the Typer command modules
# (COMMANDS-CLI-03). Commands access them as ``cli_helpers.<helper>`` module
# attributes rather than importing ``personalscraper.cli`` — that dissolves the
# cli⇄commands facade import cycle (cli.py imports the command modules; the
# command modules must not import cli.py back). Keeping them as module
# attributes (not per-command ``from`` imports) preserves the single-target test
# seam: patching ``personalscraper.cli_helpers.<helper>`` intercepts every
# command at once (the ``importlib`` gotcha documented in boundary.py).
__all__ = [
    "CommandContext",
    "_bootstrap_staging",
    "_format_validation",
    "_resolve_category",
    "boundary",
    "get_settings",
    "handle_cli_errors",
    "per_step_boundary",
    "run_ingest",
]
