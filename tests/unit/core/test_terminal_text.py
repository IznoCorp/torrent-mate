"""A command's output as text a person reads: no terminal escape (row 536 D19)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.terminal_text import strip_ansi
from personalscraper.pipeline_history import PipelineRunWriter

COLOURED = "\x1b[2m2026-12-21T17:50:07\x1b[0m [\x1b[32m\x1b[1minfo     \x1b[0m] \x1b[1mindexer.cli.status\x1b[0m"


def test_colours_and_cursor_moves_are_left_out_and_the_words_stay() -> None:
    """The structlog console's colours, a clear-line and an OSC title are escapes; the text between them is kept."""
    assert strip_ansi(COLOURED) == "2026-12-21T17:50:07 [info     ] indexer.cli.status"
    assert strip_ansi("a\x1b[2K\rb\x1b]0;title\x07c") == "a\rbc"
    assert strip_ansi("plain [2m text") == "plain [2m text"


def test_a_finalized_run_keeps_its_output_and_its_error_without_escapes(tmp_path: Path) -> None:
    """The row stores what a person reads: the tail and the error are both cleaned as they are written."""
    db_path = tmp_path / "app.db"
    ensure_app_schema(db_path)
    writer = PipelineRunWriter(db_path)
    writer.insert("run-1", "web", False, 1234, kind="maintenance", command="library-status")

    writer.finalize("run-1", "error", error=COLOURED, output_tail=COLOURED + "\nline two")

    with sqlite3.connect(db_path) as conn:
        error, tail = conn.execute("SELECT error, output_tail FROM pipeline_run WHERE run_uid = 'run-1'").fetchone()
    conn.close()
    assert error == "2026-12-21T17:50:07 [info     ] indexer.cli.status"
    assert tail == "2026-12-21T17:50:07 [info     ] indexer.cli.status\nline two"
