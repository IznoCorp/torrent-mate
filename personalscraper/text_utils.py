"""Shared text processing utilities for media title matching.

Provides media_processor() — a custom rapidfuzz processor that normalizes
media titles for accent-insensitive French matching. Used by the sorter
(matcher.py), scraper (confidence.py), and dispatcher (media_index.py).

Also provides fuzzy_match_score() — a guarded fuzzy matching function with
anti-false-positive protections (year constraint, length ratio, adaptive
threshold). Thresholds come from ``Config.fuzzy_match`` (user-tunable in
``config.json5``); callers that have no Config in hand can omit the
argument and fall back to the same defaults the model declares.

Also provides repair_mojibake(), repair_mojibake_segments() and repair_mojibake_tree() — the repair of a provider's
text that was UTF-8 encoded twice (UTF-8 bytes read as cp1252 or Latin-1, then encoded again).

See docs/rapidfuzz-reference.md for rationale on custom processing.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from rapidfuzz import utils

from personalscraper.conf.models.fuzzy import FuzzyMatchConfig
from personalscraper.core.letters import SPELT

# Year suffix pattern for length ratio normalization
_YEAR_SUFFIX = re.compile(r"\s*\(\d{4}\)\s*$")

# Characters illegal on NTFS/Windows; colon also displays as / in macOS Finder.
# Stripped outright on purpose — the project's filename patterns use `-` as a
# STRUCTURAL separator (``{Title}-poster.jpg``, ``S01E01 - {EpisodeTitle}``)
# so any attempt to replace ``:`` with `` - `` would produce filenames with
# two semantically different dashes and break the round-trip parsers in
# ``naming_patterns.py``. The cosmetic loss (a subtitle's leading
# whitespace collapses into the main title) is the lesser of two evils.
_FILENAME_ILLEGAL = re.compile(r'[<>:"/\\|?*]')
_MULTI_SPACE = re.compile(r" {2,}")

# Alias retained for callers that need to emphasise "this regex includes the
# colon" — currently a strict synonym of ``_FILENAME_ILLEGAL``. Kept as a
# named constant so post-sanitisation validators (e.g. dispatch's NTFS pre-
# scan, verify's ntfs_safe_names check) read intent at the call site.
_NTFS_ILLEGAL = _FILENAME_ILLEGAL

#: Junk filenames that show up next to media on macOS / Windows / Linux and
#: should be skipped, removed, or ignored by every consumer that walks the
#: filesystem (process/cleanup, library/scanner, library/disk_cleaner).
#: macOS resource-fork shadows ``._*`` are matched separately because they
#: are a prefix family rather than fixed names.
JUNK_FILE_NAMES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})


def sanitize_filename(name: str) -> str:
    r"""Remove characters that are illegal or problematic in filenames.

    Strips characters forbidden on NTFS/Windows (<>:"/\\|?*) and that
    display incorrectly on macOS Finder (: shows as /). Also normalizes
    non-breaking spaces (U+00A0) to regular spaces and collapses any
    resulting double spaces.

    Args:
        name: Raw filename or directory name.

    Returns:
        Sanitized name safe for cross-platform use.
    """
    # Replace non-breaking space with regular space
    name = name.replace("\u00a0", " ")
    # Remove illegal characters and collapse resulting double spaces
    name = _FILENAME_ILLEGAL.sub("", name)
    return _MULTI_SPACE.sub(" ", name).strip()


def canonical_name(name: str) -> str:
    """Sanitize a name the pipeline GIVES to a media folder or to a file named after its medium.

    On top of :func:`sanitize_filename`, the name loses its leading dots (row 789): a folder named after
    a title that starts with one (a film titled with a calibre) is hidden, and the scraper, the enforcer
    and the dispatch all skip a hidden folder without a word. Not for a name read from a disk: a hidden
    file there (a sidecar, a parked copy) keeps its dot.

    Args:
        name: The name built from a title.

    Returns:
        The sanitized name, never starting with a dot; empty when nothing but dots and spaces was given.
    """
    return sanitize_filename(name).lstrip(". ")


def media_processor(s: str) -> str:  # french-ok: the docstring quotes a French title as its example
    """Normalize a media title for fuzzy matching.

    Pipeline: the letters no decomposition splits spelled out (« œ » is « oe »),
    rapidfuzz default_process (lowercase + strip non-alphanum), then NFD
    decomposition to strip accents/diacritical marks.

    This is needed because rapidfuzz's default_process does NOT strip
    accents — "Amélie" vs "Amelie" would score poorly without this.

    Args:
        s: Raw media title string.

    Returns:
        Normalized string (lowercase, no punctuation, no accents).
    """
    # Composed first: a name read from a macOS disk holds its accents apart, and default_process makes a space of each.
    s = utils.default_process(unicodedata.normalize("NFC", s).translate(SPELT))
    # NFD decomposition splits accented chars (é → e + combining accent)
    # then we strip the combining marks (category 'Mn')
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def names_one_title(name: str, title: str) -> bool:
    """Tell whether a media folder's title and a title written elsewhere are one title.

    A folder cannot hold every title: the filesystem refuses some characters, and older tools dropped accents too.
    What a folder may have lost (punctuation, accents, case, spaces) is left out; any other word is another title,
    a translation as well as another medium's.

    Args:
        name: The title a folder's name says.
        title: The title written elsewhere (the sheet of the medium).

    Returns:
        ``True`` when they differ by nothing else.
    """
    held, said = sanitize_filename(name), sanitize_filename(title)
    key = media_processor(held).replace(" ", "")
    return key == media_processor(said).replace(" ", "") if key else held == said


# -- Double-encoded text (mojibake) ---------------------------------------------------------
#
# A provider's contributor can enter a text whose UTF-8 bytes were read as cp1252 (or Latin-1)
# and encoded to UTF-8 again: every non-ASCII character becomes a LEAD character (U+00C2-U+00F4,
# the first byte of the original UTF-8 sequence) followed by one to three CONTINUATION
# characters (U+0080-U+00BF, plus the characters cp1252 gives to the bytes 0x80-0x9F). The
# characters are written as escapes: this module holds no French.
_CONTINUATION = (
    "[\u0080-\u00bf\u20ac\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u0160\u2039"
    "\u0152\u017d\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u02dc\u2122\u0161\u203a\u0153"
    "\u017e\u0178]"
)
_MOJIBAKE_MARKS = re.compile("[\u00c2-\u00f4]" + _CONTINUATION)
# Strict codecs, in order: cp1252 first (the usual misreading), Latin-1 for the five bytes
# cp1252 leaves undefined (0x81, 0x8D, 0x8F, 0x90, 0x9D), which a lenient reader kept as C1 controls.
_MISREADINGS = ("cp1252", "latin-1")

#: The overview keys of a provider payload: the texts under them name no file, so a mixed text
#: (clean accents and double-encoded ones in one sentence) is repaired segment by segment there.
OVERVIEW_KEYS: frozenset[str] = frozenset({"overview", "overviews"})

# The first byte of a UTF-8 sequence (a segment's lead character is the character of that byte) and the
# number of continuation bytes it announces: C2-DF two bytes long, E0-EF three. F0-F4 (four bytes) is left alone.
_TWO_BYTE_LEADS = range(0xC2, 0xE0)
_THREE_BYTE_LEADS = range(0xE0, 0xF0)
# A segment is repaired only into a character a French text can hold: Latin-1 supplement and Latin
# Extended-A (U+00A0-U+017F), General Punctuation (quotes, dashes, ellipsis, bullet), the euro and
# the trade mark. A run that is valid UTF-8 for another script (a German sharp s before a closing
# guillemet reads as an N'Ko letter) is not a mojibake of a French text and stays as served.
_SEGMENT_TARGETS = ((0x00A0, 0x017F), (0x2010, 0x2044), (0x20AC, 0x20AC), (0x2122, 0x2122))
# The continuation characters a CLEAN text also places right after a word: a no-break space, an ellipsis, a
# typographic apostrophe or closing quote, a dash, a closing guillemet. A clean word ending in a capital lead
# (U+00C2-U+00C5) directly followed by one of them decodes into the targets too (a Nordic word ending in U+00C5
# before an ellipsis reads as U+0145), so a two-byte segment whose continuation is one of them is WEAK: it is a
# double encoding only when it decodes into a character French uses and its neighbours agree
# (:func:`_weak_segment_holds`).
_WEAK_CONTINUATIONS = frozenset("\u00a0\u2026\u2019\u201d\u2013\u2014\u00bb")
# What a weak segment of a French text decodes into: the word U+00E0, the letters U+00D4, U+0152 and U+00FB
# (inside a word), the no-break space and the closing guillemet (after a word).
_WEAK_A_GRAVE = "\u00e0"
_WEAK_LETTERS = frozenset("\u00d4\u0152\u00fb")
_WEAK_NO_BREAK_SPACE = "\u00a0"
_WEAK_CLOSING_QUOTE = "\u00bb"


def _is_target(char: str) -> bool:
    """Whether a repair may PRODUCE *char*: ASCII, or a character of the segment targets.

    One definition of what a double-encoded text of ours holds, shared by the whole-string trip and
    the segment rule.

    Args:
        char: One character.

    Returns:
        ``True`` for ASCII and for the targets.
    """
    code = ord(char)
    return code < 0x80 or any(low <= code <= high for low, high in _SEGMENT_TARGETS)


def has_mojibake_marks(text: str) -> bool:
    """Whether *text* MAY hold a double-encoded UTF-8 text: the cheap pre-filter, never a judge.

    The marks are a lead character of a UTF-8 sequence read as cp1252 / Latin-1 (for example
    U+00C3) directly followed by a continuation character (for example U+00A8). A text with an
    accented letter alone, or an upper-case word such as a Portuguese one ending in U+00C3,
    holds none. A CLEAN French text can hold them (an accented lower-case letter followed by a
    no-break space, an ellipsis, a guillemet or a dash), so a caller that must DECIDE whether a
    text is corrupted asks :func:`holds_double_encoding`, which answers exactly.

    Args:
        text: Any string.

    Returns:
        ``True`` when at least one lead character is directly followed by a continuation character.
    """
    return _MOJIBAKE_MARKS.search(text) is not None


def holds_double_encoding(text: str) -> bool:
    """Whether *text* holds a double-encoded character of ours: the ONE predicate that judges a text.

    At some index a lead character is followed by exactly the continuation run it announces AND
    that run decodes as one character of the targets (:data:`_SEGMENT_TARGETS`), which is what
    :func:`_segment_character` answers. A clean text never does: an accented word ending in an
    ellipsis, a title in capitals or a quotation in guillemets do not decode to a character a French
    text holds, and a word in capitals ending in U+00C2-U+00C5 before a punctuation forms only weak
    segments its neighbours refuse (:func:`_weak_segment_holds`).

    Args:
        text: Any string.

    Returns:
        ``True`` when the text holds at least one double-encoded segment.
    """
    if not has_mojibake_marks(text):
        return False
    return any(
        _segment_character(text, index, text[index - 1] if index else "") is not None for index in range(len(text))
    )


def repair_mojibake(text: str) -> str:
    """Re-read a double-encoded text as UTF-8, only when the WHOLE string allows it.

    The text is repaired when it holds a double-encoded segment (:func:`holds_double_encoding`) AND
    the whole string round-trips: encoded back to bytes with cp1252, else Latin-1, then decoded
    as UTF-8, both without an error handler, into ASCII and the targets of the segment rule only.
    A string that fails the round trip (a sentence repaired in one place and clean in another, a
    character no codec holds, a result of another script) is returned untouched: no partial,
    pair-by-pair repair. This is the only repair a name, a title or an
    alias gets, since it can name a file or a folder.

    Args:
        text: A text as a provider served it.

    Returns:
        The repaired text, or *text* itself when it holds no mark or does not round-trip.
    """
    # The text must hold a segment the judge accepts: a clean word in capitals before a punctuation
    # (``IRM\u00c3\u2026``) round-trips into the targets too, but holds only weak segments its neighbours refuse.
    if not holds_double_encoding(text):
        return text
    for codec in _MISREADINGS:
        try:
            repaired = text.encode(codec).decode("utf-8")
        except UnicodeError:
            continue
        # A round trip is accepted only into what a double-encoded text of ours can hold (ASCII and the
        # targets of the segment rule): a clean title in capitals (``CAF\u00c9\u2026``) round-trips into
        # a letter of another script and would be damaged.
        return repaired if all(_is_target(char) for char in repaired) else text
    return text


def _continuation_byte(char: str) -> int | None:
    """The byte (0x80-0xBF) a continuation character stands for, or ``None`` for any other character.

    U+0080-U+00BF are their own byte, the C1 controls U+0081, U+008D, U+008F, U+0090 and U+009D
    included: cp1252 leaves those five bytes undefined, a Latin-1 or lenient reader keeps them as
    these controls, and a segment holding one is read as that byte. The characters cp1252 gives
    to the bytes 0x80-0x9F (the euro sign, the typographic quotes, the ellipsis...) are theirs.

    Args:
        char: One character.

    Returns:
        The byte, or ``None`` when the character is no continuation byte.
    """
    code = ord(char)
    if 0x80 <= code <= 0xBF:
        return code
    try:
        byte = char.encode("cp1252")[0]
    except UnicodeEncodeError:
        return None
    return byte if 0x80 <= byte <= 0xBF else None


def _weak_segment_holds(decoded: str, previous: str, following: str) -> bool:
    """Whether a WEAK segment (a capital lead before a punctuation a clean word ends with) is a double encoding.

    A clean word in capitals ending in U+00C2-U+00C5 is directly followed by such a punctuation: the
    segment it forms is a double encoding only when it decodes into a character French uses and its
    neighbours agree. The word U+00E0 follows a lower-case letter or stands alone between spaces (never
    after a capital, never at the end of the text); the letters U+00D4, U+0152 and U+00FB sit inside a
    word (a letter follows, or a lower-case letter comes before); the no-break space follows neither a
    capital, nor a space, nor the start of the text (it follows a word, a figure or an opening
    guillemet); the closing guillemet follows a lower-case letter or a space.

    Args:
        decoded: The character the segment decodes into.
        previous: The character before the segment (``""`` at the start of the text).
        following: The character after the segment (``""`` at the end of the text).

    Returns:
        ``True`` when the segment is read as a double encoding.
    """
    if decoded == _WEAK_A_GRAVE:
        return previous.islower() or (not previous.isupper() and following.isspace())
    if decoded in _WEAK_LETTERS:
        return following.isalpha() or previous.islower()
    if decoded == _WEAK_NO_BREAK_SPACE:
        return previous != "" and not previous.isupper() and not previous.isspace()
    if decoded == _WEAK_CLOSING_QUOTE:
        return previous.islower() or previous.isspace()
    return False


def _segment_character(text: str, start: int, previous: str) -> tuple[str, int] | None:
    """The one character a lead character and its continuation characters stand for, if they do.

    Args:
        text: The text.
        start: The index of a candidate lead character.
        previous: The character before the candidate as the caller reads it (``""`` at the start): the
            judge reads the text as served, the segment repair the text it has already repaired.

    Returns:
        ``(the character, the length of the segment in characters)``, or ``None`` when the
        characters at *start* are no segment: not a lead, a continuation missing or too many
        asked, bytes that are not valid UTF-8 (overlong, surrogate), a character outside
        the targets a French text can hold, or a weak segment its neighbours refuse.
    """
    lead = ord(text[start])
    if lead in _TWO_BYTE_LEADS:
        length = 2
    elif lead in _THREE_BYTE_LEADS:
        length = 3
    else:
        return None
    data = bytearray([lead])
    for char in text[start + 1 : start + length]:
        byte = _continuation_byte(char)
        if byte is None:
            return None
        data.append(byte)
    # A truncated run (the text ends, or a continuation is missing) is no valid sequence: the decode refuses
    # it, as it refuses an overlong or a surrogate one. A valid one is exactly one character.
    try:
        decoded = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not _is_target(decoded):
        return None
    if (
        length == 2
        and text[start + 1] in _WEAK_CONTINUATIONS
        and not _weak_segment_holds(decoded, previous, text[start + 2 : start + 3])
    ):
        return None
    return decoded, length


def repair_mojibake_segments(text: str) -> str:
    """Repair a MIXED text segment by segment: clean accents and double-encoded ones in one sentence.

    A segment is a lead character (the character of a byte 0xC2-0xEF) followed by exactly the
    continuation characters (bytes 0x80-0xBF) its lead announces, replaced only when that run
    decodes as ONE valid UTF-8 character of a Latin or punctuation block
    (:func:`_segment_character`). Everything else in the text is kept, character for character.
    Only a text that can name no file (an overview) goes through this path.

    Args:
        text: A text as a provider served it.

    Returns:
        The text with every segment repaired; *text* itself when it holds none.
    """
    if not has_mojibake_marks(text):
        return text
    out: list[str] = []
    index = 0
    while index < len(text):
        segment = _segment_character(text, index, out[-1] if out else "")
        if segment is None:
            out.append(text[index])
            index += 1
        else:
            out.append(segment[0])
            index += segment[1]
    return "".join(out)


@dataclass
class MojibakeTally:
    """What a repair of a payload did to its texts.

    Attributes:
        whole: Texts repaired by the whole-string round trip.
        segment: Texts (overviews only) repaired segment by segment.
        left: Texts that still hold the marks after the repair, kept as served.
    """

    whole: int = 0
    segment: int = 0
    left: int = 0


def repair_mojibake_tree(
    value: Any, *, overview: bool = False, tally: MojibakeTally | None = None
) -> tuple[Any, MojibakeTally]:
    """Repair every text VALUE of a decoded JSON payload, and count what was and was not repaired.

    Recursive over dicts (values only, keys untouched) and lists; every other type (numbers,
    booleans, ``None``) is returned as it is. A string without the marks is returned as it is
    (an URL, an id, a slug, an image path, a clean text). A string with the marks goes through
    :func:`repair_mojibake`; when that leaves it as served and it sits under an overview key
    (:data:`OVERVIEW_KEYS`), through :func:`repair_mojibake_segments`; a text that still holds
    the marks is counted as left.

    Args:
        value: A decoded JSON value.
        overview: Whether *value* sits under an overview key (set by the recursion).
        tally: The counts to add to (set by the recursion).

    Returns:
        ``(the value with its texts repaired, the counts)``.
    """
    tally = tally if tally is not None else MojibakeTally()
    if isinstance(value, str):
        return _repair_text(value, overview, tally), tally
    if isinstance(value, dict):
        return {
            key: repair_mojibake_tree(item, overview=overview or key in OVERVIEW_KEYS, tally=tally)[0]
            for key, item in value.items()
        }, tally
    if isinstance(value, list):
        return [repair_mojibake_tree(item, overview=overview, tally=tally)[0] for item in value], tally
    return value, tally


def _repair_text(text: str, overview: bool, tally: MojibakeTally) -> str:
    """Repair one text, by the whole-string rule and, for an overview, by segment; count it.

    Args:
        text: The text.
        overview: Whether it sits under an overview key.
        tally: The counts to add to.

    Returns:
        The text as it goes on.
    """
    if not holds_double_encoding(text):
        return text
    whole = repair_mojibake(text)
    if whole != text:
        tally.whole += 1
        return whole
    if overview:
        by_segment = repair_mojibake_segments(text)
        if by_segment != text:
            if holds_double_encoding(by_segment):
                tally.left += 1
            else:
                tally.segment += 1
            return by_segment
    tally.left += 1
    return text


# Fallback defaults used when no FuzzyMatchConfig is supplied. Kept in sync
# with the FuzzyMatchConfig pydantic defaults.
_DEFAULT_MIN_LENGTH_RATIO = 0.67
_DEFAULT_SHORT_TITLE_LENGTH = 10
_DEFAULT_SHORT_TITLE_THRESHOLD = 95.0
_DEFAULT_LONG_TITLE_THRESHOLD = 90.0


def fuzzy_match_score(
    query: str,
    candidate: str,
    query_year: int | None = None,
    candidate_year: int | None = None,
    config: FuzzyMatchConfig | None = None,
) -> float | None:
    """Score a fuzzy match with anti-false-positive guards.

    Two names that state two works never score, however alike they are (« Kill Bill Volume 1 » and « Kill Bill
    Volume 2 »): :func:`personalscraper.namesakes.names_contradict`.

    Applies three guards before returning a score:
    1. Year: if both years are present, abs(diff) must be <= 1
    2. Length ratio: len(shorter)/len(longer) must be >= ``min_length_ratio``
    3. Adaptive threshold: processed len <= ``short_title_length`` requires
       ``short_title_threshold``, otherwise ``long_title_threshold``

    Uses WRatio with media_processor for accent-insensitive matching.

    Args:
        query: Search term (raw — processed internally).
        candidate: Candidate to compare (raw — processed internally).
        query_year: Year extracted from query (optional).
        candidate_year: Year extracted from candidate (optional).
        config: Optional FuzzyMatchConfig overriding the built-in defaults.
            When omitted, the same hardcoded values ship as the pydantic
            defaults on the model (67% length ratio, ≤10 chars → 95, else 90).

    Returns:
        WRatio score (0-100) if all guards pass, None if rejected or if the names state two works.
    """
    from rapidfuzz import fuzz

    min_length_ratio = config.min_length_ratio if config is not None else _DEFAULT_MIN_LENGTH_RATIO
    short_title_length = config.short_title_length if config is not None else _DEFAULT_SHORT_TITLE_LENGTH
    short_title_threshold = config.short_title_threshold if config is not None else _DEFAULT_SHORT_TITLE_THRESHOLD
    long_title_threshold = config.long_title_threshold if config is not None else _DEFAULT_LONG_TITLE_THRESHOLD

    # Guard 1 — Year constraint: ±1 year tolerance
    if query_year is not None and candidate_year is not None:
        if abs(query_year - candidate_year) > 1:
            return None

    # Process both strings for length and score comparison
    processed_query = media_processor(query)
    processed_candidate = media_processor(candidate)

    # Guard 2 — Length ratio: reject if strings are too different in length.
    # Strip year suffix before comparison so "Shrinking" vs "Shrinking (2023)"
    # doesn't get rejected — the year guard already handles year checking.
    if not processed_query or not processed_candidate:
        return None
    stripped_query = media_processor(_YEAR_SUFFIX.sub("", query))
    stripped_candidate = media_processor(_YEAR_SUFFIX.sub("", candidate))
    # Use stripped versions consistently — if EITHER is empty after stripping,
    # fall back to processed versions for both to avoid asymmetric comparison
    if stripped_query and stripped_candidate:
        len_query = len(stripped_query)
        len_candidate = len(stripped_candidate)
    else:
        len_query = len(processed_query)
        len_candidate = len(processed_candidate)
    shorter = min(len_query, len_candidate)
    longer = max(len_query, len_candidate)
    if shorter / longer < min_length_ratio:
        return None

    # Guard 3 — Adaptive threshold: short titles need higher score.
    # Use stripped length so "Shrinking" (9 chars) vs "Shrinking (2023)"
    # uses the title-only length for threshold selection.
    effective_len = len(stripped_query) if stripped_query else len(processed_query)
    threshold = short_title_threshold if effective_len <= short_title_length else long_title_threshold

    from personalscraper.namesakes import names_contradict

    score = fuzz.WRatio(query, candidate, processor=media_processor)
    if score >= threshold:
        return None if names_contradict(query, candidate, query_year, candidate_year) else score

    # If only ONE side has a year suffix, re-score without it.
    # Handles "Shrinking" vs "Shrinking (2023)" where WRatio drops to 90.
    # Don't re-score when BOTH have years — digit differences are meaningful.
    stripped_q_raw = _YEAR_SUFFIX.sub("", query).strip()
    stripped_c_raw = _YEAR_SUFFIX.sub("", candidate).strip()
    q_had_year = stripped_q_raw != query
    c_had_year = stripped_c_raw != candidate
    if q_had_year != c_had_year:  # exactly one side has a year
        score = fuzz.WRatio(stripped_q_raw, stripped_c_raw, processor=media_processor)
        if score >= threshold and not names_contradict(query, candidate, query_year, candidate_year):
            return score

    return None
