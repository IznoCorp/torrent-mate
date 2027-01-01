"""What a trailer's title says of its language: dubbed in French, subtitled in French, or neither.

The order is the operator's (2027-01-01): a French trailer first, one subtitled in French next, an English one only
when there is neither.
"""

from __future__ import annotations

import re
from typing import Final, Literal

__all__ = ["french_of"]

_SUBTITLED: Final = re.compile(r"\b(?:vost\w*|stfr|sous[- ]titr\w*)\b", re.IGNORECASE)  # french-ok: titles read
_ORIGINAL: Final = re.compile(r"\bvo\b", re.IGNORECASE)
_SPOKEN: Final = re.compile(
    r"\b(?:vf[fiq]?|french|fran[cç]aise?|bandes?[- ]annonces?)\b",  # french-ok: titles read
    re.IGNORECASE,
)


def french_of(title: str) -> Literal["spoken", "subtitled", None]:
    """Read in a trailer's title whether French people can follow it.

    Args:
        title: The video's title.

    Returns:
        ``"spoken"`` in French, ``"subtitled"`` in French, or ``None`` when it says neither.
    """
    if _SUBTITLED.search(title):
        return "subtitled"
    if _ORIGINAL.search(title):
        return None
    return "spoken" if _SPOKEN.search(title) else None
