"""The CLI's process-wide ``state`` does not outlive the test that changed it.

One test and a module-scoped fixture. The test leaves ``state`` as ``--quiet`` does. The fixture, of a wider
scope than the restore of ``tests/conftest.py``, is set up before it and torn down after it: its teardown
reads what the next test of the worker would see. Both run in one worker whatever the run's distribution —
as a pair of tests they did not: pytest-xdist may deal two tests of a file to two workers, and the second
then passed with nothing to read.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from rich.console import Console

from personalscraper.cli_state import state

#: The console the test leaves in ``state``, which the fixture must not find there after the restore.
_MUTED = Console(quiet=True)


@pytest.fixture(scope="module")
def read_after_the_restore() -> Iterator[list[bool]]:
    """Read ``state`` once the test's own fixtures are torn down.

    Yields:
        The list the test marks once it has muted the console.
    """
    muted: list[bool] = []
    yield muted

    assert muted, "the test muted the console"
    assert state["console"] is not _MUTED, "the muted console of the test was put back"
    assert state["quiet"] is False


def test_a_test_leaves_a_muted_console_in_the_state(read_after_the_restore):
    """Set ``state`` as the app's root callback does under ``--quiet``; the fixture reads what is left of it."""
    state["console"] = _MUTED
    state["quiet"] = True
    read_after_the_restore.append(True)

    assert state["console"].quiet is True
