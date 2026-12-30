"""The one reading of a release's language: its name's audio mark, and its tracker's label (row 857).

The ranking (``TrackerResult.language``) and the acquisition's hard filter read the
language through this module alone: one token list, one priority, one tier per token.

**Where the marks are read.** A release's name is ``<the medium's title>.<tags>-GROUP``,
and a title word may collide with a mark (« The French Orchard », « Invented.Kiss.French.2019 »).
The title ends at the first ANCHOR: a year, a season, a resolution, a source or a codec
token. The marks are read from that anchor on. When that anchor is a resolution, a source
or a codec, the run of marks just before it is read too: a name with no year nor season
puts its language there (``Invented.Title.FRENCH.720p``, the C411 naming,
``c411_naming.py``). Before a year or a season that run is the title's end, never a mark.
A name with no anchor at all is read whole.

**The tiers.** ``VF``: French audio (MULTI, VFF, VFQ, VFI, VF2, VOF, TRUEFRENCH, FRENCH, a
bare VF). ``VOSTFR``: French subtitles only (VOSTFR, SUBFRENCH). ``VO``: the original
version (VO, a bare VOST, VOSTA). A bare FR and DUAL are no mark (auditor rulings,
2026-12-23). MULTI followed by a subtitles word (« Multi-Subs », « MULTI.SUBS », « Multi
Sub ») says several subtitle tracks, not several audio tracks: it is no mark (auditor
ruling, 2026-12-24). A name holding several marks reads the highest-priority one, so a
French audio mark beats VOSTFR.

**A tracker's label.** Some trackers state a language beside the name. It counts only for
the values the captured samples prove
(``docs/reference/_samples/{v3x,digitalcore}/search-*.json``), by an exact match keyed by
tracker, and only for a name that carries no mark: the label never overrules the name
(auditor ruling, 2026-12-24). Every other value states nothing; an unseen value is logged
once per value.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final

from personalscraper.logger import get_logger

log = get_logger(__name__)


class AudioTier(StrEnum):
    """What a language mark says of the audio, valued as ``QualityProfile.required_audio`` names it."""

    FRENCH = "VF"
    SUBTITLES = "VOSTFR"
    ORIGINAL = "VO"


#: Every token the parser answers, best first, with its tier. The order is the ranking's
#: priority: MULTI (several tracks, French among them) before the French variants, French
#: audio before subtitles, subtitles before the original version.
_TOKEN_TIERS: Final[dict[str, AudioTier]] = {
    "MULTI": AudioTier.FRENCH,
    "VFF": AudioTier.FRENCH,
    "VFQ": AudioTier.FRENCH,
    "VFI": AudioTier.FRENCH,
    "VF2": AudioTier.FRENCH,
    "VOF": AudioTier.FRENCH,
    "TRUEFRENCH": AudioTier.FRENCH,
    "FRENCH": AudioTier.FRENCH,
    "VF": AudioTier.FRENCH,
    "VOSTFR": AudioTier.SUBTITLES,
    "SUBFRENCH": AudioTier.SUBTITLES,
    "VOST": AudioTier.ORIGINAL,
    "VOSTA": AudioTier.ORIGINAL,
    "VO": AudioTier.ORIGINAL,
}

#: The marks read as French audio: the settings note of ``acquire.accepted_audio`` names them (row 857).
FRENCH_MARKS: Final[frozenset[str]] = frozenset(
    token for token, tier in _TOKEN_TIERS.items() if tier is AudioTier.FRENCH
)

#: The tokens, best first.
LANGUAGE_PRIORITY: Final[tuple[str, ...]] = tuple(_TOKEN_TIERS)

#: A name splits into tokens on dots, spaces, dashes, underscores, brackets and parentheses.
_SEPARATORS: Final = re.compile(r"[.\s\-_()\[\]{}]+")

#: An anchor that is part of the medium's identity: a year, a season (or an episode). The
#: marks just before it are the title's last words, never its language.
_IDENTITY_ANCHOR: Final = re.compile(r"(?:19|20)\d\d|S\d{1,2}(?:E\d{1,4})*", re.IGNORECASE)

#: The words that, after MULTI, make it several subtitle tracks rather than several audio tracks.
_SUBTITLE_WORDS: Final = frozenset({"SUB", "SUBS"})

#: A token that ends the medium's title: a year, a season (or an episode), a resolution,
#: a source or a codec.
_ANCHOR: Final = re.compile(
    r"(?:19|20)\d\d|S\d{1,2}(?:E\d{1,4})*|\d{3,4}p|4k|uhd"
    r"|bluray|blu|bdrip|brrip|remux|web|webrip|webdl|dl|hdtv|dvdrip|dvd|hdrip|tvrip"
    r"|x26[45]|h26[45]|hevc|avc|av1|xvid|divx",
    re.IGNORECASE,
)

#: A tracker's label value proven by a captured sample, by (tracker, exact value).
TRACKER_LABELS: Final[dict[tuple[str, str], AudioTier]] = {
    # docs/reference/_samples/v3x/search-movie.json and search-tv.json: 27 rows, each a MULTi name.
    ("v3x", "Multi (FR inclus)"): AudioTier.FRENCH,
    # 24 searches of 2026-12-29: « Français » on 84 names carrying a French audio mark and on none carrying
    # another; the names with no mark (``1917.2019.MVFF…``, ``Les Choristes (2004) 1080p…``) were lost without it.
    ("v3x", "Français"): AudioTier.FRENCH,  # french-ok: the tracker's own value
    ("v3x", "VFF"): AudioTier.FRENCH,
    ("v3x", "VFQ"): AudioTier.FRENCH,
    ("v3x", "VOF"): AudioTier.FRENCH,
    # The same searches: « VO » on ten names, none carrying a French mark.
    ("v3x", "VO"): AudioTier.ORIGINAL,
    # docs/reference/_samples/digitalcore/search-tv.json: 12 rows.
    ("digitalcore", "french"): AudioTier.FRENCH,
    # docs/reference/_samples/v3x/search-movie.json and search-tv.json: one row each.
    ("v3x", "VOSTFR"): AudioTier.SUBTITLES,
}

#: The (tracker, value) pairs already logged as unseen, so each is logged once per process.
_UNSEEN_LABELS_LOGGED: set[tuple[str, str]] = set()

#: Label values the samples show and which state nothing, not worth a log line.
_KNOWN_SILENT_LABELS: Final[frozenset[tuple[str, str]]] = frozenset(
    {("digitalcore", "english"), ("digitalcore", "polish"), ("digitalcore", "mexican spanish")}
)


def _tags(name: str) -> list[str]:
    """Return the tokens of a release's name that follow its medium's title.

    Args:
        name: The release's name.

    Returns:
        The tokens from the first anchor on, preceded by the run of language marks just
        before it when that anchor is no year nor season; every token when the name holds
        no anchor.
    """
    tokens = [token for token in _SEPARATORS.split(name) if token]
    # The first token is always the title's, even when it looks like an anchor (« 1917 »).
    first = next((i for i, token in enumerate(tokens) if i > 0 and _ANCHOR.fullmatch(token)), None)
    if first is None:
        return tokens
    start = first
    # Before a year or a season the run is the title's end (« Invented.Kiss.French.2019 »).
    if _IDENTITY_ANCHOR.fullmatch(tokens[first]):
        return tokens[start:]
    while start > 1 and tokens[start - 1].upper() in _TOKEN_TIERS:
        start -= 1
    return tokens[start:]


def language_marks(name: str) -> frozenset[str]:
    """Read every language mark of a release's name (« MULTi.VFF » carries two).

    Args:
        name: The release's name.

    Returns:
        The marks found after the medium's title, as UPPERCASE tokens of :data:`LANGUAGE_PRIORITY`. A MULTI
        followed by a subtitles word (« Multi-Subs ») is no mark.
    """
    tags = [token.upper() for token in _tags(name)]
    return frozenset(
        token
        for i, token in enumerate(tags)
        if token in _TOKEN_TIERS and not (token == "MULTI" and i + 1 < len(tags) and tags[i + 1] in _SUBTITLE_WORDS)
    )


def parse_language(name: str) -> str | None:
    """Read a release's language mark from its name.

    Args:
        name: The release's name.

    Returns:
        The highest-priority mark found after the medium's title, as an UPPERCASE token of
        :data:`LANGUAGE_PRIORITY`; ``None`` when the name carries none. A MULTI followed by a
        subtitles word (« Multi-Subs ») is no mark.
    """
    found = language_marks(name)
    return next((token for token in LANGUAGE_PRIORITY if token in found), None)


#: The marks that say a MULTI holds the French dubbing of France: VF2 is both dubbings.
_FRANCE_DUB: Final = frozenset({"VFF", "VF2", "VOF", "TRUEFRENCH"})


def dub_of_multi(name: str) -> str:
    """Say which French a MULTI holds, when its name tells (« MULTI.VFQ » has the dubbing of Quebec alone).

    Args:
        name: The name of a release whose best mark is MULTI.

    Returns:
        ``VFF`` as soon as the dubbing of France is stated, ``VFQ`` when that of Quebec alone is, else ``MULTI``.
    """
    marks = language_marks(name)
    if marks & _FRANCE_DUB:
        return "VFF"
    return "VFQ" if "VFQ" in marks else "MULTI"


#: The words by which a release names a language other than French and English, French of Canada aside.
_FOREIGN_WORDS: Final = frozenset(
    {
        *("SPANISH", "LATIN", "LATINO", "CASTELLANO", "ESPANOL", "GERMAN", "ITALIAN", "ITA", "POLISH", "RUSSIAN"),
        *("PORTUGUESE", "BRAZILIAN", "DUTCH", "FLEMISH", "NORDIC", "SWEDISH", "NORWEGIAN", "DANISH", "FINNISH"),
        *("CZECH", "HUNGARIAN", "ROMANIAN", "GREEK", "TURKISH", "HINDI", "TAMIL", "TELUGU", "KOREAN", "CHINESE"),
        *("ARABIC", "HEBREW", "UKRAINIAN", "THAI", "VIETNAMESE", "JAPANESE"),
    }
)

#: The languages a label names that say nothing of the others a MULTI holds: English is the common value.
_COMMON_LABELS: Final = frozenset({"ENGLISH", "EN"})


def names_other_languages(name: str, label: str | None) -> bool:
    """Tell whether a release with no French mark names its languages, and French is not one of them.

    ``Mission.Impossible.2025.LATiN.SPANiSH.MULTi.DV.2160p`` holds Spanish and English, and digitalcore labels
    ``The.Odyssey.2026.1080p.Remux.MULTi.x264-DKS`` « english,spanish ». A name with a French mark beside its MULTI
    is French whatever else it names, and a label of English alone tells nothing: 40 names of French groups bear it.
    A name with no mark at all is read by its own words only (``Lamour.ouf.2024.CZECH.HDTV``): the label beside it
    is :func:`label_tier`'s.

    Args:
        name: The release's name.
        label: The tracker's label, or ``None``: one value, or several joined by commas.

    Returns:
        ``True`` when the languages named leave French out.
    """
    marks = language_marks(name)
    if set(marks) - {"MULTI"}:
        return False
    if _FOREIGN_WORDS & {token.upper() for token in _tags(name)}:
        return True
    if not marks:
        return False
    said = {one.strip().upper() for one in (label or "").split(",")} - _COMMON_LABELS
    return bool(said) and said <= _FOREIGN_WORDS


def tier_of(token: str | None) -> AudioTier | None:
    """Return what a language token says of the audio.

    Args:
        token: A token of :data:`LANGUAGE_PRIORITY`, or ``None``.

    Returns:
        Its tier; ``None`` for no token or one the list does not hold.
    """
    if token is None:
        return None
    return _TOKEN_TIERS.get(token.upper())


def label_text(value: object) -> str | None:
    """Return a tracker row's language label as the client keeps it.

    Args:
        value: The row's ``language`` value, whatever its type.

    Returns:
        The label verbatim when it is a non-empty string, else ``None``.
    """
    return value if isinstance(value, str) and value else None


def label_tier(provider: str, label: str | None) -> AudioTier | None:
    """Return what a tracker's own language label proves, if anything.

    Args:
        provider: The tracker's name, as ``TrackerResult.provider`` holds it.
        label: The label the tracker's row carries, or ``None``.

    Returns:
        The tier a sampled value proves; ``None`` for any other value, which states
        nothing. An unseen value is logged once.
    """
    if label is None:
        return None
    tier = TRACKER_LABELS.get((provider, label))
    key = (provider, label)
    if tier is None and key not in _KNOWN_SILENT_LABELS and key not in _UNSEEN_LABELS_LOGGED:
        _UNSEEN_LABELS_LOGGED.add(key)
        log.info("tracker.language_label_unseen", provider=provider, label=label)
    return tier


__all__ = [
    "FRENCH_MARKS",
    "LANGUAGE_PRIORITY",
    "TRACKER_LABELS",
    "AudioTier",
    "dub_of_multi",
    "label_text",
    "label_tier",
    "language_marks",
    "names_other_languages",
    "parse_language",
    "tier_of",
]
