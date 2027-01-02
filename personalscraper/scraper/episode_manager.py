"""Episode management: season directories, file matching, and renaming.

Handles the creation of Saison XX/ directories, matching video files
to API episode data (via S/E extraction), and renaming episodes with
proper titles from TMDB/TVDB. Subtitle files (.srt, .sub, .vtt) are
renamed alongside their associated video files.

These functions are used by the TV show orchestrator (scraper.py)
to organize episodes after metadata matching.
"""

from __future__ import annotations

import os
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from personalscraper.api.metadata._tmdb_parsers import is_placeholder_episode_title
from personalscraper.core.media_types import SUBTITLE_EXTENSIONS
from personalscraper.core.path_forms import after_prefix, fold_text
from personalscraper.core.video_length import video_minutes
from personalscraper.core.whole_work import said_by
from personalscraper.episode_names import covered_episodes, episode_span, episodes_read, first_episode
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, NamingPatterns, is_merge_landing
from personalscraper.nfo_utils import read_episode_nfo_roots
from personalscraper.scraper._name_keyed import episode_named_by_title, says_another_title
from personalscraper.scraper._pieces import episode_pieces, piece_reason
from personalscraper.scraper._subtitle_episodes import same_episodes
from personalscraper.text_utils import media_processor

if TYPE_CHECKING:
    from personalscraper.reports.reasons import StepReason

log = get_logger("episode_manager")


def _episode_facts(ep_info: dict[str, Any]) -> dict[str, str]:
    """Extract from an API episode dict what its sheet says of the episode: its ids, its plot, its air date.

    Args:
        ep_info: Single entry from the ``api_episodes`` map produced
            by :meth:`TvServiceMixin._build_episode_map`.

    Returns:
        Its ``{provider}_episode_id``, ``overview`` and ``air_date``; a sparse dict, what the provider did not give
        absent rather than empty.
    """
    return {
        key: value
        for key, value in ep_info.items()
        if value and (key.endswith("_episode_id") or key in ("overview", "air_date"))
    }


# Already-a-range pattern: a file this feature previously renamed (``S02E01-E151 - Title``, or a
# year-numbered season's ``S1946E01-E20 - Title``). Re-parsing it as a plain ``S02E01`` would collapse
# the range on the next scrape, so it is re-affirmed as a season pack instead.
_SE_RANGE_STEM = re.compile(r"^[Ss](\d{1,2}|\d{4})[Ee](\d{1,4})-[Ee](\d{1,4})(?: - (.+))?$")


def _extract_season_episode_range(stem: str) -> tuple[int, int, int, str] | None:
    """Parse a ``SxxE01-Eyy - Title`` stem into ``(season, start, end, title)``.

    Args:
        stem: Filename without extension.

    Returns:
        ``(season, episode_start, episode_end, title)`` for an already-ranged
        season-pack filename, or ``None``. ``title`` is ``""`` when absent.
    """
    m = _SE_RANGE_STEM.match(stem)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3)), (m.group(4) or "")
    return None


def episode_file_stem(
    patterns: NamingPatterns, season: int, episode: int, title: str, episode_end: int | None = None
) -> str:
    """The one name the scraper writes for an episode file, without its extension.

    Every writer of an episode name goes through it (the scrape's rename, the episode NFO, the repair's
    move of a root episode and its NFO), so a file covering several episodes is named with all of them
    wherever it is written, and every reader of coverage sees each one.

    Args:
        patterns: The naming patterns.
        season: The season.
        episode: The first (or only) episode the file covers.
        title: The episode title.
        episode_end: The last episode the file covers; ``None``, or *episode* itself, for one episode.

    Returns:
        ``episode_video_range`` (``S01E01-E02 - Title``) when the file covers more than one episode,
        else ``episode_video`` (``S01E01 - Title``).
    """
    if episode_end is not None and episode_end != episode:
        return patterns.format(
            "episode_video_range", Season=season, EpisodeStart=episode, EpisodeEnd=episode_end, EpisodeTitle=title
        )
    return patterns.format("episode_video", Season=season, Episode=episode, EpisodeTitle=title)


def titled_with_part(info: Mapping[str, Any]) -> str:
    """The title a match's file bears: the episode's, and which part of it the file is (« Title - pt1 »).

    Args:
        info: Its entry from :func:`match_episode_files`.

    Returns:
        It.
    """
    return f"{info['api_title']}{info.get('part', '')}"


#: What a name writes its episodes with, once a frame size and a codec are taken out: a season, a number after « E »,
#: « x » or « episode », and the bare end of a span.
_LOOSE_NOISE_RE: Final = re.compile(r"\d{3,4}\s*x\s*\d{3,4}|[xh][\s.]?26\d", re.IGNORECASE)
_LOOSE_SEASON_RE: Final = re.compile(
    r"s(\d{1,4})(?=[\s._-]*e\d)"
    r"|(?:saison|season)[\s._-]*(\d{1,4})"  # french-ok: release titles
    r"|(?<!\d)(\d{1,2})(?=x\d)",
    re.IGNORECASE,
)
_LOOSE_NUMBER_RE: Final = re.compile(
    r"(?:(?<![a-z])e|(?<=\d)x|[ée]pisode[\s._-]*|\be[\s._-]+)"  # french-ok: release titles
    r"(\d{1,4})(?:[-–](\d{1,3})(?![\dp]))?",
    re.IGNORECASE,
)


def may_hold_episodes(name: str, season: int, numbers: Collection[int]) -> bool:
    """Whether a file may hold one of some episodes, a name nobody can read for sure included.

    For a caller that must not take an episode for free: « S01E12-S01E13 » or « S01E12E14 » names its episodes in a
    way no span reads, and may hold every one between the lowest and the highest number it writes.

    Args:
        name: The file's name.
        season: The season.
        numbers: The episodes.

    Returns:
        Whether it may; ``False`` when the name carries no episode, or others only.
    """
    covered = covered_episodes(name)
    if covered is not None:
        return any((season, number) in covered for number in numbers)
    plain = _LOOSE_NOISE_RE.sub(" ", name)
    seasons = {int(next(filter(None, found))) for found in _LOOSE_SEASON_RE.findall(plain)}
    if seasons and season not in seasons:
        return False
    written = [int(one) for found in _LOOSE_NUMBER_RE.findall(plain) for one in found if one]
    return not written or any(min(written) <= number <= max(written) for number in numbers)


def title_after_episode(name: str) -> str | None:
    """What a name says after its episode's number: its title, and whatever follows.

    Args:
        name: The name.

    Returns:
        The rest of the name; ``None`` when no number is read in it.
    """
    read = episodes_read(name)
    return None if read is None else name[read.end :]


# Season-only patterns (no episode number) — used ONLY for season-pack
# detection, never for normal per-episode matching. ``S01`` must NOT be
# followed by an episode marker (``E\d``) so a real ``S01E01`` never matches
# here.
_SEASON_ONLY_PATTERNS = [
    re.compile(r"(?:^|[^A-Za-z0-9])[Ss](\d{1,2})(?![Ee]?\d)"),
    re.compile(r"(?:saison|season)[\s._-]*(\d{1,2})", re.IGNORECASE),
]


def _extract_season_only(name: str) -> int | None:
    """Extract a season number from a filename that has NO episode number.

    Returns ``None`` when the name carries a normal ``SxxExx`` (that is the
    per-episode matcher's job) or when no season token is present.

    Args:
        name: Raw media filename.

    Returns:
        The season number, or ``None``.
    """
    _, ep = first_episode(name)
    if ep is not None:  # a real SxxExx — not a season-only name
        return None
    for pattern in _SEASON_ONLY_PATTERNS:
        m = pattern.search(name)
        if m:
            return int(m.group(1))
    return None


def _file_season(name: str) -> int | None:
    """Return a file's season via SxxExx first, else the season-only token."""
    season, _ = first_episode(name)
    if season is not None:
        return season
    return _extract_season_only(name)


def _normalize_marker_text(text: str) -> str:
    """Lowercase + strip accents so an accented marker matches its ascii form (``integrale``)."""
    import unicodedata

    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()


def _has_season_pack_marker(name: str, markers: list[str]) -> bool:
    """True when a complete-season marker appears as a delimited token in *name*.

    Accent- and case-insensitive. A marker is matched only when it is bounded
    by non-alphanumerics (or string ends) so 'complete' does not match inside
    an unrelated word.

    Args:
        name: Raw filename.
        markers: Complete-season tokens (stored without accents).

    Returns:
        True if any marker is present.
    """
    norm = _normalize_marker_text(name)
    for marker in markers:
        mnorm = _normalize_marker_text(marker)
        if not mnorm:
            continue
        if re.search(rf"(?:^|[^a-z0-9]){re.escape(mnorm)}(?:[^a-z0-9]|$)", norm):
            return True
    return False


def _try_season_pack_match(
    video_path: Path,
    video_files: list[Path],
    api_episodes: dict[tuple[int, int], dict[str, Any]],
    markers: list[str],
) -> dict[str, Any] | None:
    """Return a range match for a genuine whole-season single file, else None.

    Applies the four cumulative gates (see :class:`MetadataSeasonPackPolicy`):
    explicit marker, season-known/episode-absent, exactly-one-video-for-season,
    and a non-empty provider episode list for that season. Only when ALL hold
    does it emit a range match (``episode`` = first, ``episode_end`` = last).

    Args:
        video_path: The candidate video file.
        video_files: Every video file for the show (to count per-season files).
        api_episodes: Provider episode map keyed by ``(season, episode)``.
        markers: Complete-season filename markers.

    Returns:
        A match dict with ``episode_end`` + ``is_season_pack=True``, or ``None``.
    """
    # Gate 2: season known, episode absent.
    season = _extract_season_only(video_path.name)
    if season is None:
        return None
    # Gate 1: explicit complete-season marker.
    if not _has_season_pack_marker(video_path.name, markers):
        return None
    # Gate 3: exactly one video file resolves to this season.
    if sum(1 for f in video_files if _file_season(f.name) == season) != 1:
        return None
    # Gate 4: provider has a non-empty episode list for this season.
    season_eps = sorted(ep for (s, ep) in api_episodes if s == season)
    if not season_eps:
        return None
    ep_start, ep_end = season_eps[0], season_eps[-1]
    first_info = api_episodes.get((season, ep_start), {})
    api_title = first_info.get("title") or f"Saison {season}"
    # Per-episode info for the Kodi multi-episode NFO (one episodedetails each).
    covered_infos = [
        {
            "episode": ep,
            "title": api_episodes.get((season, ep), {}).get("title", ""),
            "still_path": api_episodes.get((season, ep), {}).get("still_path", ""),
            **_episode_facts(api_episodes.get((season, ep), {})),
        }
        for ep in season_eps
    ]
    log.info(
        "episode_season_pack_matched",
        filename=video_path.name,
        season=season,
        episode_start=ep_start,
        episode_end=ep_end,
        covered=len(season_eps),
    )
    return {
        "season": season,
        "episode": ep_start,
        "episode_end": ep_end,
        "api_title": api_title,
        "still_path": first_info.get("still_path", ""),
        "fallback": False,
        "is_season_pack": True,
        "covered_episodes": season_eps,
        "covered_episode_infos": covered_infos,
        **_episode_facts(first_info),
    }


def create_season_dirs(
    show_dir: Path,
    episodes: list[dict[str, Any]],
    patterns: NamingPatterns,
    dry_run: bool = False,
) -> list[Path]:
    """Create Saison XX/ directories for detected seasons.

    Scans the episode list for unique season numbers and creates
    the corresponding directories using NamingPatterns.season_dir.
    Skips existing directories. Season 0 (specials) has its own, ``Saison 00/``.

    Args:
        show_dir: Path to the TV show root directory.
        episodes: List of episode dicts with 'season_number' key.
        patterns: Naming patterns for directory names.
        dry_run: If True, log without creating directories.

    Returns:
        List of created (or would-be-created) directory paths.
    """
    season_nums = sorted({ep.get("season_number", ep.get("seasonNumber", 0)) for ep in episodes})

    created: list[Path] = []
    for season_num in season_nums:
        dir_name = patterns.format("season_dir", Season=season_num)
        season_dir = show_dir / dir_name
        if season_dir.exists():
            log.info("season_dir_exists", directory=dir_name)
            created.append(season_dir)
            continue
        if dry_run:
            log.info("season_dir_would_create", directory=dir_name)
            created.append(season_dir)
            continue
        season_dir.mkdir(parents=True, exist_ok=True)
        log.info("season_dir_created", directory=dir_name)
        created.append(season_dir)

    return created


#: A special filed under words of its own: ``S00E03 - Opening``, the numbers first. A release names its show first.
#: The numbers are read whole, several of them or a span: « S00E01-02 » has no title.
_OWN_SPECIAL_RE: Final = re.compile(r"^[Ss]0{1,2}[Ee]\d{1,4}(?:-?[Ee]\d{1,4}|-\d{1,4}(?=\s*(?:-|$)))*+\s*-\s*(\S.*)$")

#: What guessit leaves at the end of a title it read in a release's name: a language it does not know.
_RELEASE_TAGS_RE: Final = re.compile(
    r"(?:^|\s)(?:MULTI\w*|VF\w{0,2}|VO\w{0,4}|TRUEFRENCH|SUBFRENCH)(?=\s|$)", re.IGNORECASE
)

#: A name that holds a special's number and nothing else: two files of it are not known to be one release.
_NUMBER_AS_NAME_RE: Final = re.compile(r"\s*[Ss]\d+(?:-?[Ee]\d+)+\s*")

#: A title that is the episode's number again, shortened (« Ep 1 »), which says nothing of it.
_NUMBER_ALONE_RE: Final = re.compile(r"ep?\.?\s*0*(\d+)", re.IGNORECASE)


def _words_of_special(name: str, episode: int) -> str | None:
    """What a special's name says after its number.

    Args:
        name: The file's name.
        episode: Its first number.

    Returns:
        Its words; ``None`` for a name with no title but its number, or a release's name.
    """
    named = _OWN_SPECIAL_RE.match(unicodedata.normalize("NFC", Path(name).stem))
    if named is None or is_placeholder_episode_title(named[1], episode):
        return None
    if (number := _NUMBER_ALONE_RE.fullmatch(named[1].strip())) and int(number[1]) == episode:
        return None
    return named[1].strip()


def _one_spelling(words: str) -> str:
    """The form two titles are compared in: no space, no accent, no case, no punctuation.

    Args:
        words: A title.

    Returns:
        It; its folded text when it is all in another script, of which nothing would be left.
    """
    return "".join(media_processor(words).split()) or fold_text(words)


def may_be_another_special(one: str, other: str) -> bool:
    """Whether two files of one number may be two different specials: neither may then be taken for a copy.

    NOBODY NUMBERS THE SPECIALS ALIKE: for season 0 one number is not one episode. Every step that replaces a video, or
    removes one as a copy, asks this first. ONE NAME IS ONE FILE, whatever it says: that is answered before the words.
    Two names are copies only when both say the same words; one that says none is a doubt, and a doubt never deletes a
    video. An ordinary episode is its number.

    Args:
        one: A file's name.
        other: Another's, of the same number.

    Returns:
        ``True`` when either is a special and the words of both are not known to be the same.
    """
    if fold_text(one) == fold_text(other):
        return False
    numbers = [first_episode(name) for name in (one, other)]
    if all(season != 0 for season, _ in numbers):
        return False
    said = [_words_of_special(name, episode or 0) for name, (_, episode) in zip((one, other), numbers, strict=True)]
    return said[0] is None or said[1] is None or _one_spelling(said[0]) != _one_spelling(said[1])


#: The element of a special's sheet that holds the name it was released under (tinyMediaManager's own).
RELEASED_AS: Final = "original_filename"


class SheetUnread(Exception):
    """A special's sheet is there and cannot be read: what it was released under is unknown, not unsaid."""


def released_as(video: Path) -> str | None:
    """The name a special was released under, which says whether its title is its own or only its number's.

    Args:
        video: The special.

    Returns:
        Its own name while it still bears it; else the one its sheet keeps; ``None`` when neither says it: no sheet, or
        one written before that name was kept.

    Raises:
        SheetUnread: The sheet is there and unreadable, malformed or empty.
    """
    _, episode = first_episode(video.name)
    if _words_of_special(video.name, episode or 0) is None:
        return video.name
    try:
        roots = read_episode_nfo_roots(video.with_suffix(".nfo"))
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ET.ParseError, ValueError) as exc:
        raise SheetUnread(f"{video.stem}.nfo: {exc}") from exc
    if not roots:
        raise SheetUnread(f"{video.stem}.nfo: empty")
    return next((said for root in roots if (said := (root.findtext(RELEASED_AS) or "").strip())), None)


def _release_to_keep(video: Path) -> str | None:
    """The name a special's new sheet keeps, which the filing reads (:func:`released_as`).

    ONE THAT ARRIVES UNDER A TITLE, with no sheet, was released under that very name. One already in a season's folder
    may bear the title the application gave it there, its sheet never written: nothing is kept, and the doubt stays.

    Args:
        video: The special, where it is before the scrape places it.

    Returns:
        It; the number alone when its former sheet cannot be read, so that the doubt outlives the sheet written anew;
        ``None`` when nothing says it.
    """
    try:
        said = released_as(video)
        placed = SEASON_DIR_RE.match(video.parent.name) is not None
        return video.name if said is None and not placed and not video.with_suffix(".nfo").exists() else said
    except SheetUnread as exc:
        log.warning("special_release_unread", filename=video.name, error=str(exc))
        _, episode = first_episode(video.name)
        return f"S00E{episode or 0:02d}{video.suffix}"


def words_of_release(name: str) -> str | None:
    """The title a release gives its special (``Show.S00E03.The.Making.Of.1080p…``, or ``S00E03 - The Making Of``).

    Args:
        name: The release's name.

    Returns:
        It, less the languages and tags guessit leaves behind it; ``None`` when it gives none but the number.
    """
    from guessit import guessit  # noqa: PLC0415 — heavy import, a doubt on a special only

    _, episode = first_episode(name)
    said = guessit(name, {"type": "episode", "excludes": ["date", "country"]}).get("episode_title")
    if not isinstance(said, str):
        return _words_of_special(name, episode or 0)
    title = _RELEASE_TAGS_RE.split(said, maxsplit=1)[0].strip(" -_.")
    return _words_of_special(f"S00E{episode or 0:02d} - {title}", episode or 0) if title else None


def special_is_proved(name: str, released: str) -> bool:
    """Whether the name a special was released under says the title it bears now.

    Args:
        name: Its name now.
        released: The other.

    Returns:
        Whether both say the same words: ``False`` for a release that gives a number alone, or another title.
    """
    _, episode = first_episode(name)
    own, given = _words_of_special(name, episode or 0), words_of_release(released)
    return own is not None and given is not None and _one_spelling(own) == _one_spelling(given)


def is_one_release(one: str, other: str) -> bool:
    """Whether two release names of one number are the same special: one very name, or a title each, in the same words.

    Args:
        one: A release's name.
        other: Another's.

    Returns:
        ``False`` for a doubt: a title missing from either, other words, or a name that is a number and no release's.
    """
    if fold_text(one) == fold_text(other):
        return _NUMBER_AS_NAME_RE.fullmatch(Path(one).stem) is None
    said = [words_of_release(name) for name in (one, other)]
    return said[0] is not None and said[1] is not None and _one_spelling(said[0]) == _one_spelling(said[1])


def is_untitled_special(name: str) -> bool:
    """Whether a file is a special whose name says no words: two of that one name may still be two specials.

    Asked where both files can stay: at the filing, a folder holds one file of a name.

    Args:
        name: The file's name.

    Returns:
        Whether it is.
    """
    season, episode = first_episode(name)
    return season == 0 and _words_of_special(name, episode or 0) is None


def bears_title(name: str, title: str) -> bool:
    """Whether a special's name, or that of a file of several episodes, says a title and nothing else.

    Args:
        name: The file's name.
        title: The title.

    Returns:
        Whether it does; ``False`` for any other name, whose words are never kept.
    """
    span = _extract_season_episode_range(Path(name).stem)
    season, episode = first_episode(name)
    words = span[3] if span is not None else _words_of_special(name, episode or 0) if season == 0 else None
    return bool(words) and bool(title) and _one_spelling(words or "") == _one_spelling(title)


def own_special_title(name: str, episode: int, listed: str | None) -> str | None:
    """The words a special keeps, because they say something else than the provider's special of that number.

    Nobody numbers the specials alike: ``S00E03`` was an opening song here and is a TV film there, and by the number
    alone the song took the film's title. Whether two titles name one special in two languages cannot be told either:
    only the same words are the same special.

    Args:
        name: The file's name.
        episode: Its number.
        listed: The title the provider gives that number; ``None`` when it lists none.

    Returns:
        Its own words; ``None`` for a name with no title but its number, a release's name, or the title listed.
    """
    words = _words_of_special(name, episode)
    return None if words is None or _one_spelling(words) == _one_spelling(listed or "") else words


def _own_special(
    video: Path, season: int, episode: int, listed: str | None, titled_for_another: Collection[Path]
) -> str | None:
    """The words a file keeps, a special of its own, said in the log.

    Args:
        video: The file.
        season: Its season.
        episode: Its first number.
        listed: The title the provider gives that number.
        titled_for_another: The specials whose words are not their own (:func:`match_episode_files`).

    Returns:
        Them; ``None`` for an ordinary episode, or one that takes the title listed.
    """
    if season != 0 or (listed and video in titled_for_another):
        return None
    own = own_special_title(video.name, episode, listed)
    if own is not None:
        log.warning("special_keeps_its_words", filename=video.name, listed=listed)
    return own


def _kept_under_its_words(episode: int, words: str, episode_range: dict[str, Any]) -> dict[str, Any]:
    """The match of a special kept under its own words: nothing of the one listed is written beside it.

    Args:
        episode: Its first number.
        words: Its words.
        episode_range: Its last number when it covers several (``episode_end``).

    Returns:
        The entry of :func:`match_episode_files`.
    """
    return {
        "season": 0,
        "episode": episode,
        "api_title": words,
        "still_path": "",
        "fallback": True,
        **episode_range,
    }


def match_episode_files(
    video_files: list[Path],
    api_episodes: dict[tuple[int, int], dict[str, Any]],
    episode_default_name: str = "Episode",
    allow_synthetic_rename: bool = False,
    season_pack_markers: list[str] | None = None,
    provider_seasons: set[int] | None = None,
    coverage_unknown: list[Path] | None = None,
    titled_for_another: Collection[Path] = (),
    pieces: dict[Path, StepReason] | None = None,
    show_titles: Collection[str] | None = None,
    diverging: list[Path] | None = None,
) -> dict[Path, dict[str, Any]]:
    """Match video files to API episode data by season/episode numbers.

    The number is the key wherever a name says one. A file that says none is matched by its title, when the caller
    gives ``show_titles`` (:func:`~personalscraper.scraper._name_keyed.episode_named_by_title`).

    A special whose own name says something else than the provider's title keeps its words
    (:func:`own_special_title`). Every other file is resolved in three cascading passes:

    1. **Direct match** — the ``(season, episode)`` parsed from the filename
       exists in ``api_episodes``. Uses the provider title and still_path.
    2. **Phantom-season remap** — the filename labels a season the show's
       catalog doesn't have (common for parallel-numbering spin-offs whose
       releases mirror the main show's season, e.g. an S17 label on a show
       whose own catalog is S01..S04). When the provider's catalog does
       contain ``(max_season_in_catalog, episode)``, the file is remapped
       to that season with the provider's title. A season the provider
       lists (``provider_seasons``) is never a phantom, even when it was not
       fetched: remapping it would relabel a real season as another one.
       The remap is an invented name: it runs only when
       ``allow_synthetic_rename`` is ``True`` (R-8).
    3. **Synthetic fallback** — no API entry available and no remap worked.
       Behavior depends on ``allow_synthetic_rename``:

       - ``True`` (legacy, asked for by name): the title becomes ``"{episode_default_name}
         {episode}"`` and the entry is flagged ``fallback=True`` so NFO
         generation can skip it. The file is propagated to
         ``rename_episodes`` and lands under ``Saison NN/``.
       - ``False`` (the default, and the contract of
         ``metadata.episode_scraping_policy.allow_synthetic_rename_on_unmatched``):
         the file is EXCLUDED from the result dict — no rename, no
         ``Saison NN/`` created. The file stays where it is
         with its raw filename. ``episode_unmatched_no_rename`` is logged
         for observability.

    Args:
        video_files: List of video file paths.
        api_episodes: Mapping from (season, episode) to episode info dict
            with keys "title" and "still_path".
        episode_default_name: Prefix used to forge a synthetic title when
            no API entry and no remap are available AND
            ``allow_synthetic_rename=True``. Combined with the episode
            number (e.g. ``"Episode" + " 8"`` → ``"Episode 8"``).
        allow_synthetic_rename: When ``True`` (legacy), Pass-3 synthesizes
            a title and the file is propagated for renaming. When
            ``False`` (the default), Pass-3 excludes the file
            entirely so it stays at its current location. The default is the
            safe one: a caller that forgets the argument invents no name. Only
            the staging scrape passes the operator's policy; the library passes
            ``False`` always.
        season_pack_markers: Complete-season filename markers enabling the
            whole-season single-file path (see :func:`_try_season_pack_match`).
            ``None`` (default) disables that path entirely — a file with no
            episode number keeps the pre-existing skip behavior.
        provider_seasons: Season numbers the metadata provider lists for the
            show, fetched or not. A labelled season in this set is matched as
            itself and never remapped by Pass 2. ``None`` (default) means the
            caller has no such list: only the seasons present in
            ``api_episodes`` count as known (legacy behavior).
        coverage_unknown: When given, receives every file left out because what its name covers is
            unknown (:func:`episode_span`): renaming it would name its first episode alone.
        titled_for_another: The specials the application itself named, after the medium their folder was first taken
            for: their words are that one's, and are not kept.
        pieces: When given, receives each file that is no whole episode (a bonus, a part whose others are missing)
            with why: it is left out, for named after the episode it would take its place.
        show_titles: The titles the show goes by; given, a file whose name says no number takes the episode whose
            title it says, unless another file holds that episode. ``None`` (default) never matches by name.
        diverging: When given, receives every file matched by its number whose name says another episode's title.

    Returns:
        Dict mapping video path to match info:
        {path: {"season": int, "episode": int, "api_title": str,
                "still_path": str, "fallback": bool, "title_fallback": bool}}.
        ``fallback=True`` signals synthetic data (no provider record), or a special kept under its own words —
        downstream NFO generation should skip these entries.
        ``title_fallback=True`` signals a provider title not in the client's language
        (see :func:`kept_filed_title`). Files
        unmatched while ``allow_synthetic_rename=False`` are absent. A file
        covering several episodes (``S01E01E02``, ``S01E01-02``) carries
        ``episode_end``; a file whose coverage is unknown is absent.
    """
    matched: dict[Path, dict[str, Any]] = {}
    whole = episode_pieces(video_files, api_episodes)
    if pieces is not None:
        pieces.update(whole.held)
    available_seasons = {s for s, _ in api_episodes.keys()}
    # A season the provider lists but that was not fetched is a real season, not
    # a phantom one: only a season the provider does not know may be remapped.
    known_seasons = available_seasons | (provider_seasons or set())
    # Never the specials: an episode of a season nobody lists is no special of the show.
    max_season = max(available_seasons - {0}, default=None)
    by_title = (
        {}
        if show_titles is None
        else _episodes_by_title(
            [video for video in video_files if video not in whole.held],
            api_episodes,
            show_titles,
            episode_default_name,
            provider_seasons or set(),
            pieces,
        )
    )
    # Every listed season may have been read for the titles: the highest is then no longer the files' own, and no
    # phantom season is remapped to it.
    if show_titles is not None and any(first_episode(video.name)[1] is None for video in video_files):
        max_season = None

    for video_path in video_files:
        if video_path in whole.held:
            continue
        part: dict[str, Any] = {"part": whole.parts[video_path]} if video_path in whole.parts else {}
        # Idempotence: a file already named as a range (S02E01-E151 - Title) is
        # a season pack this feature placed earlier. Re-affirm it as-is so a
        # re-scrape does NOT collapse it back to a single S02E01. Independent of
        # the marker gate — this only preserves an existing valid state.
        already_range = _extract_season_episode_range(video_path.stem)
        if already_range is not None:
            r_season, r_start, r_end, r_title = already_range
            r_info = api_episodes.get((r_season, r_start), {})
            own = _own_special(video_path, r_season, r_start, r_info.get("title"), titled_for_another)
            if own is not None:
                matched[video_path] = _kept_under_its_words(r_start, own, {"episode_end": r_end})
                continue
            matched[video_path] = {
                "season": r_season,
                "episode": r_start,
                "episode_end": r_end,
                "api_title": (r_info.get("title") if video_path in titled_for_another else None)
                or r_title
                or r_info.get("title")
                or f"Saison {r_season}",
                "still_path": r_info.get("still_path", ""),
                "fallback": False,
                "is_season_pack": True,
                "covered_episodes": list(range(r_start, r_end + 1)),
                "covered_episode_infos": [],
                **_episode_facts(r_info),
            }
            continue

        season, episode = first_episode(video_path.name)
        if season is None or episode is None:
            # Season-pack path: a genuine whole-season single file (episode
            # absent) may be range-matched. Gated behind season_pack_markers
            # being provided (policy enabled) AND four strict criteria. When
            # not a season pack, the original skip behavior is preserved.
            if season_pack_markers is not None:
                pack = _try_season_pack_match(video_path, video_files, api_episodes, season_pack_markers)
                if pack is not None:
                    matched[video_path] = pack
                    continue
            named = by_title.get(video_path)
            if named is not None:
                ep_info = api_episodes[named]
                log.info("episode_matched_by_title", filename=video_path.name, season=named[0], episode=named[1])
                matched[video_path] = {
                    "season": named[0],
                    "episode": named[1],
                    "api_title": ep_info["title"],
                    "still_path": ep_info.get("still_path", ""),
                    "fallback": False,
                    "title_fallback": bool(ep_info.get("title_fallback")),
                    **part,
                    **_episode_facts(ep_info),
                }
                continue
            log.warning("episode_se_not_found", filename=video_path.name)
            continue

        # A name covering several episodes is renamed with all of them; one whose coverage is unknown is
        # not renamed at all, since the name written would hold its first episode alone.
        # The span starts at the smallest episode, the marker read above at the first one written: a
        # double written in reverse (``S01E02E01``) disagrees, and is of unknown coverage too.
        span = episode_span(video_path.name)
        if span is None or span[:2] != (season, episode):
            log.warning("episode_coverage_unknown", filename=video_path.name)
            if coverage_unknown is not None:
                coverage_unknown.append(video_path)
            continue
        episode_range: dict[str, Any] = {"episode_end": span[2]} if span[2] != episode else {}

        key = (season, episode)
        # A special is matched by its words too: its number alone would give it another one's name, sheet and image.
        # One no provider lists stays where it is (Pass 3), unless a name was to be made up for it.
        if season == 0 and (key in api_episodes or allow_synthetic_rename):
            own = _own_special(video_path, season, episode, api_episodes.get(key, {}).get("title"), titled_for_another)
            if own is not None:
                matched[video_path] = _kept_under_its_words(episode, own, episode_range)
                continue

        # Pass 1: direct API match.
        if key in api_episodes:
            if (
                diverging is not None
                and not episode_range
                and says_another_title(video_path, api_episodes, episode_default_name)
            ):
                diverging.append(video_path)
            ep_info = api_episodes[key]
            matched[video_path] = {
                "season": season,
                "episode": episode,
                "api_title": ep_info["title"],
                "still_path": ep_info.get("still_path", ""),
                "fallback": False,
                "title_fallback": bool(ep_info.get("title_fallback")),
                **episode_range,
                **part,
                **_episode_facts(ep_info),
                # Its number alone gave it that title: the name that would prove it is kept for the filing.
                **({RELEASED_AS: said} if season == 0 and (said := _release_to_keep(video_path)) else {}),
            }
            continue

        # Specials are never a phantom season: every show may have some, whatever its catalogue lists.
        is_phantom_season = bool(available_seasons) and season != 0 and season not in known_seasons

        # Pass 2: phantom-season remap via (max_season, episode). The remap is an invented name (the
        # file's own label says another season) and gives the file another episode's ids: it runs only
        # under the operator's ``allow_synthetic_rename`` (R-8); off, the file falls to Pass 3 and stays.
        if is_phantom_season and max_season is not None and allow_synthetic_rename:
            remap_key = (max_season, episode)
            if remap_key in api_episodes:
                ep_info = api_episodes[remap_key]
                log.info(
                    "episode_phantom_season_remapped",
                    filename=video_path.name,
                    labeled_season=season,
                    remapped_season=max_season,
                    episode=episode,
                    api_title=ep_info["title"],
                )
                matched[video_path] = {
                    "season": max_season,
                    "episode": episode,
                    "api_title": ep_info["title"],
                    "still_path": ep_info.get("still_path", ""),
                    "fallback": False,
                    "title_fallback": bool(ep_info.get("title_fallback")),
                    **episode_range,
                    **part,
                    **_episode_facts(ep_info),
                }
                continue

        # Pass 3: synthetic fallback OR skip (per allow_synthetic_rename).
        if not allow_synthetic_rename:
            # Contract: file stays at the show-folder root with its raw
            # filename. Nothing is added to ``matched`` so downstream
            # ``rename_episodes`` never sees it.
            log.warning(
                "episode_unmatched_no_rename",
                filename=video_path.name,
                season=season,
                episode=episode,
                phantom_season=is_phantom_season,
                available_seasons=sorted(available_seasons),
            )
            continue

        # Legacy synthetic-rename branch (allow_synthetic_rename=True).
        if is_phantom_season:
            log.warning(
                "episode_phantom_season_fallback",
                filename=video_path.name,
                labeled_season=season,
                episode=episode,
                available_seasons=sorted(available_seasons),
            )
        else:
            log.warning(
                "episode_not_in_api_fallback",
                filename=video_path.name,
                season=season,
                episode=episode,
            )
        matched[video_path] = {
            "season": season,
            "episode": episode,
            "api_title": f"{episode_default_name} {episode}",
            "still_path": "",
            "fallback": True,
            **episode_range,
            **part,
        }

    return matched


def _episodes_by_title(
    video_files: list[Path],
    api_episodes: dict[tuple[int, int], dict[str, Any]],
    show_titles: Collection[str],
    episode_default_name: str,
    listed_seasons: Collection[int],
    pieces: dict[Path, StepReason] | None,
) -> dict[Path, tuple[int, int]]:
    """The files with no number that say one free episode's title, each the only one to say it.

    Args:
        video_files: Every video of the show.
        api_episodes: ``(season, episode)`` to the provider's episode.
        show_titles: The titles the show goes by.
        episode_default_name: The prefix a title the provider did not give is made of.
        listed_seasons: The seasons the provider lists for the show.
        pieces: When given, receives each file with no number that says no episode and names a bonus or a part.

    Returns:
        File to ``(season, episode)``.
    """
    held: set[tuple[int, int]] = set()
    numberless: list[Path] = []
    for video in video_files:
        season, episode = first_episode(video.name)
        if season is None or episode is None:
            numberless.append(video)
        else:
            held.update(covered_episodes(video.name) or ((season, episode),))
    named: dict[Path, tuple[int, int]] = {}
    for video in numberless:
        key = episode_named_by_title(video, api_episodes, show_titles, episode_default_name, listed_seasons)
        if key is not None:
            named[video] = key
        elif pieces is not None and (said_piece := said_by(video.stem)) is not None:
            pieces[video] = piece_reason(None, video, said_piece.kind, video_minutes(video), None)
    said = list(named.values())
    return {video: key for video, key in named.items() if key not in held and said.count(key) == 1}


#: What the destructive journal says of an episode's sheet or thumbnail left under its former name.
LEFT_BY_A_RENAME = "left under the former name of an episode renamed"


def rename_episodes(
    matched: dict[Path, dict[str, Any]],
    show_dir: Path,
    patterns: NamingPatterns,
    dry_run: bool = False,
    skipped: list[tuple[Path, Path]] | None = None,
    remove_sibling: Callable[[Path], bool] | None = None,
    on_moved: Callable[[Path, Path], None] | None = None,
    doomed: list[Path] | None = None,
    before_move: Callable[[Path, Path], bool] | None = None,
) -> int:
    """Rename matched episodes and their subtitles to standard format.

    Moves video files into the correct Saison XX/ directory and renames
    them using the pattern S01E01 - Episode Title.ext. Associated subtitle
    files (same stem, subtitle extension) are renamed and moved alongside.

    Args:
        matched: Dict from match_episode_files() mapping video paths
            to {season, episode, api_title}.
        show_dir: Path to the TV show root directory.
        patterns: Naming patterns for episode filenames.
        dry_run: If True, log without renaming/moving files.
        skipped: When given, receives a ``(source, destination)`` pair for every
            episode left where it was because its destination already exists, so
            the caller can report them; ``None`` keeps them in the log only.
        remove_sibling: Removes one stale sidecar and answers whether it went (see
            :func:`_cleanup_orphan_episode_siblings`); ``None`` leaves them all.
        on_moved: Called with ``(source, destination)`` once each video or subtitle is renamed.
        doomed: When given, receives in a dry run each stale sidecar a real run would delete.
        before_move: Called with ``(source, destination)`` before anything of an episode moves, never in a dry
            run; ``False`` leaves that episode whole where it is — video, subtitles, sidecars — and the next
            ones go on.

    Returns:
        Number of episodes successfully renamed.
    """
    renamed_count = 0
    # A dry run moves nothing: the destinations already promised are what it holds taken, so it
    # names for deletion the sidecars of the very files a real run would rename.
    claimed: set[Path] = set()

    for video_path, info in matched.items():
        season = info["season"]
        episode = info["episode"]
        api_title = info["api_title"]
        episode_end = info.get("episode_end")

        # Build destination path: show_dir/Saison XX/S01E01 - Title.ext
        season_dir_name = patterns.format("season_dir", Season=season)
        season_dir = show_dir / season_dir_name

        # A file covering several episodes (a double, a season pack) gets the Kodi multi-episode
        # form S01E01-E02; single episodes keep S01E01.
        new_stem = episode_file_stem(patterns, season, episode, titled_with_part(info), episode_end)
        new_video_name = f"{new_stem}{video_path.suffix}"
        dest = season_dir / new_video_name

        # Skip if already correctly named and in the right place. The name built from the API
        # is NFC; one written on disk may be NFD, or differ only in case: the same name.
        if video_path == dest or _already_named(video_path, dest):
            log.info("episode_already_named", filename=dest.name)
            renamed_count += 1
            continue

        # An episode already filed under its own key keeps its name rather than take a title
        # that is not in the client's language: no rename, no subtitle or sidecar touched, and
        # the NFO written after this keeps the filed title (``api_title`` now holds it).
        kept = kept_filed_title(video_path, info, show_dir, patterns)
        if kept is not None:
            log.warning(
                "episode_fallback_title_not_applied",
                filename=video_path.name,
                fallback_title=api_title,
            )
            info["api_title"] = kept
            renamed_count += 1
            continue

        # Never replace a file already at the destination: a mislabelled or
        # duplicate source would silently destroy the episode that is there.
        # Both files stay (with the source's subtitles and sidecars) so the
        # operator decides; ``Path.rename`` would overwrite without a word.
        if dest in claimed or _destination_taken(video_path, dest):
            log.warning("episode_rename_collision", source=str(video_path), dest=str(dest))
            if skipped is not None:
                skipped.append((video_path, dest))
            continue

        claimed.add(dest)
        if dry_run:
            log.info("episode_would_rename", source=video_path.name, dest=str(dest))
        else:
            season_dir.mkdir(parents=True, exist_ok=True)
            if before_move is not None and not before_move(video_path, dest):
                log.warning("episode_rename_not_prepared", source=str(video_path), dest=str(dest))
                continue
            video_path.rename(dest)
            log.info("episode_renamed", source=video_path.name, dest=dest.name)
            if on_moved is not None:
                on_moved(video_path, dest)

        renamed_count += 1

        # Rename associated subtitle files
        _rename_subtitles(video_path, new_stem, season_dir, dry_run, on_moved)

        # Cleanup orphan sibling .nfo and ``-thumb.jpg`` left behind by
        # the rename. ``_generate_episode_nfos`` writes the new NFO and
        # ``ArtworkDownloader`` writes the new thumb under the new
        # stem ; the stale siblings with the old stem would otherwise
        # be read as another episode's. One a person put there is not
        # stale: ``remove_sibling`` decides, and what it leaves stays.
        _cleanup_orphan_episode_siblings(video_path, dest, dry_run, remove_sibling, doomed)

    return renamed_count


def _already_named(source: Path, dest: Path) -> bool:
    """Whether *source* already carries *dest*'s name, in *dest*'s folder.

    A name that differs only in letter case is the same name: no rename. A name equal after
    NFC normalization but spelled otherwise (an NFD name on disk) is the same name only when
    its sidecars already carry the video's exact stem; otherwise the rename onto itself goes
    on, which gives the video and its sidecars one stem (the indexer pairs them by exact stem).

    Args:
        source: The episode file as it is on disk.
        dest: The path built for it from the provider's title.

    Returns:
        ``True`` when no rename is due.
    """
    if source.parent != dest.parent:
        return False
    src = unicodedata.normalize("NFC", source.name)
    dst = unicodedata.normalize("NFC", dest.name)
    if src.casefold() != dst.casefold():
        return False
    if src != dst:
        return True  # letter case only
    return _sidecars_share_stem(source)


def _sidecars_share_stem(video: Path) -> bool:
    """Whether every sidecar of *video* (same stem after NFC) carries its exact stem.

    Args:
        video: An episode file.

    Returns:
        ``True`` when no file beside it spells its stem otherwise; ``False`` when one does, or
        when the folder cannot be listed (the rename onto itself then decides, as before).
    """
    stem = unicodedata.normalize("NFC", video.stem)
    try:
        names = os.listdir(video.parent)
    except OSError:
        return False
    for name in names:
        if name == video.name:
            continue
        if unicodedata.normalize("NFC", name).startswith(stem) and not name.startswith(video.stem):
            return False
    return True


def kept_filed_title(video_path: Path, info: dict[str, Any], show_dir: Path, patterns: NamingPatterns) -> str | None:
    """The title an already filed episode keeps instead of a title not in the client's language.

    An episode is filed when it sits in its own season folder of *show_dir* under the
    canonical name ``SxxEyy - <title>`` of the exact key it is matched to. Such a file is
    never renamed to a fallback title (``title_fallback``, or a synthetic ``fallback``). Only a
    real filed title is kept: a filed placeholder (« Episode N » / « Épisode N » of that very
    episode, the synthetic title) gives way to any provider title.

    Args:
        video_path: The episode file as it is on disk.
        info: Its entry from :func:`match_episode_files`.
        show_dir: The show's folder.
        patterns: Naming patterns (season folder and episode name).

    Returns:
        The title read from the filed name when the match's title is a fallback; ``None``
        when the title is in the client's language, the file is not filed under that key,
        the filed title is a placeholder, or the match is a season pack.
    """
    if not (info.get("title_fallback") or info.get("fallback")):
        return None
    episode_end = info.get("episode_end")
    if info.get("is_season_pack") or (episode_end is not None and episode_end != info["episode"]):
        return None
    season, episode = info["season"], info["episode"]
    if video_path.parent != show_dir / patterns.format("season_dir", Season=season):
        return None
    prefix = patterns.format("episode_video", Season=season, Episode=episode, EpisodeTitle="")
    stem = video_path.stem
    # The pattern strips the separator's trailing space when the title is empty: strip the rest.
    title = stem[len(prefix) :].strip() if stem.startswith(prefix) else ""
    # The part it is stays said apart (``info["part"]``), never in the title.
    title = title.removesuffix(info.get("part", "")).strip()
    if is_placeholder_episode_title(title, episode):
        return None
    return title


def _destination_taken(source: Path, dest: Path) -> bool:
    """Whether renaming *source* to *dest* would replace a different existing file.

    The filesystem is case-insensitive, so a rename that only changes the case
    of a name finds ``dest`` existing: that one is the same file, not a clash.

    Args:
        source: The file about to be renamed.
        dest: Its destination path.

    Returns:
        True when *dest* exists and is not *source* itself. When identity cannot
        be established (an ``OSError``) the destination counts as taken: refusing
        is the safe side of an overwrite.
    """
    if not dest.exists():
        return False
    try:
        return not dest.samefile(source)
    except OSError:
        return True


def _cleanup_orphan_episode_siblings(
    old_video_path: Path,
    new_video_path: Path,
    dry_run: bool,
    remove: Callable[[Path], bool] | None = None,
    doomed: list[Path] | None = None,
) -> None:
    """Have the sibling .nfo and -thumb.jpg of a just-renamed video removed.

    The new video lives at a different stem after the rename, so the
    old sibling files are no longer linked to any media: ``rename`` on
    the video file does not propagate to siblings. Their name does not
    say whose they are, so ``remove`` decides: the scrape's removes only
    what the application wrote.

    An old sibling that is the same file as the new stem's sibling is not
    stale: on a normalization- or case-insensitive filesystem (HFS+, APFS) an NFD
    name renamed to its NFC spelling, or a case-only rename, keeps one stem,
    and deleting the old name deletes the episode's own NFO. That sibling is
    renamed to the new spelling instead, so the video and its sidecars keep
    byte-identical stems (the indexer pairs them by exact stem). When identity
    cannot be established, both files are left as they are.

    Args:
        old_video_path: The source path of the rename (now non-existent).
        new_video_path: The destination path of the rename.
        dry_run: When True, log the actions without unlinking or renaming.
        remove: Removes one sidecar and answers whether it went; ``None`` leaves them all.
        doomed: When given, receives in a dry run each sidecar that would be deleted.
    """
    parent = old_video_path.parent
    old_stem = old_video_path.stem
    for suffix in (".nfo", "-thumb.jpg"):
        candidate = parent / f"{old_stem}{suffix}"
        if not candidate.exists():
            continue
        if is_merge_landing(candidate):
            # An interrupted merge's landing may hold the only copy: said, never removed (wave 3, W3).
            log.warning("episode_sibling_merge_landing_kept", path=str(candidate))
            continue
        counterpart = new_video_path.parent / f"{new_video_path.stem}{suffix}"
        identity = _sidecar_identity(candidate, counterpart)
        if identity is None:
            # Neither delete nor rename what may be the episode's own sidecar.
            log.warning("episode_sibling_identity_unknown", path=str(candidate), counterpart=str(counterpart))
            continue
        if identity:
            if not dry_run and candidate.name != counterpart.name:
                try:
                    candidate.rename(counterpart)
                except OSError as exc:
                    log.warning("episode_sibling_rename_failed", path=str(candidate), error=str(exc))
            log.info("episode_sibling_kept", path=str(counterpart))
            continue
        if dry_run:
            log.info("episode_sibling_would_delete", path=str(candidate))
            if doomed is not None:
                doomed.append(candidate)
            continue
        if remove is None:
            continue
        try:
            gone = remove(candidate)
            log.info("episode_sibling_deleted" if gone else "episode_sibling_not_ours_kept", path=str(candidate))
        except OSError as exc:
            log.warning(
                "episode_sibling_delete_failed",
                path=str(candidate),
                error=str(exc),
            )


def _sidecar_identity(first: Path, second: Path) -> bool | None:
    """Whether *first* and *second* name one file on disk.

    Args:
        first: A path that exists.
        second: Any path.

    Returns:
        True when *second* exists and is *first* itself, False when it is absent
        or another file, None when identity cannot be established (an
        ``OSError``): the caller then touches neither file.
    """
    try:
        if not second.exists():
            return False
        return first.samefile(second)
    except OSError:
        return None


def _rename_subtitles(
    video_path: Path,
    new_stem: str,
    dest_dir: Path,
    dry_run: bool,
    on_moved: Callable[[Path, Path], None] | None = None,
) -> None:
    """Rename subtitle files associated with a video file.

    Looks for files with the same stem as the video file but with
    subtitle extensions (.srt, .sub, .vtt, etc.). Handles language
    suffixes like .en.srt or .fra.srt. A subtitle whose destination is another
    existing file stays where it is, and the collision is logged.

    Args:
        video_path: Original video file path (to find sibling subtitles).
        new_stem: New base filename stem (without extension).
        dest_dir: Destination directory for renamed subtitles.
        dry_run: If True, log without renaming.
        on_moved: Called with ``(source, destination)`` once each subtitle is renamed.
    """
    video_stem = video_path.stem
    parent = video_path.parent

    for sub_file in parent.iterdir():
        if not sub_file.is_file():
            continue

        ext = sub_file.suffix.lstrip(".").lower()
        if ext not in SUBTITLE_EXTENSIONS:
            continue

        # Check if this subtitle belongs to the video file
        # Handles: video.srt, video.en.srt, video.fra.srt. « Show.1x10.en » is no subtitle of « Show.1x1 ».
        sub_stem = sub_file.stem
        lang_suffix = after_prefix(sub_stem, video_stem)  # the language suffix it bears (« .en », « .fra »)
        if lang_suffix is None or lang_suffix[:1].isalnum():
            continue
        # « Show.S01E01 & E02.fr » is no subtitle of « Show.S01E01 »: the scrape says it (``_loose_subtitles``).
        if not same_episodes(sub_stem, video_stem):
            continue

        new_sub_name = f"{new_stem}{lang_suffix}.{ext}"
        dest = dest_dir / new_sub_name

        if sub_file == dest:
            continue

        # Never replace a subtitle already at the destination (``rename`` would, without a word).
        if _destination_taken(sub_file, dest):
            log.warning("subtitle_rename_collision", source=str(sub_file), dest=str(dest))
            continue

        if dry_run:
            log.info("subtitle_would_rename", source=sub_file.name, dest=new_sub_name)
        else:
            sub_file.rename(dest)
            log.info("subtitle_renamed", source=sub_file.name, dest=new_sub_name)
            if on_moved is not None:
                on_moved(sub_file, dest)
