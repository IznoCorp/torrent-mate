"""Torrent-client commands: ``torrents-list`` and ``torrents adopt``.

Split out of :mod:`personalscraper.commands.pipeline` (solidify — module-size
relief). Neither is a journaled pipeline step: they use :func:`per_step_boundary`
directly (no ``stream_events``) rather than the ``@boundary`` decorator the
pipeline steps carry. ``torrents-list`` only reads. ``torrents adopt`` is the
switchover's one-off (K9 DESIGN § 5.2): it reads the client and adds tags,
nothing else.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

import typer

from personalscraper import cli_helpers
from personalscraper.cli_app import app as _root_app
from personalscraper.cli_app import command_with_telemetry
from personalscraper.cli_helpers import (
    handle_cli_errors,
    per_step_boundary,
)
from personalscraper.cli_state import state
from personalscraper.conf.models.api_config import ProductionScope
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from personalscraper.i18n import t
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Sequence

    from personalscraper.api.torrent._base import TorrentItem

log = get_logger("cli.torrents")

torrents_app = typer.Typer(help=t("cli_core.torrents.group_help"))


class _AdoptionClient(Protocol):
    """All of the torrent client that adoption is allowed: read, and add tags."""

    def get_all_hashes(self) -> set[str]:
        """Return every torrent's hash."""
        ...

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents of those hashes."""
        ...

    def add_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Add tags to a torrent."""
        ...


@command_with_telemetry("torrents-list", help=t("cli_core.torrents.list_help"))
@handle_cli_errors
def torrents_list(ctx: typer.Context) -> None:
    """List completed torrents from the active qBittorrent client.

    Prints one line per completed torrent (state / progress / size /
    seeding / name) and a summary count. Exits 2 with a friendly
    message when the torrent client is unreachable (auth lockout, IP
    ban, daemon down) so monitoring tools can branch on the exit
    code. Used by the ``pipeline-monitor`` skill's GATE 0 inventory.

    Output format respects the global ``--format`` flag.
    """
    from personalscraper.api.torrent._base import scoped, scoped_hashes  # noqa: PLC0415
    from personalscraper.api.torrent._errors import TORRENT_LISTING_ERRORS  # noqa: PLC0415
    from personalscraper.cli_helpers.output import emit  # noqa: PLC0415

    config = ctx.obj.config
    assert config is not None
    console = state["console"]
    settings = cli_helpers.get_settings()

    # Torrent client is boot-wired into AppContext (DESIGN D3) and read here
    # rather than built inline. None when no torrent client is configured
    # (DESIGN D9) — exit 2 so monitoring tools can branch on the code.
    # No stream_events: a listing command is not a journaled pipeline step.
    with per_step_boundary(config, settings, build_torrent_client=True) as app_context:
        client = app_context.torrent_client
        if client is None:
            console.print("[yellow]" + t("cli_core.torrents.no_client") + "[/yellow]")
            raise typer.Exit(2)

        try:
            scope = config.torrent.active_scope()
            torrents = scoped(client.get_completed(), scope)
            active_hashes = scoped_hashes(client, scope)
        except TORRENT_LISTING_ERRORS as exc:
            console.print("[yellow]" + t("cli_core.torrents.listing_failed_label") + "[/yellow] " + str(exc))
            raise typer.Exit(2) from exc

        payload = {
            "torrents": [
                {
                    "name": torrent.name,
                    "state": torrent.state,
                    "progress": torrent.progress,
                    "size_gb": torrent.size_bytes / (1024**3),
                    "seeding": client.is_seeding(torrent),
                }
                for torrent in torrents
            ],
            "completed": len(torrents),
            "tracked": len(active_hashes),
        }
        emit(payload, rich_renderer=lambda: _print_torrents_rich(payload))


def _adoption_tags(item: TorrentItem, scope: ProductionScope) -> list[str]:
    """Return the tags adoption owes one torrent of production (K9 DESIGN § 5.2).

    Args:
        item: A torrent outside the sandboxes.
        scope: Production's scope.

    Returns:
        ``seed-only`` first where the torrent is ``seed-pure`` without it, then the instance tags
        it lacks; empty for a torrent already adopted.
    """
    from personalscraper.api.torrent._base import tags_to_take  # noqa: PLC0415

    seed_only = [SEED_ONLY] if SEED_PURE in item.tags and SEED_ONLY not in item.tags else []
    return seed_only + tags_to_take(item, scope)


@torrents_app.command("adopt", help=t("cli_core.torrents.adopt.help"))
@handle_cli_errors
def torrents_adopt(
    ctx: typer.Context,
    apply: bool = typer.Option(False, "--apply", help=t("cli_core.torrents.adopt.apply_help")),
) -> None:
    """Mark the torrents already in the client as production's; a preview unless ``--apply``.

    Every torrent outside the sandboxes takes the instance tags, and ``seed-only`` too where it
    is ``seed-pure``. One request per torrent carries both. Nothing is paused, moved,
    re-categorised nor removed, and a sandbox's torrent gets nothing.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.
        apply: Add the tags; without it nothing is written.

    Raises:
        typer.Exit: Code 1 without ``production_scope`` or when a tag was refused; code 2
            without a torrent client or when it cannot be listed.
    """
    from personalscraper.api.torrent._base import scoped  # noqa: PLC0415
    from personalscraper.api.torrent._errors import TORRENT_LISTING_ERRORS  # noqa: PLC0415

    config = ctx.obj.config
    assert config is not None
    console = state["console"]
    scope = config.torrent.active_scope()
    if not isinstance(scope, ProductionScope):
        console.print("[red]" + t("cli_core.torrents.adopt.no_production_scope") + "[/red]")
        raise typer.Exit(1)

    with per_step_boundary(config, cli_helpers.get_settings(), build_torrent_client=True) as app_context:
        client: _AdoptionClient | None = app_context.torrent_client
        if client is None:
            console.print("[yellow]" + t("cli_core.torrents.no_client") + "[/yellow]")
            raise typer.Exit(2)
        try:
            held = client.get_by_hashes(client.get_all_hashes())
        except TORRENT_LISTING_ERRORS as exc:
            console.print("[yellow]" + t("cli_core.torrents.listing_failed_label") + "[/yellow] " + str(exc))
            raise typer.Exit(2) from exc

        own = scoped(held, scope)
        owed = [(item, tags) for item in own if (tags := _adoption_tags(item, scope))]
        failed = 0
        for item, tags in owed:
            # Rich markup off: a release name holds brackets.
            row = f"{item.hash}  + {', '.join(tags)}  {item.name}"
            console.print(row, markup=False, highlight=False, soft_wrap=True)
            if not apply:
                continue
            try:
                client.add_tags(item.hash, tags)
            except TORRENT_LISTING_ERRORS as exc:
                failed += 1
                log.warning("torrents_adopt_tag_failed", info_hash=item.hash, error=type(exc).__name__)
                console.print("[yellow]" + t("cli_core.torrents.adopt.refused", info_hash=item.hash) + "[/yellow]")

    owed_count, own_count, left = str(len(owed)), str(len(own)), str(len(held) - len(own))
    log.info("torrents_adopt", apply=apply, owed=len(owed), failed=failed, own=len(own))
    if apply:
        marked = str(len(owed) - failed)
        summary = t("cli_core.torrents.adopt.summary", marked=marked, owed=owed_count, own=own_count, left=left)
    else:
        summary = t("cli_core.torrents.adopt.summary_dry_run", owed=owed_count, own=own_count, left=left)
    console.print(summary, soft_wrap=True)
    if failed:
        raise typer.Exit(1)


def _print_torrents_rich(payload: dict[str, object]) -> None:
    """Render the torrent list via Rich console.

    Args:
        payload: Dict with ``torrents`` list and ``completed``/``tracked`` counts.
    """
    from typing import cast  # noqa: PLC0415

    console = state["console"]
    torrents = cast("list[dict[str, object]]", payload.get("torrents", []))
    for row in torrents:
        seeding = t("cli_core.torrents.seeding") if row.get("seeding") else t("cli_core.torrents.idle")
        row_progress = cast(float, row.get("progress", 0))
        row_size_gb = cast(float, row.get("size_gb", 0))
        row_name = cast(str, row.get("name", ""))
        row_state = cast(str, row.get("state", ""))
        console.print(
            t(
                "cli_core.torrents.row",
                state=f"{row_state:<14}",
                progress=f"{row_progress * 100:5.1f}",
                size=f"{row_size_gb:7.2f}",
                seeding=f"{seeding:8}",
                name=row_name,
            )
        )
    summary = t("cli_core.torrents.total", completed=str(payload["completed"]), tracked=str(payload["tracked"]))
    console.print("[bold]" + t("cli_core.torrents.total_label") + "[/bold] " + summary)


# Register the torrents sub-group on the root Typer app (import side-effect, called by cli.py).
_root_app.add_typer(torrents_app, name="torrents")
