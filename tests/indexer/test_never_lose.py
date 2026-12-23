"""The index never loses a disk or a file to a walk that could not look.

Four defects, one contract — not seen is not gone:

- A1: one ``OSError`` during a walk (EIO, ENOENT, ENOTCONN, ETIMEDOUT) set the disk
  ``is_mounted = 0, mount_path = NULL``, and nothing ever wrote it back. ENOENT is what a
  folder replaced by a dispatch mid-scan raises, so an ordinary dispatch could unmount a
  whole disk in the index for ever. The walk failing is now its own fact; the disk is
  unmounted only when its volume no longer verifies, and each scan restores the mount of
  every configured disk whose volume verifies again.
- A2: a disk whose walk aborted still took one strike on every file (three such runs
  soft-delete the disk). Only a disk whose walk completed is struck now.
- A3: a file whose ``stat`` fails was skipped unsheltered and struck although it exists.
- A5: an outbox row that failed (1.25 s of lock contention is enough) was terminal and
  read by nothing. It is retried by every drain within a bound, and past the bound
  ``library-doctor`` counts it until a completed walk of its disk retires it.
"""

from __future__ import annotations

import dataclasses
import errno
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.cli import app
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.indexer import IndexerConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.drift import mark_missed_files
from personalscraper.indexer.merkle import DiskMountStatus
from personalscraper.indexer.repos import disk_repo
from personalscraper.indexer.scanner import ScanMode, scan
from personalscraper.indexer.scanner import scan_with as real_scan_with
from personalscraper.indexer.scanner._walker import SkeletonVisitor, WalkBudget, WalkCheckpoint, walk
from personalscraper.indexer.schema import DiskRow
from tests.conftest import make_cli_runner

_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "personalscraper" / "indexer" / "migrations"
_GUARD_PATCH = "personalscraper.indexer.scanner.guard_disk_mounted"
_SCANNER_VERIFY_PATCH = "personalscraper.indexer.scanner.verify_disk_mounted"
_MERKLE_VERIFY_PATCH = "personalscraper.indexer.merkle.verify_disk_mounted"
_SCANDIR_PATCH = "personalscraper.indexer.scanner._walker.os.scandir"
_LIST_PATCH = "personalscraper.indexer.scanner._walker._list_dir_entries"
_VERIFIED = DiskMountStatus.MOUNTED_AND_VERIFIED
_RUNNER = make_cli_runner()


def _conn(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a store with every migration applied, in memory or at *db_path*."""
    conn = sqlite3.connect(str(db_path) if db_path else ":memory:", isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys=ON")
    apply_migrations(conn, _MIGRATIONS_DIR)
    return conn


def _disk(conn: sqlite3.Connection, mount: Path | None, *, label: str = "NeverLose") -> DiskRow:
    """Insert one disk row, mounted at *mount* (or unmounted when ``None``)."""
    row = DiskRow(
        id=0,
        uuid=f"uuid-{label}",
        label=label,
        mount_path=str(mount) if mount is not None else None,
        last_seen_at=int(time.time()),
        merkle_root=None,
        is_mounted=1 if mount is not None else 0,
        unreachable_strikes=0,
    )
    return dataclasses.replace(row, id=disk_repo.insert(conn, row))


def _tree(mount: Path) -> Path:
    """One film folder holding one video; returns the folder."""
    folder = mount / "films" / "Film (2020)"
    folder.mkdir(parents=True)
    (folder / "Film (2020).mkv").write_bytes(b"x" * 2048)
    return folder


def _scandir_failing_at(target: Path, err: int) -> Any:
    """An ``os.scandir`` that raises *err* when listing *target*, and lists the rest."""
    real_scandir = os.scandir

    def _scandir(path: object) -> Any:
        if str(path) == str(target):
            raise OSError(err, os.strerror(err), str(path))
        return real_scandir(path)  # type: ignore[arg-type]

    return _scandir


def _mount_row(conn: sqlite3.Connection, disk_id: int) -> tuple[int, str | None]:
    row = conn.execute("SELECT is_mounted, mount_path FROM disk WHERE id = ?", (disk_id,)).fetchone()
    return row[0], row[1]


# ---------------------------------------------------------------------------
# A1 — a walk error does not unmount a disk whose volume still verifies
# ---------------------------------------------------------------------------


def test_a_folder_vanishing_mid_walk_does_not_unmount_the_disk(tmp_path: Path) -> None:
    """Defect A1: ENOENT on a folder replaced by a dispatch set the disk unmounted for ever."""
    conn = _conn()
    folder = _tree(tmp_path)
    disk = _disk(conn, tmp_path)

    with (
        patch(_GUARD_PATCH, return_value=None),
        patch(_SCANNER_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_SCANDIR_PATCH, side_effect=_scandir_failing_at(folder, errno.ENOENT)),
    ):
        scan([disk], ScanMode.full, generation=1, conn=conn, event_bus=EventBus())

    assert _mount_row(conn, disk.id) == (1, str(tmp_path)), (
        "a walk error on a volume that still verifies must leave the disk mounted"
    )


def _cli_config(tmp_path: Path, disks: list[DiskConfig]) -> Any:
    """A minimal config for ``library_index_command``: a tmp store and the given disks."""
    cfg = MagicMock()
    cfg.indexer = IndexerConfig(db_path=tmp_path / "library.db")
    cfg.paths.staging_dir = tmp_path / "staging"
    cfg.paths.data_dir = tmp_path / "data"
    cfg.all_category_ids = frozenset({"movies"})
    cfg.torrent.active = ""  # no torrent client: the boot fail-fast stays quiet
    cfg.disks = disks
    return cfg


def _run_index(cfg: Any, scan_side_effect: Any, *extra: str) -> int:
    """Run ``library-index --mode full`` (plus *extra* args) on *cfg*, its scan routed through *scan_side_effect*."""
    with (
        patch("personalscraper.conf.loader.resolve_config_path", return_value=Path("/fake/config.json5")),
        patch("personalscraper.conf.loader.load_config", return_value=cfg),
        patch("personalscraper.indexer.scanner.scan_with", side_effect=scan_side_effect),
    ):
        result = _RUNNER.invoke(app, ["library-index", "--mode", "full", *extra])
    assert result.exception is None or isinstance(result.exception, SystemExit), result.output
    return result.exit_code


def test_each_scan_restores_the_mount_of_a_configured_disk_that_verifies(tmp_path: Path) -> None:
    """Defect A1: nothing wrote an unmounted disk back; it was never scanned again."""
    mount = tmp_path / "Disk1" / "medias"
    mount.mkdir(parents=True)
    cfg = _cli_config(tmp_path, [DiskConfig(id="disk1", path=mount, categories=["movies"])])
    conn = _conn(cfg.indexer.db_path)
    disk = _disk(conn, None, label="disk1")
    conn.close()
    seen: list[DiskRow] = []

    def _scan(request: Any) -> Any:
        seen.extend(request.disks)
        return real_scan_with(dataclasses.replace(request, config=None))

    with (
        patch(_MERKLE_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_SCANNER_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_GUARD_PATCH, return_value=None),
    ):
        assert _run_index(cfg, _scan) == 0

    conn = _conn(cfg.indexer.db_path)
    assert _mount_row(conn, disk.id) == (1, str(mount))
    assert [d.mount_path for d in seen] == [str(mount)], "the restored mount must be the one the scan walks"


def test_a_configured_disk_whose_volume_does_not_verify_stays_unmounted(tmp_path: Path) -> None:
    """The restore is a verification, not a reset: an absent volume stays unmounted."""
    mount = tmp_path / "Disk1" / "medias"
    cfg = _cli_config(tmp_path, [DiskConfig(id="disk1", path=mount, categories=["movies"])])
    conn = _conn(cfg.indexer.db_path)
    disk = _disk(conn, None, label="disk1")
    conn.close()

    with patch(_MERKLE_VERIFY_PATCH, return_value=DiskMountStatus.UNMOUNTED):
        assert _run_index(cfg, lambda request: real_scan_with(dataclasses.replace(request, config=None))) == 0

    conn = _conn(cfg.indexer.db_path)
    assert _mount_row(conn, disk.id) == (0, None)


# ---------------------------------------------------------------------------
# A2 — only a disk whose walk completed takes strikes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("err", [errno.EIO, errno.ENOENT], ids=["EIO", "ENOENT"])
def test_a_disk_whose_walk_aborted_takes_no_strike(tmp_path: Path, err: int) -> None:
    """Defect A2: the aborted disk's files each took a strike; three runs soft-delete it."""
    mount = tmp_path / "Disk1"
    folder = _tree(mount)
    cfg = _cli_config(tmp_path, [])
    conn = _conn(cfg.indexer.db_path)
    disk = _disk(conn, mount, label="disk1")
    conn.close()

    def _scan(request: Any) -> Any:
        return real_scan_with(dataclasses.replace(request, config=None))

    with (
        patch(_MERKLE_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_SCANNER_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_GUARD_PATCH, return_value=None),
    ):
        assert _run_index(cfg, _scan) == 0  # generation 1 indexes the film
        with patch(_SCANDIR_PATCH, side_effect=_scandir_failing_at(folder, err)):
            assert _run_index(cfg, _scan) == 0  # generation 2 aborts on the film's folder

    conn = _conn(cfg.indexer.db_path)
    strikes = conn.execute(
        "SELECT mf.miss_strikes FROM media_file mf JOIN path p ON p.id = mf.path_id WHERE p.disk_id = ?",
        (disk.id,),
    ).fetchall()
    assert strikes == [(0,)], f"an aborted walk looked for nothing and may strike nothing, got {strikes}"


def test_a_disk_whose_walk_completed_still_takes_its_strike(tmp_path: Path) -> None:
    """The guard must not disarm the strike: a file gone from a fully walked disk is struck."""
    mount = tmp_path / "Disk1"
    folder = _tree(mount)
    cfg = _cli_config(tmp_path, [])
    conn = _conn(cfg.indexer.db_path)
    disk = _disk(conn, mount, label="disk1")
    conn.close()

    def _scan(request: Any) -> Any:
        return real_scan_with(dataclasses.replace(request, config=None))

    with (
        patch(_MERKLE_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_SCANNER_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_GUARD_PATCH, return_value=None),
    ):
        assert _run_index(cfg, _scan) == 0  # generation 1 indexes the film
        (folder / "Film (2020).mkv").unlink()
        assert _run_index(cfg, _scan) == 0  # generation 2 walks the whole disk without it

    conn = _conn(cfg.indexer.db_path)
    strikes = conn.execute(
        "SELECT mf.miss_strikes FROM media_file mf JOIN path p ON p.id = mf.path_id WHERE p.disk_id = ?",
        (disk.id,),
    ).fetchall()
    assert strikes == [(1,)], f"a file gone from a completed walk takes its strike, got {strikes}"


# ---------------------------------------------------------------------------
# A3 — a file whose stat fails is sheltered
# ---------------------------------------------------------------------------


class _FailingStatEntry:
    """A directory entry whose ``stat`` fails, standing for a real one."""

    def __init__(self, entry: os.DirEntry[str], err: int) -> None:
        self._entry = entry
        self._err = err
        self.name = entry.name
        self.path = entry.path

    def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
        raise OSError(self._err, os.strerror(self._err), self.path)

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        return self._entry.is_dir(follow_symlinks=follow_symlinks)


def _walk(conn: sqlite3.Connection, disk: DiskRow, generation: int) -> None:
    walk(
        str(disk.mount_path),
        SkeletonVisitor(conn, disk, generation, [0], [0]),
        budget=WalkBudget(None, time.monotonic()),
        shutdown=lambda: False,
        checkpoint=WalkCheckpoint(scan_run_id=0, checkpoint_every=2**62),
    )


@pytest.mark.parametrize("target", ["file", "folder"])
def test_an_entry_whose_stat_fails_is_sheltered(tmp_path: Path, target: str) -> None:
    """Defect A3: the file was skipped as if gone and took a strike although it exists."""
    conn = _conn()
    folder = _tree(tmp_path)
    disk = _disk(conn, tmp_path)
    _walk(conn, disk, 1)
    failing = folder / "Film (2020).mkv" if target == "file" else folder

    from personalscraper.indexer.scanner._walker import _list_dir_entries as real_list

    def _list(dir_abs: str) -> list[Any]:
        return [_FailingStatEntry(e, errno.EIO) if e.path == str(failing) else e for e in real_list(dir_abs)]

    with patch(_LIST_PATCH, side_effect=_list):
        _walk(conn, disk, 2)
    mark_missed_files(conn, disk.id, 2)

    strikes = conn.execute("SELECT filename, miss_strikes FROM media_file").fetchall()
    assert strikes == [("Film (2020).mkv", 0)], f"an entry the walk could not stat is not gone, got {strikes}"


# ---------------------------------------------------------------------------
# A5 — a failed outbox row is retried, within a bound, and counted past it
# ---------------------------------------------------------------------------


def _outbox_move(conn: sqlite3.Connection, disk_id: int, filename: str, *, created_at: int | None = None) -> int:
    """Queue one ``move`` outbox row for *filename* on *disk_id*; returns its id."""
    from personalscraper.indexer.repos import outbox_repo

    row_id = outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {"disk_id": disk_id, "dst_rel_path": "films/Film (2020)", "filename": filename, "size_bytes": 512}
        ),
    )
    if created_at is not None:
        conn.execute("UPDATE index_outbox SET created_at = ? WHERE id = ?", (created_at, row_id))
    return row_id


def _status(conn: sqlite3.Connection, row_id: int) -> str:
    return conn.execute("SELECT status FROM index_outbox WHERE id = ?", (row_id,)).fetchone()[0]


def _drain_once(conn: sqlite3.Connection, outcome: str | None = None) -> None:
    """Drain the outbox, every apply answering *outcome* (``None``: the real apply).

    Only ``"failed"`` or ``"skip"`` may be faked: a faked ``"done"`` leaves the row
    pending and the drain loops on it.
    """
    from personalscraper.indexer.config import IndexerConfig as OutboxConfig
    from personalscraper.indexer.outbox._drain import drain

    if outcome is None:
        drain(conn, OutboxConfig())
        return
    with patch("personalscraper.indexer.outbox._drain._apply_row_with_retry", return_value=outcome):
        drain(conn, OutboxConfig())


def test_a_failed_outbox_row_is_applied_by_a_later_drain(tmp_path: Path) -> None:
    """Defect A5: a row failed on lock contention was terminal; its effect never reached the index."""
    conn = _conn()
    disk = _disk(conn, tmp_path)
    row_id = _outbox_move(conn, disk.id, "Film (2020).mkv")

    _drain_once(conn, "failed")
    assert _status(conn, row_id) == "failed"
    _drain_once(conn)

    assert _status(conn, row_id) == "done", "a failed row inside its retry window is applied by the next drain"


def test_a_failed_row_superseded_by_a_later_one_is_not_replayed(tmp_path: Path) -> None:
    """A retried row must never undo a later event for the same file."""
    from personalscraper.indexer.config import IndexerConfig as OutboxConfig
    from personalscraper.indexer.outbox import _drain
    from personalscraper.indexer.outbox._drain import drain

    conn = _conn()
    disk = _disk(conn, tmp_path)
    old = _outbox_move(conn, disk.id, "Film (2020).mkv")
    _drain_once(conn, "failed")
    # The newer row for the same file was already applied by an earlier drain.
    new = _outbox_move(conn, disk.id, "Film (2020).mkv")
    conn.execute("UPDATE index_outbox SET status = 'done' WHERE id = ?", (new,))

    with patch.object(_drain, "_apply_row_with_retry", wraps=_drain._apply_row_with_retry) as apply:
        drain(conn, OutboxConfig())

    applied = [call.args[1].id for call in apply.call_args_list]
    assert applied == [], f"the superseded row must not be applied after the newer one, got {applied}"
    assert (_status(conn, old), _status(conn, new)) == ("done", "done")


def test_a_failed_row_past_its_retry_window_stays_failed_and_doctor_counts_it(tmp_path: Path) -> None:
    """Past the bound the row is no longer retried, and library-doctor tells the operator."""
    from personalscraper.commands.library.doctor import CheckStatus, _check_index_outbox_failed
    from personalscraper.indexer.outbox._drain import FAILED_RETRY_WINDOW_S

    conn = _conn()
    disk = _disk(conn, tmp_path)
    old = int(time.time()) - FAILED_RETRY_WINDOW_S - 60
    row_id = _outbox_move(conn, disk.id, "Film (2020).mkv", created_at=old)
    _drain_once(conn, "failed")
    _drain_once(conn)

    assert _status(conn, row_id) == "failed"
    check = _check_index_outbox_failed(conn)
    assert check.status is CheckStatus.WARN
    assert check.message.startswith("1 "), check.message


def test_a_busy_store_at_the_failed_row_retry_does_not_stop_the_drain(tmp_path: Path) -> None:
    """The retry pass is best-effort: a locked store there must not keep pending rows from draining."""
    conn = _conn()
    disk = _disk(conn, tmp_path)
    row_id = _outbox_move(conn, disk.id, "Film (2020).mkv")

    with patch(
        "personalscraper.indexer.outbox._drain._requeue_failed_rows",
        side_effect=sqlite3.OperationalError("database is locked"),
    ):
        _drain_once(conn)

    assert _status(conn, row_id) == "done"


def test_doctor_does_not_count_an_old_failed_row_a_later_row_superseded(tmp_path: Path) -> None:
    """A superseded failed row lost nothing: counting it kept the warning up for ever, its detail false."""
    from personalscraper.commands.library.doctor import CheckStatus, _check_index_outbox_failed
    from personalscraper.indexer.outbox._drain import FAILED_RETRY_WINDOW_S

    conn = _conn()
    disk = _disk(conn, tmp_path)
    old = int(time.time()) - FAILED_RETRY_WINDOW_S - 60
    superseded = _outbox_move(conn, disk.id, "Film (2020).mkv", created_at=old)
    lost = _outbox_move(conn, disk.id, "Other (2021).mkv", created_at=old)
    conn.execute("UPDATE index_outbox SET status = 'failed' WHERE id IN (?, ?)", (superseded, lost))
    newer = _outbox_move(conn, disk.id, "Film (2020).mkv")
    conn.execute("UPDATE index_outbox SET status = 'done' WHERE id = ?", (newer,))

    check = _check_index_outbox_failed(conn)
    assert check.status is CheckStatus.WARN
    assert check.message.startswith("1 "), f"only the row whose change is lost counts: {check.message}"

    conn.execute("UPDATE index_outbox SET status = 'done' WHERE id = ?", (lost,))
    assert _check_index_outbox_failed(conn).status is CheckStatus.OK


def test_a_drain_retires_an_old_failed_row_a_later_row_superseded(tmp_path: Path) -> None:
    """The way out of the counted set: past its window too, a superseded failed row is marked done."""
    from personalscraper.indexer.outbox._drain import FAILED_RETRY_WINDOW_S

    conn = _conn()
    disk = _disk(conn, tmp_path)
    old = int(time.time()) - FAILED_RETRY_WINDOW_S - 60
    superseded = _outbox_move(conn, disk.id, "Film (2020).mkv", created_at=old)
    conn.execute("UPDATE index_outbox SET status = 'failed' WHERE id = ?", (superseded,))
    _outbox_move(conn, disk.id, "Film (2020).mkv")
    _drain_once(conn)

    assert _status(conn, superseded) == "done"


def _lost_row(conn: sqlite3.Connection, disk_id: int | None, filename: str, *, op: str = "move") -> int:
    """Queue an *op* row failed past its retry window that nothing supersedes; returns its id."""
    from personalscraper.indexer.outbox._drain import FAILED_RETRY_WINDOW_S
    from personalscraper.indexer.repos import outbox_repo

    payload: dict[str, Any] = {"dst_rel_path": "films/Film (2020)", "filename": filename, "size_bytes": 512}
    if op != "move":
        payload = {"rel_path": "films/Film (2020)", "filename": filename}
    if disk_id is not None:
        payload["disk_id"] = disk_id
    row_id = outbox_repo.insert(conn, source="dispatch", op=op, payload_json=json.dumps(payload))
    conn.execute(
        "UPDATE index_outbox SET status = 'failed', created_at = ? WHERE id = ?",
        (int(time.time()) - FAILED_RETRY_WINDOW_S - 60, row_id),
    )
    conn.commit()
    return row_id


def test_a_completed_walk_of_its_disk_retires_a_lost_outbox_row(tmp_path: Path) -> None:
    """A lost row had no way out: the doctor warned for ever and every drain read an ever-longer tail."""
    from personalscraper.commands.library.doctor import CheckStatus, _check_index_outbox_failed
    from personalscraper.indexer.outbox import _drain
    from personalscraper.indexer.repos import outbox_repo

    mount = tmp_path / "Disk1"
    _tree(mount)
    cfg = _cli_config(tmp_path, [])
    conn = _conn(cfg.indexer.db_path)
    disk = _disk(conn, mount, label="disk1")
    lost = _lost_row(conn, disk.id, "Film (2020).mkv")
    assert _check_index_outbox_failed(conn).status is CheckStatus.WARN
    conn.close()

    def _scan(request: Any) -> Any:
        return real_scan_with(dataclasses.replace(request, config=None))

    with (
        patch(_MERKLE_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_SCANNER_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_GUARD_PATCH, return_value=None),
    ):
        assert _run_index(cfg, _scan) == 0  # the walk of disk1 goes to its end

    conn = _conn(cfg.indexer.db_path)
    assert _status(conn, lost) == "done", "a completed walk re-read the truth: the lost row it covers is retired"
    assert _check_index_outbox_failed(conn).status is CheckStatus.OK
    with patch.object(outbox_repo, "rows_from_id", wraps=outbox_repo.rows_from_id) as tail:
        _drain_once(conn)
    assert tail.call_count == 0, "with no failed row left, the next drain reads no tail"
    assert _drain.lost_failed_rows(conn, int(time.time())) == []


def test_an_aborted_walk_retires_no_lost_outbox_row(tmp_path: Path) -> None:
    """Only a walk that went to its end has re-read the files a lost row was about."""
    mount = tmp_path / "Disk1"
    folder = _tree(mount)
    cfg = _cli_config(tmp_path, [])
    conn = _conn(cfg.indexer.db_path)
    disk = _disk(conn, mount, label="disk1")
    lost = _lost_row(conn, disk.id, "Film (2020).mkv")
    keyless = _lost_row(conn, None, "Other (2021).mkv")
    conn.close()

    def _scan(request: Any) -> Any:
        return real_scan_with(dataclasses.replace(request, config=None))

    with (
        patch(_MERKLE_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_SCANNER_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_GUARD_PATCH, return_value=None),
        patch(_SCANDIR_PATCH, side_effect=_scandir_failing_at(folder, errno.EIO)),
    ):
        assert _run_index(cfg, _scan) == 0

    conn = _conn(cfg.indexer.db_path)
    assert (_status(conn, lost), _status(conn, keyless)) == ("failed", "failed")


def test_a_walk_started_before_a_lost_row_was_written_does_not_retire_it(tmp_path: Path) -> None:
    """A walk that began before the row was written may have read the file before its change."""
    from personalscraper.indexer.outbox._drain import retire_lost_rows

    conn = _conn()
    disk = _disk(conn, tmp_path)
    lost = _lost_row(conn, disk.id, "Film (2020).mkv")
    other = _lost_row(conn, disk.id + 1, "Film (2020).mkv")
    written = conn.execute("SELECT created_at FROM index_outbox WHERE id = ?", (lost,)).fetchone()[0]

    assert retire_lost_rows(conn, {disk.id}, walk_started_at=written) == 0
    assert _status(conn, lost) == "failed"
    assert retire_lost_rows(conn, {disk.id}, walk_started_at=written + 1) == 1
    assert (_status(conn, lost), _status(conn, other)) == ("done", "failed"), "another disk's row stays lost"


def test_doctor_reads_a_locked_store_as_unread_not_as_a_missing_table(tmp_path: Path) -> None:
    """Every OperationalError answered « table missing », a busy store included."""
    from personalscraper.commands.library.doctor import CheckStatus, _check_index_outbox_failed

    conn = _conn()
    with patch(
        "personalscraper.indexer.outbox._drain.lost_failed_rows",
        side_effect=sqlite3.OperationalError("database is locked"),
    ):
        check = _check_index_outbox_failed(conn)
    assert check.status is CheckStatus.WARN
    assert "missing" not in check.message and "database is locked" in check.message, check.message

    bare = sqlite3.connect(":memory:")
    assert _check_index_outbox_failed(bare).status is CheckStatus.SKIP


def _two_disk_config(tmp_path: Path) -> tuple[Any, DiskRow]:
    """A store with two disks, each holding one film; returns the config and disk1."""
    cfg = _cli_config(tmp_path, [])
    conn = _conn(cfg.indexer.db_path)
    disks = []
    for label in ("disk1", "disk2"):
        mount = tmp_path / label
        _tree(mount)
        disks.append(_disk(conn, mount, label=label))
    conn.close()
    return cfg, disks[0]


def _index(cfg: Any, *extra: str) -> None:
    def _scan(request: Any) -> Any:
        return real_scan_with(dataclasses.replace(request, config=None))

    with (
        patch(_MERKLE_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_SCANNER_VERIFY_PATCH, return_value=_VERIFIED),
        patch(_GUARD_PATCH, return_value=None),
    ):
        assert _run_index(cfg, _scan, *extra) == 0


def test_a_disk_filtered_run_does_not_retire_a_lost_row_naming_no_disk(tmp_path: Path) -> None:
    """A row naming no disk may concern a disk no walk read: no walk retires it."""
    from personalscraper.commands.library.doctor import CheckStatus, _check_index_outbox_failed

    cfg, _ = _two_disk_config(tmp_path)
    conn = _conn(cfg.indexer.db_path)
    keyless = _lost_row(conn, None, "Film (2020).mkv")
    conn.close()

    _index(cfg, "--disk", "disk1")

    conn = _conn(cfg.indexer.db_path)
    assert _status(conn, keyless) == "failed"
    assert _check_index_outbox_failed(conn).status is CheckStatus.WARN


def test_a_completed_walk_does_not_retire_a_lost_trailer_row(tmp_path: Path) -> None:
    """A full walk never writes ``trailer_found``: retiring that row cleared the alert while the change was lost."""
    from personalscraper.commands.library.doctor import CheckStatus, _check_index_outbox_failed

    cfg, disk1 = _two_disk_config(tmp_path)
    conn = _conn(cfg.indexer.db_path)
    trailer = _lost_row(conn, disk1.id, "Film (2020)-trailer.mkv", op="trailer_download")
    conn.close()

    _index(cfg)

    conn = _conn(cfg.indexer.db_path)
    assert _status(conn, trailer) == "failed"
    assert _check_index_outbox_failed(conn).status is CheckStatus.WARN


def test_doctor_does_not_count_a_failed_row_still_inside_its_retry_window(tmp_path: Path) -> None:
    """A failed row the next drain still retries lost nothing yet: the doctor does not count it."""
    from personalscraper.commands.library.doctor import CheckStatus, _check_index_outbox_failed

    conn = _conn()
    disk = _disk(conn, tmp_path)
    row_id = _outbox_move(conn, disk.id, "Film (2020).mkv")
    _drain_once(conn, "failed")

    assert _status(conn, row_id) == "failed"
    assert _check_index_outbox_failed(conn).status is CheckStatus.OK
