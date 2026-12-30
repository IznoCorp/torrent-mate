"""A provider's text without the characters nobody sees.

TMDB serves « La Bataille de Gaulle : J'écris ton nom » behind a left-to-right mark: the film's folder took it, and a
library sorted by letter filed the film after Z, under « # », where nobody looks for it.
"""

from __future__ import annotations

import re
from typing import Any, Final

__all__ = ["visible", "visible_json"]

#: Zero-width space, direction marks and embeddings, word joiner, invisible operators, byte-order mark. The two
#: joiners (U+200C, U+200D) are kept: they shape what is read, in Persian or in an emoji.
_INVISIBLE: Final[re.Pattern[str]] = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")


def visible(text: str) -> str:
    """Drop the invisible characters of a text.

    Args:
        text: Any text.

    Returns:
        The text as it is read.
    """
    return _INVISIBLE.sub("", text)


def visible_json(value: Any) -> Any:
    """Drop the invisible characters of every text of a parsed answer.

    Args:
        value: What a JSON answer holds.

    Returns:
        The same value, its texts as they are read; the keys are left alone.
    """
    if isinstance(value, str):
        return visible(value)
    if isinstance(value, list):
        return [visible_json(one) for one in value]
    if isinstance(value, dict):
        return {key: visible_json(one) for key, one in value.items()}
    return value
