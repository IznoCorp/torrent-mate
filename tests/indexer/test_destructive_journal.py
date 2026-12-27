"""Unit tests for the §7 append-only destructive-op journal (Star City)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from personalscraper.core.app_store import ensure_app_schema
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INDEX_ONLY_DETAIL,
    INTENT_PREFIX,
    NOTHING_DESTROYED_PREFIX,
    OP_DELETE,
    OP_METADATA_REFRESH,
    OP_OVERWRITE,
    journal_reachable,
    list_recent,
    read_page,
    record_destruction,
    with_rewritten,
)


def _db(tmp_path: Path) -> Path:
    """Create a migrated app.db (where the journal lives, k9 P17a) and return its path."""
    db_path = tmp_path / "app.db"
    ensure_app_schema(db_path)
    return db_path


def test_record_and_list_round_trip(tmp_path: Path) -> None:
    """A recorded op is readable back, newest first."""
    db_path = _db(tmp_path)
    record_destruction(
        db_path, op=OP_OVERWRITE, path="/disk/Ferrari (2023)", actor="dispatch", detail="REPLACE film", run_uid="r1"
    )
    record_destruction(db_path, op=OP_DELETE, path="/disk/.actors", actor="disk-clean", detail="Nettoyage")

    rows = list_recent(db_path)
    assert len(rows) == 2
    # Newest first.
    assert rows[0]["op"] == OP_DELETE
    assert rows[0]["actor"] == "disk-clean"
    assert rows[1]["op"] == OP_OVERWRITE
    assert rows[1]["path"] == "/disk/Ferrari (2023)"
    assert rows[1]["run_uid"] == "r1"


def test_record_is_fail_soft_on_missing_table(tmp_path: Path) -> None:
    """A DB without the table never raises — the destruction it records must proceed."""
    db_path = tmp_path / "empty.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE unrelated (x INTEGER)")
    conn.commit()
    conn.close()
    # Must not raise.
    record_destruction(db_path, op=OP_DELETE, path="/x", actor="dispatch")
    assert list_recent(db_path) == []


def test_append_only_accumulates(tmp_path: Path) -> None:
    """Every record adds a row — nothing is overwritten (append-only)."""
    db_path = _db(tmp_path)
    for i in range(5):
        record_destruction(db_path, op=OP_DELETE, path=f"/disk/item{i}", actor="disk-clean")
    assert len(list_recent(db_path)) == 5


def test_journal_reachable_on_a_migrated_library(tmp_path: Path) -> None:
    """A library holding the table answers the probe."""
    assert journal_reachable(_db(tmp_path))


def test_journal_unreachable_when_the_library_is_absent(tmp_path: Path) -> None:
    """No file: the probe says no, and creates none."""
    absent = tmp_path / "absent.db"

    assert not journal_reachable(absent)
    assert not absent.exists()


def test_journal_unreachable_without_the_table(tmp_path: Path) -> None:
    """A database without ``destructive_op`` could not trace a destruction."""
    db_path = tmp_path / "other.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE unrelated (x INTEGER)")
    conn.commit()
    conn.close()

    assert not journal_reachable(db_path)


def test_served_journal_shows_one_line_for_one_overwrite(tmp_path: Path) -> None:
    """An overwrite journaled as an intent then its closing row is served as ONE line (row 645, 1b)."""
    db_path = _db(tmp_path)
    record_destruction(db_path, op=OP_OVERWRITE, path="/disk/Dune", actor="dispatch", detail=f"{INTENT_PREFIX}x")
    record_destruction(db_path, op=OP_OVERWRITE, path="/disk/Dune", actor="dispatch", detail="x")

    total, rows = read_page(db_path, limit=10, offset=0)

    assert total == 1
    assert [(r.op, r.path) for r in rows] == [(OP_OVERWRITE, "/disk/Dune")]


def test_served_journal_shows_no_line_for_a_failed_overwrite(tmp_path: Path) -> None:
    """An intent closed by a ``failed:`` row destroyed nothing: neither row is served."""
    db_path = _db(tmp_path)
    record_destruction(db_path, op=OP_OVERWRITE, path="/disk/Dune", actor="dispatch", detail=f"{INTENT_PREFIX}x")
    record_destruction(db_path, op=OP_OVERWRITE, path="/disk/Dune", actor="dispatch", detail=f"{FAILED_PREFIX}x")

    assert read_page(db_path, limit=10, offset=0) == (0, ())


def test_served_journal_shows_an_open_intent(tmp_path: Path) -> None:
    """An intent no row closed (the process stopped mid-act) is served."""
    db_path = _db(tmp_path)
    record_destruction(db_path, op=OP_OVERWRITE, path="/disk/Dune", actor="dispatch", detail=f"{INTENT_PREFIX}x")
    record_destruction(db_path, op=OP_DELETE, path="/disk/Other", actor="dispatch", detail="y")

    total, rows = read_page(db_path, limit=10, offset=0)

    assert total == 2
    assert {(r.op, r.path) for r in rows} == {(OP_OVERWRITE, "/disk/Dune"), (OP_DELETE, "/disk/Other")}


def test_a_later_intent_does_not_close_an_open_one(tmp_path: Path) -> None:
    """Two intents on one path with no closing row: both acts stopped mid-way, both are served."""
    db_path = _db(tmp_path)
    for _ in range(2):
        record_destruction(db_path, op=OP_OVERWRITE, path="/disk/Dune", actor="dispatch", detail=f"{INTENT_PREFIX}x")

    assert read_page(db_path, limit=10, offset=0)[0] == 2


def test_served_journal_shows_no_line_for_an_act_that_destroyed_nothing(tmp_path: Path) -> None:
    """An intent closed by a ``nothing destroyed:`` row is served as no line."""
    db_path = _db(tmp_path)
    record_destruction(db_path, op=OP_OVERWRITE, path="/disk/Show", actor="dispatch", detail=f"{INTENT_PREFIX}x")
    record_destruction(
        db_path, op=OP_OVERWRITE, path="/disk/Show", actor="dispatch", detail=f"{NOTHING_DESTROYED_PREFIX}x"
    )

    assert read_page(db_path, limit=10, offset=0) == (0, ())


def test_a_later_act_does_not_close_an_earlier_abandoned_intent(tmp_path: Path) -> None:
    """A run stopped mid-act, then the next run's act on the same path: both are served (row 645, finding 1)."""
    db_path = _db(tmp_path)
    for detail in (f"{INTENT_PREFIX}run1", f"{INTENT_PREFIX}run2", "run2"):
        record_destruction(db_path, op=OP_OVERWRITE, path="/disk/Show", actor="dispatch", detail=detail)

    total, rows = read_page(db_path, limit=10, offset=0)

    assert total == 2
    assert len(rows) == 2


def test_a_later_failure_does_not_close_an_earlier_abandoned_intent(tmp_path: Path) -> None:
    """A run stopped mid-act, then the next run's failed act on the same path: the stopped one is served."""
    db_path = _db(tmp_path)
    for detail in (f"{INTENT_PREFIX}run1", f"{INTENT_PREFIX}run2", f"{FAILED_PREFIX}run2"):
        record_destruction(db_path, op=OP_OVERWRITE, path="/disk/Show", actor="dispatch", detail=detail)

    total, rows = read_page(db_path, limit=10, offset=0)

    assert total == 1
    assert [r.path for r in rows] == ["/disk/Show"]


def test_one_deletion_is_one_line_when_its_index_record_was_journaled_too(tmp_path: Path) -> None:
    """Metropolis, deleted once, read as two: its folder, then its index record in the same second."""
    db_path = _db(tmp_path)
    record_destruction(db_path, op=OP_DELETE, path="/disk/Metropolis (1927)", actor="web:one", detail="x")
    record_destruction(db_path, op=OP_DELETE, path="index:media_item/8", actor="web:one")

    total, rows = read_page(db_path, limit=10, offset=0)

    assert (total, [row.path for row in rows]) == (1, ["/disk/Metropolis (1927)"])


def test_an_index_record_removed_alone_keeps_its_line(tmp_path: Path) -> None:
    """A record whose folder was already gone is a deletion of its own, whatever was deleted just before it."""
    db_path = _db(tmp_path)
    record_destruction(db_path, op=OP_DELETE, path="/disk/Metropolis (1927)", actor="web:one", detail="x")
    record_destruction(db_path, op=OP_DELETE, path="index:media_item/9", actor="web:one", detail=INDEX_ONLY_DETAIL)
    record_destruction(db_path, op=OP_DELETE, path="/disk/Other", actor="web:one", detail="x")
    record_destruction(db_path, op=OP_DELETE, path="index:media_item/10", actor="maintenance")

    total, rows = read_page(db_path, limit=10, offset=0)

    assert total == 4
    assert [row.removed for row in rows] == ["index-duplicate", None, "index", None]


def test_journal_unreachable_when_it_cannot_be_written(tmp_path: Path) -> None:
    """A journal that answers a read but refuses a write could not trace a destruction (row 800).

    The probe read one row and said yes; the intent row then failed in silence, and the act went on
    untraced.
    """
    db_path = _db(tmp_path)
    record_destruction(db_path, op=OP_DELETE, path="/disk/a", actor="dispatch")
    sidecars = [db_path, *(db_path.with_name(db_path.name + suffix) for suffix in ("-wal", "-shm"))]
    for file in sidecars:
        if file.exists():
            file.chmod(0o444)
    try:
        assert not journal_reachable(db_path)
    finally:
        for file in sidecars:
            if file.exists():
                file.chmod(0o644)
    assert [row["path"] for row in list_recent(db_path)] == ["/disk/a"]


def test_the_probe_of_a_writable_journal_leaves_no_row(tmp_path: Path) -> None:
    """The write the probe tries is taken back: the journal holds what it held."""
    db_path = _db(tmp_path)

    assert journal_reachable(db_path)
    assert list_recent(db_path) == []


def test_a_journal_another_writer_holds_this_instant_is_reachable(tmp_path: Path) -> None:
    """A store busy with another writer takes writes: the probe answers reachable, never « unwritable »."""
    db_path = _db(tmp_path)
    holder = sqlite3.connect(db_path, timeout=0)
    try:
        holder.execute("BEGIN IMMEDIATE")

        assert journal_reachable(db_path)
    finally:
        holder.rollback()
        holder.close()


def test_a_refresh_says_what_it_wrote_over_and_an_older_folder_row_says_nothing(tmp_path: Path) -> None:
    """The row of a file is its own record; a folder's says the kinds, and one older than the record names none."""
    db_path = _db(tmp_path)
    for path, detail in (
        ("/disk/Primer (2004)/Primer.nfo", "NFO regenerated"),
        ("/disk/Silo (2023)", with_rewritten("merge", {"artwork", "nfo"})),
        ("/disk/Silo (2023)", "merge"),
    ):
        record_destruction(db_path, op=OP_METADATA_REFRESH, path=path, actor="dispatch", detail=detail)
    record_destruction(db_path, op=OP_DELETE, path="/disk/A.nfo", actor="web")

    _total, entries = read_page(db_path, limit=9, offset=0)

    assert [entry.rewritten for entry in entries] == [None, None, ("nfo", "artwork"), ("nfo",)]
