"""A store is checked once per process and per file as it stands; later openings only connect."""

from __future__ import annotations

import contextlib
import multiprocessing
import os
import shutil
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.acquire.errors import AcquireCorruptError
from personalscraper.acquire.store import ConcreteAcquireStore, open_acquire_db
from personalscraper.app.store.store import AppStore
from personalscraper.core.sqlite import _open
from personalscraper.core.sqlite._read_only import connect_read_only


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Path]]:
    """Record each integrity check run.

    Args:
        monkeypatch: pytest's.

    Yields:
        The path of each checked file.
    """
    ran: list[Path] = []
    real = _open._quarantine_if_corrupt

    def _spy(path: Path, **kwargs: object) -> Path | None:
        """Record, then check.

        Args:
            path: The file.
            **kwargs: The check's own.

        Returns:
            What the check returns.
        """
        ran.append(path)
        return real(path, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(_open, "_quarantine_if_corrupt", _spy)
    yield ran


def _acquire(db: Path) -> None:
    """Open and close the acquire store.

    Args:
        db: Its file.
    """
    with closing(ConcreteAcquireStore(db)) as store:
        store.follow.list_all()


def _app(db: Path) -> None:
    """Open and close the app store.

    Args:
        db: Its file.
    """
    with closing(AppStore(db)) as store:
        _ = store.accounts


def _catalogue(db: Path) -> None:
    """Open and close the catalogue store.

    Args:
        db: Its file.
    """
    with closing(CatalogueStore(db)) as store:
        store.fetched_at("tvdb", "1")


@pytest.mark.parametrize("opened", [_acquire, _app, _catalogue])
def test_later_openings_of_a_checked_file_run_no_check(opened: object, tmp_path: Path, checks: list[Path]) -> None:
    """Ten openings after the first run no integrity check."""
    db = tmp_path / "store.db"
    opened(db)  # type: ignore[operator]
    for _ in range(10):
        opened(db)  # type: ignore[operator]

    assert checks == []


def test_a_replaced_file_is_checked_again(tmp_path: Path, checks: list[Path]) -> None:
    """A file put in the place of the checked one is another file."""
    db = tmp_path / "acquire.db"
    _acquire(db)
    copy = tmp_path / "copy.db"
    shutil.copyfile(db, copy)
    os.replace(copy, db)

    _acquire(db)
    _acquire(db)

    assert checks == [db]


def test_a_deleted_file_is_built_and_migrated_again(tmp_path: Path) -> None:
    """A store deleted under a running process is made whole at the next opening."""
    db = tmp_path / "acquire.db"
    _acquire(db)
    db.unlink()

    _acquire(db)

    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] > 0


def test_a_file_overwritten_with_garbage_is_refused_and_quarantined(tmp_path: Path) -> None:
    """The same inode, no longer a database: the opening refuses it and moves it aside, as ever."""
    db = tmp_path / "acquire.db"
    _acquire(db)
    for sidecar in (Path(f"{db}-wal"), Path(f"{db}-shm")):
        sidecar.unlink(missing_ok=True)
    db.write_bytes(b"not a database at all " * 500)

    with pytest.raises(AcquireCorruptError):
        _acquire(db)

    assert list(tmp_path.glob("acquire.db.corrupt-*"))
    with pytest.raises(AcquireCorruptError):
        _acquire(db)
    assert not db.exists()


def test_threads_opening_first_at_once_check_once(tmp_path: Path, checks: list[Path]) -> None:
    """The second waits for the first's check instead of running its own."""
    db = tmp_path / "acquire.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
    barrier = threading.Barrier(8)
    failed: list[BaseException] = []

    def _open_one() -> None:
        """Open with the others."""
        barrier.wait()
        try:
            _acquire(db)
        except BaseException as exc:  # noqa: BLE001 — reported by the test
            failed.append(exc)

    threads = [threading.Thread(target=_open_one) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert failed == []
    assert checks == [db]


def _child(db: str) -> None:
    """Open in another process.

    Args:
        db: The store's file.
    """
    _acquire(Path(db))


def test_processes_opening_a_new_store_at_once_all_succeed(tmp_path: Path) -> None:
    """The cross-process lock still serialises the first openings."""
    db = tmp_path / "acquire.db"
    context = multiprocessing.get_context("spawn")
    children = [context.Process(target=_child, args=(str(db),)) for _ in range(3)]
    for child in children:
        child.start()
    for child in children:
        child.join(60)

    assert [child.exitcode for child in children] == [0, 0, 0]


def test_a_forked_child_checks_for_itself(tmp_path: Path, checks: list[Path]) -> None:
    """What the parent checked is not what the child checked."""
    db = tmp_path / "acquire.db"
    _acquire(db)
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:  # pragma: no cover — the child reports through the pipe
        try:
            checks.clear()
            _acquire(db)
            os.write(write, str(len(checks)).encode())
        finally:
            os._exit(0)
    os.close(write)
    with os.fdopen(read) as pipe:
        said = pipe.read()
    os.waitpid(pid, 0)

    assert said == "1"


def _damage(db: Path, table: str) -> None:
    """Overwrite a table's root page in place, the file staying the same one.

    Args:
        db: The store's file, no connection left on it.
        table: The table to damage.
    """
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
    with db.open("r+b") as raw:
        raw.seek((root - 1) * size)
        raw.write(b"\xa5" * size)


def _fetch(conn: sqlite3.Connection) -> None:
    """Read with ``fetchall``.

    Args:
        conn: The connection.
    """
    conn.execute("SELECT * FROM wanted").fetchall()


def _iterate(conn: sqlite3.Connection) -> None:
    """Read by iterating a cursor.

    Args:
        conn: The connection.
    """
    list(conn.cursor().execute("SELECT * FROM wanted"))


@pytest.mark.parametrize("read", [_fetch, _iterate])
@pytest.mark.parametrize("opener", [open_acquire_db, connect_read_only])
def test_damage_a_reader_swallows_is_refused_at_the_next_opening(
    opener: Callable[[Path], sqlite3.Connection], read: Callable[[sqlite3.Connection], None], tmp_path: Path
) -> None:
    """A page damaged in place, its error caught and dropped: the next opening checks, quarantines and refuses."""
    db = tmp_path / "acquire.db"
    _acquire(db)
    _damage(db, "wanted")

    with closing(opener(db)) as conn, contextlib.suppress(Exception):
        read(conn)

    with pytest.raises(AcquireCorruptError):
        _acquire(db)
    assert list(tmp_path.glob("acquire.db.corrupt-*"))
