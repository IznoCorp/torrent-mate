"""Rewrite the shows' NFO texts an old fault left in another language than the library's.

Without ``--apply`` (the default) the texts are listed and nothing is written. Only a text that equals the provider's
in another language is rewritten; any other is a person's and is listed as left. Only titles and summaries change:
nothing is moved or renamed, no id is touched. ``--undo`` takes the last run back. Nothing schedules this.

Examples:
    personalscraper library-fix-nfo-language
    personalscraper library-fix-nfo-language --apply
    personalscraper library-fix-nfo-language --undo --apply
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import typer

from personalscraper import cli_helpers
from personalscraper.cli_app import app
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.cli_helpers.output import emit, for_interface, print_payload
from personalscraper.commands.library._trial import echo_unread
from personalscraper.core.unread import UnreadReason
from personalscraper.i18n import t, t_code
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.maintenance.nfo_language import Catalogue, NfoText, ShowTexts

log = get_logger("commands.library.fix_nfo_language")


@app.command("library-fix-nfo-language", help=t("cli_library.nfo_language.command_help"))
@handle_cli_errors
def library_fix_nfo_language(
    ctx: typer.Context,
    apply: bool = typer.Option(False, "--apply", help=t("cli_library.nfo_language.apply_help")),
    undo: bool = typer.Option(False, "--undo", help=t("cli_library.nfo_language.undo_help")),
) -> None:
    """List, and with ``--apply`` rewrite, the texts the old fault wrote in another language.

    Args:
        ctx: Typer context carrying the loaded configuration.
        apply: Write; the default only lists.
        undo: Take the last run back instead.

    Raises:
        typer.Exit: Code 1 when the configured language is one TVDB cannot be asked in.
    """
    from personalscraper.api.metadata._tvdb_parsers import knows_language  # noqa: PLC0415

    config = ctx.obj.config
    if undo:
        _undo(config, apply=apply)
        return
    if not knows_language(config.scraper.language):
        typer.echo(t("cli_library.nfo_language.unknown_language", language=config.scraper.language), err=True)
        raise typer.Exit(code=1)
    _repair(config, apply=apply)


def _catalogue(config: Config) -> Catalogue:
    """TVDB, in the configured language.

    Args:
        config: The configuration.

    Returns:
        The client.
    """
    from personalscraper.app.composition import build_provider_registry  # noqa: PLC0415
    from personalscraper.core.event_bus import EventBus  # noqa: PLC0415

    registry = build_provider_registry(config, cli_helpers.get_settings(), event_bus=EventBus())
    return cast("Catalogue", registry.get("tvdb"))


def _follower(config: Config, untold: list[str]) -> Callable[[Path], None]:
    """How the index and Plex are told a folder was written in.

    Args:
        config: The configuration.
        untold: Receives the folders Plex did not take the word of.

    Returns:
        What to call with each folder.
    """
    from personalscraper.api.plex import PlexClient  # noqa: PLC0415
    from personalscraper.app.tunnels.filed_index import owe_written  # noqa: PLC0415
    from personalscraper.conf.plex_scope import library_settings  # noqa: PLC0415

    server = library_settings(config, cli_helpers.get_settings())
    plex = PlexClient(server.plex_url, server.plex_token) if server.plex_token else None

    def follow(folder: Path) -> None:
        """Have the index and Plex read a folder again.

        Args:
            folder: The show's folder.
        """
        owe_written(config, [folder])
        if plex is not None:
            accepted = plex.changed(folder)
            log.info("library_fix_nfo_language_plex", path=str(folder), accepted=accepted)
            untold.extend([] if accepted else [folder.name])

    return follow


def _repair(config: Config, *, apply: bool) -> None:
    """List, or rewrite, the fault's texts.

    Args:
        config: The configuration.
        apply: Write.
    """
    from personalscraper.maintenance.nfo_language import repair_nfo_language  # noqa: PLC0415

    untold: list[str] = []
    found = repair_nfo_language(config, apply=apply, catalogue=_catalogue(config), on_written=_follower(config, untold))
    payload: dict[str, Any] = {
        "apply": apply,
        "texts_rewritten" if apply else "texts_to_rewrite": found.count(),
        "texts_left": sum(len(show.left) for show in found.shows),
        "shows_compared": found.looked_at,
        "shows_without_tvdb_id": found.without_id,
        "shows_not_read": sum(one.reason is UnreadReason.CATALOGUE for one in found.unread),
        "nfo_groups": [{"title": show.folder.name, "notes": _lines(show, apply=apply)} for show in found.shows],
        **({"plex_untold": untold} if untold else {}),
    }

    def render() -> None:
        """Print the facts the interface words, or a terminal's lines."""
        if for_interface():
            print_payload(payload)
        else:
            for group in payload["nfo_groups"]:
                # ``typer.echo``, not the Rich console: a folder such as ``Title [UNCUT]`` is not markup.
                typer.echo(group["title"])
                for note in group["notes"]:
                    typer.echo("  " + note)
            counts: dict[str, Any] = {
                "texts": found.count(),
                "left": payload["texts_left"],
                "shows": found.looked_at,
                "without": found.without_id,
                "unanswered": payload["shows_not_read"],
            }
            typer.echo(
                t("cli_library.nfo_language.summary_applied", **counts)
                if apply
                else t("cli_library.nfo_language.summary_dry_run", **counts)
            )
            for name in untold:
                typer.echo(t("cli_library.nfo_language.plex_untold", name=name))
        echo_unread(found.unread)

    emit(
        {**payload, "unread": [{"entry": one.entry, "reason": one.reason} for one in found.unread]},
        rich_renderer=render,
    )


def _by_file(texts: list[NfoText]) -> dict[str, str]:
    """The elements named of each file, in words.

    Args:
        texts: The texts.

    Returns:
        ``{file: words}``.
    """
    found: dict[str, list[str]] = {}
    for one in texts:
        word = t_code("cli_library.nfo_language.element", one.element)
        found.setdefault(one.file, []).append(word)
    return {file: ", ".join(dict.fromkeys(words)) for file, words in found.items()}


def _lines(show: ShowTexts, *, apply: bool) -> list[str]:
    """What becomes of a show's texts, one sentence per file.

    Args:
        show: The show.
        apply: Whether they were written.

    Returns:
        The sentences.
    """
    rewritten = [
        t("cli_library.nfo_language.rewritten_line", file=file, elements=words)
        if apply
        else t("cli_library.nfo_language.rewrite_line", file=file, elements=words)
        for file, words in _by_file(show.rewritten).items()
    ]
    left = [
        t("cli_library.nfo_language.left_line", file=file, elements=words)
        for file, words in _by_file(show.left).items()
    ]
    refused = [t_code("cli_library.nfo_language.kept", show.kept)] if show.kept is not None else []
    return rewritten + left + refused


def _undo(config: Config, *, apply: bool) -> None:
    """Say, or take, the last run back.

    Args:
        config: The configuration.
        apply: Write.
    """
    from personalscraper.maintenance.nfo_language import undo_nfo_language  # noqa: PLC0415

    untold: list[str] = []
    undone = undo_nfo_language(config, apply=apply, on_written=_follower(config, untold))
    lines = [str(path) for path in undone.restored]
    kept = [
        t(
            "cli_library.nfo_language.undo_kept_line",
            file=str(one.file),
            reason=t_code("cli_library.nfo_language.kept", one.why),
        )
        for one in undone.kept
    ]
    if undone.nothing:
        kept = [t("cli_library.nfo_language.nothing_to_undo")]
    payload: dict[str, Any] = {
        "apply": apply,
        "files_restored" if apply else "files_to_restore": len(undone.restored),
        "files_kept": len(undone.kept),
        "nfo_groups": [
            {"title": title, "notes": notes}
            for title, notes in (
                (t("cli_library.nfo_language.restored_title"), lines),
                (t("cli_library.nfo_language.kept_title"), kept),
            )
            if notes
        ],
        **({"plex_untold": untold} if untold else {}),
    }

    def render() -> None:
        """Print the facts the interface words, or a terminal's lines."""
        if for_interface():
            print_payload(payload)
            return
        for group in payload["nfo_groups"]:
            typer.echo(group["title"])
            for note in group["notes"]:
                typer.echo("  " + note)
        for name in untold:
            typer.echo(t("cli_library.nfo_language.plex_untold", name=name))

    emit(payload, rich_renderer=render)
