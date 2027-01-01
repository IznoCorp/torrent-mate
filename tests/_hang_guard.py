"""The end of a test that no longer advances: every stack printed, then the whole process ended.

Playwright's synchronous API goes round for ever once its connection is gone under a waiting call: no exception, no
timeout of Playwright's, and a signal's handler never runs. One such test held a whole core for twenty-four minutes on
the operator's machine (2027-01-01). The watchdog is a thread of the interpreter's C side, so a test that goes round
cannot hold it back; the lane's server lives in the process and the browser on its pipe, so both end with it.
"""

from __future__ import annotations

import faulthandler
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

#: How long one browser test may take, its server and its browser included. The longest takes under a minute in CI.
BROWSER_TEST_S: Final = 180.0


@contextmanager
def ended_when_stuck(seconds: float, *, stacks_to: int) -> Iterator[None]:
    """End the process when the block lasts longer than it may.

    Args:
        seconds: How long the block may last.
        stacks_to: The file descriptor every thread's stack is written to first.

    Yields:
        Nothing.
    """
    faulthandler.dump_traceback_later(seconds, exit=True, file=stacks_to)
    try:
        yield
    finally:
        faulthandler.cancel_dump_traceback_later()
