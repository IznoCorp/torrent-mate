"""The titles a show is owed: its episodes filed under another language's while its own list did not answer.

The filing notes it (:func:`personalscraper.owed.note_unread_titles`). Once the list answers, the episodes whose name
differs are renamed by the one act that renames filed episodes, the item's rescrape; the next try looks whether it did.
"""

from __future__ import annotations

import unicodedata
from typing import Final

from personalscraper.api._contracts import CircuitOpenError
from personalscraper.app.owed.model import Attempt, Outcome, OwedContext, OwedKind, OwedMedium
from personalscraper.core import ApiError
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.naming_patterns import NamingPatterns, season_number_from_dir
from personalscraper.owed import OwedKindId
from personalscraper.scraper.episode_manager import episode_file_stem, match_episode_files
from personalscraper.scraper.existing_validator_repair import _fetch_season_episodes_tvdb

__all__ = ["EPISODE_TITLES"]


def _same_name(one: str, other: str) -> bool:
    """Whether two names are the same on the disk.

    Args:
        one: A name.
        other: Another.

    Returns:
        Whether they differ by nothing but their letter case and their Unicode form.
    """
    return unicodedata.normalize("NFC", one).casefold() == unicodedata.normalize("NFC", other).casefold()


def _obtain(context: OwedContext, medium: OwedMedium) -> Attempt:
    """Read the titles again, and ask the show's rescrape when an episode bears another.

    Args:
        context: What a try may use.
        medium: The show.

    Returns:
        ``REFUSED`` while TVDB does not answer: it is down for every show.
    """
    tvdb_id = medium.item.ids.get("tvdb")
    if tvdb_id is None:
        return Attempt(Outcome.OBTAINED)
    seasons = {
        number: folder
        for folder in medium.folder.iterdir()
        if folder.is_dir() and (number := season_number_from_dir(folder.name))
    }
    failed: list[int] = []
    try:
        client = context.registry.get("tvdb")
        episodes = _fetch_season_episodes_tvdb(client, int(tvdb_id), sorted(seasons), failed)  # type: ignore[arg-type]
    except (ApiError, CircuitOpenError) as exc:
        return Attempt(Outcome.REFUSED, str(exc))
    if failed or any(episode.get("title_unread") for episode in episodes.values()):
        return Attempt(Outcome.REFUSED, "the list in the client's language did not answer")

    videos = [
        file
        for folder in seasons.values()
        for file in folder.iterdir()
        if file.is_file() and file.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
    ]
    patterns = NamingPatterns()
    for video, info in match_episode_files(videos, episodes, allow_synthetic_rename=False).items():
        stem = episode_file_stem(patterns, info["season"], info["episode"], info["api_title"], info.get("episode_end"))
        # A title the language does not have never replaces the filed one: nothing more will come.
        if not info.get("title_fallback") and not _same_name(video.stem, stem):
            context.ask_rescrape(medium.item.item_id)
            return Attempt(Outcome.ASKED, f"{video.name} is to be named {stem}")
    return Attempt(Outcome.OBTAINED)


EPISODE_TITLES: Final = OwedKind(id=OwedKindId.EPISODE_TITLES, lane="tvdb", obtain=_obtain, pause_s=2.0)
