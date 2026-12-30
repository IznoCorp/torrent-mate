"""The letters of a title or a name as they are compared: what every reader of them folds in one way.

Two readers that spell « œ » or « ł » differently hold one title for two: the medium is not recognised, or is asked for
again. What each comparison leaves out besides (an article, a year, the punctuation) is its own.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from typing import Final

__all__ = ["ROMAN_SEQUELS", "SPELT", "title_letters", "without_accents"]

#: What Unicode's decomposition does not split, spelt as it is typed and as a release's name writes it.
SPELT: Final[Mapping[int, str]] = str.maketrans(
    {
        **{"œ": "oe", "æ": "ae", "ø": "o", "ß": "ss", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i"},
        **{"Œ": "OE", "Æ": "AE", "Ø": "O", "ẞ": "SS", "Ł": "L", "Đ": "D", "Ð": "D", "Þ": "TH"},
    }
)

#: The Roman numbers no word is spelt as: « Men in Black II » is « Men in Black 2 ». Those of one letter are letters
#: too often.
ROMAN_SEQUELS: Final[Mapping[str, str]] = {
    **{"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9"},
}


def without_accents(text: str) -> str:
    """Write a text without its accents, its other letters kept as they are.

    Args:
        text: The text, in either Unicode form.

    Returns:
        The text.
    """
    return "".join(one for one in unicodedata.normalize("NFKD", text) if not unicodedata.combining(one))


def title_letters(title: str) -> str:
    """Write a title as its letters and digits alone: case, accents, ligatures, punctuation and spaces left out.

    Args:
        title: The title.

    Returns:
        Them, joined; empty for a title of signs alone.
    """
    return "".join(one for one in without_accents(title.translate(SPELT)).casefold() if one.isalnum())
