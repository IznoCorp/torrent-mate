"""Find again where the torrents of a store put back from a backup were filed.

Last night's store may not know a torrent taken since, may say of one that it was only grabbed when its files are in
the library by now, or may name a folder its medium has left. Its word on a place is then worth nothing: the files of
each such torrent say where it is, as they do for one added by hand (:mod:`.obligation_backfill`).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from personalscraper.acquire.client_comparison import ComparisonHeld
from personalscraper.acquire.obligation_backfill import is_filed_video
from personalscraper.api.torrent._base import is_ratio, lookup_scoped, scoped
from personalscraper.core.path_forms import exists_in_any_form
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import SeedObligation
    from personalscraper.acquire.obligation_backfill import BackfillClient
    from personalscraper.api.torrent._base import HashLookup, TorrentItem
    from personalscraper.conf.models.api_config import ClientScope

log = get_logger("acquire.restored_store")


@dataclass(frozen=True)
class PlacedAgain:
    """What one pass found.

    Attributes:
        whole: Whether every torrent in question was looked for; ``False`` keeps the store unknown.
        disk_away: The disk that could not be read, when that is why it is not whole.
        filed: The torrents the library holds, each with its folder: every video there, or its obligation names it.
    """

    whole: bool
    filed: tuple[tuple[TorrentItem, Path], ...] = ()
    disk_away: str | None = None


class DiskAway(OSError):
    """A library disk is not there: what it holds cannot be told.

    Attributes:
        disk: Its configured id.
    """

    def __init__(self, disk: str) -> None:
        """Name the disk.

        Args:
            disk: Its configured id.
        """
        super().__init__(f"the disk {disk} is away")
        self.disk = disk


def client_short(store: AcquireStore, client: HashLookup, *, scope: ClientScope | None) -> ComparisonHeld | None:
    """Say whether the client lacks torrents the restored store knows to owe.

    Asked BEFORE the sweep: a client put in place empty, or half filled, is « those torrents left » to it, and half an
    hour later their obligations are written as broken, for good. Counted are the torrents the store last saw there and
    that still owe: a broken one, and one already missing when the backup was made, are expected from nobody. A
    backup is a day old, so nearly all are there: one in ten may have been removed since, or one of a few, never all.

    Args:
        store: The store put back.
        client: The torrent client.
        scope: What this instance owns in a shared client, or ``None`` for the whole of it.

    Returns:
        How many it holds of how many, when more are missing than a day explains; else ``None``.

    Raises:
        Exception: The client did not answer, as its adapter raises it.
    """
    expected = {
        row.info_hash.lower()
        for row in store.seed.list_unreleased()
        if row.breached_at is None and row.absent_since is None and row.satisfied_at is None
    }
    if not expected:
        return None
    own, foreign = lookup_scoped(client, expected, scope)
    present = len(({item.hash.lower() for item in own} | foreign) & expected)
    if present and len(expected) - present <= max(1, len(expected) // 10):
        return None
    return ComparisonHeld("client_short", owed=len(expected), present=present)


def place_again(
    store: AcquireStore,
    client: BackfillClient,
    *,
    scope: ClientScope | None,
    folders_holding: Callable[[Collection[int]], Mapping[int, Collection[Path]]],
) -> PlacedAgain:
    """Look for the files of every completed torrent the store names no standing folder for.

    Run after the back-fill, which gave a row to each torrent that can have one. A torrent wholly in one folder gives
    it to its obligation; else each folder that holds a part of it is held for it. In none: its files are not in the
    library.

    Args:
        store: The store put back.
        client: The torrent client.
        scope: What this instance owns in a shared client, or ``None`` for the whole of it.
        folders_holding: The media folders holding a video of each of these exact sizes, as the library is now: a
            restored index knows no more than the store. It raises when a part of the library cannot be read.

    Returns:
        What was found.
    """
    whole, filed = True, list[tuple["TorrentItem", Path]]()
    try:
        held = scoped(client.get_completed(), scope)
        rows = {row.info_hash.lower(): row for row in store.seed.list_unreleased()}
        asked = {one.hash.lower(): one for one in held if not is_ratio(one) and _unplaced(rows.get(one.hash.lower()))}
        for item in held:
            row = rows.get(item.hash.lower())
            if row is not None and row.cross_seed_of is None and row.dispatched_path and not _unplaced(row):
                filed.append((item, Path(row.dispatched_path)))
        videos = {
            info_hash: {size for name, size in client.list_files(item.hash) if is_filed_video(PurePosixPath(name))}
            for info_hash, item in asked.items()
        }
        wanted = {size for sizes in videos.values() for size in sizes}
        places = folders_holding(wanted) if wanted else {}
    except Exception as exc:  # noqa: BLE001 — what cannot be read is unknown: the store stays so, the next pass asks again
        log.warning("acquire.restored_store.unread", error=str(exc) or type(exc).__name__)
        return PlacedAgain(whole=False, disk_away=exc.disk if isinstance(exc, DiskAway) else None)
    for info_hash, sizes in videos.items():
        folders = sorted({folder for size in sizes for folder in places.get(size, ())})
        complete = len(folders) == 1 and all(size in places for size in sizes)
        try:
            if complete and info_hash in rows:
                store.seed.set_dispatched_path(info_hash, str(folders[0]))
            else:
                for folder in folders:
                    store.provenance.file_loosely([info_hash], str(folder))
                # That write is advisory and swallows its failure: read back, since a deletion will stand on it.
                whole = whole and store.provenance.loose_folders(info_hash) >= {str(folder) for folder in folders}
        except Exception as exc:  # noqa: BLE001 — as above, for this one
            log.warning("acquire.restored_store.unwritten", info_hash=info_hash, error=str(exc))
            whole = False
            continue
        if complete:
            filed.append((asked[info_hash], folders[0]))
        log.info("acquire.restored_store.looked_for", info_hash=info_hash, folders=[str(one) for one in folders])
    return PlacedAgain(whole, tuple(filed))


def _unplaced(row: SeedObligation | None) -> bool:
    """Whether the store names no standing folder for a torrent.

    Args:
        row: Its running obligation, if any.

    Returns:
        ``False`` for a cross-seed's too: it seeds the files of the torrent it was made from.
    """
    if row is None:
        return True
    if row.cross_seed_of is not None:
        return False
    return row.dispatched_path is None or not exists_in_any_form(row.dispatched_path)
