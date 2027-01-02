"""An episode's name as a second key, when the number cannot be the only one.

Two uses, and the number stays the key wherever a name says one. A file whose name says no number takes the episode
whose title it says, and nothing else. A file whose name says its number and another episode's title keeps its number
and is reported.

A title is compared whole, in one spelling: a part of it, a second episode bearing it, or a name that also says a
number is no answer, since the name written from it could later replace a file of the library.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any, Final

from personalscraper.api.metadata._tmdb_parsers import is_placeholder_episode_title
from personalscraper.core.path_forms import fold_text
from personalscraper.core.whole_work import said_by
from personalscraper.episode_names import first_episode
from personalscraper.naming_patterns import season_number_from_dir
from personalscraper.text_utils import media_processor

__all__ = ["episode_named_by_title", "says_another_title", "stated_seasons"]

#: The season a name or a folder states with no episode (« Show.S01.Title »).
_SEASON_TOKEN_RE: Final = re.compile(
    r"(?<![^\W_])(?:s|saison|season)[\s._-]?(\d{1,2})(?![^\W_])",  # french-ok: release titles
    re.IGNORECASE,
)
#: The tags a release puts after its title, the ONLY words read as none: whatever is not one of them is the title's, or
#: leaves the file where it is.
_TAG: Final = (
    r"(?:480p|576p|720p|1080[pi]|2160p|4k|uhd|hdr(?:10)?|web(?:[ ._-]?(?:dl|rip))?|hdtv|blu[ ._-]?ray|[bh]drip"
    r"|dvdrip|remux|[xh][ .]?26[45]|hevc|avc|av1|xvid|(?:8|10)bits?|(?:aac|e?ac3|ddp?|dts(?:[ ._-]?hd)?|truehd)"
    r"(?:[ .]?[257][ .][01])?|atmos|multi|(?:true|sub)?french|vost(?:fr)?|vf[fqi2]?|proper|repack)"
)
#: The tags that end a name, and the group that may only follow them.
_TAGS_RE: Final = re.compile(
    rf"(?:[ ._\-\[\]()]+{_TAG}(?![^\W_]))+[\])]?(?:-(?!(?:cd|disc|part|pt)?\d*(?![^\W_]))[^\W_]+)?$",
    re.IGNORECASE,
)


def _one_spelling(words: str) -> str:
    """The form two titles are compared in: no space, no accent, no case, no punctuation.

    Args:
        words: A title.

    Returns:
        It; its folded text when nothing of it is left (another script).
    """
    return "".join(media_processor(words).split()) or fold_text(words)


def _titles(
    api_episodes: Mapping[tuple[int, int], Mapping[str, Any]], episode_default_name: str
) -> dict[str, list[tuple[int, int]]]:
    """The episodes by their titles, those that only say a number left out. Specials are left out.

    Args:
        api_episodes: ``(season, episode)`` to the provider's episode.
        episode_default_name: The prefix a title the provider did not give is made of.

    Returns:
        Title, in one spelling, to the episodes bearing it.
    """
    found: dict[str, list[tuple[int, int]]] = {}
    for (season, episode), info in api_episodes.items():
        title = str(info.get("title") or "")
        spelled = _one_spelling(title)
        if (
            season == 0
            or not spelled
            or is_placeholder_episode_title(title, episode)
            or spelled == _one_spelling(f"{episode_default_name} {episode}")
        ):
            continue
        found.setdefault(spelled, []).append((season, episode))
    return found


def stated_seasons(video: Path) -> set[int]:
    """The seasons a file with no episode number states, by its name and by the season folder it is in.

    Args:
        video: The file.

    Returns:
        Them; empty when neither states one, two when they disagree.
    """
    token = _SEASON_TOKEN_RE.search(video.stem)
    folder = season_number_from_dir(video.parent.name)
    return {season for season in (folder, int(token[1]) if token else None) if season is not None}


def episode_named_by_title(
    video: Path,
    api_episodes: Mapping[tuple[int, int], Mapping[str, Any]],
    show_titles: Collection[str],
    episode_default_name: str,
    listed_seasons: Collection[int],
) -> tuple[int, int] | None:
    """The one episode a file with no number says the title of, alone or after its show's.

    The name must be that and technical tags, nothing else. A file that states no season is judged against every
    season the provider lists: while one of them is not read, no title is known to be one episode's alone.

    Args:
        video: The file.
        api_episodes: ``(season, episode)`` to the provider's episode.
        show_titles: The titles the show goes by.
        episode_default_name: The prefix a title the provider did not give is made of.
        listed_seasons: The seasons the provider lists for the show.

    Returns:
        ``(season, episode)``; ``None`` for any doubt.
    """
    seasons = stated_seasons(video)
    read = {season for season, _ in api_episodes}
    if len(seasons) > 1 or (not seasons and (not listed_seasons or not set(listed_seasons) <= read)):
        return None
    stem = _SEASON_TOKEN_RE.sub(" ", video.stem)
    tags = _TAGS_RE.search(stem)
    said = {_one_spelling(stem)}
    # A « group » that names a bonus is no group.
    if tags is not None and said_by(tags[0]) is None:
        said.add(_one_spelling(stem[: tags.start()]))
    shows = {"", *(_one_spelling(show) for show in show_titles)}
    found = {
        key
        for title, keys in _titles(api_episodes, episode_default_name).items()
        if any(words == show + title for words in said - shows for show in shows)
        for key in keys
    }
    if len(found) != 1:
        return None
    ((season, episode),) = found
    return (season, episode) if not seasons or season in seasons else None


def _read(name: str) -> Mapping[str, Any]:
    """Read a release's name.

    Args:
        name: The file's name.

    Returns:
        What guessit says of it.
    """
    from guessit import guessit  # noqa: PLC0415 — heavy import

    said: Mapping[str, Any] = guessit(name, {"type": "episode", "excludes": ["date", "country"]})
    return said


def says_another_title(
    video: Path,
    api_episodes: Mapping[tuple[int, int], Mapping[str, Any]],
    episode_default_name: str,
) -> bool:
    """Whether a file's name says, after its number, the title of another episode than that number's.

    A title in another language, or none, says nothing either way.

    Args:
        video: The file.
        api_episodes: ``(season, episode)`` to the provider's episode.
        episode_default_name: The prefix a title the provider did not give is made of.

    Returns:
        Whether it does.
    """
    season, episode = first_episode(video.name)
    title = _read(video.name).get("episode_title")
    if season is None or episode is None or not isinstance(title, str):
        return False
    bearing = _titles(api_episodes, episode_default_name).get(_one_spelling(title), [])
    return bool(bearing) and (season, episode) not in bearing
