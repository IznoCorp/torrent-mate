"""Format-aware output helper consumed by CLI commands.

Provides :func:`emit` as the single dispatch point for format-aware output
(rich, plain, or json) based on the global ``state["format"]`` value set
by the top-level ``--format`` callback.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import Any

import typer

from personalscraper.cli_helpers.write_hold import RUN_UID_ENV
from personalscraper.cli_state import state
from personalscraper.logger import get_logger

log = get_logger("cli.output")


def for_interface() -> bool:
    """Whether a run asked from the interface reads this output, and words the result itself.

    Such a command prints its result as one JSON line and none of its terminal sentences: a flag to
    add, a file's path on the server or a table drawn in characters says nothing on a page.

    Returns:
        ``True`` for a child of the worker that prints for a person.
    """
    return bool(os.environ.get(RUN_UID_ENV)) and state["format"] == "rich"


def print_payload(payload: dict[str, Any] | str) -> None:
    """Print a payload no renderer words, in the readable format.

    A run asked from the interface prints it as one JSON line: the interface words it from the
    catalogue, and could not read the console's Python representation, folded at its width.

    Args:
        payload: The payload.
    """
    if for_interface() and not isinstance(payload, str):
        typer.echo(json.dumps(payload, default=str))
    else:
        state["console"].print(payload)


def emit(
    payload: dict[str, Any] | str,
    *,
    rich_renderer: Callable[[], None] | None = None,
) -> None:
    """Print *payload* according to the global ``--format`` choice.

    Args:
        payload: A dict (structured data) or a plain string.
        rich_renderer: Optional Rich rendering callback, called when
            ``--format rich``.  When not provided, Rich mode falls back
            to ``console.print(payload)``.

    - ``rich`` → call *rich_renderer* (or :func:`print_payload`).
    - ``plain`` → ``typer.echo(str(payload))`` for strings, or ``key: value``
      lines for dicts.
    - ``json`` → ``typer.echo(json.dumps(payload, default=str, indent=2))``.

    If *rich_renderer* raises, the exception is logged as
    ``emit_rich_renderer_failed`` and output falls back to
    ``console.print(payload)``.

    Note: this module is the legitimate CLI output boundary — Typer's
    ``echo`` is used (not ``print``) so the ``check_logging.py`` no-print
    rule passes uniformly across the codebase.
    """
    fmt: str = state["format"]

    if fmt == "json":
        typer.echo(json.dumps(payload, default=str, indent=2))
    elif fmt == "rich":
        if rich_renderer is not None:
            try:
                rich_renderer()
            except Exception:
                log.error("emit_rich_renderer_failed", exc_info=True)
                print_payload(payload)
        else:
            print_payload(payload)
    else:  # plain
        if isinstance(payload, str):
            typer.echo(payload)
        else:
            for key, value in payload.items():
                typer.echo(f"{key}: {value}")  # french-ok: layout only, a machine-readable key: value line
