"""``library-status`` prints dates a reader can read, in a table a phone can hold (dev pass 2026-12-22, N2).

The web interface shows the command's output as is, wrapped (nothing scrolls sideways on a phone).
The disk table printed the stored epochs (``VU_LE 1797937123``) and was 64 characters wide, so its
last column broke onto a second line at 390 px.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import Language, use_language
from personalscraper.indexer.cli import library_status_command
from personalscraper.indexer.db import apply_migrations

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"
# What the interface's wrapped log holds on one line at 390 px, in monospace characters.
PHONE_LINE = 56
SEEN = 1797937123
FINISHED = 1797937272


def _status_text(tmp_path: Path, capsys: pytest.CaptureFixture[str], language: Language) -> list[str]:
    """Runs ``library_status_command`` on a DB with one seen disk and one finished scan.

    Args:
        tmp_path: Directory holding the (empty) database file the command's drift guard looks at.
        capsys: Capture fixture whose stdout is returned.
        language: Language pinned around the call.

    Returns:
        The printed lines.
    """
    conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    apply_migrations(conn, MIGRATIONS_DIR)
    conn.execute(
        "INSERT INTO disk (uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes) "
        "VALUES ('u1', 'medias1', '/x', ?, '7fe9d1bbed11aaaaaaaaaaaa', 1, 0)",
        (SEEN,),
    )
    conn.execute(
        "INSERT INTO scan_run (generation, mode, started_at, finished_at, status) VALUES (0, 'full', 1, ?, 'ok')",
        (FINISHED,),
    )
    # The scan's own drain of the outbox, a run of its own that ends after it: the scan is what is said.
    conn.execute(
        "INSERT INTO scan_run (generation, mode, started_at, finished_at, status) VALUES (0, 'repair', 1, ?, 'ok')",
        (FINISHED + 86400,),
    )
    db_file = tmp_path / "library.db"
    db_file.touch()
    cfg = SimpleNamespace(indexer=SimpleNamespace(db_path=db_file), all_category_ids=frozenset())

    @contextmanager
    def _open(*_args: Any, **_kwargs: Any) -> Iterator[sqlite3.Connection]:
        yield conn

    with (
        use_language(language),
        patch("personalscraper.conf.loader.load_config", return_value=cfg),
        patch("personalscraper.conf.loader.resolve_config_path", return_value=tmp_path),
        patch("personalscraper.indexer.commands._ceremony.open_indexer_db", _open),
    ):
        library_status_command(None, event_bus=EventBus())
    return capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("language", [Language.FR, Language.EN])
def test_status_prints_dates_and_fits_a_phone(
    language: Language, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No stored epoch is printed, and the disk table is not wider than a phone's line."""
    lines = _status_text(tmp_path, capsys, language)
    text = "\n".join(lines)
    assert not re.search(r"\b\d{10}\b", text), text
    assert re.search(r"\b\d{4}-\d{2}-\d{2} \d{2}:\d{2}\b", text), text
    assert datetime.fromtimestamp(FINISHED).strftime("%Y-%m-%d %H:%M") in text, "the scan, not the drain after it"
    header = next(i for i, line in enumerate(lines) if "MERKLE" in line)
    table = lines[header : header + 2]
    assert all(len(line) <= PHONE_LINE for line in table), table
