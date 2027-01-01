"""Keep the best copy of each medium one index row holds in several folders, and delete the others.

Over the one-row groups of ``library-duplicates-by-id``: each copy is scored by the configured
acquisition ranking on the facts the index holds, and the lesser copies are deleted. A group the
facts do not settle is kept whole and reported with its reason. Nothing schedules it.

``--in-folder`` looks instead for several videos of one episode inside one folder
(``app/library/episode_copies.py``).

``--apply`` deletes; without it (the default) the verdicts are printed, with each copy's
translated facts and score, and nothing is written to the disks. Either way, a compared video whose
indexed streams are older than its file is read again first (its headers), and ``library.db`` holds its tracks.

Examples:
    personalscraper library-keep-best-copy
    personalscraper library-keep-best-copy --apply
    personalscraper --format json library-keep-best-copy
    personalscraper library-keep-best-copy --in-folder
    personalscraper library-keep-best-copy --in-folder --apply --show 255968
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from personalscraper.cli_app import app
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.cli_helpers.output import emit, for_interface, print_payload
from personalscraper.commands.library._trial import echo_trial
from personalscraper.i18n import format_decimal, t, t_code

if TYPE_CHECKING:
    from personalscraper.app.library.copies import FileFacts, GroupReport
    from personalscraper.app.library.episode_copies import EpisodeCopies
    from personalscraper.conf.models.config import Config


@app.command("library-keep-best-copy", help=t("cli_library.keep_best_copy.command_help"))
@handle_cli_errors
def library_keep_best_copy(
    ctx: typer.Context,
    apply: bool = typer.Option(False, "--apply", help=t("cli_library.keep_best_copy.apply_help")),
    config: Path | None = typer.Option(None, "--config", "-c", help=t("cli_library.keep_best_copy.config_help")),
    in_folder: bool = typer.Option(False, "--in-folder", help=t("cli_library.keep_best_copy.in_folder_help")),
    show: list[str] | None = typer.Option(None, "--show", help=t("cli_library.keep_best_copy.show_help")),
) -> None:
    """Print, and with ``--apply`` carry out, which copy of each duplicated medium stays.

    Args:
        ctx: Typer context carrying the loaded configuration.
        apply: Delete the lesser copies; the default only prints them.
        config: ``config.json5`` or its directory, when the context holds none.
        in_folder: Look instead for several videos of one episode inside one folder.
        show: With ``--in-folder``, the only shows acted on, by title or provider id.

    Raises:
        typer.Exit: Code 1 when the deletion is refused (a run holds the pipeline lock, the
            seed obligations or the index cannot be read, a read-only instance), or when with
            ``--apply`` a file that should have gone did not.
    """
    from personalscraper.app.composition import build_app_services  # noqa: PLC0415
    from personalscraper.app.errors import AppRefusal  # noqa: PLC0415
    from personalscraper.conf.loader import load_config  # noqa: PLC0415
    from personalscraper.config import get_settings  # noqa: PLC0415
    from personalscraper.core.event_bus import EventBus  # noqa: PLC0415

    if show and not in_folder:
        typer.echo(t("cli_library.keep_best_copy.show_needs_in_folder"), err=True)
        raise typer.Exit(code=1)
    cfg = ctx.obj.config if ctx.obj is not None else load_config(config)
    if in_folder:
        _in_folder(cfg, apply=apply, shows=show or [])
        return
    services = build_app_services(cfg, get_settings(), event_bus=EventBus())
    try:
        groups = services.deletion.delete_lesser_copies(
            services.credentials.system_actor(),
            cfg.ranking,
            apply=apply,
            # The maintenance runner's run (see library-clean); none when typed by hand.
            run_uid=os.environ.get("PERSONALSCRAPER_RUN_UID") or None,
        )
    except AppRefusal as exc:
        typer.echo(t("cli_library.keep_best_copy.refused", code=str(exc.code)), err=True)
        raise typer.Exit(code=1) from exc
    finally:
        services.close()

    verdicts = [str(copy.verdict) for group in groups for copy in group.copies]
    counted = "deleted" if apply else "to_delete"
    payload: dict[str, Any] = {
        "apply": apply,
        counted: verdicts.count("deleted" if apply else "delete"),
        "failed": verdicts.count("failed"),
        "kept_whole": sum(1 for group in groups if group.reason is not None),
        "groups": [_group(group) for group in groups],
    }

    def _render() -> None:
        """Print the groups: as facts the interface words, or as a terminal's lines."""
        if not for_interface():
            _print(groups, apply=apply, count=payload[counted])
            return
        print_payload(
            {
                "apply": apply,
                "copies_deleted" if apply else "copies_to_delete": payload[counted],
                "copies_not_deleted": payload["failed"],
                "kept_whole": payload["kept_whole"],
                "copy_groups": [
                    {"title": group.title, "notes": _group_lines(group, for_page=True)} for group in groups
                ],
            }
        )
        if not groups:
            echo_trial([], [])

    emit(payload, rich_renderer=_render)
    if apply and payload["failed"]:
        raise typer.Exit(code=1)


def _in_folder(cfg: Config, *, apply: bool, shows: Sequence[str]) -> None:
    """Print, and with ``--apply`` carry out, which video of each episode doubled inside a folder stays.

    Args:
        cfg: The configuration.
        apply: Delete the lesser videos.
        shows: The only shows acted on; every one when empty.

    Raises:
        typer.Exit: Code 1 when the deletion is refused, or when with ``--apply`` a file that should have gone did
            not.
    """
    from personalscraper.acquire.catalogue import CatalogueStore  # noqa: PLC0415
    from personalscraper.app.composition import build_app_services  # noqa: PLC0415
    from personalscraper.app.errors import AppRefusal  # noqa: PLC0415
    from personalscraper.app.library.catalogue import catalogue_key  # noqa: PLC0415
    from personalscraper.config import get_settings  # noqa: PLC0415
    from personalscraper.core.event_bus import EventBus  # noqa: PLC0415

    def titles(ids: Mapping[str, int | str], canonical: str | None) -> dict[tuple[int, int], str]:
        key = catalogue_key(ids, canonical)
        if key is None or cfg.acquire.db_path is None:
            return {}
        store = CatalogueStore.read_only(cfg.acquire.db_path)
        try:
            return {(one.season, one.episode): one.title for one in store.episodes(*key) or [] if one.title}
        except (OSError, sqlite3.Error):  # unknown: two titles of one content then keep both
            return {}
        finally:
            store.close()

    services = build_app_services(cfg, get_settings(), event_bus=EventBus())
    try:
        chosen, left = services.deletion.delete_episode_copies(
            services.credentials.system_actor(),
            cfg.ranking,
            apply=apply,
            titles=titles,
            shows=shows,
            run_uid=os.environ.get("PERSONALSCRAPER_RUN_UID") or None,
        )
    except AppRefusal as exc:
        typer.echo(t("cli_library.keep_best_copy.refused", code=str(exc.code)), err=True)
        raise typer.Exit(code=1) from exc
    finally:
        services.close()

    def total(entries: Sequence[EpisodeCopies], verdict: str) -> tuple[int, int]:
        sizes = [one.size_bytes for entry in entries for one in entry.files if one.verdict == verdict]
        return len(sizes), sum(sizes)

    count, size = total(chosen, "deleted" if apply else "delete")
    left_count, left_size = total(left, "delete")
    kept = sum(1 for entry in chosen if entry.reason is not None)
    payload = {
        "apply": apply,
        "deleted" if apply else "to_delete": count,
        "size_bytes": size,
        # A file found to differ was listed to go and did not: counted, its own verdict saying why.
        "failed": total(chosen, "failed")[0] + total(chosen, "differs")[0],
        "kept_whole": kept,
        "left_in_other_shows": left_count,
        "left_size_bytes": left_size,
        "episodes": [
            {
                "show": entry.title,
                "show_id": entry.show_id,
                "episode": entry.episode,
                "folder": entry.folder,
                "reason": entry.reason,
                "detail": entry.detail,
                "identical": entry.identical and all(one.verdict != "differs" for one in entry.files),
                "files": [
                    {"file": one.path.name, "verdict": one.verdict, "size_bytes": one.size_bytes} for one in entry.files
                ],
            }
            for entry in chosen
        ],
    }

    def _render() -> None:
        """Print each episode's videos, why, and the totals."""
        for entry in chosen:
            typer.echo(" ".join((entry.title, entry.show_id, entry.episode, entry.folder)))  # data only, no words
            for one in entry.files:
                label = t_code("cli_library.keep_best_copy.verdict", one.verdict)
                typer.echo(
                    "  "
                    + t(
                        "cli_library.keep_best_copy.copy_told",
                        verdict=label,
                        folder=one.path.name,
                        facts=_gigabytes(one.size_bytes),
                    )
                )
            if any(one.verdict == "differs" for one in entry.files):
                continue  # each file's own line says why it stayed: « same content » would say the opposite
            if entry.reason is None:
                same = t("cli_library.keep_best_copy.why_identical")
                typer.echo("  " + (same if entry.identical else t("cli_library.keep_best_copy.why_deleted")))
            else:
                reason = t_code("cli_library.keep_best_copy.reason", entry.reason)
                detail = f" ({entry.detail})" if entry.detail else ""
                typer.echo("  " + t("cli_library.keep_best_copy.kept_whole", reason=reason) + detail)
        if apply:
            typer.echo(t("cli_library.keep_best_copy.episodes_applied", files=count, size=_gigabytes(size), kept=kept))
        else:
            typer.echo(t("cli_library.keep_best_copy.episodes_dry_run", files=count, size=_gigabytes(size), kept=kept))
        if shows:
            typer.echo(t("cli_library.keep_best_copy.left", files=left_count, size=_gigabytes(left_size)))

    emit(payload, rich_renderer=_render)
    if apply and payload["failed"]:
        raise typer.Exit(code=1)


def _gigabytes(size: int) -> str:
    """A size as a person reads it."""
    return f"{format_decimal(size / 1024**3)} {t('units.gb')}"


def _group_lines(group: GroupReport, *, for_page: bool = False) -> list[str | dict[str, Any]]:
    """What becomes of each copy of one medium, and why, one sentence each.

    Args:
        group: The medium's copies.
        for_page: A copy's line is given with its exact bytes, ``%size%`` standing where the interface writes
            the size: a rounded figure wrote a small copy « 0,0 Go ».

    Returns:
        One entry per copy, then why, then what Plex was told.
    """
    lines: list[str | dict[str, Any]] = []
    for copy in group.copies:
        held = sum(one.size_bytes or 0 for one in copy.files)
        size = "%size%" if for_page else f"{format_decimal(held / 1024**3)} {t('units.gb')}"
        seen = sorted({" ".join(filter(None, (one.resolution, one.codec))) for one in copy.files} - {""})
        facts = ", ".join([*seen, size])
        label = t_code("cli_library.keep_best_copy.verdict", copy.verdict)
        line = t("cli_library.keep_best_copy.copy_told", verdict=label, folder=copy.folder, facts=facts)
        lines.append({"text": line, "size_bytes": held} if for_page else line)
    if group.reason is None:
        lines.append(t("cli_library.keep_best_copy.why_deleted"))
    else:
        reason = t_code("cli_library.keep_best_copy.reason", group.reason)
        detail = f" ({group.detail})" if group.detail else ""
        lines.append(t("cli_library.keep_best_copy.kept_whole", reason=reason) + detail)
    if group.plex is not None:
        outcome = t_code("cli_maintenance.keep_best_copy.plex_outcome", group.plex)
        lines.append(t("cli_library.keep_best_copy.plex", outcome=outcome))
    return lines


def _group(group: GroupReport) -> dict[str, Any]:
    """One group as the JSON output carries it."""
    return {
        "provider": group.provider,
        "provider_id": group.provider_id,
        "item_id": group.item_id,
        "title": group.title,
        "reason": group.reason,
        "detail": group.detail,
        "plex": group.plex,
        "copies": [
            {
                "folder": copy.folder,
                "verdict": copy.verdict,
                "score": copy.score,
                "files": [
                    {
                        "file": one.name,
                        "resolution": one.resolution,
                        "codec": one.codec,
                        "audio": list(one.audio),
                        "language": one.language,
                        "format": one.format,
                        "size_bytes": one.size_bytes,
                        "duration_ms": one.duration_ms,
                        "audio_languages": sorted(one.audio_languages),
                        "audio_unnamed": one.audio_unnamed,
                        "subtitle_languages": sorted(one.subtitle_languages),
                        "score": one.score,
                    }
                    for one in copy.files
                ],
            }
            for copy in group.copies
        ],
    }


def _file_line(one: FileFacts) -> str:
    """One video's translated facts and score; an unread fact shows as ``?``."""
    return t(
        "cli_library.keep_best_copy.file_line",
        file=one.name,
        resolution=one.resolution or "?",
        codec=one.codec or "?",
        audio="+".join(one.audio) or "?",
        marker=one.language or "?",
        format=one.format,
        size=one.size_bytes,
        duration="?" if one.duration_ms is None else str(timedelta(seconds=one.duration_ms // 1000)),
        audio_languages=", ".join(
            [*sorted(one.audio_languages), *([t("cli_library.keep_best_copy.unnamed")] if one.audio_unnamed else [])]
        )
        or "-",
        subtitle_languages=", ".join(sorted(one.subtitle_languages)) or "-",
        score="?" if one.score is None else one.score,
    )


def _print(groups: Sequence[GroupReport], *, apply: bool, count: int) -> None:
    """Print each group's verdict, its copies' facts and scores, and the totals.

    ``typer.echo``, not the Rich console: a folder such as ``Title [UNCUT]`` is not markup.
    """
    for group in groups:
        typer.echo(" ".join((group.title, group.provider, group.provider_id)))  # data only, no words
        for copy in group.copies:
            label = t_code("cli_library.keep_best_copy.verdict", copy.verdict)
            score = "?" if copy.score is None else copy.score
            typer.echo("  " + t("cli_library.keep_best_copy.copy_line", verdict=label, folder=copy.folder, score=score))
            for one in copy.files:
                typer.echo("      " + _file_line(one))
        if group.reason is None:
            typer.echo("  " + t("cli_library.keep_best_copy.why_deleted"))
        else:
            reason = t_code("cli_library.keep_best_copy.reason", group.reason)
            detail = f" ({group.detail})" if group.detail else ""
            typer.echo("  " + t("cli_library.keep_best_copy.kept_whole", reason=reason) + detail)
        if group.plex is not None:
            typer.echo(
                "  "
                + t(
                    "cli_library.keep_best_copy.plex",
                    outcome=t_code("cli_maintenance.keep_best_copy.plex_outcome", group.plex),
                )
            )
    kept = sum(1 for group in groups if group.reason is not None)
    if apply:
        typer.echo(t("cli_library.keep_best_copy.summary_applied", copies=count, kept=kept))
    else:
        typer.echo(t("cli_library.keep_best_copy.summary_dry_run", copies=count, kept=kept))
