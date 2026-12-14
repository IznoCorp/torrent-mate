"""The engine writes the three tables of ``app.db`` alone, and the history reads them (k9 P17a, DESIGN § 2.6).

Red-first lines of PLAN P17:

- a run, a decision and a destruction written by the engine alone, with ``personalscraper.app`` never
  imported, are read by the history;
- ``app.db`` held by another process delays a journal line and loses none;
- a store below the baseline is refused by the writer and left unchanged (k9 P17b), a store newer than the
  code is refused.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from personalscraper.core import app_store
from personalscraper.core.app_store import AppStoreUnavailable, connect_for_write, ensure_app_schema
from personalscraper.core.sqlite import SqliteSchemaNewerError, apply_migrations
from tests._store_chains import APP_CHAIN, chain_upto

# The child process writes with the engine's three writers only, then reports which modules it loaded.
_ENGINE_ONLY = textwrap.dedent(
    """
    import json, sys
    from pathlib import Path

    from personalscraper.indexer.destructive_journal import record_destruction
    from personalscraper.pipeline_history import PipelineRunWriter
    from personalscraper.scraper.decision_writer import DecisionWriter

    db = Path(sys.argv[1])
    PipelineRunWriter(db).insert("run-engine", trigger="cli", dry_run=False, pid=1)
    PipelineRunWriter(db).finalize("run-engine", "success")
    DecisionWriter(db).upsert("/staging/Engine (2020)", "movie", "Engine", 2020, "ambiguous", "[]", "run-engine")
    record_destruction(db, op="delete", path="/disk/Engine (2020)", actor="engine", run_uid="run-engine")
    print(json.dumps(sorted(name for name in sys.modules if name.startswith("personalscraper.app."))))
    """
)


def test_the_three_writes_of_the_engine_alone_are_read_by_the_history(tmp_path: Path) -> None:
    """A process that never imports ``personalscraper.app`` creates ``app.db`` and writes the three tables."""
    db = tmp_path / "app.db"

    done = subprocess.run(  # noqa: S603 — fixed interpreter and script
        [sys.executable, "-c", _ENGINE_ONLY, str(db)],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PERSONALSCRAPER_ENV": "prod"},
        timeout=120,
    )

    assert json.loads(done.stdout.strip().splitlines()[-1]) == [], "the engine loaded the application layer"
    # The history is read by the application's reader, here in the test process.
    from personalscraper.app.history.run_reader import RunHistoryIndex  # noqa: PLC0415 — after the child ran

    with RunHistoryIndex(db).reader() as reader:
        assert reader.run_outcome("run-engine") == "success"
    # The decision and the destruction too: the application's own reads, never a SELECT of the test's.
    from personalscraper.app.tunnels.decisions import DecisionRecords  # noqa: PLC0415 — after the child ran
    from personalscraper.indexer.destructive_journal import list_recent  # noqa: PLC0415

    decision = DecisionRecords(db).of_folder("/staging/Engine (2020)")
    assert decision is not None and (decision.status, decision.extracted_title) == ("pending", "Engine")
    assert [(row["op"], row["path"], row["actor"], row["run_uid"]) for row in list_recent(db)] == [
        ("delete", "/disk/Engine (2020)", "engine", "run-engine")
    ]


def test_a_store_held_by_another_process_delays_a_journal_line_and_loses_none(tmp_path: Path) -> None:
    """The write waits for the holder's lock (busy_timeout) and lands once it is released."""
    from personalscraper.indexer.destructive_journal import list_recent, record_destruction  # noqa: PLC0415

    db = tmp_path / "app.db"
    ensure_app_schema(db)
    holder = sqlite3.connect(db, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN EXCLUSIVE")
    started = time.monotonic()

    def release() -> None:
        time.sleep(0.6)
        holder.execute("ROLLBACK")

    threading.Thread(target=release).start()
    record_destruction(db, op="delete", path="/disk/Held (2021)", actor="engine")
    waited = time.monotonic() - started
    holder.close()

    assert waited >= 0.5, "the write did not wait for the lock"
    assert [row["path"] for row in list_recent(db)] == ["/disk/Held (2021)"]


# The child holds the store's migration lock for a while, then lets go: a second process at work on the file.
_LOCK_HOLDER = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path

    from personalscraper.core.sqlite import db_lock

    with db_lock(Path(sys.argv[1])):
        print("held", flush=True)
        time.sleep(float(sys.argv[2]))
    """
)


def test_a_migration_lock_held_past_its_timeout_by_another_process_delays_the_line_and_loses_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real second process holds ``db_lock`` longer than the writer's wait for it: the line still lands."""
    from personalscraper.indexer.destructive_journal import list_recent, record_destruction  # noqa: PLC0415

    db = tmp_path / "app.db"
    monkeypatch.setattr(app_store, "_MIGRATION_LOCK_TIMEOUT_S", 0.3)
    monkeypatch.setattr(app_store, "_RETRY_PAUSE_S", 0.05)
    holder = subprocess.Popen(  # noqa: S603 — fixed interpreter and script
        [sys.executable, "-c", _LOCK_HOLDER, str(db), "2.0"], stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        started = time.monotonic()
        record_destruction(db, op="delete", path="/disk/Waited (2022)", actor="engine")
        waited = time.monotonic() - started
    finally:
        holder.wait(timeout=30)

    assert waited >= 1.0, "the write did not wait for the other process"
    assert [row["path"] for row in list_recent(db)] == ["/disk/Waited (2022)"]


def test_a_transient_failure_to_ensure_does_not_disable_the_writes_of_the_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store that fails to ensure once (an I/O error) is tried again by the next write, not refused for good."""
    from personalscraper.indexer.destructive_journal import list_recent, record_destruction  # noqa: PLC0415

    db = tmp_path / "app.db"
    real = app_store.ensure_app_schema
    failures = [sqlite3.OperationalError("disk I/O error")]

    def flaky(path: Path) -> None:
        """Fail once, then ensure for real.

        Args:
            path: The store.
        """
        if failures:
            raise failures.pop()
        real(path)

    monkeypatch.setattr(app_store, "_ENSURE_BUDGET_S", 0.0)
    monkeypatch.setattr(app_store, "ensure_app_schema", flaky)
    record_destruction(db, op="delete", path="/disk/Lost (2022)", actor="engine")
    record_destruction(db, op="delete", path="/disk/Kept (2022)", actor="engine")

    assert [row["path"] for row in list_recent(db)] == ["/disk/Kept (2022)"]


def test_the_journal_is_not_reachable_for_a_store_the_writer_refuses(tmp_path: Path) -> None:
    """A store newer than the code answers a read but takes no write: the guard before a destruction says no."""
    from personalscraper.indexer.destructive_journal import journal_reachable  # noqa: PLC0415

    db = tmp_path / "app.db"
    ensure_app_schema(db)
    assert journal_reachable(db) is True
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version = 99")
    conn.commit()
    conn.close()
    app_store._AT_HEAD.discard(db)  # noqa: SLF001 — a fresh process has probed nothing

    assert journal_reachable(db) is False
    with pytest.raises(AppStoreUnavailable):
        connect_for_write(db)


def _shape(db: Path) -> tuple[int, list[tuple[str, str]]]:
    """Read a store's version and its objects, whatever the journal mode left in its header.

    Args:
        db: The store file.

    Returns:
        ``(user_version, [(type, name), ...])``.
    """
    conn = sqlite3.connect(db)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        return version, conn.execute("SELECT type, name FROM sqlite_master ORDER BY name").fetchall()
    finally:
        conn.close()


def test_a_store_below_the_baseline_is_refused_by_the_writer_and_left_unchanged(tmp_path: Path) -> None:
    """A store the old chain left at 26 is below the baseline (28): the engine writes nothing and says why.

    The application's stores are rebuilt or migrated by their owner before this code runs on them (k9 P17b);
    a journal line must never half-write one.
    """
    db = tmp_path / "app.db"
    conn = sqlite3.connect(db)
    apply_migrations(conn, chain_upto(APP_CHAIN, 26, tmp_path / "old"))
    conn.close()
    before = _shape(db)
    app_store._AT_HEAD.discard(db)  # noqa: SLF001 — a fresh process has probed nothing
    app_store._REFUSED.discard(db)  # noqa: SLF001

    with pytest.raises(AppStoreUnavailable):
        connect_for_write(db)

    assert _shape(db) == before
    assert not list(tmp_path.glob("*.bak"))


def test_a_store_newer_than_the_code_is_refused_untouched(tmp_path: Path) -> None:
    """A store at 24 above no script... here: above the head, the writer refuses and writes nothing."""
    db = tmp_path / "app.db"
    ensure_app_schema(db)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version = 999")
    conn.commit()
    conn.close()
    before = db.read_bytes()
    app_store._AT_HEAD.discard(db)  # noqa: SLF001

    with pytest.raises((SqliteSchemaNewerError, AppStoreUnavailable)):
        connect_for_write(db)

    assert db.read_bytes() == before


def test_a_missing_store_is_created_once_at_the_head(tmp_path: Path) -> None:
    """The writer creates a missing ``app.db`` at the head, never an empty file."""
    db = tmp_path / "data" / "app.db"

    conn = connect_for_write(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == app_store._head()  # noqa: SLF001
        assert conn.execute("SELECT COUNT(*) FROM pipeline_run").fetchone()[0] == 0
    finally:
        conn.close()
