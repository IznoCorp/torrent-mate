"""Give the library's subtitles the names Plex reads: beside their video, with their language.

A subtitle filed before its release's folders were read stays in ``Subs/``, or beside its video under a name that says
no language: Plex attaches the first to nothing and shows the second as « Unknown ». Nothing schedules this.

``--apply`` renames; without it (the default) each name is proposed and nothing is touched. No video ever is.

Examples:
    personalscraper library-name-subtitles
    personalscraper library-name-subtitles --apply
    personalscraper --format json library-name-subtitles
"""

from __future__ import annotations

import os
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from personalscraper import cli_helpers
from personalscraper.cli_app import app
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.cli_helpers.output import emit, for_interface, print_payload
from personalscraper.commands.library._trial import echo_unread
from personalscraper.i18n import t, t_code
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.maintenance.subtitle_names import MediumNames, SubtitleNames

log = get_logger("commands.library.name_subtitles")


@app.command("library-name-subtitles", help=t("cli_library.name_subtitles.command_help"))
@handle_cli_errors
def library_name_subtitles(
    ctx: typer.Context,
    apply: bool = typer.Option(False, "--apply", help=t("cli_library.name_subtitles.apply_help")),
) -> None:
    """Propose, and with ``--apply`` give, the names the filed subtitles need for Plex to read them.

    Args:
        ctx: Typer context carrying the loaded configuration.
        apply: Give the names; the default only proposes them.
    """
    from personalscraper.api.plex import PlexClient  # noqa: PLC0415
    from personalscraper.app.composition import build_engine_ports  # noqa: PLC0415
    from personalscraper.app.tunnels.filed_index import owe_written  # noqa: PLC0415
    from personalscraper.cli_helpers import per_step_boundary  # noqa: PLC0415
    from personalscraper.conf.plex_scope import library_settings  # noqa: PLC0415
    from personalscraper.core.app_store import ensure_app_schema  # noqa: PLC0415
    from personalscraper.maintenance.subtitle_names import name_filed_subtitles  # noqa: PLC0415

    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    server = library_settings(config, settings)
    plex = PlexClient(server.plex_url, server.plex_token) if apply and server.plex_token else None

    untold: list[str] = []

    def follow(folder: Path) -> None:
        """Have the index and Plex read a folder again: both know its subtitles by their former names.

        Args:
            folder: The medium's folder.
        """
        owe_written(config, [folder])
        if plex is not None:
            accepted = plex.changed(folder)
            log.info("library_name_subtitles_plex", path=str(folder), accepted=accepted)
            untold.extend([] if accepted else [folder.name])

    if apply:
        # As the application does at boot: a journal whose store cannot be brought up refuses each name below.
        try:
            ensure_app_schema(config.app_db_path)
        except Exception as exc:  # noqa: BLE001
            log.error("library_name_subtitles.journal_store_unavailable", error=str(exc))
    with ExitStack() as opened:
        try:
            context = opened.enter_context(
                per_step_boundary(config, settings, build_torrent_client=True, trial=not apply)
            )
        except Exception as exc:  # noqa: BLE001
            # Without the client, only what a folder still owed its seeding seeds from is unknown: it keeps its names.
            log.warning("library_name_subtitles.no_torrent_client", error=type(exc).__name__)
            context = opened.enter_context(per_step_boundary(config, settings, trial=not apply))
        found = name_filed_subtitles(
            config,
            apply=apply,
            seeding=None if context.acquire is None else context.acquire.delete_authority,
            journal=build_engine_ports(config).destruction,
            on_named=follow,
            # The maintenance runner's run (see library-clean); none when typed by hand.
            run_uid=os.environ.get("PERSONALSCRAPER_RUN_UID") or None,
        )
    named = found.count(kept=False)
    payload: dict[str, Any] = {
        "apply": apply,
        "named" if apply else "to_name": named,
        "kept": found.count(kept=True),
        "media_looked_at": found.looked_at,
        "media": [
            {
                "folder": str(medium.folder),
                "subtitles": [
                    {"file": one.former, "name": one.name, "kept": one.kept, "silent": one.silent}
                    for one in medium.names
                ],
            }
            for medium in found.media
        ],
        "plex_untold": untold,
        "unread": [{"entry": one.entry, "reason": one.reason} for one in found.unread],
    }
    emit(payload, rich_renderer=lambda: _print(found, apply=apply, named=named, untold=untold))


def _lines(medium: MediumNames) -> list[str]:
    """What becomes of each of a medium's subtitles, one sentence each.

    Args:
        medium: The medium.

    Returns:
        The sentences.
    """
    return [
        (
            t("cli_library.name_subtitles.silent_line", file=one.former, name=one.name)
            if one.silent and one.name is not None
            else f"{one.former} → {one.name}"
        )
        if one.kept is None
        else t(
            "cli_library.name_subtitles.kept_line",
            file=one.former,
            reason=t_code("cli_library.name_subtitles.kept", one.kept),
        )
        for one in medium.names
    ]


def _print(found: SubtitleNames, *, apply: bool, named: int, untold: list[str]) -> None:
    """Print the names: as facts the interface words, or as a terminal's lines.

    Args:
        found: What the pass found.
        apply: Whether the names were given.
        named: How many were, or would be.
        untold: The media Plex did not take the word of: it shows the former names until it looks again.
    """
    if for_interface():
        print_payload(
            {
                "apply": apply,
                "subtitles_named" if apply else "subtitles_to_name": named,
                "subtitles_kept": found.count(kept=True),
                "subtitle_groups": [{"title": one.folder.name, "notes": _lines(one)} for one in found.media],
                **({"plex_untold": untold} if untold else {}),
            }
        )
    else:
        for medium in found.media:
            typer.echo(str(medium.folder))
            for line in _lines(medium):
                typer.echo("  " + line)
        typer.echo(
            t("cli_library.name_subtitles.summary_applied", subtitles=named, media=found.looked_at)
            if apply
            else t("cli_library.name_subtitles.summary_dry_run", subtitles=named, media=found.looked_at)
        )
        for one in untold:
            typer.echo(t("cli_library.name_subtitles.plex_untold", name=one))
    echo_unread(found.unread)
