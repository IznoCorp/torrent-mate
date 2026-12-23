"""The CLI's process-wide ``state`` does not outlive the test that changed it.

The two tests are a pair, in file order: the first leaves ``state`` as ``--quiet`` does, the second
reads what the next test of the worker would see.
"""

from __future__ import annotations

from rich.console import Console

from personalscraper.cli_state import state

#: The console of the pair's first test, which the second must not find in ``state``.
_MUTED = Console(quiet=True)


def test_a_test_leaves_a_muted_console_in_the_state():
    """The first of the pair: set ``state`` as the app's root callback does under ``--quiet``."""
    state["console"] = _MUTED
    state["quiet"] = True

    assert state["console"].quiet is True


def test_the_next_test_finds_the_console_unmuted():
    """The second of the pair: the muted console of the test before it was put back."""
    assert state["console"] is not _MUTED
    assert state["quiet"] is False
