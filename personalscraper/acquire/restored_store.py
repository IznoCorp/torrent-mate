"""Find again where the torrents of a store put back from a backup were filed.

Last night's store may not know a torrent taken since, may say of one that it was only grabbed when its files are in
the library by now, or may name a folder its medium has left. Its word on a place is then worth nothing: the files of
each such torrent say where it is, as they do for one added by hand (:mod:`.obligation_backfill`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.acquire.client_comparison import ComparisonHeld
from personalscraper.acquire.obligation_backfill import (
    BackfillClient,
    is_filed_video,
    recorded_already,
)
from personalscraper.acquire.unplaced_obligations import FolderReadings, TorrentTraces, may_be_filed_in
from personalscraper.api.torrent._base import is_ratio, lookup_scoped, scoped_hashes
from personalscraper.api.torrent._contracts import TorrentLister
from personalscraper.core.media_types import is_sample_path
from personalscraper.core.path_forms import exists_in_any_form
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import SeedObligation
    from personalscraper.api.torrent._base import HashLookup, TorrentItem
    from personalscraper.conf.models.api_config import ClientScope

log = get_logger("acquire.restored_store")

#: A volume of a RAR set: ``name.part01.rar``, ``name.rar``, ``name.r00``.
_VOLUME: Final = re.compile(r"(?:\.part\d+)?\.rar$|\.[r-z]\d{2,3}$", re.IGNORECASE)
#: What a set may weigh beside its video, in parts of it: its own headers, a recovery record.
_ARCHIVE_EXCESS: Final = 0.05
#: Below this, a set holds subtitles and no video.
_LEAST_ARCHIVE: Final = 30_000_000


@dataclass(frozen=True)
class PlacedAgain:
    """What one pass found.

    Attributes:
        whole: Whether every torrent in question was looked for; ``False`` keeps the store unknown.
        disk_away: The disk that could not be read, when that is why it is not whole.
        filed: The torrents the library holds, each with its folder: every video there, or its obligation names it.
        unsettled: How many torrents keep the store unknown: taken in archives and not found by their name.
    """

    whole: bool
    filed: tuple[tuple[TorrentItem, Path], ...] = ()
    disk_away: str | None = None
    unsettled: int = 0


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
    A store no sweep ever read, the previous version's at the switchover, is no backup of a day: it may still name
    torrents gone long ago, which this sweep is there to close. Half of them are then enough.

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
    gone = max(1, len(expected) // 10) if store.was_compared else len(expected) // 2
    if present and len(expected) - present <= gone:
        return None
    return ComparisonHeld("client_short", owed=len(expected), present=present)


class RestoredClient(BackfillClient, TorrentLister, Protocol):
    """The slice of a torrent client a restored store is read against: every torrent, whatever its state."""


@dataclass(frozen=True)
class _Found:
    """Where the files of one torrent are, as the disks say.

    Attributes:
        item: The torrent.
        folders: The library folders to hold for it, beside the one its obligation names.
        home: The one folder that holds every video of it, if any.
        lost: Whether it was taken in archives and its name fits no folder, though it may owe its seeding.
    """

    item: TorrentItem
    folders: tuple[Path, ...] = ()
    home: Path | None = None
    lost: bool = False


def place_again(
    store: AcquireStore,
    client: RestoredClient,
    *,
    scope: ClientScope | None,
    library: Callable[[], Mapping[Path, Collection[int]]],
) -> PlacedAgain:
    """Look for the files of every torrent of the client among those of the library.

    Run after the back-fill, which gave a row to each completed torrent that can have one. A torrent wholly in one
    folder gives it to its obligation; else each folder that holds a part of it is held for it. In none: its files
    are not in the library. Nothing is asked of what the client has of it: one still being checked has no row yet,
    and a folder held for a torrent without one is refused until it is checked, or gone.

    Args:
        store: The store put back.
        client: The torrent client.
        scope: What this instance owns in a shared client, or ``None`` for the whole of it.
        library: The sizes of the videos of each media folder, as the disks hold them now: a restored index knows no
            more than the store. It raises when a part of the library cannot be read.

    Returns:
        What was found.
    """
    try:
        held = [one for one in client.get_by_hashes(scoped_hashes(client, scope)) if not is_ratio(one)]
        rows = {row.info_hash.lower(): row for row in store.seed.list_unreleased()}
        shelves = _Shelves(library() if held else {})
        found = [_look_for(store, client, one, rows.get(one.hash.lower()), shelves) for one in held]
    except Exception as exc:  # noqa: BLE001 — what cannot be read is unknown: the store stays so, the next pass asks again
        log.warning("acquire.restored_store.unread", error=str(exc) or type(exc).__name__)
        return PlacedAgain(whole=False, disk_away=exc.disk if isinstance(exc, DiskAway) else None)
    whole = all([_write(store, one) for one in found])
    unsettled = [one.item.hash.lower() for one in found if one.lost]
    if unsettled:
        log.warning("acquire.restored_store.unsettled", info_hashes=unsettled)
    filed = tuple((one.item, one.home) for one in found if one.home is not None)
    return PlacedAgain(whole, filed, unsettled=len(unsettled))


class _Shelves:
    """The library's media folders, by the sizes of the videos they hold."""

    def __init__(self, held: Mapping[Path, Collection[int]]) -> None:
        """Keep them.

        Args:
            held: The sizes of the videos of each media folder.
        """
        self.folders = sorted(held)
        # Every release in archives asks about every folder: their sheets and names are read once for them all.
        self.readings = FolderReadings()
        self._by_size: dict[int, set[Path]] = {}
        for folder, sizes in held.items():
            for size in sizes:
                self._by_size.setdefault(size, set()).add(folder)

    def holding(self, size: int) -> set[Path]:
        """Name the folders with a video of this exact size.

        Args:
            size: The size.

        Returns:
            Them.
        """
        return self._by_size.get(size, set())

    def unpacked(self, size: int) -> set[Path]:
        """Name the folders with a video that volumes of this whole size may have held.

        Args:
            size: The size of the set.

        Returns:
            Them: a video is stored in its archive as it is, beside little else.
        """
        least = size * (1 - _ARCHIVE_EXCESS)
        return {folder for one, folders in self._by_size.items() if least <= one <= size for folder in folders}


def _look_for(
    store: AcquireStore,
    client: BackfillClient,
    item: TorrentItem,
    row: SeedObligation | None,
    shelves: _Shelves,
) -> _Found:
    """Look for the files of one torrent.

    Args:
        store: The store put back.
        client: The torrent client.
        item: The torrent.
        row: Its running obligation, if any.
        shelves: The library.

    Returns:
        Where they are.
    """
    if row is not None and row.cross_seed_of is not None:
        return _Found(item)  # it seeds the files of the torrent it was made from
    videos, archives = _filed_sizes(client.list_files(item.hash))
    recorded = Path(row.dispatched_path) if row is not None and row.dispatched_path and not _unplaced(row) else None
    if recorded is not None:
        # Its folder stands, and a part of it may have been moved to another since.
        elsewhere = [shelves.holding(size) for size in videos] + [shelves.unpacked(size) for size in archives]
        moved = {one for places in elsewhere if not any(_same_place(recorded, one) for one in places) for one in places}
        return _Found(item, tuple(sorted(moved)), recorded)
    places = [shelves.holding(size) for size in videos]
    named: set[Path] = set()
    if archives:
        named = {one for one in shelves.folders if may_be_filed_in(one, _named(item.name), shelves.readings)}
    # A folder whose sheet cannot be read may be anybody's: it is held, and settles nothing.
    sure = any(not may_be_filed_in(one, _named(), shelves.readings) for one in named)
    lost = False
    for size in archives:
        # By weight and by name both: in thousands of videos one often weighs as much, which proves nothing alone. Its
        # video has another name and another size than what was taken: found by neither is not « nowhere ».
        places.append(shelves.unpacked(size) | named)
        lost = lost or not sure
    folders = tuple(sorted({folder for one in places for folder in one}))
    home = folders[0] if len(folders) == 1 and all(places) and not archives else None
    return _Found(item, folders, home, lost=lost and _may_owe_unseen(store, item, row))


def _may_owe_unseen(store: AcquireStore, item: TorrentItem, row: SeedObligation | None) -> bool:
    """Whether a torrent whose files are found nowhere may owe its seeding with nothing else to say so.

    Args:
        store: The store put back.
        item: The torrent.
        row: Its running obligation, if any.

    Returns:
        ``False`` when what it owed is met or released, or when the store knew it was filed: the permit then holds the
        folder its medium's ids and its names fit.
    """
    if row.satisfied_at is not None if row is not None else recorded_already(store, item):
        return False
    provenance = store.provenance.by_hash(item.hash.lower())
    return provenance is None or provenance.status != "dispatched"


def _write(store: AcquireStore, found: _Found) -> bool:
    """Write where the files of one torrent are.

    Args:
        store: The store put back.
        found: What was found.

    Returns:
        ``False`` when a deletion cannot stand on it: a write failed.
    """
    info_hash = found.item.hash.lower()
    try:
        if found.home is not None and found.folders:
            store.seed.set_dispatched_path(info_hash, str(found.home))
        # Held loosely all the same when no row took it. That write is advisory and swallows its failure: read back.
        placed = store.seed.find_active_by_hash(info_hash)
        for folder in found.folders:
            if placed is None or placed.dispatched_path != str(folder):
                store.provenance.file_loosely([info_hash], str(folder))
        loose = store.provenance.loose_folders(info_hash)
        whole = all(
            str(one) in loose or (placed is not None and placed.dispatched_path == str(one)) for one in found.folders
        )
    except Exception as exc:  # noqa: BLE001 — fail-soft: unknown of this one, the others go on
        log.warning("acquire.restored_store.unwritten", info_hash=info_hash, error=str(exc))
        return False
    if found.folders:
        log.info("acquire.restored_store.looked_for", info_hash=info_hash, folders=[str(one) for one in found.folders])
    return whole


def _filed_sizes(files: Iterable[tuple[str, int]]) -> tuple[set[int], list[int]]:
    """Read what of a torrent the library would hold.

    Args:
        files: Its files, each with its size.

    Returns:
        The sizes of its videos, and of each set of archives one may be unpacked from.
    """
    videos: set[int] = set()
    sets: dict[str, int] = {}
    for name, size in files:
        file = PurePosixPath(name)
        if is_filed_video(file):
            videos.add(size)
        elif (volume := _VOLUME.search(name)) is not None and not is_sample_path(PurePosixPath(), file):
            base = name[: volume.start()].casefold()
            sets[base] = sets.get(base, 0) + size
    return videos, [size for size in sets.values() if size >= _LEAST_ARCHIVE]


def _named(*names: str) -> TorrentTraces:
    """Give what the client alone says of a torrent.

    Args:
        *names: Its name; none for a torrent of which nothing is known.

    Returns:
        Its traces.
    """
    return TorrentTraces("", (), None, names, None, False, None)


def _same_place(recorded: Path, folder: Path) -> bool:
    """Whether a folder is the one recorded, or one holds the other.

    Args:
        recorded: The folder an obligation names: its medium's, or a season's below it.
        folder: A medium's folder.

    Returns:
        Whether they are.
    """
    return recorded == folder or recorded.is_relative_to(folder) or folder.is_relative_to(recorded)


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
