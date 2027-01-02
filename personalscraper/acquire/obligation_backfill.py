"""Write the seed obligations no writer recorded: the back-fill of the sweep (row 873).

A torrent no writer recorded (a grab-time write that failed, a torrent added by hand, a grab made
before the writers recorded a tracker with no economy, row 1015) seeds with no obligation row, and the
deletion authority, finding nothing under its folder, used to let it go. Each sweep pass gives such a
torrent its row:

- a completed torrent of this instance's client with no row (nor a row released in this life) gets one,
  its tracker resolved by :class:`~personalscraper.acquire.entry_tracker.EntryTracker` (tag, else
  announce host), its start the client's ``added_on``, its path the provenance's filed folder; a tracker
  that declares no economy gets a row whose rule is ``unknown``, which nothing meets (operator ruling
  O-3 B: unknown is never free);
- a filed torrent the provenance knows, no row names and the client's listing answered without, gets an
  ``unknown`` row already marked absent, which the sweep releases once the torrent stays gone for its
  confirmation window: the folder it was filed into stops being held for a torrent nobody seeds.

A torrent added by hand and filed before the ingest recorded such a torrent has no provenance, and names no folder: its
files say it (:func:`_place_by_files`). Nothing renames nor cuts a video's content between the client and the library,
so the library's video of exactly the same size is its own, whatever both are called.

A torrent whose tracker cannot be resolved or whose client states no ``added_on`` gets no row: one
warning per hash and process says why, and the deletion authority still keeps its folder through the
provenance (:meth:`~personalscraper.acquire.store._SeedSubStore.unrecorded_under`).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.obligations import written_rule
from personalscraper.api.torrent._base import is_ratio, lookup_scoped, scoped
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_sample_path
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.conf.models.api_config import ClientScope, TrackerEconomyConfig

log = get_logger("acquire.obligation_backfill")

#: The tracker an absent row names: the provenance keeps none, and the torrent is gone from the client.
UNRESOLVED_TRACKER = ""

#: The hashes already warned about in this process: the warning is said once, not at every pass.
_warned: set[str] = set()


class BackfillClient(Protocol):
    """The slice of a torrent client the back-fill reads."""

    def get_completed(self) -> list[TorrentItem]:
        """Return the completed torrents."""
        ...

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents matching *hashes* (any state)."""
        ...

    def list_files(self, info_hash: str) -> list[tuple[str, int]]:
        """Return the ``(relative path, size)`` of each file of a torrent."""
        ...


@dataclass(frozen=True)
class BackfillReport:
    """What one back-fill pass wrote.

    Attributes:
        backfilled: Rows written for a torrent the client holds.
        written_absent: ``unknown`` rows written, marked absent, for a filed torrent the client no longer holds.
        skipped: Torrents held with no row possible (tracker unresolved, no ``added_on``).
        failed: Rows owed that the store refused: tried again by the next pass.
        unread: Whether the client did not list its torrents: nothing is known of what it holds.
    """

    backfilled: int = 0
    written_absent: int = 0
    skipped: int = 0
    failed: int = 0
    unread: bool = False


def held_row(
    item: TorrentItem,
    *,
    tracker_of: Callable[[TorrentItem], str | None],
    economies: Mapping[str, TrackerEconomyConfig],
    dispatched_path: str | None,
) -> SeedObligation | None:
    """Build the obligation row of a torrent the client holds, or say why none can be.

    Args:
        item: The torrent, as the client lists it.
        tracker_of: The tracker resolver (:meth:`EntryTracker.of`).
        economies: Each tracker's economy now; a tracker absent from it declares none.
        dispatched_path: Where its media was filed, ``None`` before its dispatch.

    Returns:
        The row, or ``None`` when its tracker cannot be resolved or the client states no ``added_on``
        (warned once per hash and process).
    """
    tracker = tracker_of(item)
    if tracker is None or item.added_on is None:
        if item.hash.lower() not in _warned:
            _warned.add(item.hash.lower())
            log.warning(
                "acquire.obligation_backfill.no_row",
                info_hash=item.hash,
                reason="tracker-unresolved" if tracker is None else "no-added-on",
                consequence="kept through its provenance, never free",
            )
        return None
    return obligation_row(
        item.hash,
        tracker,
        economies.get(tracker),
        added_at=int(item.added_on.timestamp()),
        dispatched_path=dispatched_path,
    )


def obligation_row(
    info_hash: str,
    tracker: str,
    economy: TrackerEconomyConfig | None,
    *,
    added_at: int,
    dispatched_path: str | None,
) -> SeedObligation:
    """Build the obligation row a torrent owes its tracker: THE one builder of every writer (row 1015).

    The row snapshots the economy's floors and the rule that meets them (:func:`written_rule`). A tracker
    that declares no economy still gets its row: its rule is ``unknown`` and its floors 0, which nothing
    meets until the sweep adopts the rule its tracker writes (operator ruling O-3 B: unknown is never free).

    Args:
        info_hash: The torrent's info hash.
        tracker: The tracker it was taken from.
        economy: That tracker's economy, ``None`` when it declares none.
        added_at: When its seeding started, Unix epoch seconds.
        dispatched_path: Where its media was filed, ``None`` before its dispatch.

    Returns:
        The row, not yet written.
    """
    return SeedObligation(
        info_hash=info_hash,
        source_tracker=tracker,
        min_seed_time_s=economy.min_seed_time if economy else 0,
        min_ratio=economy.min_ratio if economy else 0.0,
        added_at=added_at,
        dispatched_path=dispatched_path,
        seed_rule=written_rule(economy),
    )


def recorded_already(store: AcquireStore, item: TorrentItem) -> bool:
    """Say whether *item* needs no back-filled row.

    Args:
        store: The acquire store.
        item: A completed torrent of the client.

    Returns:
        ``True`` when a row stands for it, a row was released in this torrent's life, it is a cross-seed
        entry (its own writer records it) or an open publication keeps its files.
    """
    # Imported here: the delete authority imports this module's writer.
    from personalscraper.acquire.delete_authority import _released_in_this_life  # noqa: PLC0415

    if store.seed.find_active_by_hash(item.hash) is not None:
        return True
    released = store.seed.find_released_by_hash(item.hash)
    if released is not None and _released_in_this_life(released, item.added_on):
        return True
    return bool(store.cross_seed_pairs.by_entry(item.hash.lower())) or store.publications.keeps_files(item.hash)


def _add(store: AcquireStore, row: SeedObligation) -> bool | None:
    """Write *row* unless another writer recorded its hash meanwhile, fail-soft: a store error is logged.

    Logged as an error, which the health check pushes: a torrent of ours seeds with nothing saying it owes.

    Args:
        store: The acquire store.
        row: The obligation to write.

    Returns:
        ``True`` when the row was written; ``False`` when an active row already stood (the dispatch
        wrote it since this pass read); ``None`` when the write failed (the next pass tries again).
    """
    try:
        return store.seed.add_if_absent(row) is not None
    except Exception as exc:  # noqa: BLE001 — fail-soft store write: the sweep goes on
        log.error("acquire.obligation_backfill.write_failed", info_hash=row.info_hash, error=str(exc))
        return None


def backfill_obligations(
    store: AcquireStore,
    client: BackfillClient,
    *,
    now: int,
    scope: ClientScope | None,
    tracker_of: Callable[[TorrentItem], str | None],
    economies: Mapping[str, TrackerEconomyConfig],
    folders_holding: Callable[[Collection[int]], Mapping[int, Collection[Path]]] | None = None,
) -> BackfillReport:
    """Write the obligation rows no writer recorded, for the held torrents and the gone filed ones.

    Each listing is asked once. A listing that fails writes nothing of what it feeds: no held row when
    the completed torrents cannot be listed, and no absent row unless the by-hash listing answered
    without the hash (a torrent held in another instance's category is not absent).

    Args:
        store: The acquire store.
        client: The torrent client.
        now: Unix epoch seconds stamped as ``absent_since`` on an absent row.
        scope: What this instance owns in a shared client, or ``None`` (the whole client).
        tracker_of: The tracker resolver (:meth:`EntryTracker.of`).
        economies: Each tracker's economy now.
        folders_holding: The media folders of the library that hold a video of each of these exact sizes; ``None``
            places no torrent by its files.

    Returns:
        The pass's counts.
    """
    backfilled = written_absent = skipped = failed = 0
    filed = {info_hash.lower(): (path, grabbed) for info_hash, path, grabbed in store.seed.unrecorded_dispatches()}
    try:
        completed = scoped(client.get_completed(), scope)
    except Exception:  # noqa: BLE001 — fail-soft: nothing listed, nothing written; the next pass retries
        log.warning("acquire.obligation_backfill.client_error", listing="completed", exc_info=True)
        completed = None
    held: set[str] = set()
    for item in completed or ():
        held.add(item.hash.lower())
        if recorded_already(store, item):
            continue
        path = filed.get(item.hash.lower(), (None, None))[0]
        row = held_row(item, tracker_of=tracker_of, economies=economies, dispatched_path=path)
        if row is None:
            skipped += 1
            continue
        written = _add(store, row)
        if not written:
            failed += written is None
            continue
        backfilled += 1
        log.info("acquire.obligation_backfill.recorded", info_hash=item.hash, tracker=row.source_tracker)
    gone = set(filed) - held
    if gone and completed is not None:
        try:
            items, foreign = lookup_scoped(client, gone, scope)
        except Exception:  # noqa: BLE001 — fail-soft: unanswered is not absent
            log.warning("acquire.obligation_backfill.client_error", listing="by-hash", exc_info=True)
        else:
            present = {i.hash.lower() for i in items} | {h.lower() for h in foreign}
            for info_hash in sorted(gone - present):
                path, grabbed = filed[info_hash]
                absent = SeedObligation(
                    info_hash=info_hash,
                    source_tracker=UNRESOLVED_TRACKER,
                    min_seed_time_s=0,
                    min_ratio=0.0,
                    added_at=grabbed if grabbed is not None else now,
                    dispatched_path=path,
                    absent_since=now,
                    seed_rule="unknown",
                )
                written = _add(store, absent)
                if not written:
                    failed += written is None
                    continue
                written_absent += 1
                log.info("acquire.obligation_backfill.absent", info_hash=info_hash, dispatched_path=path)
    if folders_holding is not None:
        _place_by_files(store, client, completed or (), folders_holding)
    return BackfillReport(backfilled, written_absent, skipped, failed, unread=completed is None)


def is_filed_video(file: PurePosixPath) -> bool:
    """Whether a torrent's file is a video its filing puts in the library.

    Args:
        file: Its path in the torrent.

    Returns:
        ``False`` for a sample, which the staging throws away.
    """
    return file.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not is_sample_path(PurePosixPath(), file)


def _place_by_files(
    store: AcquireStore,
    client: BackfillClient,
    held: Iterable[TorrentItem],
    folders_holding: Callable[[Collection[int]], Mapping[int, Collection[Path]]],
) -> None:
    """Find by its files the library folder of each held torrent nothing recorded says was filed.

    Every video in one folder: its obligation takes it. Otherwise, or with no obligation to give it to, each folder is
    held for it, and the next pass asks again: the index may not know the others yet. None: no folder of the library
    has a file of its (a game, a pack not filed yet). Fail-soft, torrent by torrent: one whose files or whose library
    cannot be read is asked again as well.

    Args:
        store: The acquire store.
        client: The torrent client.
        held: The completed torrents of this instance.
        folders_holding: Names the media folders holding a video of each of these exact sizes.
    """
    pathless = {row.info_hash.lower() for row in store.seed.untraced()}
    for item in held:
        if is_ratio(item):
            # Never a medium: a library file of the same size is not its own.
            continue
        info_hash = item.hash.lower()
        rowed = info_hash in pathless
        try:
            if not rowed and (recorded_already(store, item) or store.provenance.knows(info_hash)):
                continue
            videos = {size for name, size in client.list_files(item.hash) if is_filed_video(PurePosixPath(name))}
            found = folders_holding(videos) if videos else {}
            folders = sorted({folder for one in found.values() for folder in one})
            whole = len(folders) == 1 and videos == set(found)
            if rowed and whole:
                store.seed.set_dispatched_path(info_hash, str(folders[0]))
        except Exception as exc:  # noqa: BLE001 — fail-soft: nothing is known of this one yet, the others go on
            log.warning("acquire.obligation_backfill.files_unread", info_hash=info_hash, error=str(exc))
            continue
        if not (rowed and whole):
            for folder in folders:
                store.provenance.file_loosely([info_hash], str(folder))
        if folders:
            log.info("acquire.obligation_backfill.placed", info_hash=info_hash, folders=[str(one) for one in folders])
