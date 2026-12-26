"""Media filename cleaner powered by guessit.

Replaces FileMate's regex-based NodeNameCleaner with guessit, which handles
140+ streaming services, French conventions (VFF, VOSTFR, TRUEFRENCH, MULTi,
Saison), titles with embedded years (Blade Runner 2049), double episodes,
and season packs natively.

See docs/guessit-evaluation.md for the full evaluation.
"""

import re
import unicodedata
from datetime import datetime
from functools import lru_cache
from typing import Any

from guessit import guessit as guess

# Fields whose values can appear as tokens in the filename AFTER the title.
# Used to locate the title/metadata boundary when no year anchor is present.
_METADATA_FIELDS = (
    "screen_size",
    "source",
    "video_codec",
    "audio_codec",
    "release_group",
    "language",
    "subtitle_language",
    "alternative_title",
    "other",
    "audio_channels",
    "streaming_service",
    "container",
)


# Tokens guessit only classifies as alternative_title when a year anchor is
# present. Without a year, they leak into the title. We supplement the
# metadata extraction so the boundary detector can see them.
_ALT_TITLE_TOKENS = frozenset({"VOF", "VO", "AD", "NOST", "VF2", "VFI"})


def _extract_metadata_values(result: dict[str, Any]) -> set[str]:
    """Extract and normalize metadata values from a guessit result.

    Collects string representations of all non-title metadata fields,
    normalizing them for token matching: uppercase, no dots/hyphens/underscores.

    Args:
        result: Raw guessit result dictionary.

    Returns:
        Set of normalized metadata strings.
    """
    tokens: set[str] = set()
    for field in _METADATA_FIELDS:
        value = result.get(field)
        if value is None:
            continue
        items = value if isinstance(value, list) else [value]
        for item in items:
            raw = str(item).upper()
            # Normalize: strip dots/hyphens/underscores (H.265 → H265, DTS-HD → DTSHD)
            clean = raw.replace(".", "").replace("-", "").replace("_", "")
            tokens.add(clean)
            if " " in clean:
                tokens.add(clean.replace(" ", ""))
    tokens.update(_ALT_TITLE_TOKENS)
    return tokens


def _find_boundary_index(parts: list[str], metadata: set[str]) -> int | None:
    """Locate the first metadata token in a dot-split filename.

    Scans left to right; the first token that matches a known metadata
    value marks the end of the title portion.

    Args:
        parts: Filename split on dots.
        metadata: Normalized metadata tokens from guessit.

    Returns:
        Index of the first metadata token, or None if no boundary found.
    """
    for i, part in enumerate(parts):
        clean = part.upper().replace(".", "").replace("-", "").replace("_", "")
        if clean in metadata:
            return i
    return None


#: What separates the words of a release name.
_SEPARATORS = re.compile(r"[._\s]+")

#: A group named in brackets before the title (« [Grp] Some Show »): never a title word.
_LEADING_GROUP = re.compile(r"^\s*\[[^\]]*\]\s*")

#: The tokens no title holds, as a release writes them: a resolution, a codec, a French release tag.
#: A word a title can carry (« Web », « French », « Cam », « Proper ») is deliberately absent.
_RELEASE_ONLY_TOKEN = re.compile(
    r"^(?:\d{3,4}[pi]|[xh]\.?26[45]|hevc|xvid|divx|multi|vostfr|truefrench|subfrench|vff|vfq|vfi|vf2|vof)$",
    re.IGNORECASE,
)

#: What a cut span is trimmed of at its ends: separators and the brackets a year or a tag stood in.
_SPAN_TAIL = " -([{"
_SPAN_HEAD = " -)]}"


def _words(text: str) -> list[str]:
    """Return the words of *text*, composed and case-folded, for comparing two spellings of a title.

    Args:
        text: A title, in any spelling.

    Returns:
        Its runs of letters and digits, in order.
    """
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold())


def _matches(parsed: dict[str, Any], key: str) -> list[Any]:
    """Return guessit's positioned matches for one key as a list (it gives one match or several).

    Args:
        parsed: guessit's advanced result.
        key: The guessit key.

    Returns:
        The key's matches, empty when guessit found none.
    """
    value = parsed.get(key)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _tidy_span(span: str) -> str:
    """Spell the part of a name standing before its year as a title, dropping nothing a title can hold.

    Args:
        span: The name's text up to its release year (or its season marker).

    Returns:
        The span with its separators as spaces, without a bracketed group before it, without the
        brackets the year stood in, and without the resolution, codec or release tags closing it.
    """
    text = span
    group = _LEADING_GROUP.match(text)
    if group is not None and text[group.end() :].strip(_SPAN_TAIL):
        text = text[group.end() :]
    text = _SEPARATORS.sub(" ", text).strip(_SPAN_TAIL).lstrip(_SPAN_HEAD)
    while text:
        head, _, last = text.rpartition(" ")
        if not head or not _RELEASE_ONLY_TOKEN.match(last):
            break
        text = head.rstrip(_SPAN_TAIL)
    return unicodedata.normalize("NFC", text)


def _title_before_year(name: str, result: dict[str, Any], parsed: dict[str, Any]) -> tuple[str, int | None]:
    """Give a dated name the title its own text spells: every word before the release year (row 699).

    guessit files title words under other keys (a volume, an alternative title, a language, an episode
    detail, a release group), and the title key alone then names another film. The words standing before
    the release year belong to the title: when guessit's title does not hold them all, the name's own
    text is the title. A season marker standing before the year ends the title where it starts. A name
    that is its year and nothing before it (« 2012.BluRay ») is the film of that name, with no year.

    Args:
        name: The raw name.
        result: guessit's plain result for it (``title`` already composed), holding a year.
        parsed: guessit's advanced result for it, whose matches carry their position.

    Returns:
        The title and the year to keep.
    """
    title: str = result["title"]
    year: int | None = result.get("year")
    years = _matches(parsed, "year")
    if not years:
        return title, year
    year_match = min(years, key=lambda match: match.start)
    boundary = year_match.start
    # guessit also reads a year in brackets as a season: that match is the year's, not a marker.
    seasons = [match for match in _matches(parsed, "season") if match.span != year_match.span]
    markers = [*seasons, *(_matches(parsed, "episode") if seasons else [])]
    boundary = min([boundary, *(match.start for match in markers)])
    span = _tidy_span(name[:boundary])
    if not span:
        if not title and not markers:
            return str(year), None
        return title, year
    if _words(span) == _words(title):
        return title, year
    return span, year


def _leading_words_kept(name: str, title: str) -> str:
    """Give back to an undated name's title the words the name starts with (row 699).

    guessit reads a sound format (« Dolby Atmos Demo ») or a language (« En plein vol ») in the words a
    name opens with and leaves them out of its title. A name starts with its title: what stands before
    guessit's title, a bracketed group apart, is put back.

    Args:
        name: The raw name.
        title: The title found for it.

    Returns:
        The title, preceded by the words of the name standing before it.
    """
    wanted = _words(title)
    if not wanted:
        return title
    group = _LEADING_GROUP.match(name)
    tokens = [token for token in _SEPARATORS.split(name[group.end() :] if group is not None else name) if token]
    for index in range(len(tokens)):
        tail = [word for token in tokens[index:] for word in _words(token)]
        if tail[: len(wanted)] == wanted:
            lead = " ".join(tokens[:index]).strip(_SPAN_TAIL)
            return unicodedata.normalize("NFC", f"{lead} {title}") if lead else title
    return title


@lru_cache(maxsize=512)
def _guess_cached(name: str) -> dict[str, Any]:
    """Run guessit on a name, caching the result.

    When no year is detected, inserts a synthetic year at the title/metadata
    boundary and re-runs guessit so the parser can separate title from noise
    tokens (VOF, AD, NOST, etc.) that would otherwise be absorbed.

    The title never loses a word of the name's own title (row 699): a dated name keeps every word
    before its release year (:func:`_title_before_year`), an undated one the words it starts with
    (:func:`_leading_words_kept`).

    Args:
        name: Raw media filename or directory name.

    Returns:
        Dictionary of guessit results (title, year, season, episode, type, etc.).
    """
    result = dict(guess(name))
    result["title"] = unicodedata.normalize("NFC", str(result.get("title", "")))

    if result.get("year") is not None:
        result["title"], result["year"] = _title_before_year(name, result, dict(guess(name, {"advanced": True})))
        return result

    # No year → title may be polluted. Locate boundary via metadata fields.
    metadata = _extract_metadata_values(result)
    if not metadata:
        return result

    parts = name.replace(" ", ".").split(".")
    boundary = _find_boundary_index(parts, metadata)
    if boundary is not None and boundary != 0:
        fake_year = str(datetime.now().year)
        modified = ".".join(parts[:boundary] + [fake_year] + parts[boundary:])
        recovered = dict(guess(modified))
        result["title"] = unicodedata.normalize("NFC", str(recovered.get("title", result["title"])))

    result["title"] = _leading_words_kept(name, result["title"])
    return result


class NameCleaner:
    """Media filename cleaner powered by guessit.

    Thin wrapper that parses media filenames/directory names via guessit
    and exposes cleaned title, year, season/episode, and media type.
    All methods use a shared cached guessit call per name.
    """

    def clean(self, name: str) -> str:
        """Clean a media filename, returning title with season/episode preserved.

        Examples:
            'Shrinking.S03.MULTi.1080p.WEBRiP.DDP5.1.x265-R3MiX' -> 'Shrinking S03'
            'The.Boys.S05E01.MULTi.1080p-R3MiX' -> 'The Boys S05E01'
            'Your.Friends...H265-TFA.mkv' -> 'Your Friends'

        Args:
            name: Raw media filename or directory name.

        Returns:
            Cleaned string: title only, or title + season/episode code.
        """
        r = _guess_cached(name)
        title: str = r.get("title", name)
        season = r.get("season")
        episode = r.get("episode")

        # Handle lists (double episodes, season packs)
        if isinstance(season, list):
            season = season[0]
        if isinstance(episode, list):
            episode = episode[0]

        if season is not None and episode is not None:
            return f"{title} S{season:02d}E{episode:02d}"
        if season is not None:
            return f"{title} S{season:02d}"
        return title

    def extract_year(self, name: str) -> int | None:
        """Extract year from a media name via guessit.

        Correctly handles titles containing years like "2001: A Space Odyssey"
        or "Blade Runner 2049" where the year is part of the title vs. the
        release year.

        Args:
            name: Raw media filename or directory name.

        Returns:
            The release year as int, or None if not detected.
        """
        return _guess_cached(name).get("year")

    def extract_season_episode(self, name: str) -> tuple[int | None, int | None]:
        """Extract season and episode numbers from a media name.

        Supports: S01E04, s01e04, 1x04, Saison 1 Episode 4, S03 (season only),
        double episodes (S02E01E02 returns first episode), season packs
        (S01-S08 returns first season).

        Args:
            name: Raw media filename or directory name.

        Returns:
            Tuple of (season, episode). Either may be None.
        """
        r = _guess_cached(name)
        season = r.get("season")
        episode = r.get("episode")

        # guessit returns lists for multi-values (packs, doubles)
        if isinstance(season, list):
            season = season[0]
        if isinstance(episode, list):
            episode = episode[0]

        return season, episode

    def clean_for_folder(self, name: str) -> str:
        """Clean a name for folder creation: 'Title (Year)' or 'Title'.

        Used when creating destination directories for movies.
        TV shows get folders without year at sort time;
        year is added after API matching in the scraping step.

        Args:
            name: Raw media filename or directory name.

        Returns:
            Cleaned folder name.
        """
        r = _guess_cached(name)
        # NEVER A LEADING DOT (row 789): a hidden folder is skipped by every later step without a word.
        # A title of dots alone keeps the raw name's own characters, so the item is still sorted and seen.
        title = str(r.get("title", name)).lstrip(". ") or name.lstrip(". ") or name
        year = r.get("year")
        return f"{title} ({year})" if year else title

    def get_media_type(self, name: str) -> str | None:
        """Return guessit media type: 'movie' or 'episode', or None.

        Used by file_type.py to reinforce movie vs tvshow detection
        when extension-only detection is ambiguous.

        Args:
            name: Raw media filename or directory name.

        Returns:
            'movie', 'episode', or None if guessit can't determine the type.
        """
        return _guess_cached(name).get("type")
