"""A cron CLI stopped by SIGINT is ``killed``, not ``error: KeyboardInterrupt``.

PM2 stops an app with SIGINT; Python turns it into ``KeyboardInterrupt``. ``cli_run_row`` wrote
that as an ``error`` row (4 of them in prod's journal, library-index and follow-detect) while
``run_journal.cli_step_journal`` already says ``killed`` for the same signal: one outcome, one word.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.commands._cli_run_row import cli_run_row
from personalscraper.core.sqlite._pragmas import apply_pragmas

DDL = """
CREATE TABLE pipeline_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_uid TEXT UNIQUE NOT NULL, trigger TEXT NOT NULL,
    dry_run INTEGER NOT NULL DEFAULT 0, started_at REAL NOT NULL, ended_at REAL, outcome TEXT,
    steps_json TEXT, error TEXT, pid INTEGER, kind TEXT NOT NULL DEFAULT 'pipeline',
    command TEXT NULL, options_json TEXT NULL, output_tail TEXT NULL
)
"""


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A config whose indexer DB holds an empty ``pipeline_run`` table."""
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    db = tmp_path / "library.db"
    conn = sqlite3.connect(str(db), isolation_level=None)
    apply_pragmas(conn)
    conn.executescript(DDL)
    conn.close()
    return SimpleNamespace(indexer=SimpleNamespace(db_path=db))


def _only_row(config: SimpleNamespace) -> sqlite3.Row:
    """The single row the test's run wrote."""
    conn = sqlite3.connect(str(config.indexer.db_path))
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM pipeline_run").fetchone()
    conn.close()
    return row


def test_keyboard_interrupt_closes_the_row_killed(config: SimpleNamespace) -> None:
    """The follow-detect 02:59:59 row of 2026-12-07 read ``error`` / ``KeyboardInterrupt``."""
    with pytest.raises(KeyboardInterrupt):
        with cli_run_row(config, "follow-detect"):
            raise KeyboardInterrupt

    row = _only_row(config)
    assert row["outcome"] == "killed"
    assert row["error"] == "KeyboardInterrupt"
    assert row["ended_at"] is not None


def test_a_real_failure_still_closes_the_row_error(config: SimpleNamespace) -> None:
    """Only the signal changed: an exception is still an ``error``."""
    with pytest.raises(RuntimeError):
        with cli_run_row(config, "grab"):
            raise RuntimeError("boom")

    row = _only_row(config)
    assert (row["outcome"], row["error"]) == ("error", "boom")
