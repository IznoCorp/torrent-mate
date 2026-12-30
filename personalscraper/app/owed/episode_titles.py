"""The titles a show is owed: its episodes filed under another language's while its own list did not answer.

The filing notes it (:func:`personalscraper.owed.note_unread_titles`). Once the list answers, the episodes whose name
differs are renamed by the one act that renames filed episodes, the item's rescrape; the next try looks whether it did.
"""

from __future__ import annotations

import json
from typing import Final

from personalscraper.app.owed.model import Attempt, Outcome, OwedContext, OwedKind, OwedMedium
from personalscraper.core import ApiError, CircuitOpenError
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.core.path_forms import fold_text
from personalscraper.naming_patterns import NamingPatterns, season_number_from_dir
from personalscraper.owed import OwedKindId, episodes_in
from personalscraper.scraper.episode_manager import episode_file_stem, match_episode_files, titled_with_part
from personalscraper.scraper.existing_validator_repair import fetch_season_episodes_tvdb

__all__ = ["EPISODE_TITLES"]


def _obtain(context: OwedContext, medium: OwedMedium) -> Attempt:
    """Read the titles again, and ask the show's rescrape when an episode bears another.

    Args:
        context: What a try may use.
        medium: The show.

    Returns:
        ``REFUSED`` while TVDB does not answer: it is down for every show. ``BUSY`` while none of the episodes noted is
        filed: the scrape noted them before.
    """
    noted = set(json.loads(medium.progress or "{}"))
    there = {f"S{season:02d}E{number:02d}" for season, number in episodes_in(medium.folder)}
    waiting = noted - there
    if waiting and waiting == noted:
        return Attempt(Outcome.BUSY, "the episodes noted are not filed yet", unfiled=True)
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
        episodes = fetch_season_episodes_tvdb(client, int(tvdb_id), sorted(seasons), failed)  # type: ignore[arg-type]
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
        stem = episode_file_stem(
            patterns, info["season"], info["episode"], titled_with_part(info), info.get("episode_end")
        )
        # A title the language does not have never replaces the filed one: nothing more will come.
        if not info.get("title_fallback") and fold_text(video.stem) != fold_text(stem):
            context.ask_rescrape(medium.item.item_id)
            return Attempt(Outcome.ASKED, f"{video.name} is to be named {stem}", progress=medium.progress)
    if waiting:
        still = json.dumps(dict.fromkeys(sorted(waiting), True))
        return Attempt(Outcome.FAILED, f"not filed yet: {', '.join(sorted(waiting))}", progress=still, unfiled=True)
    return Attempt(Outcome.OBTAINED)


EPISODE_TITLES: Final = OwedKind(id=OwedKindId.EPISODE_TITLES, lane="tvdb", obtain=_obtain, pause_s=2.0)
