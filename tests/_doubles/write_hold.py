"""Doubles for the hand commands' guard (``cli_helpers.write_hold.write_hold``).

A command test that is not about the guard stands it down: the command runs as if nothing else
wrote (:func:`free_hold`), or as if another writer held the library (:func:`busy_hold`). Both are
``new_callable`` factories, so ``patch(..., new_callable=free_hold)`` injects the recording mock as
an argument exactly as a ``patch(..., return_value=...)`` did. The guard's own behaviour is
``tests/unit/test_write_hold.py``'s.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import typer

from personalscraper.cli_state import state


def free_hold() -> MagicMock:
    """A ``write_hold`` that lets the command write; it records how it was called and when it was given back.

    Returns:
        The mock: calling it returns a context manager that does nothing; its ``released`` attribute counts
        the blocks that ended, on every way out.
    """
    hold = MagicMock(name="write_hold")
    hold.released = 0

    @contextmanager
    def _free(*_args: Any, **_kwargs: Any) -> Iterator[None]:
        """Hold nothing; count the release."""
        try:
            yield
        finally:
            hold.released += 1

    hold.side_effect = _free
    return hold


def busy_hold() -> MagicMock:
    """A ``write_hold`` that finds another writer: it says so and ends the command with the busy code.

    Returns:
        The mock: calling it prints the busy sentence and raises ``typer.Exit`` with the caller's ``exit_busy``.
    """

    def _busy(*_args: Any, **kwargs: Any) -> Any:
        """Print the busy sentence and end the command as the real guard does."""
        state["console"].print("[red]Another instance is running. Exiting.[/red]")
        raise typer.Exit(kwargs.get("exit_busy", 1))

    return MagicMock(name="write_hold", side_effect=_busy)
