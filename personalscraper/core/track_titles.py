"""Reading the language of a track from the title its container gives it.

Matroska leaves a track's language out more often than not, and the person who made the file wrote it in the track's
title instead (« Anglais VO », « English AC3 5.1 »). What :func:`said_by_title` reads is a person's words, not a
field: it is SHOWN, and decides nothing about a file. :func:`may_be_french` only keeps a file from being refused.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from personalscraper.core.languages import LANGUAGE_NAMES

__all__ = ["NOT_SAID", "ORIGINAL", "SaidLanguage", "may_be_french", "said_by_title"]


@dataclass(frozen=True, slots=True)
class SaidLanguage:
    """The language something says a track is in.

    Attributes:
        code: Its two letter code; ``None`` when it is not said.
        original: It is only said to be the medium's original one, whichever that is.
    """

    code: str | None = None
    original: bool = False


NOT_SAID: Final = SaidLanguage()
ORIGINAL: Final = SaidLanguage(original=True)

#: French dubs: never the original version.
_DUBS: Final[frozenset[str]] = frozenset({"vf", "vff", "vfq", "vfi", "vfb", "truefrench"})

#: What a title's words say of a language: its names (:data:`~personalscraper.core.languages.LANGUAGE_NAMES`), and those
#: a title alone is read for, without accents. The codes no title writes for anything else: « dan », « ita » or « es »
#: (« DTS-ES ») are other words too.
_NAMES: Final[Mapping[str, str]] = {
    **LANGUAGE_NAMES,
    **dict.fromkeys((*_DUBS, "vof", "francaise", "quebecois", "fr", "fre", "fra"), "fr"),
    **dict.fromkeys(("anglaise", "british", "eng"), "en"),
}

#: « EN » is English in capitals, or as a tag at the head (« en-gb »): in small letters it is a French word.
_ENGLISH_CODE: Final = re.compile(r"(?<![A-Za-z])EN(?![A-Za-z])|^en(?=[-_]|$)")
#: The original version, « VOA » included: which language it is, neither says.
_ORIGINAL: Final = re.compile(r"\b(?:voa?|version originale)\b|^\W*original\W*$")
#: A release's name put there by a tool: its words speak of the release, or are its medium's title.
_RELEASE_NAME: Final = re.compile(r"(?i)\bS\d{1,2}E\d{1,3}\b|\b(?:480|576|720|1080|2160)[pi]\b")
_WORD: Final = re.compile(r"[a-z]+")


def may_be_french(title: str | None) -> bool:
    """Whether a track's title has a word for French, whatever else it says: a doubt, wider than what is shown.

    Args:
        title: The title, as the container writes it.

    Returns:
        Whether it does.
    """
    plain = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode("ascii").replace("_", " ")
    return any(_NAMES.get(word) == "fr" for word in _WORD.findall(plain.lower()))


def said_by_title(title: str | None) -> SaidLanguage:
    """Read the language a track's title says.

    Args:
        title: The title, as the container writes it; ``None`` or empty when it has none.

    Returns:
        The language named; :data:`ORIGINAL` when only the original version is named; :data:`NOT_SAID` when the title
        says nothing of it, or two things.
    """
    if not title or _RELEASE_NAME.search(title):
        return NOT_SAID
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii").replace("_", " ").strip()
    words = set(_WORD.findall(plain.lower()))
    said = {_NAMES[word] for word in words if word in _NAMES}
    if _ENGLISH_CODE.search(plain):
        said.add("en")
    original = _ORIGINAL.search(plain.lower()) is not None
    if len(said) > 1 or (original and words & _DUBS):
        return NOT_SAID
    if said:
        return SaidLanguage(said.pop())
    return ORIGINAL if original else NOT_SAID
