"""SQLite never opens a file of v0's folder: a private copy of each store and its ``-wal`` is read."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import sqlite3
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.app.reprise.plan import Table, plan_reprise
from personalscraper.app.reprise.refusals import Refusal, RepriseRefused
from tests.unit.app.reprise.conftest import World
from tests.unit.app.reprise.world import V0, V0_TIME, media_ref


def _every_file(folder: Path) -> dict[str, tuple[int, str]]:
    """Size and sum of every file of a folder, SQLite's side files included.

    Args:
        folder: The folder.

    Returns:
        Name to (size, sha256).
    """
    return {
        path.name: (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
        for path in sorted(folder.iterdir())
    }


def _writer(store: Path) -> sqlite3.Connection:
    """A writer of a store in WAL mode, whose commits stay in the ``-wal`` while it is open.

    Args:
        store: The store.

    Returns:
        The open connection.
    """
    conn = sqlite3.connect(store, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    return conn


def _follow_through(writer: sqlite3.Connection, title: str, tvdb: int) -> None:
    """Add a follow through a writer.

    Args:
        writer: A writer of ``acquire.db``.
        title: Its title.
        tvdb: Its TVDB id.
    """
    writer.execute(
        "INSERT INTO followed_series (title, media_ref_json, kind, active, added_at) VALUES (?, ?, 'show', 1, ?)",
        (title, media_ref(tvdb=tvdb), V0_TIME),
    )


def _close_in_wal(v0: V0) -> None:
    """Leave v0's two stores in WAL mode as their last writer closing them does: no side file.

    Args:
        v0: The folder.
    """
    for store in (v0.acquire, v0.library):
        _writer(store).close()
        for side in ("-wal", "-shm"):
            store.with_name(store.name + side).unlink(missing_ok=True)


def _follows(world: World) -> list[str]:
    """The follows a run reads.

    Args:
        world: The world.

    Returns:
        Their labels.
    """
    return [line.label for line in plan_reprise(world.config, world.v0.root).lines if line.table is Table.FOLLOWS]


def test_a_wal_store_its_writer_closed(ready: World) -> None:
    """Read, and no ``-wal`` nor ``-shm`` appears beside it."""
    ready.v0.follow("Closed", media_ref(tvdb=1))
    _close_in_wal(ready.v0)
    before = _every_file(ready.v0.root)

    assert _follows(ready) == ["Closed"]
    assert _every_file(ready.v0.root) == before


def test_a_wal_store_with_a_live_writer(ready: World) -> None:
    """What it committed is read, from the ``-wal``; its ``-shm`` is not written."""
    writers = [_writer(ready.v0.acquire), _writer(ready.v0.library)]
    try:
        _follow_through(writers[0], "In The Wal", 1)
        before = _every_file(ready.v0.root)

        assert _follows(ready) == ["In The Wal"]
        assert _every_file(ready.v0.root) == before
    finally:
        for writer in writers:
            writer.close()


def test_a_wal_left_by_a_killed_writer_with_no_shm(ready: World) -> None:
    """The ``-wal``'s commits are read and it stays as it is: nothing recovers it into the store."""
    wal = ready.v0.acquire.with_name("acquire.db-wal")
    writer = _writer(ready.v0.acquire)
    _follow_through(writer, "In The Wal", 1)
    left = (ready.v0.acquire.read_bytes(), wal.read_bytes())
    writer.close()
    ready.v0.acquire.write_bytes(left[0])
    wal.write_bytes(left[1])
    ready.v0.acquire.with_name("acquire.db-shm").unlink(missing_ok=True)
    before = _every_file(ready.v0.root)
    assert before["acquire.db-wal"][0] > 0

    assert _follows(ready) == ["In The Wal"]
    assert _every_file(ready.v0.root) == before


def test_a_schema_refusal_writes_nothing_either(tmp_path: Path, ready: World) -> None:
    """The version is read on the copy too."""
    other = V0(tmp_path / "other", acquire_schema=23)
    _close_in_wal(other)
    before = _every_file(other.root)

    with pytest.raises(RepriseRefused) as caught:
        plan_reprise(ready.config, other.root)

    assert caught.value.code is Refusal.SOURCE_SCHEMA
    assert _every_file(other.root) == before


def _after_the_store_is_copied(monkeypatch: pytest.MonkeyPatch, store: Path, act: Callable[[Path], None]) -> None:
    """Have something happen once a store is copied, before its ``-wal`` is.

    Args:
        monkeypatch: The test's patcher.
        store: The store of v0.
        act: What happens, given the copy.
    """
    copyfile = shutil.copyfile

    def copy_then_act(source: Path, target: Path) -> None:
        copyfile(source, target)
        if Path(source) == store:
            act(Path(target))

    monkeypatch.setattr("personalscraper.app.reprise.source.shutil.copyfile", copy_then_act)


@pytest.mark.parametrize("move", ["store touched", "wal appears", "wal grows", "wal goes"])
def test_a_source_that_moves_during_the_copy_is_refused(
    ready: World, monkeypatch: pytest.MonkeyPatch, move: str
) -> None:
    """A copy taken across a write is no state v0 ever had."""
    store = ready.v0.acquire
    wal = store.with_name("acquire.db-wal")
    writer = _writer(store)
    if move in ("store touched", "wal appears"):
        writer.close()
    else:
        _follow_through(writer, "Before", 1)

    def act(_copy: Path) -> None:
        if move == "store touched":
            os.utime(store, ns=(store.stat().st_atime_ns, store.stat().st_mtime_ns + 1_000_000))
        elif move == "wal appears":
            wal.write_bytes(b"\x00" * 32)
        elif move == "wal grows":
            _follow_through(writer, "During", 2)
        else:
            writer.close()

    _after_the_store_is_copied(monkeypatch, store, act)
    try:
        with pytest.raises(RepriseRefused) as caught:
            plan_reprise(ready.config, ready.v0.root)
    finally:
        writer.close()

    assert caught.value.code is Refusal.SOURCE_MOVED
    assert caught.value.params["path"] == str(store)


@pytest.mark.parametrize("schema", [24, 23])
def test_the_copies_are_private_and_gone_after_the_run(
    tmp_path: Path, ready: World, monkeypatch: pytest.MonkeyPatch, schema: int
) -> None:
    """A folder only its owner reads, deleted whether the run reads v0 or refuses it."""
    v0 = V0(tmp_path / "other", acquire_schema=schema)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    modes: list[tuple[Path, int]] = []
    _after_the_store_is_copied(
        monkeypatch,
        v0.acquire,
        lambda copy: modes.append((copy.parent.parent, stat.S_IMODE(copy.parent.stat().st_mode))),
    )

    if schema == 24:
        plan_reprise(ready.config, v0.root)
    else:
        with pytest.raises(RepriseRefused):
            plan_reprise(ready.config, v0.root)

    assert modes == [(scratch, 0o700)]
    assert list(scratch.iterdir()) == []


def test_a_copy_that_fails_is_refused(tmp_path: Path, ready: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without its ``-wal`` a store reads as it was before the commits the ``-wal`` holds."""
    writer = _writer(ready.v0.acquire)
    _follow_through(writer, "In The Wal", 1)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    copyfile = shutil.copyfile

    def full_disk(source: Path, target: Path) -> None:
        if Path(source).name == "acquire.db-wal":
            raise OSError(errno.ENOSPC, "No space left on device")
        copyfile(source, target)

    monkeypatch.setattr("personalscraper.app.reprise.source.shutil.copyfile", full_disk)
    try:
        with pytest.raises(RepriseRefused) as caught:
            plan_reprise(ready.config, ready.v0.root)
    finally:
        writer.close()

    assert caught.value.code is Refusal.SOURCE_UNREADABLE
    assert list(scratch.iterdir()) == []
