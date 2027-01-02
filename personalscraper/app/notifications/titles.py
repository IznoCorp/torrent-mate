"""What a push names: an obligation's medium (``PushCode``: « ``title`` as the engine composes it ») and a disk.

The events of an obligation carry its torrent's hash, never a title. :func:`medium_title` reads it from
``acquire.db``, most telling first: the folder a correction renamed since, the medium its journey was identified
as when it is not the one asked for, the follow the grab served, its own journey when no follow served it (each
with its season and episode), the release that was grabbed, then the folder or file the media went to.
A torrent ``acquire.db`` says nothing of is named as the process's torrent client knows it.
Nothing is invented and a hash is never a title: with no source it answers ``None``, and the relay words a
neutral label in the recipient's language.

:func:`filed_title` names a medium just filed by its own sheet, else by its folder, for an arrival's push: the
library, whose title is said first (:func:`shown_title`), is not told of it yet.

:func:`disk_name` names the disk a disk's breaker knows only by the index's uuid.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.core.sqlite import connect_read_only, is_mounted, volume_name
from personalscraper.indexer.repos import disk_repo
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import parse_title_year

if TYPE_CHECKING:
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.app.library.one_title import OneTitle
    from personalscraper.app.trackers.corrected import CorrectedMediaRead
    from personalscraper.conf.models.config import Config
    from personalscraper.core.identity import MediaRef

__all__ = ["disk_id", "disk_name", "filed_title", "medium_title", "path_title", "shown_title"]

log = get_logger("app.notifications.titles")


def path_title(path: str | None) -> str | None:
    """Name a dispatched folder or file.

    Args:
        path: The path, or ``None``.

    Returns:
        Its last part, a video extension stripped; ``None`` when there is none.
    """
    if not path:
        return None
    name = PurePosixPath(path.rstrip("/")).name
    if PurePosixPath(name).suffix.lower().lstrip(".") in VIDEO_EXTENSIONS:
        name = PurePosixPath(name).stem
    return name or None


def filed_title(path: str, fallback: str) -> str:
    """Name a medium just filed: the title its sheet gives it, else its folder's, the year left out.

    The folder cannot spell every title (a colon, a slash); the sheet beside the video does, and the library will say
    that one.

    Args:
        path: The folder it was filed in.
        fallback: What names it when the path does not.

    Returns:
        The title.
    """
    from personalscraper.app.tunnels.plex import sheet_medium  # noqa: PLC0415 — every command imports this module

    try:
        title = sheet_medium(Path(path)).title
    except Exception:  # a sheet nothing reads must not cost the push its send
        log.warning("push_title_sheet_unread", folder=path, exc_info=True)
        title = None
    return title or parse_title_year(path_title(path) or fallback)[0]


def shown_title(titles: OneTitle, media_ref: MediaRef | None, kind: str | None, fallback: str) -> str:
    """The title every screen says of a medium: the library's when it holds it, else the one given.

    Args:
        titles: The library's titles.
        media_ref: The medium's ids.
        kind: ``"movie"`` or ``"show"``; anything else names no kind.
        fallback: The title the caller holds.

    Returns:
        The title.
    """
    return titles.book().of(media_ref, "movie" if kind == "movie" else "show" if kind == "show" else None, fallback)


def _stored_title(
    store: ConcreteAcquireStore,
    info_hash: str,
    dispatched_path: str | None,
    corrected: Callable[[], CorrectedMediaRead] | None,
    titles: OneTitle | None,
) -> str | None:
    """Read the title from ``acquire.db``.

    Args:
        store: The acquire store.
        info_hash: The torrent's hash.
        dispatched_path: Where the event says the files went, if it says.
        corrected: Gives the read of the torrents that hold another medium than asked; ``None`` knows of none.
        titles: The library's titles, which a followed medium it holds is said with; ``None`` says the follow's.

    Returns:
        The title, ``None`` when nothing names the torrent.
    """
    from personalscraper.app.trackers.media import numbered  # noqa: PLC0415 — every command imports this module

    row = store.provenance.by_hash(info_hash)
    season, episode = (None, None) if row is None else (row.season, row.episode)
    title = None
    if corrected is not None:
        media = corrected()
        if info_hash in media.keys(store, [info_hash]):
            # The follow and the release name the former medium; its folder was renamed after the one it holds.
            title = path_title(store.seed.latest_dispatched_path(info_hash))
        else:
            title = media.identified_title(store, info_hash)
    if title is None and row is not None and row.followed_id is not None:
        followed = store.follow.get(row.followed_id)
        if followed is not None:
            title = followed.shown_title if titles is None else titles.of_follow(followed)
    if title is None and corrected is not None and (row is None or row.followed_id is None):
        # Added by hand: its own journey names it, as its card and what is owed on it do.
        own = corrected().own(store, info_hash)
        if own is not None and own.title is not None:
            title, season, episode = own.title, own.season, own.episode
    if title is not None:
        return numbered(title, season, episode)
    if row is not None and row.release_name:
        return row.release_name
    named = path_title(dispatched_path) or (path_title(row.dispatch_path) if row is not None else None)
    return named or path_title(store.seed.latest_dispatched_path(info_hash))


def _client_name(torrent_client: TorrentLister | None, info_hash: str) -> str | None:
    """Read the torrent's name from the client, fail-soft.

    Args:
        torrent_client: The process's client, or ``None`` when it holds none.
        info_hash: The torrent's hash, lower case.

    Returns:
        The name, ``None`` when there is no client, it no longer holds the torrent, or it cannot be asked.
    """
    if torrent_client is None:
        return None
    try:
        return next((item.name for item in torrent_client.get_by_hashes({info_hash}) if item.name), None)
    except Exception:  # an unreachable client must not cost the push its send
        log.warning("push_title_client_unreadable", exc_info=True)
        return None


def medium_title(
    open_store: Callable[[], ConcreteAcquireStore],
    info_hash: str,
    dispatched_path: str | None,
    *,
    torrent_client: TorrentLister | None = None,
    corrected: Callable[[], CorrectedMediaRead] | None = None,
    titles: OneTitle | None = None,
) -> str | None:
    """Name the medium of a torrent, fail-soft.

    Args:
        open_store: Builds an acquire store of this call's own, closed here: the call may come from any
            thread, and a connection belongs to the thread that opened it.
        info_hash: The torrent's hash, in any letter case.
        dispatched_path: Where the event says the files went, if it says.
        torrent_client: The process's torrent client, asked only when ``acquire.db`` names nothing.
        corrected: Gives the read of the torrents that hold another medium than asked; ``None`` knows of none.
        titles: The library's titles, which a followed medium it holds is said with; ``None`` says the follow's.

    Returns:
        The title, ``None`` when nothing names the torrent. When ``acquire.db`` cannot be read, the
        event's path then the client still name it.
    """
    lower = info_hash.lower()
    try:
        store = open_store()
        try:
            title = _stored_title(store, lower, dispatched_path, corrected, titles)
        finally:
            store.close()
    except Exception:  # an unreadable store must not cost the push its send
        log.warning("push_title_unreadable", exc_info=True)
        title = path_title(dispatched_path)
    return title or _client_name(torrent_client, lower)


def _indexed_label(config: Config, uuid: str) -> str | None:
    """Read from the index the configured id of the disk it knows by *uuid*.

    Args:
        config: The typed configuration; ``config.indexer`` names ``library.db``.
        uuid: The disk row's uuid.

    Returns:
        The row's label; ``None`` when no row holds the uuid or the index cannot be read.
    """
    db_path = config.indexer.db_path
    if db_path is None:
        return None
    try:
        conn = connect_read_only(db_path)
        try:
            row = disk_repo.get_by_uuid(conn, uuid)
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        log.warning("push_disk_unnamed", error=str(exc))
        return None
    return row.label if row is not None else None


def disk_id(config: Config, uuid: str) -> str | None:
    """Give the configured id of the disk a disk's breaker knows by *uuid*.

    Args:
        config: The typed configuration: its disks, and the index holding each one's uuid.
        uuid: The index's uuid of the disk; a row the scan built itself holds the configured id there.

    Returns:
        The id; ``None`` when nothing knows the uuid.
    """
    return uuid if any(disk.id == uuid for disk in config.disks) else _indexed_label(config, uuid)


def disk_name(config: Config, uuid: str) -> str | None:
    """Name the disk a disk's breaker knows by *uuid*.

    Args:
        config: The typed configuration: its disks, and the index holding each one's uuid.
        uuid: The index's uuid of the disk; a row the scan built itself holds the configured id there.

    Returns:
        The volume's name while the disk is mounted, as a full disk's push names it; else the configured
        id (a failing disk may be gone); ``None`` when nothing knows the uuid.
    """
    configured = {disk.id: disk.path for disk in config.disks}
    label = disk_id(config, uuid)
    if label is None:
        return None
    path = configured.get(label)
    return volume_name(path) if path is not None and is_mounted(path) else label
