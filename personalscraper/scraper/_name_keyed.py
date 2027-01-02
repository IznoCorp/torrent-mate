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
from personalscraper.episode_names import first_episode
from personalscraper.naming_patterns import season_number_from_dir
from personalscraper.text_utils import media_processor

__all__ = ["episode_named_by_title", "says_another_title"]

#: What a release name says of which file it is, beyond its words: a name holding one is not read by its title.
_NUMBERED: Final = ("episode", "part", "cd", "disc", "absolute_episode")
#: The season a name says with no episode (« Show.S01.Title »), which guessit may keep among the words.
_SEASON_TOKEN_RE: Final = re.compile(
    r"(?<![^\W_])(?:s|saison|season)[\s._-]?(\d{1,2})(?![^\W_])",
    re.IGNORECASE,  # french-ok: release titles
)


def _one_spelling(words: str) -> str:
    """The form two titles are compared in: no space, no accent, no case, no punctuation.

    Args:
        words: A title.

    Returns:
        It; its folded text when nothing of it is left (another script).
    """
    return "".join(media_processor(words).split()) or fold_text(words)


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


def episode_named_by_title(
    video: Path,
    api_episodes: Mapping[tuple[int, int], Mapping[str, Any]],
    show_titles: Collection[str],
    episode_default_name: str,
) -> tuple[int, int] | None:
    """The one episode a file with no number says the title of, alone or after its show's.

    Args:
        video: The file. The season folder it is in, or a season its name says, restricts the answer.
        api_episodes: ``(season, episode)`` to the provider's episode.
        show_titles: The titles the show goes by.
        episode_default_name: The prefix a title the provider did not give is made of.

    Returns:
        ``(season, episode)``; ``None`` for a name that says a number, no title or more than one.
    """
    token = _SEASON_TOKEN_RE.search(video.stem)
    said = _read(_SEASON_TOKEN_RE.sub(" ", video.name))
    if any(key in said for key in _NUMBERED):
        return None
    seasons = {season_number_from_dir(video.parent.name), int(token[1]) if token else None} - {None}
    if len(seasons) > 1:
        return None
    # What follows a dash is an « alternative title » to guessit; several of them come as a list.
    parts = (said.get(key, []) for key in ("title", "alternative_title", "episode_title"))
    listed = (part if isinstance(part, list) else [part] for part in parts)
    words = _one_spelling(" ".join(str(word) for part in listed for word in part))
    shows = {"", *(_one_spelling(show) for show in show_titles)}
    if words in shows:
        return None
    found = {
        key
        for title, keys in _titles(api_episodes, episode_default_name).items()
        if any(words == show + title for show in shows)
        for key in keys
    }
    if len(found) != 1:
        return None
    ((season, episode),) = found
    return (season, episode) if not seasons or season in seasons else None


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
