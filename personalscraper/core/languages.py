"""Reading the language codes media containers carry.

One language is written many ways (``fr``, ``fre``, ``fra``, ``fr-FR``, ``fr-CA``) and many
tags name none (``und``, ``unk``, the private ``qaa``–``qtz`` range). :func:`language_code`
folds the first onto one code and answers ``None`` for the second.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Final

__all__ = ["LANGUAGE_ALIASES", "NO_SPOKEN_LANGUAGE", "language_code"]

#: TMDB's code of a film in which nobody speaks (« City Lights », « Flow »).
NO_SPOKEN_LANGUAGE: Final = "xx"

#: Two and three letter codes of a language, folded onto its two letter one.
LANGUAGE_ALIASES: Final[Mapping[str, str]] = {
    **dict.fromkeys(("fr", "fre", "fra"), "fr"),
    **dict.fromkeys(("en", "eng"), "en"),
    **dict.fromkeys(("de", "ger", "deu"), "de"),
    **dict.fromkeys(("es", "spa"), "es"),
    **dict.fromkeys(("it", "ita"), "it"),
    **dict.fromkeys(("ja", "jpn"), "ja"),
    **dict.fromkeys(("ko", "kor"), "ko"),
    **dict.fromkeys(("zh", "chi", "zho"), "zh"),
    **dict.fromkeys(("pt", "por"), "pt"),
    **dict.fromkeys(("nl", "dut", "nld"), "nl"),
    **dict.fromkeys(("ru", "rus"), "ru"),
    **dict.fromkeys(("da", "dan"), "da"),
}

#: Tags that name no language: ISO 639's special codes, and what some muxers write instead.
_NO_LANGUAGE: Final[frozenset[str]] = frozenset(
    {"", "und", "unk", "mis", "mul", "zxx", "non défini"}  # french-ok: a value some files carry as their language tag
)
#: ISO 639-2's range reserved for private use.
_PRIVATE_USE: Final[re.Pattern[str]] = re.compile(r"q[a-t][a-z]")
_REGION: Final[re.Pattern[str]] = re.compile(r"[-_]")


def language_code(raw: str | None) -> str | None:
    """Read a container's language tag.

    Args:
        raw: The tag (``"fre"``, ``"fr-CA"``, ``"und"``…), or ``None``.

    Returns:
        The language's code, without its region: its two letter one when
        :data:`LANGUAGE_ALIASES` knows it, else the tag's own. ``None`` when the tag names
        no language.
    """
    if raw is None:
        return None
    code = _REGION.split(unicodedata.normalize("NFC", raw).strip().casefold())[0]
    if code in _NO_LANGUAGE or _PRIVATE_USE.fullmatch(code):
        return None
    return LANGUAGE_ALIASES.get(code, code)
