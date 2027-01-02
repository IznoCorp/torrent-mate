"""Carry a selection into production, and check it afterwards.

Every step is run again from the start after an interruption and finds what it already did. The order holds at
every instant: a torrent's debt is written in production before the preprod's client category is taken off it,
and a follow is paused in the preprod only once its media or itself left.

``handover.json`` in production's data folder holds what a later run cannot read again: the folders filed, with
their files, and the torrents moved, with where they were.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import tempfile
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager, nullcontext, suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol

from personalscraper.acquire.delete_authority import build_delete_authority
from personalscraper.acquire.domain import OPEN_WANTED_STATUSES
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.standing import tracker_economies
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent import is_ratio
from personalscraper.app.handover.kept_follows import carry_kept, held_follow, kept_in_preprod, missing_kept
from personalscraper.app.handover.records import (
    carry_exclusions,
    carry_media_records,
    carry_rejections,
    insert,
    missing_records,
    rejections,
    unindexed,
)
from personalscraper.app.handover.selection import (
    Follow,
    HandoverRefused,
    Row,
    Selection,
    Side,
    Title,
    is_under,
    nfc,
    rows,
)
from personalscraper.app.reprise.aside import copy_store, set_aside
from personalscraper.app.staging.carried import carry_ingested
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.ids import MOVIES, TV_CATEGORY_IDS
from personalscraper.conf.models.api_config import TorrentScope
from personalscraper.conf.resolver import category_held
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.core.sqlite import connect_read_only, open_db
from personalscraper.dispatch import filesystem_type, linking
from personalscraper.dispatch.commit_record import settle_cut_filings
from personalscraper.dispatch.dispatcher import Dispatcher, DispatchResult
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.dispatch.post_maintenance import maybe_run_post_dispatch_maintenance
from personalscraper.dispatch.run import dispatch_one
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from personalscraper.indexer.repos import item_repo
from personalscraper.ingest.tracker import tracker_file
from personalscraper.io_utils import atomic_write_json
from personalscraper.logger import get_logger
from personalscraper.verify.verifier import VerifyResult

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.config import Settings

log = get_logger("app.handover")

#: The journal's file, in production's data folder.
JOURNAL_NAME: Final = "handover.json"

#: The dispatch actions that filed the folder.
_FILED: Final = ("moved", "merged", "replaced")

#: The filesystems this handover files by hard link on. Any other is copied, when that is asked.
_LINKING: Final = frozenset({"apfs", "hfsplus", "ext4"})


class TorrentClient(Protocol):
    """What the handover asks of the preprod's torrent client, scoped to its category."""

    def get_completed(self) -> list[TorrentItem]:
        """The preprod's completed torrents."""
        ...

    def get_by_hashes_whole(self, hashes: set[str]) -> list[TorrentItem]:
        """The torrents of these hashes, whoever's."""
        ...

    def set_location(self, hashes: Sequence[str], location: Path) -> None:
        """Move torrents' files."""
        ...

    def add_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Add tags."""
        ...

    def remove_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Remove tags."""
        ...

    def set_category(self, info_hash: str, category: str) -> None:
        """Set the category; ``""`` removes it."""
        ...


class Plex(Protocol):
    """What the handover asks of Plex: a partial scan of a folder."""

    def refresh(self, target: Path) -> bool:
        """Scan it."""
        ...


@dataclass
class Report:
    """What a run did, said as it goes.

    Attributes:
        say: Where a line is printed.
        problems: What is not done, each in a sentence.
    """

    say: Callable[[str], None] = print
    problems: list[str] = field(default_factory=list)

    def problem(self, line: str) -> None:
        """Say something not done.

        Args:
            line: The sentence.
        """
        self.problems.append(line)
        self.say(f"NOT DONE: {line}")


# -- The journal ----------------------------------------------------------------


def journal_path(prod: Side) -> Path:
    """Where the journal is.

    Args:
        prod: Production.

    Returns:
        Its path.
    """
    return prod.config.paths.data_dir / JOURNAL_NAME


def read_journal(prod: Side) -> dict[str, Any]:
    """Read the journal of the runs before this one.

    Args:
        prod: Production.

    Returns:
        ``titles``, ``torrents``, ``follows``, ``paused`` (the preprod follows the handover paused itself),
        ``token`` and ``aside``; empty before the first run.
    """
    empty: dict[str, Any] = {
        "titles": {},
        "torrents": {},
        "follows": {},
        "paused": [],
        "accounts": {},
        "token": None,
        "aside": None,
    }
    path = journal_path(prod)
    if not path.is_file():
        return empty
    return {**empty, **json.loads(path.read_text(encoding="utf-8"))}


# -- Media ------------------------------------------------------------------------


def inventory(folder: Path) -> dict[str, int]:
    """Every file of a folder with its size.

    Args:
        folder: The folder.

    Returns:
        Path below it to size.

    Raises:
        OSError: A folder in it cannot be listed.
    """

    def refuse(error: OSError) -> None:
        raise error

    found: dict[str, int] = {}
    for where, _folders, names in os.walk(folder, onerror=refuse):
        for name in names:
            path = Path(where) / name
            found[nfc(path.relative_to(folder))] = path.lstat().st_size
    return found


def can_link(source: Path, dest: Path) -> bool:
    """Whether a folder can be filed at *dest* by hard link, no byte copied.

    Args:
        source: The folder.
        dest: Where it is filed; need not exist.

    Returns:
        Whether both are on one volume whose filesystem links files.
    """
    existing = next(one for one in (dest, *dest.parents) if one.exists())
    if existing.stat().st_dev != source.stat().st_dev:
        return False
    return filesystem_type(existing) in _LINKING


@contextmanager
def _preview_config(prod: Side) -> Iterator[Any]:
    """Production's configuration over a private copy of its index, for a preview that writes nothing.

    Args:
        prod: Production.

    Yields:
        The configuration.
    """
    with tempfile.TemporaryDirectory(prefix="handover-") as folder:
        copy = store_path(Path(folder), StoreName.LIBRARY)
        copy_store(prod.stores.library_db, copy)
        yield prod.config.model_copy(update={"indexer": prod.config.indexer.model_copy(update={"db_path": copy})})


def predict(prod: Side, title: Title, settings: Settings) -> DispatchResult:
    """Say where production's filing rules would put a folder, without writing.

    Args:
        prod: Production.
        title: The folder.
        settings: The process's settings.

    Returns:
        The dispatch's dry-run result.
    """
    with _preview_config(prod) as config:
        index_path = config.indexer.db_path
        assert index_path is not None
        with MediaIndex(index_path, config=config, auto_rebuild=False, event_bus=EventBus()) as index:
            dispatcher = Dispatcher(config=config, settings=settings, index=index, dry_run=True, event_bus=EventBus())
            if title.media_type == "movie":
                return dispatcher.dispatch_movie(title.source, title.category)
            return dispatcher.dispatch_tvshow(title.source, title.category)


def _file(prod: Side, title: Title, settings: Settings, event_bus: EventBus) -> DispatchResult:
    """File one folder into production's library, by the engine's dispatch.

    Args:
        prod: Production.
        title: The folder.
        settings: The process's settings.
        event_bus: The bus.

    Returns:
        The dispatch's result.
    """
    config = prod.config
    with closing(build_acquire_store(config.acquire)) as store:
        permit = build_delete_authority(
            store,
            economy=tracker_economies(config.tracker.providers),
            scope=config.torrent.active_scope(),
            event_bus=event_bus,
            entry_tracker=EntryTracker(config),
            # Not awaited: this store was made minutes ago from the obligations of the version that ran until then, all
            # of them (`reprise`), and its first sweep comes after the handover.
            awaits_client=False,
        )
        return dispatch_one(
            VerifyResult(media_path=title.source, media_type=title.media_type, category=title.category, status="valid"),
            settings,
            config,
            event_bus=event_bus,
            permit=permit,
            destruction=AppDestructionJournal(prod.stores.app_db),
        )


def _is_video(name: str) -> bool:
    """Whether a file is a video.

    Args:
        name: Its path.

    Returns:
        Whether it is.
    """
    return Path(name).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS


def _finish_filed(source: Path, entry: dict[str, Any]) -> bool:
    """Finish a filing cut after its commit, while the source was being removed.

    What is left of such a source is not a medium: filed again, it would take the whole one's place.

    Args:
        source: The preprod's folder.
        entry: Its journal entry, begun.

    Returns:
        Whether it was filed; its leftover, each file the library holds, is then removed.
    """
    dest = Path(entry["dest"])
    if not dest.is_dir():
        return False
    held = inventory(dest)
    videos = [name for name in entry["files"] if _is_video(name)]
    if not videos or any(held.get(name) != entry["files"][name] for name in videos):
        return False
    left = inventory(source)
    removing = any(name not in left for name in videos)
    if not removing and not all(os.path.samefile(source / name, dest / name) for name in videos):
        return False
    for name, size in left.items():
        if held.get(name) == size:
            (source / name).unlink()
    for where, _folders, _names in os.walk(source, topdown=False):
        with suppress(OSError):  # it still holds something
            os.rmdir(where)
    return True


def _settle_gone(prod: Side, source: str, journal: dict[str, Any], report: Report) -> None:
    """Settle a folder an earlier run began and the preprod's library no longer lists.

    Args:
        prod: Production.
        source: Its preprod path.
        journal: The journal.
        report: What the run says.
    """
    entry = journal["titles"][source]
    if entry["state"] == "moved":
        return
    if Path(entry["dest"]).is_dir() and not Path(source).exists():
        entry["state"] = "moved"
        atomic_write_json(journal_path(prod), journal)
        return
    report.problem(f"{source}: begun by an earlier run, and neither there nor filed")


def _file_title(
    prod: Side,
    title: Title,
    journal: dict[str, Any],
    settings: Settings,
    report: Report,
    *,
    allow_copy: bool,
    event_bus: EventBus,
) -> DispatchResult | None:
    """File one folder that is still in the preprod's library.

    Args:
        prod: Production.
        title: The folder.
        journal: The journal, written before and after.
        settings: The process's settings.
        report: What the run says.
        allow_copy: Copy a folder that cannot be linked.
        event_bus: The bus.

    Returns:
        The dispatch's result when it filed it, ``None`` otherwise.
    """
    source = str(title.source)
    entry = journal["titles"].get(source)
    if entry is not None and entry["state"] == "moving" and _finish_filed(title.source, entry):
        entry["state"] = "moved"
        atomic_write_json(journal_path(prod), journal)
        report.say(f"filed by an earlier run: {source} -> {entry['dest']}")
        return None
    forecast = predict(prod, title, settings)
    if forecast.action not in _FILED or forecast.destination is None:
        report.problem(f"{source}: {forecast.action}, {forecast.reason}")
        return None
    linked = can_link(title.source, forecast.destination)
    if not linked and not allow_copy:
        report.problem(f"{source}: it would be COPIED, not linked; run again with --allow-copy")
        return None
    entry = journal["titles"][source] = {
        "state": "moving",
        "dest": str(forecast.destination),
        "files": {**(entry or {}).get("files", {}), **inventory(title.source)},
        "follows": list(title.follow_ids),
    }
    atomic_write_json(journal_path(prod), journal)
    with linking(allow_copy) if linked else nullcontext():
        result = _file(prod, title, settings, event_bus)
    if result.action not in _FILED or result.destination is None:
        report.problem(f"{source}: {result.action}, {result.reason}")
        return None
    entry.update(state="moved", dest=str(result.destination))
    atomic_write_json(journal_path(prod), journal)
    report.say(f"filed: {source} -> {result.destination} ({result.action})")
    if title.source.exists():
        report.problem(f"{source}: filed, and files stayed behind in it")
    return result


def _disk_of(prod: Side, dest: Path) -> str | None:
    """The configured disk a folder is on.

    Args:
        prod: Production.
        dest: The folder.

    Returns:
        Its id.
    """
    return next((one.id for one in prod.config.disks if dest.is_relative_to(one.path)), None)


def _indexed_category(prod: Side, folder: Path) -> str | None:
    """The category production's index files a folder's title in.

    Args:
        prod: Production.
        folder: The library folder.

    Returns:
        Its id, or ``None`` when the index has no title for the folder.
    """
    with closing(connect_read_only(prod.stores.library_db, isolation_level=None)) as conn:
        item_id = item_repo.find_id_by_dispatch_path(conn, str(folder))
        if item_id is None:
            return None
        category: str = conn.execute("SELECT category_id FROM media_item WHERE id = ?", (item_id,)).fetchone()[0]
    return category


def _name_filed(prod: Side, entries: Iterable[Mapping[str, Any]], event_bus: EventBus) -> None:
    """Write in production's index the title of each filed folder it has none for.

    The scan that follows reads files and creates no title: after ``reprise --undo`` put an older index back, a
    folder already filed would stay one nobody sees. A title the index holds is left as it is; a title written
    takes the category of the library folder that holds it.

    Args:
        prod: Production.
        entries: The journal's entries of those folders.
        event_bus: The bus.
    """
    index_path = prod.config.indexer.db_path
    assert index_path is not None, "indexer.db_path must be resolved"
    folders = [dest for entry in entries if _indexed_category(prod, dest := Path(entry["dest"])) is None]
    with MediaIndex(index_path, config=prod.config, auto_rebuild=False, event_bus=event_bus) as index:
        for dest in folders:
            category = category_held(prod.config, dest, MOVIES)
            index.add(
                IndexEntry(
                    name=dest.name,
                    disk=_disk_of(prod, dest) or "",
                    category=category,
                    path=str(dest),
                    media_type="tvshow" if category in TV_CATEGORY_IDS else "movie",
                )
            )


def _index_filed(prod: Side, journal: dict[str, Any], plex: Plex | None, report: Report, event_bus: EventBus) -> None:
    """Index, and have Plex scan, every folder filed by this run or an earlier one and not yet.

    Args:
        prod: Production.
        journal: The journal, which keeps what is still owed.
        plex: Plex, or ``None`` when it is not asked.
        report: What the run says.
        event_bus: The bus.
    """
    filed = {source: entry for source, entry in journal["titles"].items() if entry["state"] == "moved"}
    # The index is asked too: ``reprise --undo`` puts an older one back under a journal that says it was done.
    owed = {s: entry for s, entry in filed.items() if not entry.get("indexed") or unindexed(prod, entry)}
    if owed:
        _name_filed(prod, owed.values(), event_bus)
    results = [
        DispatchResult(
            source=Path(source),
            destination=Path(entry["dest"]),
            disk=_disk_of(prod, Path(entry["dest"])),
            action="moved",
        )
        for source, entry in owed.items()
    ]
    if results:
        if maybe_run_post_dispatch_maintenance(prod.config, results, dry_run=False, event_bus=event_bus):
            for entry in owed.values():
                entry["indexed"] = True
            atomic_write_json(journal_path(prod), journal)
        else:
            report.problem("production's index did not take every filed folder; run again")
    if plex is None:
        return
    for source, entry in filed.items():
        if entry.get("scanned"):
            continue
        refused = [folder for folder in (Path(entry["dest"]), Path(source).parent) if not plex.refresh(folder)]
        for folder in refused:
            report.problem(f"Plex did not take the scan of {folder}: run again, or scan its section by hand")
        if not refused:
            entry["scanned"] = True
            atomic_write_json(journal_path(prod), journal)


def _file_titles(
    prod: Side,
    titles: Sequence[Title],
    journal: dict[str, Any],
    settings: Settings,
    report: Report,
    *,
    allow_copy: bool,
    plex: Plex | None,
) -> None:
    """File every folder that leaves and is not filed yet.

    Args:
        prod: Production.
        titles: The folders selected, those still in the preprod's library.
        journal: The journal, written as each folder goes.
        settings: The process's settings.
        report: What the run says.
        allow_copy: Copy a folder that cannot be linked.
        plex: Plex, or ``None`` when it is not asked.
    """
    settle_cut_filings(prod.config.paths.data_dir)
    event_bus = EventBus()
    listed = {str(one.source) for one in titles}
    for source in [one for one in journal["titles"] if one not in listed]:
        _settle_gone(prod, source, journal, report)
    for title in titles:
        _file_title(prod, title, journal, settings, report, allow_copy=allow_copy, event_bus=event_bus)
    _index_filed(prod, journal, plex, report, event_bus)


# -- Follows ----------------------------------------------------------------------


def _key(wanted: Row) -> tuple[object, object, object]:
    """What a request asks for within its follow.

    Args:
        wanted: The ``wanted`` row.

    Returns:
        Its kind, season and episode.
    """
    return wanted["kind"], wanted["season"], wanted["episode"]


def _statuses_by_key(conn: sqlite3.Connection, followed_id: int) -> dict[tuple[object, object, object], set[str]]:
    """The statuses of a follow's requests in production's store.

    Args:
        conn: Production's store.
        followed_id: The follow.

    Returns:
        By what they ask for, their statuses.
    """
    found: dict[tuple[object, object, object], set[str]] = {}
    sql = "SELECT kind, season, episode, status FROM wanted WHERE followed_id = ?"
    for kind, season, episode, status in conn.execute(sql, (followed_id,)):
        found.setdefault((kind, season, episode), set()).add(status)
    return found


def _carry_follow(conn: sqlite3.Connection, follow: Follow) -> int:
    """Write one follow, its requesters and what it still asks for; a follow production holds is merged.

    Args:
        conn: Production's store.
        follow: The follow.

    Returns:
        Production's row id.
    """
    row = follow.row
    held = held_follow(conn, row)
    if held is None:
        followed_id = insert(conn, "followed_series", {name: value for name, value in row.items() if name != "id"})
    else:
        followed_id, removed = held
        if removed:
            conn.execute(
                "UPDATE followed_series SET removed_at = NULL, left_ask_json = NULL, active = ?, scope = ?,"
                " added_at = ? WHERE id = ?",
                (row["active"], row["scope"], row["added_at"], followed_id),
            )
    for mark in follow.marks:
        insert(conn, "episode_set_aside", {**mark, "followed_id": followed_id})
    for ask in follow.requesters:
        insert(conn, "acquisition_requester", {**ask, "followed_id": followed_id})
    # Compared with what production held BEFORE these rows: a season split, then asked whole again, stands as a
    # closed row and an open one at one key, and both go.
    held_rows = _statuses_by_key(conn, followed_id)
    for wanted in follow.wanted:
        there = held_rows.get(_key(wanted), set())
        if not there or (wanted["status"] in OPEN_WANTED_STATUSES and not there & OPEN_WANTED_STATUSES):
            status = "pending" if wanted["status"] in ("searching", "available") else wanted["status"]
            kept = {name: value for name, value in wanted.items() if name not in ("id", "absorbed_by")}
            insert(conn, "wanted", {**kept, "followed_id": followed_id, "status": status})
    return followed_id


def _check_stores(prod: Side, journal: dict[str, Any], report: Report) -> None:
    """Forget what the journal says was carried when production's store no longer holds it.

    The number of the first run is written in ``acquire.db``'s header. ``reprise --undo`` puts back a store
    without it, while the journal stays: its follows are then carried again. A follow somebody removed in
    production since is not: the number is still there.

    Args:
        prod: Production.
        journal: The journal.
        report: What the run says.
    """
    with closing(open_db(prod.stores.acquire_db)) as conn:
        held = conn.execute("PRAGMA application_id").fetchone()[0]
        if journal["token"] is None or held != journal["token"]:
            if journal["follows"]:
                report.say("production's stores were put back since the last run: its follows are carried again")
                journal["follows"] = {}
            journal["token"] = 1 + secrets.randbelow(2**31 - 1)
            atomic_write_json(journal_path(prod), journal)
            conn.execute(f"PRAGMA application_id = {int(journal['token'])}")


def _carry_follows(prod: Side, follows: Sequence[Follow], journal: dict[str, Any], report: Report) -> dict[int, int]:
    """Write every follow that leaves.

    Args:
        prod: Production.
        follows: Them.
        journal: The journal: a follow carried once is not judged again from the preprod's row.
        report: What the run says.

    Returns:
        Preprod follow id to production's.
    """
    where: dict[int, int] = {}
    with closing(open_db(prod.stores.acquire_db)) as conn:
        for follow in follows:
            key = str(follow.row["id"])
            done = journal["follows"].get(key)
            if done is not None:
                # The preprod's row is paused since: what was carried is production's now.
                where[follow.row["id"]] = done
                continue
            if follow.row["id"] in journal["paused"]:
                # Paused by an earlier run, not by its owner: it is carried as it stood.
                follow = replace(follow, row={**follow.row, "active": 1})
            conn.execute("BEGIN IMMEDIATE")
            try:
                followed_id = _carry_follow(conn, follow)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            where[follow.row["id"]] = journal["follows"][key] = followed_id
            atomic_write_json(journal_path(prod), journal)
            report.say(f"follow carried: {follow.row['title']}")
    return where


# -- Torrents ---------------------------------------------------------------------


def rebased(path: str | None, journal: dict[str, Any]) -> str | None:
    """A recorded library path, where the handover filed it.

    Args:
        path: The preprod's path.
        journal: The journal.

    Returns:
        Production's path, or the path as it was when its folder did not leave.
    """
    if not path:
        return path
    for source, entry in journal["titles"].items():
        if entry["state"] == "moved" and is_under(path, source):
            return str(entry["dest"]) + nfc(path)[len(nfc(source)) :]
    return path


def move_refusal(
    item: TorrentItem, old_root: Path, new_root: Path, *, arrived: Collection[str] = ()
) -> tuple[Path | None, str]:
    """Where a torrent's files would go, or why they stay.

    Args:
        item: The torrent.
        old_root: The preprod's complete folder.
        new_root: Production's.
        arrived: Files already where another torrent of the same files put them, by real path.

    Returns:
        The new save path and ``""``; ``None`` and ``""`` when it is under production's already; else
        ``None`` and why it stays.
    """
    save = Path(os.path.realpath(item.save_path))
    old, new = Path(os.path.realpath(old_root)), Path(os.path.realpath(new_root))
    if save == new or save.is_relative_to(new):
        return None, ""
    if not (save == old or save.is_relative_to(old)):
        return None, f"it is saved outside the preprod's complete folder ({item.save_path})"
    if not new.is_dir() or new.stat().st_dev != old.stat().st_dev:
        return None, "the two complete folders are not on one volume, the move would copy"
    target = new / save.relative_to(old)
    moved = None if item.content_path is None else target / Path(item.content_path).name
    if moved is not None and str(moved) not in arrived and os.path.lexists(moved):
        return None, f"production already holds a file named {moved.name}"
    return target, ""


def _moved(
    client: TorrentClient, hashes: set[str], target: Path, *, timeout: float, sleep: Callable[[float], None]
) -> bool:
    """Wait for the client to have moved torrents.

    Args:
        client: The client.
        hashes: Them.
        target: Their new save path.
        timeout: Seconds waited.
        sleep: Waits.

    Returns:
        Whether each is at the new path and no longer moving.
    """
    deadline = time.monotonic() + timeout
    while True:
        found = client.get_by_hashes_whole(hashes)
        if len(found) == len(hashes) and all(
            os.path.realpath(one.save_path) == os.path.realpath(target) and one.state != "moving" for one in found
        ):
            return True
        if time.monotonic() >= deadline:
            return False
        sleep(2.0)


def _carry_named(
    conn: sqlite3.Connection, loose: Sequence[Row], published: Sequence[Row], journal: dict[str, Any]
) -> None:
    """Write a torrent's records that name a folder or an account, each said as production knows it.

    Args:
        conn: Production's store.
        loose: Its ``loose_filing`` rows: a folder of the staging is left, one filed is rebased.
        published: Its ``cross_seed_publication`` rows.
        journal: The journal, for the folders and the accounts.
    """
    for row in loose:
        if row["dispatch_path"]:
            filed = rebased(row["dispatch_path"], journal)
            conn.execute(
                "INSERT INTO loose_filing (info_hash, dispatch_path) SELECT ?, ? WHERE NOT EXISTS"
                " (SELECT 1 FROM loose_filing WHERE info_hash = ? AND dispatch_path = ?)",
                (row["info_hash"], filed, row["info_hash"], filed),
            )
    for row in published:
        asked_by = journal["accounts"].get(row["asked_by"], row["asked_by"])
        insert(conn, "cross_seed_publication", {**row, "asked_by": asked_by})


def _carry_records(
    preprod: Side,
    prod: Side,
    info_hash: str,
    journal: dict[str, Any],
    follows: dict[int, int],
    name: str,
) -> None:
    """Write in production everything the preprod records of one torrent.

    Args:
        preprod: The preprod.
        prod: Production.
        info_hash: The torrent, lower case.
        journal: The journal, for where its folder went.
        follows: Preprod follow id to production's.
        name: The torrent's name, for the ingest tracker.
    """
    source = preprod.stores.acquire_db

    def of(table: str, column: str) -> list[Row]:
        return rows(source, f"SELECT * FROM {table} WHERE lower({column}) = ?", info_hash)  # noqa: S608

    dest: str | None = None
    with closing(open_db(prod.stores.acquire_db)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for row in of("seed_obligation", "info_hash"):
                held = conn.execute(
                    "SELECT id, dispatched_path FROM seed_obligation WHERE lower(info_hash) = ? AND source_tracker = ?",
                    (info_hash, row["source_tracker"]),
                ).fetchone()
                path = _debt_path(preprod, prod, info_hash, row["dispatched_path"], journal)
                if held is None:
                    kept = {key: value for key, value in row.items() if key != "id"}
                    insert(conn, "seed_obligation", {**kept, "dispatched_path": path})
                elif held[1] == row["dispatched_path"] and held[1] != path:
                    # Written while the files stayed, by a run that was cut; they have moved since.
                    conn.execute("UPDATE seed_obligation SET dispatched_path = ? WHERE id = ?", (path, held[0]))
            for row in of("staging_provenance", "info_hash"):
                dest = rebased(row["dispatch_path"], journal)
                insert(
                    conn,
                    "staging_provenance",
                    {
                        **row,
                        "followed_id": follows.get(row["followed_id"]),
                        "dispatch_path": dest,
                        "decision_id": None,
                    },
                )
            _carry_named(conn, of("loose_filing", "info_hash"), of("cross_seed_publication", "source_hash"), journal)
            for table, column in (
                ("grab_cost", "info_hash"),
                ("torrent_upload", "info_hash"),
                ("torrent_upload_day", "info_hash"),
                ("cross_seed_pair", "source_hash"),
                ("cross_seed_history", "source_hash"),
                ("download_marks", "info_hash"),
            ):
                for row in of(table, column):
                    insert(conn, table, row)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    # Without its entry production's ingest would take the torrent again and file it a second time. Dated now:
    # ``reprise --back`` hands the previous version what was ingested since the switchover.
    carry_ingested(
        tracker_file(prod.config.paths.data_dir),
        info_hash,
        name=name,
        action="copied",
        date=datetime.now().isoformat(timespec="seconds"),
        dest_path=dest,
    )


def _debt_path(preprod: Side, prod: Side, info_hash: str, path: str | None, journal: dict[str, Any]) -> str | None:
    """The path a torrent's debt names, in production.

    A debt names the folder the torrent was filed in, or, a cross-seed's, its downloaded files. The delete
    guard refuses only a path that still exists: either follows what the handover moved.

    Args:
        preprod: The preprod.
        prod: Production.
        info_hash: The torrent, lower case.
        path: The preprod's path.
        journal: The journal.

    Returns:
        Production's path, or the path as it was when what it names did not move.
    """
    old = preprod.config.paths.torrent_complete_dir
    moved = journal["torrents"].get(info_hash)
    if moved is not None and not moved["stays"] and is_under(path, old):
        return str(prod.config.paths.torrent_complete_dir) + nfc(path)[len(nfc(old)) :]
    return rebased(path, journal)


def _recorded_paths(preprod: Side, info_hash: str) -> list[str]:
    """The library folders the preprod records for a torrent.

    Args:
        preprod: The preprod.
        info_hash: The torrent.

    Returns:
        The paths.
    """
    sql = (
        "SELECT dispatch_path FROM staging_provenance WHERE lower(info_hash) = ?"
        " UNION SELECT dispatched_path FROM seed_obligation WHERE lower(info_hash) = ?"
        " UNION SELECT dispatch_path FROM loose_filing WHERE lower(info_hash) = ?"
    )
    found = rows(preprod.stores.acquire_db, sql, info_hash, info_hash, info_hash)
    return [row["dispatch_path"] for row in found if row["dispatch_path"]]


def _files_key(item: TorrentItem, roots: tuple[Path, Path]) -> str:
    """What names a torrent's files wherever the handover left them.

    Args:
        item: The torrent.
        roots: The preprod's complete folder, then production's.

    Returns:
        Their path below either folder; the torrent's own hash when the client gives none.
    """
    if item.content_path is None:
        return item.hash.lower()
    real = Path(os.path.realpath(item.content_path))
    for root in roots:
        base = Path(os.path.realpath(root))
        if real.is_relative_to(base):
            return str(real.relative_to(base))
    return str(real)


def _group(
    item: TorrentItem, roots: tuple[Path, Path], client: TorrentClient, begun: Collection[str]
) -> dict[str, TorrentItem]:
    """A torrent and every torrent of the preprod's on the same files, as the client says them now.

    Args:
        item: The torrent.
        roots: The preprod's complete folder, then production's.
        client: The preprod's client.
        begun: The torrents a run began to hand over, which may no longer bear the preprod's category.

    Returns:
        Lower-case hash to torrent.
    """
    key = _files_key(item, roots)
    there = [*client.get_completed(), *_found(client, set(begun)).values()]
    shared = {one.hash.lower(): one for one in there if _files_key(one, roots) == key}
    return {**shared, item.hash.lower(): item}


def _move_files(
    group: dict[str, TorrentItem],
    hashes: set[str],
    roots: tuple[Path, Path],
    client: TorrentClient,
    *,
    timeout: float,
    sleep: Callable[[float], None],
) -> tuple[bool, str]:
    """Move the files of torrents that share them under production's complete folder, all or none.

    Args:
        group: The torrents on one set of files.
        hashes: Every torrent that leaves.
        roots: The preprod's complete folder, then production's.
        client: The preprod's client.
        timeout: Seconds the move is waited for.
        sleep: Waits.

    Returns:
        Whether the handover of these torrents goes on, and why their files stay where they are (``""`` when
        moved).
    """
    arrived = {os.path.realpath(one.content_path) for one in group.values() if one.content_path is not None}
    targets: dict[Path, list[str]] = {}
    for info_hash, item in sorted(group.items()):
        target, why = move_refusal(item, *roots, arrived=arrived)
        if why:
            return True, why
        if target is not None:
            targets.setdefault(target, []).append(info_hash)
    if not targets:
        return True, ""
    if not set(group) <= hashes:
        return True, "another torrent that stays shares its files"
    try:
        for target, members in targets.items():
            client.set_location(members, target)
        done = all(
            _moved(client, set(members), target, timeout=timeout, sleep=sleep) for target, members in targets.items()
        )
    except Exception as exc:  # noqa: BLE001 — whatever the client refuses, the torrents stay the preprod's
        log.warning("app.handover.move_refused", error=str(exc))
        return False, ""
    return done, ""


def _move_noted(
    prod: Side,
    group: dict[str, TorrentItem],
    members: set[str],
    hashes: set[str],
    roots: tuple[Path, Path],
    client: TorrentClient,
    journal: dict[str, Any],
    *,
    timeout: float,
    sleep: Callable[[float], None],
) -> tuple[bool, str]:
    """Write where each torrent was, move their files, then write whether they stayed.

    Both are on disk before any mark changes in the client: a run cut later must know whether the files moved.

    Args:
        prod: Production, for the journal.
        group: The torrents on one set of files.
        members: Those of them that leave.
        hashes: Every torrent that leaves.
        roots: The preprod's complete folder, then production's.
        client: The preprod's client.
        journal: The journal.
        timeout: Seconds the move is waited for.
        sleep: Waits.

    Returns:
        As :func:`_move_files`.
    """
    for one in members:
        item = group[one]
        journal["torrents"].setdefault(
            one, {"name": item.name, "save_path": item.save_path, "tags": list(item.tags), "stays": ""}
        )
    atomic_write_json(journal_path(prod), journal)
    goes, why = _move_files(group, hashes, roots, client, timeout=timeout, sleep=sleep)
    if goes:
        for one in members:
            journal["torrents"][one]["stays"] = why
        atomic_write_json(journal_path(prod), journal)
    return goes, why


def _hand_over(
    preprod: Side,
    prod: Side,
    item: TorrentItem,
    why: str,
    journal: dict[str, Any],
    follows: dict[int, int],
    client: TorrentClient,
    report: Report,
) -> None:
    """Write what a torrent owes in production, then give it production's marks.

    Args:
        preprod: The preprod.
        prod: Production.
        item: The torrent.
        why: Why its files stayed where they are, ``""`` when they did not.
        journal: The journal.
        follows: Preprod follow id to production's.
        client: The preprod's client.
        report: What the run says.
    """
    scope = preprod.config.torrent.active_scope()
    theirs = prod.config.torrent.active_scope()
    assert scope is not None and theirs is not None
    if why:
        report.say(f"torrent {item.name}: its files stay where they are, {why}")
    _carry_records(preprod, prod, item.hash.lower(), journal, follows, item.name)
    client.add_tags(item.hash, theirs.grab_tags)
    client.remove_tags(item.hash, scope.instance_tags)
    # Last: while the category stands, a run again still finds the torrent the preprod's.
    client.set_category(item.hash, "")
    report.say(f"torrent handed over: {item.name}")


def _carry_group(
    preprod: Side,
    prod: Side,
    info_hash: str,
    hashes: set[str],
    pending: Sequence[Title],
    journal: dict[str, Any],
    follows: dict[int, int],
    client: TorrentClient,
    report: Report,
    *,
    timeout: float,
    sleep: Callable[[float], None],
) -> set[str]:
    """Hand over one torrent, with every torrent that leaves on the same files.

    Args:
        preprod: The preprod.
        prod: Production.
        info_hash: The torrent.
        hashes: Every torrent that leaves.
        pending: The folders that leave and are not filed yet.
        journal: The journal.
        follows: Preprod follow id to production's.
        client: The preprod's client.
        report: What the run says.
        timeout: Seconds a move is waited for.
        sleep: Waits.

    Returns:
        The torrents dealt with, handed over or not.
    """
    scope = preprod.config.torrent.active_scope()
    assert isinstance(scope, TorrentScope)
    roots = (preprod.config.paths.torrent_complete_dir, prod.config.paths.torrent_complete_dir)
    # Read now: an earlier torrent's move may have taken these files.
    item = _found(client, {info_hash}).get(info_hash)
    if item is not None and is_ratio(item):
        report.say(f"torrent {item.name}: kept for the ratio (RWK); it stays the preprod's, with its debt")
        return {info_hash}
    group = {} if item is None else _group(item, roots, client, journal["torrents"])
    members = {info_hash, *(set(group) & hashes)}
    names = {one: group[one].name if one in group else one[:8] for one in sorted(members)}
    recorded = [path for one in members for path in _recorded_paths(preprod, one)]
    if any(is_under(path, title.source) for path in recorded for title in pending):
        for name in names.values():
            report.problem(f"torrent {name}: its media is not filed, so it stays the preprod's. Run again.")
        return members
    if item is None or not item.category:
        _carry_records(preprod, prod, info_hash, journal, follows, info_hash if item is None else item.name)
        if item is None:
            report.say(f"torrent {info_hash[:8]}: not in the client; its records carried")
        return {info_hash}
    if item.category != scope.category:
        report.problem(f"torrent {item.name}: in the category {item.category}, neither side's; left")
        return {info_hash}
    goes, why = _move_noted(prod, group, members, hashes, roots, client, journal, timeout=timeout, sleep=sleep)
    for one in sorted(members):
        if goes:
            _hand_over(preprod, prod, group[one], why, journal, follows, client, report)
        else:
            report.problem(
                f"torrent {names[one]}: the client did not move it; it stays the preprod's, with its debt. Run again."
            )
    return members


def _carry_torrents(
    preprod: Side,
    prod: Side,
    selection: Selection,
    journal: dict[str, Any],
    follows: dict[int, int],
    client: TorrentClient,
    report: Report,
    *,
    timeout: float,
    sleep: Callable[[float], None],
) -> None:
    """Move each torrent's files, write what it owes in production, then give it production's marks.

    Args:
        preprod: The preprod.
        prod: Production.
        selection: What leaves.
        journal: The journal.
        follows: Preprod follow id to production's.
        client: The preprod's client, which acts on its own category alone.
        report: What the run says.
        timeout: Seconds a move is waited for.
        sleep: Waits.
    """
    hashes = set(selection.hashes) | set(journal["torrents"])
    if not hashes:
        return
    pending = [one for one in selection.titles if journal["titles"].get(str(one.source), {}).get("state") != "moved"]
    handled: set[str] = set()
    for info_hash in sorted(hashes):
        if info_hash not in handled:
            handled |= _carry_group(
                preprod,
                prod,
                info_hash,
                hashes,
                pending,
                journal,
                follows,
                client,
                report,
                timeout=timeout,
                sleep=sleep,
            )


# -- The run ----------------------------------------------------------------------


def _found(client: TorrentClient, hashes: frozenset[str] | set[str]) -> dict[str, TorrentItem]:
    """The client's torrents of these hashes, whoever's.

    Args:
        client: The client.
        hashes: Them; none asks nothing.

    Returns:
        Lower-case hash to torrent.
    """
    return {one.hash.lower(): one for one in client.get_by_hashes_whole(set(hashes))} if hashes else {}


def _downloading(found: dict[str, TorrentItem]) -> list[str]:
    """Name the torrents whose end the handover waits for.

    Args:
        found: The selected torrents the client holds.

    Returns:
        Those still downloading, less the ratio's (RWK), which stay the preprod's.
    """
    return [one.name for one in found.values() if one.progress < 1.0 and not is_ratio(one)]


def _where_it_goes(item: TorrentItem, old_root: Path, new_root: Path) -> str:
    """Say what the handover would do of a torrent.

    Args:
        item: The torrent.
        old_root: The preprod's download folder.
        new_root: Production's.

    Returns:
        The words.
    """
    if is_ratio(item):
        return "kept for the ratio (RWK); it stays the preprod's, with its debt"
    target, why = move_refusal(item, old_root, new_root)
    return f"moves to {target}" if target is not None else why or "already under production's folder"


def preview_handover(
    preprod: Side, prod: Side, selection: Selection, *, client: TorrentClient, settings: Settings, report: Report
) -> None:
    """Say what :func:`apply_handover` would do. Writes nothing.

    Args:
        preprod: The preprod.
        prod: Production.
        selection: What leaves.
        client: The preprod's torrent client, read only here.
        settings: The process's settings.
        report: Where it is said.
    """
    say = report.say
    say(f"cut: asked from {datetime.fromtimestamp(selection.cut).astimezone().isoformat(timespec='seconds')} on")
    say(f"media that leave: {len(selection.titles)}")
    for title in selection.titles:
        forecast = predict(prod, title, settings)
        size = sum(inventory(title.source).values()) / 1024**3
        followed = "" if title.with_follow else ", carried without a follow"
        if forecast.action not in _FILED or forecast.destination is None:
            report.problem(f"{title.source}: {forecast.action}, {forecast.reason}")
            continue
        how = (
            "by hard link, no byte copied"
            if can_link(title.source, forecast.destination)
            else f"by COPYING {size:.1f} GB, needs --allow-copy"
        )
        say(f"  {title.source} -> {forecast.destination} ({forecast.action}, {size:.1f} GB, {how}{followed})")
    say(f"media that stay: {len(selection.left_media)}")
    for folder, why in selection.left_media:
        say(f"  {folder}: {why}")
    for label, follows in (("follows carried", selection.follows), ("follows HELD", selection.held)):
        say(f"{label}: {len(follows)}")
        for follow in follows:
            why = f", {'; '.join(follow.doubts)}" if follow.doubts else ""
            say(f"  {follow.row['title']} ({len(follow.wanted)} still wanted{why})")
    marks = rejections(preprod, selection.accounts)
    every = rows(preprod.stores.app_db, "SELECT COUNT(*) AS n FROM suggestion_rejection")[0]["n"]
    say(f"« not interested » marks carried: {len(marks)}, waiting for an account not signed in: {every - len(marks)}")
    kept = kept_in_preprod(preprod, selection.accounts)
    say(f"answers « Garder » carried where production holds the follow, at most: {len(kept)}")
    say(f"follows that stay: {len(selection.left_follows)}")
    for title_name, why in selection.left_follows:
        say(f"  {title_name}: {why}")
    found = _found(client, selection.hashes)
    say(f"torrents: {len(selection.hashes)}")
    old_root, new_root = preprod.config.paths.torrent_complete_dir, prod.config.paths.torrent_complete_dir
    for info_hash in sorted(selection.hashes):
        item = found.get(info_hash)
        if item is None:
            say(f"  {info_hash[:8]}: not in the client, its records carried")
            continue
        say(f"  {item.name}: {_where_it_goes(item, old_root, new_root)}")
    running = list(selection.running) + _downloading(found)
    for name in running:
        report.problem(f"still running, --apply would refuse: {name}")


def _pause_preprod(preprod: Side, prod: Side, ids: Sequence[int], journal: dict[str, Any]) -> None:
    """Pause the preprod's follows that left, or whose media did: its library no longer holds them.

    Without this the preprod would ask again for what it just handed over.

    Args:
        preprod: The preprod.
        prod: Production, for the journal.
        ids: Its follow ids.
        journal: The journal: which of them ran until now, written before the pause.
    """
    with closing(open_db(preprod.stores.acquire_db)) as conn:
        running = {row[0] for row in conn.execute("SELECT id FROM followed_series WHERE active = 1")}
        journal["paused"] = sorted(set(journal["paused"]) | (running & set(ids)))
        atomic_write_json(journal_path(prod), journal)
        for followed_id in ids:
            conn.execute("UPDATE followed_series SET active = 0 WHERE id = ?", (followed_id,))


def apply_handover(
    preprod: Side,
    prod: Side,
    selection: Selection,
    *,
    client: TorrentClient,
    plex: Plex | None,
    settings: Settings,
    report: Report,
    allow_copy: bool = False,
    move_timeout: float = 600.0,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Carry what leaves: the follows, the media, the torrents and their debts.

    Args:
        preprod: The preprod.
        prod: Production.
        selection: What leaves.
        client: The preprod's torrent client.
        plex: Plex, or ``None`` when it is not asked.
        settings: The process's settings.
        report: What the run says.
        allow_copy: Copy a folder that cannot be linked.
        move_timeout: Seconds a torrent's move is waited for.
        sleep: Waits.

    Raises:
        HandoverRefused: A journey still runs in the preprod, or a selected torrent is still downloading.
    """
    running = list(selection.running) + _downloading(_found(client, selection.hashes))
    if running:
        raise HandoverRefused(f"a journey is still running in the preprod, wait for its end: {', '.join(running)}")
    journal = read_journal(prod)
    if journal["aside"] is None:
        # ``reprise --undo <this folder>`` puts production's stores back as they were before the first run.
        journal["aside"] = str(set_aside(prod.config, now=datetime.now()))
        atomic_write_json(journal_path(prod), journal)
    report.say(f"production's stores before the handover: {journal['aside']}")
    # Made and migrated before anything is written into it.
    with closing(build_acquire_store(prod.config.acquire)) as store:
        store.follow.list_active()
    _check_stores(prod, journal, report)
    journal["accounts"] = dict(selection.accounts)
    atomic_write_json(journal_path(prod), journal)
    carry_exclusions(preprod, prod, selection.cut)
    follows = _carry_follows(prod, selection.follows, journal, report)
    _file_titles(prod, selection.titles, journal, settings, report, allow_copy=allow_copy, plex=plex)
    carry_media_records(preprod, prod, journal)
    carry_rejections(preprod, prod, journal["accounts"])
    carry_kept(preprod, prod, journal["accounts"])
    _carry_torrents(preprod, prod, selection, journal, follows, client, report, timeout=move_timeout, sleep=sleep)
    gone = {source for source, entry in journal["titles"].items() if entry["state"] == "moved"}
    paused = {int(one) for one in journal["follows"]}
    paused |= {one for source in gone for one in journal["titles"][source]["follows"]}
    _pause_preprod(preprod, prod, sorted(paused), journal)


# -- The check --------------------------------------------------------------------


def _wrong_media(prod: Side, journal: dict[str, Any]) -> Iterator[str]:
    """Check every folder filed holds what left the preprod.

    Args:
        prod: Production.
        journal: The journal.

    Yields:
        What is wrong.
    """
    for source, entry in journal["titles"].items():
        if entry["state"] != "moved":
            yield f"{source}: begun, not filed"
            continue
        dest = Path(entry["dest"])
        held = inventory(dest) if dest.is_dir() else {}
        category = _indexed_category(prod, dest)
        if category is None:
            yield f"{source}: production's index has no title for {dest}"
        elif category != (folder := category_held(prod.config, dest, category)):
            yield f"{source}: production's index files it in {category}, and its folder is {folder}'s"
        for name in unindexed(prod, entry):
            yield f"{source}: {name} is not in production's index"
        for name, size in entry["files"].items():
            # An image gives way to the real one the library holds; a video does not change.
            if name not in held or (_is_video(name) and held[name] != size):
                yield f"{source}: {name} is not in {dest} as it was"


def _wrong_torrent(
    preprod: Side, prod: Side, info_hash: str, item: TorrentItem | None, journal: dict[str, Any]
) -> Iterator[str]:
    """Check one torrent is production's, with its debts.

    Args:
        preprod: The preprod.
        prod: Production.
        info_hash: The torrent.
        item: It in the client, when there.
        journal: The journal.

    Yields:
        What is wrong.
    """
    label = item.name if item is not None else info_hash[:8]
    theirs = prod.config.torrent.active_scope()
    assert theirs is not None
    if item is not None and (item.category or not set(theirs.grab_tags) <= set(item.tags)):
        yield f"torrent {label}: not marked as production's"
    ignored = ("id", "dispatched_path")
    sql = "SELECT * FROM seed_obligation WHERE lower(info_hash) = ?"
    ours = {row["source_tracker"]: row for row in rows(prod.stores.acquire_db, sql, info_hash)}
    for row in rows(preprod.stores.acquire_db, sql, info_hash):
        carried = ours.get(row["source_tracker"])
        debt = f"torrent {label}: its debt to {row['source_tracker']}"
        if carried is None:
            yield f"{debt} is not in production"
            continue
        if any(carried[name] != value for name, value in row.items() if name not in ignored):
            yield f"{debt} differs"
        if carried["dispatched_path"] != _debt_path(preprod, prod, info_hash, row["dispatched_path"], journal):
            yield f"{debt} names another folder"
    sql = "SELECT dispatch_path FROM loose_filing WHERE lower(info_hash) = ? AND dispatch_path IS NOT NULL"
    filed = {row["dispatch_path"] for row in rows(prod.stores.acquire_db, sql, info_hash)}
    for row in rows(preprod.stores.acquire_db, sql, info_hash):
        if rebased(row["dispatch_path"], journal) not in filed:
            yield f"torrent {label}: what it owes in {row['dispatch_path']} is not in production"
    tracker = tracker_file(prod.config.paths.data_dir)
    ingested = json.loads(tracker.read_text(encoding="utf-8")) if tracker.is_file() else {}
    if info_hash not in {one.lower() for one in ingested}:
        yield f"torrent {label}: production's ingest would take it again"


def _wrong_follows(preprod: Side, prod: Side, selection: Selection, journal: dict[str, Any]) -> Iterator[str]:
    """Check the follows carried stand in production and are paused in the preprod.

    Args:
        preprod: The preprod.
        prod: Production.
        selection: What leaves.
        journal: The journal.

    Yields:
        What is wrong.
    """
    with closing(connect_read_only(prod.stores.acquire_db, isolation_level=None)) as conn:
        for follow in selection.follows:
            label = follow.row["title"] or follow.row["media_ref_json"]
            standing = held_follow(conn, follow.row)
            if standing is None or standing[1]:
                yield f"follow {label}: not in production"
                continue
            sql = "SELECT account_id FROM acquisition_requester WHERE followed_id = ?"
            asking = {row[0] for row in conn.execute(sql, (standing[0],))}
            if any(ask["account_id"] not in asking for ask in follow.requesters):
                yield f"follow {label}: a requester is missing"
            sql = "SELECT 1 FROM episode_set_aside WHERE followed_id = ? AND season = ? AND episode IS ?"
            for mark in follow.marks:
                if conn.execute(sql, (standing[0], mark["season"], mark["episode"])).fetchone() is None:
                    yield f"follow {label}: season {mark['season']} set aside in the preprod is not in production"
            held_rows = _statuses_by_key(conn, standing[0])
            for wanted in follow.wanted:
                there = held_rows.get(_key(wanted), set())
                if not there or (wanted["status"] in OPEN_WANTED_STATUSES and not there & OPEN_WANTED_STATUSES):
                    episode = "" if wanted["episode"] is None else f" episode {wanted['episode']}"
                    season = "" if wanted["season"] is None else f" season {wanted['season']}"
                    yield f"follow {label}: the {wanted['status']} request of{season}{episode} is not in production"
    for key in journal["follows"]:
        sql = "SELECT active FROM followed_series WHERE id = ?"
        if any(row["active"] for row in rows(preprod.stores.acquire_db, sql, int(key))):
            yield f"preprod follow {key}: carried, and not paused"


def verify_handover(preprod: Side, prod: Side, selection: Selection, *, client: TorrentClient) -> list[str]:
    """Check what the runs carried against the disks, the client and both stores. Writes nothing.

    For right after the run: production's own work changes these values afterwards.

    Args:
        preprod: The preprod.
        prod: Production.
        selection: What leaves, as read now.
        client: The preprod's torrent client, read only here.

    Returns:
        What is wrong, one sentence each; empty when nothing is.
    """
    journal = read_journal(prod)
    wrong = [f"{title.source}: still in the preprod's library" for title in selection.titles]
    wrong.extend(_wrong_media(prod, journal))
    hashes = set(selection.hashes) | set(journal["torrents"])
    found = _found(client, hashes)
    hashes -= {info_hash for info_hash, item in found.items() if is_ratio(item)}  # they stay the preprod's
    for info_hash in sorted(hashes):
        wrong.extend(_wrong_torrent(preprod, prod, info_hash, found.get(info_hash), journal))
    wrong.extend(_wrong_follows(preprod, prod, selection, journal))
    wrong.extend(missing_records(preprod, prod, journal, selection.cut, hashes, selection.accounts))
    wrong.extend(missing_kept(preprod, prod, selection.accounts))
    return wrong
