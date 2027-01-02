"""The outbox's applied rows leave by themselves, at the drain: only a command run by hand removed them."""

from __future__ import annotations

import time
from pathlib import Path

from personalscraper.core.event_bus import EventBus
from personalscraper.indexer import migrations
from personalscraper.indexer.config import IndexerConfig
from personalscraper.indexer.db import apply_migrations, open_db
from personalscraper.indexer.outbox._drain import drain

_DAY = 86_400


def test_a_drain_removes_what_was_applied_over_a_month_ago_and_nothing_else(tmp_path: Path) -> None:
    """A row still to apply, one that failed and one on a disk away stay, however old."""
    conn = open_db(tmp_path / "library.db", event_bus=EventBus())
    apply_migrations(conn, Path(migrations.__file__).parent)
    now = int(time.time())
    rows = [
        ("applied long ago", "done", 31),
        ("failed long ago", "failed", 400),
        ("waiting for its disk", "deferred", 400),
        ("applied this month", "done", 29),
    ]
    for name, status, days in rows:
        conn.execute(
            "INSERT INTO index_outbox (source, op, payload_json, created_at, processed_at, status)"
            " VALUES ('dispatch', 'move', ?, ?, ?, ?)",
            (f'{{"name": "{name}"}}', now - days * _DAY, now - days * _DAY, status),
        )

    drain(conn, IndexerConfig())

    kept = [row[0] for row in conn.execute("SELECT json_extract(payload_json, '$.name') FROM index_outbox ORDER BY id")]
    conn.close()
    assert kept == ["failed long ago", "waiting for its disk", "applied this month"]


def test_a_store_quiet_for_months_keeps_its_last_row(tmp_path: Path) -> None:
    """The next row takes the number after the highest: emptied whole, the table would give a number twice."""
    conn = open_db(tmp_path / "library.db", event_bus=EventBus())
    apply_migrations(conn, Path(migrations.__file__).parent)
    old = int(time.time()) - 200 * _DAY
    conn.executemany(
        "INSERT INTO index_outbox (source, op, payload_json, created_at, processed_at, status)"
        " VALUES ('dispatch', 'move', '{}', ?, ?, 'done')",
        [(old, old)] * 3,
    )

    drain(conn, IndexerConfig())

    kept = [row[0] for row in conn.execute("SELECT id FROM index_outbox")]
    conn.close()
    assert kept == [3]
