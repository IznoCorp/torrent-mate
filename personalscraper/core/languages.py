"""Reading the language codes media containers carry.

One language is written many ways (``fr``, ``fre``, ``fra``, ``fr-FR``, ``fr-CA``, or its name in
full) and many tags name none (``und``, ``unk``, the private ``qaa``–``qtz`` range, « unknown »).
:func:`language_code` folds the first onto one code and answers ``None`` for the second.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Final

__all__ = ["FRENCH_SUBTITLE_WORDS", "LANGUAGE_ALIASES", "LANGUAGE_NAMES", "file_words", "language_code"]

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

#: The languages' own names, in English and in French, small and without accents: an AVI or an MP4 may write one for
#: its tag. Names alone: what a title says of a language beside them (« VFF ») is ``core.track_titles``' own, and the
#: name of a file reads neither (:data:`LANGUAGE_ALIASES`).
LANGUAGE_NAMES: Final[Mapping[str, str]] = {
    **dict.fromkeys(("french", "francais"), "fr"),
    **dict.fromkeys(("english", "anglais"), "en"),
    **dict.fromkeys(("german", "allemand"), "de"),
    **dict.fromkeys(("spanish", "espagnol"), "es"),
    **dict.fromkeys(("italian", "italien"), "it"),
    **dict.fromkeys(("japanese", "japonais"), "ja"),
    **dict.fromkeys(("korean", "coreen"), "ko"),
    **dict.fromkeys(("chinese", "chinois"), "zh"),
    **dict.fromkeys(("portuguese", "portugais"), "pt"),
    **dict.fromkeys(("dutch", "neerlandais"), "nl"),
    **dict.fromkeys(("russian", "russe"), "ru"),
    **dict.fromkeys(("danish", "danois"), "da"),
}

#: What the name of a SUBTITLE FILE writes for French, small and without accents. « VOSTFR » says French subtitles over
#: another language: beside a video it is read here, and never as French sound.
FRENCH_SUBTITLE_WORDS: Final[frozenset[str]] = frozenset(
    {"fr", "fre", "fra", "french", "francais", "vf", "vff", "vfq", "vostfr", "subfrench", "truefrench"}
)

#: Tags that name no language: ISO 639's special codes, and what some muxers write instead, without accents.
_NO_LANGUAGE: Final[frozenset[str]] = frozenset(
    {"", "und", "unk", "mis", "mul", "zxx"}
    | {"undefined", "undetermined", "unknown", "unspecified", "none", "not defined"}
    | {"non defini", "non definie", "indefini", "indefinie"}  # french-ok: values some files carry as their language tag
    | {"non specifie", "non specifiee", "aucun", "aucune"}  # french-ok: idem
    | {"indetermine", "indeterminee", "inconnu", "inconnue"}  # french-ok: idem
)
#: ISO 639-2's range reserved for private use.
_PRIVATE_USE: Final[re.Pattern[str]] = re.compile(r"q[a-t][a-z]")
_REGION: Final[re.Pattern[str]] = re.compile(r"[-_]")


def _without_accents(text: str) -> str:
    """Write a text without its accents, its other letters kept as they are.

    Args:
        text: The text, in either Unicode form.

    Returns:
        The text.
    """
    return "".join(one for one in unicodedata.normalize("NFKD", text) if not unicodedata.combining(one))


def file_words(text: str) -> list[str]:
    """Split a file's name into the words it is read by: small, without accents nor punctuation.

    Args:
        text: The name, or the end of it.

    Returns:
        Its words, in their order.
    """
    return re.findall(r"[^\W_]+", _without_accents(text).casefold())


def language_code(raw: str | None) -> str | None:
    """Read a container's language tag.

    Args:
        raw: The tag (``"fre"``, ``"fr-CA"``, ``"French"``, ``"und"``…), or ``None``.

    Returns:
        The language's code, without its region: its two letter one when
        :data:`LANGUAGE_ALIASES` knows it, or :data:`LANGUAGE_NAMES` when the whole tag is its
        name, else the tag's own. ``None`` when the tag names no language.
    """
    if raw is None:
        return None
    tag = unicodedata.normalize("NFC", raw).strip().casefold()
    # THE WHOLE TAG, never a word of it: « French-English » or « not French » is no French track.
    said = " ".join(_without_accents(tag).replace("-", " ").replace("_", " ").split())
    if said in _NO_LANGUAGE:
        return None
    if said in LANGUAGE_NAMES:
        return LANGUAGE_NAMES[said]
    code = _REGION.split(tag)[0]
    if code in _NO_LANGUAGE or _PRIVATE_USE.fullmatch(code):
        return None
    return LANGUAGE_ALIASES.get(code, code)
