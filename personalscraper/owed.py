"""What the engine says a medium will miss once filed, written in ``app.db`` (migration 045).

The engine names the medium by its provider id, before it is filed: the retry (:mod:`personalscraper.app.owed`) finds
it in the library under the same id. Most of what is missing is seen on the disk by the retry itself; only what leaves
no trace there (a title filed in another language because the provider did not answer) is noted here.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable, Mapping
from contextlib import closing
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from personalscraper.core.app_store import connect_for_write
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.logger import get_logger

__all__ = [
    "EPISODE_IMAGES_GIVEN",
    "EPISODE_IMAGES_UNTOLD",
    "PLEX_ITSELF",
    "POSTER_REFUSED",
    "POSTER_UNTOLD",
    "OwedKindId",
    "episodes_in",
    "is_owed",
    "note_owed",
    "note_unread_titles",
]

log = get_logger("owed")

#: What the images given to the episodes in Plex are remembered under (:mod:`personalscraper.app.owed.episode_images`):
#: one row, of Plex itself and of no medium, which no screen lists.
EPISODE_IMAGES_GIVEN: Final = "episode_images_given"
PLEX_ITSELF: Final = "plex"
#: A medium whose disk refused a poster under a name Plex finds: said once, and tried again at each look, until it is
#: written.
POSTER_REFUSED: Final = "poster_refused"


class OwedKindId(StrEnum):
    """What a filed medium may miss, by the name the store and the contract give it.

    ``EPISODE_TITLES`` is a show whose episodes were filed under another language's titles because the list in the
    client's language did not answer. ``POSTER_LANGUAGE`` is a medium filed with a poster in another language than its
    own, what lists its own having failed then. The last two are images the folder holds and Plex does not show: the
    medium lacks nothing, and a screen lists them only once Plex failed to take them.
    """

    TRAILER = "trailer"
    EPISODE_TITLES = "episode_titles"
    POSTER_LANGUAGE = "poster_language"
    POSTER = "poster"
    LANDSCAPE = "landscape"
    SEASON_POSTER = "season_poster"
    EPISODE_IMAGE = "episode_image"
    EPISODE_NFO = "episode_nfo"
    POSTER_UNTOLD = "poster_untold"
    EPISODE_IMAGES_UNTOLD = "episode_images_untold"


#: What a film, or a show for its seasons, is owed when a poster was written under a name Plex finds: that Plex be told.
POSTER_UNTOLD: Final = OwedKindId.POSTER_UNTOLD
#: What a show is owed when Plex does not take the image of one of its episodes.
EPISODE_IMAGES_UNTOLD: Final = OwedKindId.EPISODE_IMAGES_UNTOLD


def note_owed(
    app_db: Path | None, medium: str, kind: str, detail: str, *, told: Mapping[str, Any] | None = None
) -> None:
    """Remember that a medium is owed something; a write that fails is logged and never fails the act it follows.

    A thing already owed is due at once again, and owed since now: what was tried before is of the former filing, whose
    deletion since must not take this one with it.

    Args:
        app_db: ``app.db``; ``None``, or a file not there, remembers nothing.
        medium: The medium's key, ``"<movie|tvshow>:<provider>:<id>"``.
        kind: What it is owed, an :class:`OwedKindId`.
        detail: Why, technical.
        told: What the retry needs to know of it, kept as its progress beside what was told before.
    """
    if app_db is None or not app_db.exists():
        return
    now = time.time()
    try:
        with closing(connect_for_write(app_db)) as conn:
            conn.execute(
                "INSERT INTO owed (medium, kind, since, cause, detail, next_try, failing_since, progress)"
                " VALUES (?, ?, ?, 'failed', ?, ?, ?, ?)"
                " ON CONFLICT (medium, kind) DO UPDATE SET since = excluded.since, cause = 'failed',"
                " detail = excluded.detail, attempts = 0,"
                " next_try = excluded.next_try, failing_since = COALESCE(failing_since, excluded.failing_since),"
                " progress = CASE WHEN excluded.progress IS NULL THEN progress"
                " ELSE json_patch(COALESCE(progress, '{}'), excluded.progress) END",
                (medium, str(kind), now, detail, now, now, None if told is None else json.dumps(told)),
            )
    except sqlite3.Error as exc:
        log.error("owed.not_noted", medium=medium, kind=kind, error=str(exc))
        return
    log.info("owed.noted", medium=medium, kind=kind, detail=detail)


def is_owed(app_db: Path | None, media: Iterable[str], kind: OwedKindId) -> bool:
    """Whether a medium is owed something.

    Args:
        app_db: ``app.db``.
        media: The medium's keys, one per provider.
        kind: What.

    Returns:
        Whether it is; ``False`` where the store does not answer, which is logged.
    """
    keys = sorted(media)
    if app_db is None or not keys or not app_db.exists():
        return False
    marks = ", ".join("?" for _ in keys)
    try:
        with closing(connect_for_write(app_db)) as conn:
            row = conn.execute(
                f"SELECT 1 FROM owed WHERE kind = ? AND medium IN ({marks})",  # noqa: S608 — question marks
                (kind.value, *keys),
            ).fetchone()
    except sqlite3.Error as exc:
        log.warning("owed.unread", kind=kind, error=str(exc))
        return False
    return row is not None


def episodes_in(show_dir: Path) -> set[tuple[int, int]]:
    """The episodes a show's folder has a video of, each by the first number its name says.

    Args:
        show_dir: The folder, staged or filed.

    Returns:
        ``(season, episode)`` of each.
    """
    from personalscraper.scraper.episode_manager import _extract_season_episode  # noqa: PLC0415 — it imports this module

    videos = (one for one in show_dir.rglob("*") if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS)
    numbers = (_extract_season_episode(one.name) for one in videos)
    return {(season, episode) for season, episode in numbers if season is not None and episode is not None}


def note_unread_titles(
    app_db: Path | None,
    tvdb_id: int | str,
    episodes: Mapping[tuple[int, int], Mapping[str, Any]],
    show_dir: Path,
) -> None:
    """Remember a show whose episodes take another language's titles because its own list did not answer.

    The episodes of the folder are kept with it: they may not be filed yet when the retry looks, and those already in
    the library would then say that no title is missing.

    Args:
        app_db: ``app.db``.
        tvdb_id: The show's TVDB id: only TVDB's titles come from a list of their own.
        episodes: The episodes read, each saying whether its title is ``title_unread``.
        show_dir: The folder they are read for.
    """
    unread = {numbers for numbers, episode in episodes.items() if episode.get("title_unread")}
    if unread:
        seasons = sorted({season for season, _ in unread})
        detail = f"titles of season {', '.join(map(str, seasons))} not read in the client's language"
        told = {f"S{season:02d}E{number:02d}": True for season, number in sorted(unread & episodes_in(show_dir))}
        note_owed(app_db, f"tvshow:tvdb:{tvdb_id}", OwedKindId.EPISODE_TITLES, detail, told=told)
