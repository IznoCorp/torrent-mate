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

from personalscraper.namesakes import one_year_named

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

#: The tokens no title holds, however a release writes them: a resolution, a codec, a rip, a French
#: release tag. A word a title can carry (« Web », « French », « Cam ») is deliberately absent.
_RELEASE_ONLY_TOKEN = re.compile(
    r"^(?:\d{3,4}[pi]|[xh]\.?26[45]|hevc|xvid|divx|multi|vostfr|truefrench|subfrench|vff|vfq|vfi|vf2|vof"
    r"|blu-?ray|b[dr]rip|dvdrip|hdrip|webrip|web-?dl|hdtv|hdcam|hdlight)$",
    re.IGNORECASE,
)

#: The season or the episode a release writes (« S01 », « S01E02 », « 1x02 », « Saison 2 »).
_RELEASE_MARKER = re.compile(
    r"(?<![^\W_])(?:s\d{1,4}(?:[ ._-]?e\d+)*|\d{1,2}x\d{2,3}|(?:saison|season)[ ._-]?\d+)(?![^\W_])", re.I
)


def names_a_release(name: str) -> bool:
    """Tell a release's raw name from a title already read out of one (« Les 4400 », « The 100 »).

    Args:
        name: A folder's or a file's name.

    Returns:
        ``True`` when it writes its words with dots or underscores, a season or episode marker, or a token no
        title holds.
    """
    spaced = " " in name.strip()
    if not spaced and re.search(r"[^\W_][._][^\W_]", name):
        return True
    return bool(_RELEASE_MARKER.search(name)) or any(_RELEASE_ONLY_TOKEN.match(t) for t in _SEPARATORS.split(name))


#: What a cut span is trimmed of at its ends: separators and the brackets a year or a tag stood in.
_SPAN_TAIL = " -([{"
_SPAN_HEAD = " -)]}"

#: Where a token of a release name ends.
_TOKEN_EDGES = "._ \t-()[]{}"

#: The guessit keys whose text is a title's own: never cut out of what stands before the year.
_TITLE_KEYS = frozenset({"title", "alternative_title", "volume", "part", "film", "film_title", "episode_title", "year"})

#: The guessit keys a title word can hide under: a language (« En plein vol », « Broken English »), a
#: release group (« Afrique noire », a subtitle in parentheses), an episode detail, a country, a source
#: (« Dark Web », « Cam »), a sound format. Such a match is a title word when it is written as a word,
#: a release tag when written as one (:func:`_written_as_a_tag`).
_AMBIGUOUS_KEYS = frozenset(
    {"language", "subtitle_language", "release_group", "episode_details", "country", "source", "audio_codec"}
)

#: The word a season or an episode number is announced by, when it stands apart from the number.
_MARKER_WORD = re.compile(r"(?:^|[._\s\-(\[])((?:saison|season|s|episode|ep|e)[._\s]*)$", re.IGNORECASE)

#: The marker a bare number continues (« S01E01-02 », « 1x01-02 »): the number is its last episode.
_MARKER_RANGE = re.compile(r"(?:[se]\d+|\d+x\d+)-$", re.IGNORECASE)

#: Brackets a cut tag left empty.
_EMPTY_BRACKETS = re.compile(r"\(\s*\)|\[\s*\]|\{\s*\}")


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


def _written_as_a_tag(raw: str) -> bool:
    """Tell whether a release wrote *raw* as a tag (« FRENCH », « MULTi », « VF », « BluRay »), not a word.

    A release writes its tags in capitals, whole or scattered; a title's word is lower-case or
    capitalized (« En », « English », « Afrique noire »). A name written whole in capitals reads as tags
    throughout, which leaves guessit's own reading of it untouched.

    Args:
        raw: The text of one guessit match, as the name spells it.

    Returns:
        True when one of its tokens holds a capital after its first character, or is a token no title
        holds.
    """
    for token in re.findall(r"[^\W_]+(?:-[^\W_]+)*", raw):
        if any(char.isupper() for char in token[1:]) or _RELEASE_ONLY_TOKEN.match(token):
            return True
    return False


def _token_span(name: str, span: tuple[int, int]) -> tuple[int, int]:
    """Widen a match standing inside a token to that whole token (the « CD » of « CD1 », the « S » of « S01 »).

    Args:
        name: The raw name.
        span: A guessit match's span.

    Returns:
        The span, widened to the token's edges on each side where the match stops mid-token.
    """
    start, end = span
    while 0 < start < len(name) and name[start] not in _TOKEN_EDGES and name[start - 1] not in _TOKEN_EDGES:
        start -= 1
    while 0 < end < len(name) and name[end - 1] not in _TOKEN_EDGES and name[end] not in _TOKEN_EDGES:
        end += 1
    return start, end


def _marker_span(name: str, match: Any) -> tuple[int, int] | None:
    """Give the whole span of a season or episode marker, from its letter to the end of its token.

    guessit's match is the number alone: the « S » of « S01 », the « E » of « E02 », the « x » of
    « 1x02 » and the word of « Saison 2 » stand around it. A bare number that no marker announces is
    not one (« Apollo 13 »): it is left to the title.

    Args:
        name: The raw name.
        match: A guessit ``season`` or ``episode`` match.

    Returns:
        The marker's span in *name*, or None when the number stands alone.
    """
    start, end = _token_span(name, match.span)
    if not name[start:end].isdigit():
        return start, end
    if _MARKER_RANGE.search(name[:start]):
        return start, end
    word = _MARKER_WORD.search(name[:start])
    if word is None:
        return None
    return word.start(1), end


def _is_a_title_word(name: str, key: str, match: Any, title_start: int | None) -> bool:
    """Tell whether a match guessit filed under an ambiguous key is a word of the title.

    Args:
        name: The raw name.
        key: The guessit key of the match, one of :data:`_AMBIGUOUS_KEYS`.
        match: The match.
        title_start: Where guessit's own title starts in the name, None when it found none.

    Returns:
        True when the match is written as a word and stands where a title word of its kind can: a sound
        format only where the name opens with it (« Dolby Atmos Demo »), a release group only as
        several words or in parentheses (« Afrique noire », « (Not Suitable for Children) »).
    """
    raw = str(match.raw)
    if _written_as_a_tag(raw):
        return False
    start, end = match.span
    if key == "audio_codec":
        return title_start is None or end <= title_start
    if key == "release_group":
        return name[start:end].strip().startswith("(") or len(_words(raw)) > 1
    return True


def _tidy(text: str) -> str:
    """Spell a cut of a release name as a title: separators as spaces, no bracket or release tag closing it.

    Args:
        text: Part of a raw name, what was cut out of it already blanked.

    Returns:
        The text, composed.
    """
    text = _EMPTY_BRACKETS.sub(" ", text)
    text = _SEPARATORS.sub(" ", text).strip(_SPAN_TAIL).lstrip(_SPAN_HEAD)
    while text:
        head, _, last = text.rpartition(" ")
        if not head or not _RELEASE_ONLY_TOKEN.match(last):
            break
        text = head.rstrip(_SPAN_TAIL)
    # The trim above takes the bracket a name opens or closes with: its partner goes with it.
    if text.count(")") > text.count("("):
        text = text[:-1].rstrip() if text.endswith(")") else f"({text}"
    return unicodedata.normalize("NFC", text)


def _title_words_of(name: str, end: int, parsed: dict[str, Any]) -> str:
    """Spell as a title what *name* holds before *end*, without what a release adds around a title.

    Everything guessit files under a release's own keys leaves (an edition, a repack, a site, a disc
    number, a season or episode marker), as does a match of an ambiguous key that is not a title word
    (:func:`_is_a_title_word`) and a group in brackets opening the name. The rest stays: the title, the
    words guessit filed under a key a title word hides in, and the text it left unread.

    Args:
        name: The raw name.
        end: Where the title's part of the name stops (its release year, or the start of its title).
        parsed: guessit's advanced result for the name, whose matches carry their position.

    Returns:
        The kept text, tidied (:func:`_tidy`).
    """
    title_start = min((match.start for match in _matches(parsed, "title")), default=None)
    cut: list[tuple[int, int]] = []
    group = _LEADING_GROUP.match(name)
    if group is not None and name[group.end() :].strip(_SPAN_TAIL):
        cut.append(group.span())
    for key in parsed:
        if key in _TITLE_KEYS:
            continue
        for match in _matches(parsed, key):
            span = getattr(match, "span", None)
            if span is None or span[0] >= span[1] or span[0] >= end:
                continue
            if key in ("season", "episode"):
                marker = _marker_span(name, match)
                if marker is not None:
                    cut.append(marker)
                continue
            if key in _AMBIGUOUS_KEYS and _is_a_title_word(name, key, match, title_start):
                continue
            cut.append(_token_span(name, span))
    chars = list(name[:end])
    for start, stop in cut:
        for index in range(start, min(stop, end)):
            chars[index] = " "
    return _tidy("".join(chars))


def _title_before_year(name: str, result: dict[str, Any], parsed: dict[str, Any]) -> tuple[str, int | None]:
    """Give a dated name the title its own text spells before its release year (row 699).

    guessit files title words under other keys (a volume, an alternative title, a language, an episode
    detail, a release group), and the title key alone then names another film. What stands before the
    release year is the title, save what a release adds there (:func:`_title_words_of`): when guessit's
    title does not hold those words, the name's own text is the title. A season or episode marker
    standing before the year ends the title where the marker starts, its letter included. A name whose
    « year » is its season's number (« S2024E05 ») keeps guessit's reading. A name that is its year and
    nothing before it (« 2012.BluRay ») is the film of that name, with no year.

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
    numbered = [match for key in ("season", "episode") for match in _matches(parsed, key)]
    # guessit reads a year as a season too. In brackets or alone, that match is the year's, not a
    # marker; inside a marker (« S2024E05 ») the year is the season's number and cuts nothing.
    if any(match.span == year_match.span and _marker_span(name, match) is not None for match in numbered):
        return title, year
    markers = [
        span
        for span in (
            _marker_span(name, match)
            for match in numbered
            if match.span != year_match.span and match.start < year_match.start
        )
        if span is not None
    ]
    boundary = min([year_match.start, *(start for start, _ in markers)])
    span = _title_words_of(name, boundary, parsed)
    if span:
        return (title, year) if _words(span) == _words(title) else (span, year)
    if title or markers:
        return title, year
    # guessit found no title: the word before the year is one (« Cam (2018) »), whatever it filed it as.
    unread = _tidy(name[:boundary])
    return (unread, year) if unread else (str(year), None)


def _leading_words_kept(name: str, title: str, parsed: dict[str, Any]) -> str:
    """Give back to an undated name's title the title words the name starts with (row 699).

    guessit reads a sound format (« Dolby Atmos Demo ») or a language (« En plein vol ») in the words a
    name opens with and leaves them out of its title. What stands before guessit's title is put back
    when it can be a title word (:func:`_title_words_of`): a site, a bracketed group or the episode's
    own marker is not one.

    Args:
        name: The raw name.
        title: The title found for it.
        parsed: guessit's advanced result for the name, whose matches carry their position.

    Returns:
        The title, preceded by the title words of the name standing before it.
    """
    titles = _matches(parsed, "title")
    if not title or not titles:
        return title
    lead = _title_words_of(name, min(match.start for match in titles), parsed)
    return unicodedata.normalize("NFC", f"{lead} {title}") if lead else title


def _following_words_kept(title: str, parsed: dict[str, Any]) -> str:
    """Give back to an undated film the words guessit read as a second title (« OSS 117 Rio ne répond plus »).

    « OSS 117 » alone names another film of the series. An episode's second title is its own, and a release tag
    guessit read as a title (« VOF ») is not one.

    Args:
        title: The title found for the name.
        parsed: guessit's advanced result for the name, whose matches carry their position.

    Returns:
        The title, followed by the words standing right after it.
    """
    titles, seconds = _matches(parsed, "title"), _matches(parsed, "alternative_title")
    if not title or not titles or not seconds or _matches(parsed, "season") or _matches(parsed, "episode"):
        return title
    end = max(match.end for match in titles)
    others = [m for key in parsed for m in _matches(parsed, key) if key not in _TITLE_KEYS and hasattr(m, "span")]
    for second in sorted(seconds, key=lambda match: match.start):
        raw = str(second.raw)
        between = any(end <= other.start < second.start for other in others)
        if second.start < end or between or _written_as_a_tag(raw):
            break
        words = _tidy(raw)
        if words and not title.endswith(words):
            title = unicodedata.normalize("NFC", f"{title} {words}")
        end = second.end
    return title


@lru_cache(maxsize=512)
def _guess_cached(name: str) -> dict[str, Any]:
    """Run guessit on a name, caching the result.

    When no year is detected, inserts a synthetic year at the title/metadata
    boundary and re-runs guessit so the parser can separate title from noise
    tokens (VOF, AD, NOST, etc.) that would otherwise be absorbed.

    The title never loses a word of the name's own title (row 699): a dated name keeps every word
    before its release year (:func:`_title_before_year`), an undated one the words it starts with
    (:func:`_leading_words_kept`) and those that follow its first ones (:func:`_following_words_kept`).

    Args:
        name: Raw media filename or directory name.

    Returns:
        Dictionary of guessit results (title, year, season, episode, type, etc.).
    """
    name = one_year_named(name)
    result = dict(guess(name))
    result["title"] = unicodedata.normalize("NFC", str(result.get("title", "")))
    # A run of years (« 1999-2003 ») comes as a list: its last is the one year a folder can carry.
    if isinstance(result.get("year"), list):
        result["year"] = max(result["year"])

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

    parsed = dict(guess(name, {"advanced": True}))
    result["title"] = _leading_words_kept(name, _following_words_kept(result["title"], parsed), parsed)
    return result


def _part_left_out(title: str, parsed: dict[str, Any]) -> str:
    """The part's number guessit took out of an undated film's title (« Kill.Bill.Vol.2.MULTi »), to put back behind it.

    Without it, the folder of the second film bears the first one's name, and is searched and joined as such.

    Args:
        title: The title found.
        parsed: guessit's plain result for the name.

    Returns:
        `` Volume 2``, `` Part 2``, or nothing when the name says none or its title says it already.
    """
    for key, word in (("volume", "Volume"), ("part", "Part")):
        number = parsed.get(key)
        if isinstance(number, int) and not re.search(rf"(?<!\d){number}(?!\d)", title):
            return f" {word} {number}"
    return ""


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

    def country(self, name: str) -> str | None:
        """Return the country that closes a show's title in a release name, as the providers write it.

        « The.Office.US.S03 » is « The Office (US) », and « MasterChef.Australia.S15 » bears its name whole. Read
        after the season's mark, a country is an episode's title or a tag (« Fargo.S01E02.Welcome.to.Australia »,
        « Breaking.Bad.S01E01.US.BluRay »): it says nothing of the show.

        Args:
            name: Raw media filename or directory name.

        Returns:
            ``(US)``, ``(UK)``, ``Australia``…; ``None`` when none stands between the title and the season.
        """
        name = one_year_named(name)
        parsed = dict(guess(name, {"advanced": True}))
        countries, titles = _matches(parsed, "country"), _matches(parsed, "title")
        marks = [m.start for key in ("season", "episode") for m in _matches(parsed, key)]
        if len(countries) != 1 or not titles or not marks:
            return None
        found, end = countries[0], max(match.end for match in titles)
        between = re.sub(r"[\W_]|(?:19|20)\d\d", "", name[end : found.start])
        if found.start < end or found.start > min(marks) or between:
            return None
        said = str(found.raw)
        if len(said) > 2:
            return said
        return f"({'UK' if said.upper() == 'GB' else said.upper()})"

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
        return f"{title} ({year})" if year else f"{title}{_part_left_out(title, r)}"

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
