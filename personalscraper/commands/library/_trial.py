"""How a deleting command's trial names what its real run would take: one entry per line.

The lines go through :func:`typer.echo`, never the Rich console: the console wraps a long path over
several lines and reads a bracketed folder name as markup. A trial run by v1's worker keeps those
lines alone, or one sentence when there is none: no summary payload. What could not be read follows,
one line each, so that sentence never stands alone for something nobody looked at.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

import typer

from personalscraper.cli_helpers.output import emit
from personalscraper.cli_state import state
from personalscraper.core.unread import Unread
from personalscraper.i18n import t, t_code
from personalscraper.logger import TRIAL_ENV


def is_trial() -> bool:
    """Whether a person reads this output as a trial, before the real run.

    Returns:
        ``True`` when v1's worker started the command as a deleting action's dry run.
    """
    return bool(os.environ.get(TRIAL_ENV))


def nothing_deleted() -> str:
    """The sentence of a trial whose real run would delete nothing.

    Returns:
        The sentence.
    """
    return t("cli_library.trial.nothing_deleted")


def would_delete(entry: object) -> str:
    """The line naming one file, folder or index entry the real run would delete.

    Args:
        entry: Its path, or ``index:media_item/<id> <title>``.

    Returns:
        The line.
    """
    return t("cli_library.trial.would_delete", entry=str(entry))


def would_delete_row(item_id: int, title: object) -> str:
    """The line naming one index row the real run would delete.

    Args:
        item_id: ``media_item.id``.
        title: Its title.

    Returns:
        The line.
    """
    # The identity the destruction journal records the row under, then the title a person reads.
    return would_delete(f"index:media_item/{item_id} {title}")


def would_rewrite(path: object) -> str:
    """The line naming one file whose present content the real run would destroy.

    Args:
        path: The file.

    Returns:
        The line.
    """
    return t("cli_library.trial.would_rewrite", entry=str(path))


def echo_unread(unread: Sequence[Unread]) -> None:
    """Print one line per thing not read, each once.

    Args:
        unread: What the pass could not read.
    """
    for one in dict.fromkeys(unread):
        entry = one.entry
        if one.season is not None:
            entry = t("cli_library.trial.season", entry=entry, season=one.season)
        reason = t_code("cli_library.trial.reason", one.reason)
        typer.echo(t("cli_library.trial.not_read", entry=entry, reason=reason))


def echo_trial(lines: Sequence[str], unread: Sequence[Unread], *, nothing: str | None = None) -> None:
    """Print a dry run's lines, then what it could not read.

    Args:
        lines: One line per entry named.
        unread: What the pass could not read.
        nothing: The sentence of a trial with no line; :func:`nothing_deleted` by default.
    """
    for line in lines or ([nothing or nothing_deleted()] if is_trial() else []):
        typer.echo(line)
    echo_unread(unread)


def emit_with_trial(
    payload: dict[str, Any], lines: Sequence[str], *, nothing: str | None = None, unread: Sequence[Unread] = ()
) -> None:
    """Emit a command's summary, followed in the readable format by the trial's lines.

    Args:
        payload: The summary, which ``--format json`` and ``plain`` print alone, and a trial leaves out.
        lines: One line per entry named; empty on a real run.
        nothing: The sentence of a trial with no line; :func:`nothing_deleted` by default.
        unread: What a dry run could not read; empty on a real run.
    """
    if is_trial():
        echo_trial(lines, unread, nothing=nothing)
        return

    def _render() -> None:
        state["console"].print(payload)
        echo_trial(lines, unread)

    emit(payload, rich_renderer=_render)
