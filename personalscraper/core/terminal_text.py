"""A command's output as text a person reads (row 536 D19).

A child process prints for a terminal: the structlog console colours its lines, and a progress bar moves
the cursor. Stored as it came, that output reads ``[2m2026-12-21[0m`` on a screen that is no terminal.
"""

from __future__ import annotations

import re
from typing import Final

#: A CSI sequence (colours, cursor moves, line clears) or an OSC one (a window title), ended by BEL or ST.
_ESCAPES: Final = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def strip_ansi(text: str) -> str:
    """Leave the terminal escapes out of *text*, and everything else in it.

    Args:
        text: Output as a terminal receives it.

    Returns:
        The same text with every colour, cursor and title sequence removed.
    """
    return _ESCAPES.sub("", text)
