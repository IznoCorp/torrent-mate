"""Move a filed medium's folder to another category of its disk, with everything that names it by its path.

One rename on one disk: nothing is copied, merged, replaced or deleted. A move is WRITTEN DOWN
(``<data_dir>/recategorized/``) before anything is touched, and every step that follows may be run again: a process
killed at any instant leaves either the folder where it was, or a record the next real run finishes. The same record
takes the move back.

The order, once the folders' and the index's locks are held and every refusal has been asked:

1. the record, in state ``moving``;
2. the category folder, made if the disk lacks it;
3. the journal's intent;
4. the seeding records and the journeys (:class:`~personalscraper.core.filing_port.JourneysToo`), committed after the
   rename made inside their transaction: the new name is written first as one that may be owed for;
5. the index: its directory rows, the item's category and its recorded folder;
6. the category the folder's own sheet says;
7. the trailers' record;
8. what Plex is owed for the old place;
9. Plex told, then the record in state ``done``.

SEEDING. A torrent that seeds from inside the folder would lose its files: the move is refused. So is one that cannot
be ruled out: a client that does not answer, or no client configured. A torrent filed there
by a copy or a hard link seeds from the download folder and is not touched; what it owes follows the folder.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, closing
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from personalscraper.acquire.file_footprint import FileFootprints, folded, overlap
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.library.episode_moves import NameTaken, bearer_of, rename_on_disk, same_disk
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.app.library.listing import on_a_mounted_volume
from personalscraper.app.library.misfiled import Misfiled, Why, disk_of
from personalscraper.app.store.store import AppStore
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox
from personalscraper.core.app_store import connect_for_write
from personalscraper.core.path_forms import fold_text, is_same_or_under, rebased
from personalscraper.core.sqlite import SqliteLockError, connect_read_only
from personalscraper.indexer.db import indexer_lock
from personalscraper.indexer.destructive_journal import INTENT_PREFIX, OP_MOVE
from personalscraper.indexer.folder_identity import names_another_medium
from personalscraper.indexer.refiled import Unproved, rebase_folder, rows_below
from personalscraper.io_utils import atomic_write_json, atomic_write_text
from personalscraper.lock import library_folders_lock
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import glob_nfo_candidates
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.app.library.episode_moves import MoveJournal
    from personalscraper.app.library.plex_gone import PlexGone
    from personalscraper.conf.models.config import Config
    from personalscraper.core.filing_port import FiledRecords

log = get_logger("app.library.refiling")

#: Where the moves are written down, below the data directory.
RECORDS_DIR: Final = "recategorized"

#: A move under way, one brought to its end, one taken back.
MOVING: Final = "moving"
DONE: Final = "done"
UNDONE: Final = "undone"


class Refused(Exception):
    """The move is not made. Nothing was changed.

    Attributes:
        code: Why.
        params: What its words name.
    """

    def __init__(self, code: Why, **params: str) -> None:
        """Hold the code.

        Args:
            code: Why.
            params: What its words name.
        """
        super().__init__(code)
        self.code = code
        self.params = params


@dataclass(frozen=True)
class Move:
    """One folder's move, as it is written down.

    Attributes:
        id: Its record's name.
        item_id: The index row.
        kind: ``"movie"`` or ``"show"``.
        title: The medium's title.
        ids: Its provider ids.
        disk_id: The index's disk.
        root: The disk's root.
        old: The folder before, ``<category folder>/<media folder>``.
        new: The folder after.
        old_category: Its category before.
        new_category: Its category after.
        at: When it was written down, epoch seconds.
        undo_of: The move this one takes back; ``None`` for a move of its own.
        state: :data:`MOVING`, :data:`DONE` or :data:`UNDONE`.
        files: Each file's inode and size when it began, by its path below the folder: what proves, after a scan of
            a cut move, that a file there is the one that was here.
    """

    id: str
    item_id: int
    kind: str
    title: str
    ids: Mapping[str, int | str]
    disk_id: int
    root: str
    old: str
    new: str
    old_category: str
    new_category: str
    at: float
    undo_of: str | None = None
    state: str = MOVING
    files: Mapping[str, Sequence[int]] = field(default_factory=dict)

    @property
    def source(self) -> Path:
        """The folder before."""
        return Path(self.root) / self.old

    @property
    def target(self) -> Path:
        """The folder after."""
        return Path(self.root) / self.new


def move_of(config: Config, found: Misfiled) -> Move:
    """Plan the move of a misfiled medium.

    Args:
        config: The configuration.
        found: It.

    Returns:
        The move, not written down yet.

    Raises:
        Refused: ``other_disk`` when its disk does not take the category: nothing is copied from one to another.
    """
    medium = found.medium
    if not found.same_disk:
        raise Refused(Why.OTHER_DISK)
    # The folder's name as its disk lists it, which is what it keeps.
    parent, _, name = medium.folder.partition("/")
    try:
        listed = os.listdir(medium.root / parent)
    except OSError as exc:
        raise Refused(Why.FOLDER_UNREACHABLE) from exc
    spelled = next((one for one in listed if one == name), None) or next(
        (one for one in listed if fold_text(one) == fold_text(name)), None
    )
    if spelled is None:
        raise Refused(Why.FOLDER_UNREACHABLE)
    return Move(
        id=uuid4().hex,
        item_id=medium.item_id,
        kind=medium.kind,
        title=medium.title,
        ids=dict(medium.ids),
        disk_id=medium.disk_id,
        root=str(medium.root),
        old=f"{parent}/{spelled}",
        new=f"{config.category(found.target).folder_name}/{spelled}",
        old_category=medium.category,
        new_category=found.target,
        at=time.time(),
    )


def read_moves(data_dir: Path) -> list[Move]:
    """Every move written down, the oldest first.

    Args:
        data_dir: The data directory.

    Returns:
        Them.

    Raises:
        Refused: ``record_unreadable``: what was moved cannot be told, so nothing more is.
    """
    moves = []
    for record in sorted((data_dir / RECORDS_DIR).glob("*.json")):
        try:
            moves.append(Move(**json.loads(record.read_text(encoding="utf-8"))))
        except (OSError, ValueError, TypeError) as exc:
            log.error("app.library.refiling_record_unreadable", record=str(record), error=str(exc))
            raise Refused(Why.RECORD_UNREADABLE) from exc
    return sorted(moves, key=lambda move: move.at)


def _write_record(data_dir: Path, move: Move) -> None:
    """Write one move's record, seen on the disk before this returns.

    Args:
        data_dir: The data directory.
        move: The move.
    """
    atomic_write_json(data_dir / RECORDS_DIR / f"{move.id}.json", asdict(move))


def _strings(value: Any) -> Iterator[str]:
    """Every string a stored JSON value holds.

    Args:
        value: It, decoded.

    Yields:
        Them, keys included.
    """
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from _strings(key)
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)


def _names(said: str | None, move: Move) -> bool:
    """Whether a stored text names the folder to move, whole or below the disk's root.

    Args:
        said: A JSON document, or a plain path.
        move: The move.

    Returns:
        Whether it does.
    """
    if said is None:
        return False
    try:
        decoded: Any = json.loads(said)
    except ValueError:
        decoded = said
    below = Path("/", move.old)
    return any(
        is_same_or_under(one, move.source) or is_same_or_under(Path("/", one), below) for one in _strings(decoded)
    )


class Refiling:
    """Move media folders between the categories of their disks."""

    def __init__(
        self,
        config: Config,
        *,
        records: Callable[[], AbstractContextManager[FiledRecords]],
        torrents: Callable[[], Sequence[TorrentItem]] | None,
        journal: MoveJournal,
        plex: PlexGone | None,
    ) -> None:
        """Wire the move.

        Args:
            config: The configuration; its index and data directory are read and written.
            records: Opens the seeding records and the journeys of the library's folders.
            torrents: Lists every torrent of the client; ``None`` when no client is configured: no move then.
            journal: The destructive journal.
            plex: Tells Plex what left a place; ``None`` with no Plex.
        """
        self._config = config
        self._records = records
        self._torrents = torrents
        self._journal = journal
        self._plex = plex
        self._data_dir = Path(config.paths.data_dir)
        assert config.indexer.db_path is not None, "indexer.db_path is resolved at load"
        self._index = Path(config.indexer.db_path)

    def check(self, move: Move) -> None:
        """Ask every reason a move is not made. Nothing is written.

        Args:
            move: The move.

        Raises:
            Refused: The first reason found.
        """
        source, target = move.source, move.target
        disk = disk_of(self._config, Path(move.root))
        if disk is None or not disk.path.is_dir() or not on_a_mounted_volume(disk.path.resolve()):
            raise Refused(Why.DISK_NOT_MOUNTED)
        if move.new_category not in disk.categories:
            raise Refused(Why.OTHER_DISK)
        try:
            if source.is_symlink() or source.parent.is_symlink() or not source.is_dir():
                raise Refused(Why.FOLDER_UNREACHABLE)
            if target.parent.is_symlink():
                raise Refused(Why.FOLDER_UNREACHABLE)
            beside = target.parent if target.parent.is_dir() else Path(move.root)
            if not same_disk(source.parent, beside):
                raise Refused(Why.OTHER_DISK)
            if target.parent.is_dir() and bearer_of(target) is not None:
                raise Refused(Why.TARGET_TAKEN)
        except OSError as exc:
            raise Refused(Why.FOLDER_UNREACHABLE) from exc
        try:
            assert_within_sandbox(self._config, source)
            assert_within_sandbox(self._config, target)
        except SandboxGuardError as exc:
            raise Refused(Why.OUTSIDE_SANDBOX) from exc
        if names_another_medium(source, move.kind, move.ids):
            raise Refused(Why.ANOTHER_MEDIUM)
        self._check_index(move)
        self._check_app_store(move)
        self._check_seeding(move)

    def _check_index(self, move: Move) -> None:
        """Refuse a folder another medium shares, a new name the index holds live, or work the index is still owed.

        Args:
            move: The move.

        Raises:
            Refused: ``shared_folder``, ``target_indexed``, ``index_owed`` or ``records_unreadable``.
        """
        try:
            with closing(connect_read_only(self._index)) as conn:
                for folder, code in ((move.old, Why.SHARED_FOLDER), (move.new, Why.TARGET_INDEXED)):
                    for path_id, _rel_path, _below in rows_below(conn, move.disk_id, folder):
                        holders = {
                            row[0]
                            for row in conn.execute(
                                "SELECT COALESCE(r.item_id, s.item_id) FROM media_file f"
                                " LEFT JOIN media_release r ON r.id = f.release_id"
                                " LEFT JOIN episode e ON e.id = r.episode_id LEFT JOIN season s ON s.id = e.season_id"
                                " WHERE f.path_id = ? AND f.deleted_at IS NULL",
                                (path_id,),
                            )
                        }
                        if holders - ({move.item_id, None} if folder == move.old else set()):
                            raise Refused(code)
                owed = conn.execute(_OWED).fetchall()
        except sqlite3.Error as exc:
            raise Refused(Why.RECORDS_UNREADABLE) from exc
        if any(_names(payload, move) for (payload,) in owed):
            raise Refused(Why.INDEX_OWED)
        self._check_owed_records(move)

    def _check_owed_records(self, move: Move) -> None:
        """Refuse a folder a filing, or a correction, still owes the index: it is written in the data directory.

        Args:
            move: The move.

        Raises:
            Refused: ``index_owed`` or ``records_unreadable``.
        """
        for kind in ("filed-refreshes", "index-refreshes"):
            for record in (self._data_dir / kind).glob("*.json"):
                try:
                    said = record.read_text(encoding="utf-8")
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise Refused(Why.RECORDS_UNREADABLE) from exc
                if _names(said, move):
                    raise Refused(Why.INDEX_OWED)

    def _check_app_store(self, move: Move) -> None:
        """Refuse a medium with a journey, a filing, a deletion or an episode correction of its own under way.

        Args:
            move: The move.

        Raises:
            Refused: ``journey``, ``filing``, ``deletion``, ``correction`` or ``records_unreadable``.
        """
        self._check_corrections(move)
        app_db = self._config.app_db_path
        if not app_db.is_file():
            return
        keys = set()
        for provider, value in move.ids.items():
            keys.add(AcquisitionKey.of(parse_media_ref(Provider(provider), str(value)), None).wire)
        try:
            with closing(connect_for_write(app_db)) as conn:
                journeys = conn.execute(
                    "SELECT staging_path, filed_path, media_key FROM tunnel WHERE state NOT IN ('done', 'closed')"
                ).fetchall()
                filings = conn.execute("SELECT folder FROM filing_progress").fetchall()
                deletions = conn.execute("SELECT said FROM begun_deletion").fetchall()
        except Exception as exc:  # whatever the store raises: unknown is never « none »
            log.warning("app.library.refiling_records_unreadable", error=str(exc))
            raise Refused(Why.RECORDS_UNREADABLE) from exc
        for staging, filed, key in journeys:
            if key in keys or any(
                said is not None and (is_same_or_under(said, move.source) or is_same_or_under(said, move.target))
                for said in (staging, filed)
            ):
                raise Refused(Why.JOURNEY)
        if any(_names(folder, move) for (folder,) in filings):
            raise Refused(Why.FILING)
        if any(_names(said, move) for (said,) in deletions):
            raise Refused(Why.DELETION)

    def _check_corrections(self, move: Move) -> None:
        """Refuse a folder an episode correction can still give back, or left half way.

        Args:
            move: The move.

        Raises:
            Refused: ``correction`` or ``records_unreadable``.
        """
        from personalscraper.app.library.episode_correction import SHOWN_S  # noqa: PLC0415 — the act loads

        try:
            store = AppStore(store_path(self._data_dir, StoreName.APP))
            try:
                corrections = store.corrections.corrections(since=0.0)
            finally:
                store.close()
        except Exception as exc:  # whatever the store raises: unknown is never « none »
            log.warning("app.library.refiling_records_unreadable", error=str(exc))
            raise Refused(Why.RECORDS_UNREADABLE) from exc
        recent = time.time() - SHOWN_S
        folder = Path("/", move.old)
        for one in corrections:
            if one.whole and (one.done_at or one.begun_at) < recent:
                continue
            if move.root not in (str(one.root), str(one.dest_root)):
                continue
            places = (Path("/", str(place)) for moved in one.moves for place in (moved.old, moved.new))
            if any(is_same_or_under(place, folder) for place in places):
                raise Refused(Why.CORRECTION)

    def _check_seeding(self, move: Move) -> None:
        """Refuse a folder a torrent seeds from, and one where that cannot be ruled out.

        Args:
            move: The move.

        Raises:
            Refused: ``seeding`` or ``seeding_unknown``.
        """
        if self._torrents is None:
            raise Refused(Why.SEEDING_UNKNOWN)
        try:
            torrents = self._torrents()
            footprints = FileFootprints(None)
            held = (folded(move.source),)
            if any(overlap(footprints.footprint(item), held) for item in torrents):
                raise Refused(Why.SEEDING)
        except Refused:
            raise
        except Exception as exc:  # whatever the client's library raises
            log.warning("app.library.refiling_client_unread", error=type(exc).__name__)
            raise Refused(Why.SEEDING_UNKNOWN) from exc

    def make(self, move: Move) -> None:
        """Ask every reason again under the locks, then make the move.

        Args:
            move: The move.

        Raises:
            Refused: It is not made.
        """
        with ExitStack() as held:
            self._hold(held, move)
            self.check(move)
            try:
                move = replace(move, files=_files_of(move.source))
            except OSError as exc:
                raise Refused(Why.FOLDER_UNREACHABLE) from exc
            _write_record(self._data_dir, move)
            _make_category(move.target.parent)
            self._journal.record_strict(
                op=OP_MOVE, path=move.source, actor=_ACTOR, detail=f"{INTENT_PREFIX}{_said(move)}"
            )
            try:
                self._carry_out(move)
            except NameTaken as exc:
                # The disk refused the name: nothing moved, and the records rolled back.
                self._forget(move)
                raise Refused(Why.TARGET_TAKEN) from exc

    def finish(self, move: Move) -> bool:
        """Bring a move that was cut to its end.

        Args:
            move: A move in state :data:`MOVING`.

        Returns:
            ``True`` when it is made; ``False`` when its folder never left, and the record is forgotten.

        Raises:
            Refused: ``disk_not_mounted``, ``locked``, or ``stopped`` when the folder is at both places or at neither:
                the record stays and nothing is touched.
        """
        disk = disk_of(self._config, Path(move.root))
        if disk is None or not disk.path.is_dir() or not on_a_mounted_volume(disk.path.resolve()):
            raise Refused(Why.DISK_NOT_MOUNTED)
        with ExitStack() as held:
            self._hold(held, move)
            try:
                at_source = bearer_of(move.source) is not None
                at_target = bearer_of(move.target) is not None
            except OSError as exc:
                raise Refused(Why.FOLDER_UNREACHABLE) from exc
            if at_source and not at_target:
                self._forget(move)
                return False
            if at_source or not at_target:
                raise Refused(Why.STOPPED)
            self._carry_out(move)
        return True

    def _hold(self, held: ExitStack, move: Move) -> None:
        """Take both folders' locks and the index's, without waiting.

        Args:
            held: Where they are held.
            move: The move.

        Raises:
            Refused: ``locked``.
        """
        try:
            held.enter_context(library_folders_lock([move.source, move.target], self._data_dir, timeout=0))
            held.enter_context(indexer_lock(self._index, timeout=0))
        except (SqliteLockError, OSError) as exc:
            raise Refused(Why.LOCKED) from exc

    def _carry_out(self, move: Move) -> None:
        """Every step after the record: each does nothing more when it was done already.

        Args:
            move: The move.
        """
        with self._records() as records, records.moving_filed(move.source, move.target):
            _rename(move.source, move.target)
        try:
            rebase_folder(
                self._index,
                disk_id=move.disk_id,
                item_id=move.item_id,
                old=move.source,
                new=move.target,
                root=Path(move.root),
                category=move.new_category,
                files=move.files,
            )
        except Unproved as exc:
            record = self._data_dir / RECORDS_DIR / f"{move.id}.json"
            raise Refused(Why.INDEX_DOUBT, files=", ".join(exc.files), record=str(record)) from exc
        _rewrite_sheets(move.target, move.old_category, move.new_category, WrittenFiles(self._config.app_db_path))
        _rebase_trailers(self._config, move)
        if self._plex is not None:
            # Written down before Plex is told: a cut leaves it to the hourly job.
            self._plex.owe([move.source])
        self._journal.record(op=OP_MOVE, path=move.source, actor=_ACTOR, detail=_said(move))
        _tell(self._plex, move)
        if move.undo_of is not None:
            for one in read_moves(self._data_dir):
                if one.id == move.undo_of:
                    _write_record(self._data_dir, replace(one, state=UNDONE))
        _write_record(self._data_dir, replace(move, state=DONE))
        log.info("app.library.refiled", item_id=move.item_id, old=move.old, new=move.new, undo=move.undo_of is not None)

    def _forget(self, move: Move) -> None:
        """Take away the record of a move that moved nothing.

        Args:
            move: The move.
        """
        (self._data_dir / RECORDS_DIR / f"{move.id}.json").unlink(missing_ok=True)


def last_move(data_dir: Path) -> Move | None:
    """The latest move made that nothing took back: the one ``--undo`` takes back.

    Args:
        data_dir: The data directory.

    Returns:
        It, or ``None``.
    """
    made = [move for move in read_moves(data_dir) if move.state == DONE and move.undo_of is None]
    return made[-1] if made else None


def way_back(move: Move) -> Move:
    """The move that takes one back, asked the same refusals as any other.

    Args:
        move: A move made.

    Returns:
        From its new place to its old one.
    """
    return replace(
        move,
        id=uuid4().hex,
        old=move.new,
        new=move.old,
        old_category=move.new_category,
        new_category=move.old_category,
        at=time.time(),
        undo_of=move.id,
        state=MOVING,
        files={},
    )


#: What the index is still owed, in its own database.
_OWED: Final = (
    "SELECT payload_json FROM index_outbox WHERE status IN ('pending', 'deferred')"
    " UNION ALL SELECT payload_json FROM pending_op WHERE replayed_at IS NULL"
    " UNION ALL SELECT payload_json FROM repair_queue WHERE status IN ('pending', 'running')"
)

#: Who the journal names.
_ACTOR: Final = "recategorize"


def _said(move: Move) -> str:
    """The journal's sentence for a move.

    Args:
        move: The move.

    Returns:
        It.
    """
    return f"{move.old} -> {move.new}"


def _files_of(folder: Path) -> dict[str, list[int]]:
    """The inode and size of every file of a folder, links left aside.

    Args:
        folder: It.

    Returns:
        Them, by path below the folder.

    Raises:
        OSError: A directory or a file cannot be read.
    """

    def refuse(exc: OSError) -> None:
        raise exc

    found = {}
    for directory, _dirs, names in os.walk(folder, onerror=refuse):
        for name in names:
            path = Path(directory, name)
            held = path.lstat()
            found[path.relative_to(folder).as_posix()] = [held.st_ino, held.st_size]
    return found


def _make_category(folder: Path) -> None:
    """Make the category folder the disk lacks.

    Args:
        folder: It.
    """
    folder.mkdir(exist_ok=True)


def _rename(source: Path, target: Path) -> None:
    """Rename the media folder, never onto a name somebody bears; nothing when it left already.

    Args:
        source: The folder.
        target: Its new name.

    Raises:
        NameTaken: The name is borne.
        OSError: The disk refused.
    """
    if bearer_of(source) is None and bearer_of(target) is not None:
        return
    rename_on_disk(source, target)


def _rewrite_sheets(folder: Path, former: str, category: str, written: WrittenFiles) -> None:
    """Have the folder's sheet say the category it is in: a later scrape would file by the former one.

    Only the element the application writes is changed; one a person typed bare is left.

    Args:
        folder: The media folder.
        former: The category it said.
        category: The one it says now.
        written: Keeps the sheet the application's own through its rewrite.

    Raises:
        OSError: A sheet cannot be read or written.
    """
    said = re.compile(rb'(<category source="personalscraper">)\s*' + re.escape(former.encode()) + rb"\s*(</category>)")
    for sheet in glob_nfo_candidates(folder):
        text = sheet.read_bytes()
        renewed = said.sub(lambda found: found[1] + category.encode() + found[2], text)
        if renewed != text:
            with written.rewriting(sheet):
                atomic_write_text(sheet, renewed.decode("utf-8"), mode=sheet.stat().st_mode & 0o777)


def _rebase_trailers(config: Config, move: Move) -> None:
    """Point the trailers' record at the folder's new name.

    Args:
        config: The configuration.
        move: The move.

    Raises:
        OSError: The record cannot be written.
    """
    state = Path(config.trailers.state_file or Path(config.paths.data_dir) / "trailers_state.json")
    try:
        held = json.loads(state.read_text(encoding="utf-8"))
        entries = list(held["entries"].values())
    except (FileNotFoundError, ValueError, KeyError, AttributeError):
        return  # no record, or one its own reader sets aside
    changed = False
    for entry in entries:
        for name in ("media_path", "trailer_path"):
            said = entry.get(name)
            there = rebased(said, move.source, move.target) if isinstance(said, str) else None
            if there is not None:
                entry[name], changed = there, True
    if changed:
        atomic_write_json(state, held)


def _tell(plex: PlexGone | None, move: Move) -> None:
    """Tell Plex, as after a filing: the new place first, so that it knows the files before the old ones go.

    Args:
        plex: Tells Plex; ``None`` with no Plex.
        move: The move.
    """
    if plex is None:
        return
    try:
        plex.plex.refresh(move.target)
        plex.tell([move.source], clean_bundles=False)
    except Exception:  # the folder is moved: Plex finds it at its next scan, and the old place stays owed
        log.warning("app.library.refiling_plex_failed", exc_info=True)


__all__ = ["DONE", "MOVING", "RECORDS_DIR", "UNDONE", "Move", "Refiling", "Refused", "last_move", "move_of"]
