"""Every table of the stores has a decision: a migration that adds one fails here until it has."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.handover import tables
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.acquire import AcquireConfig


def _tables(store: Path) -> set[str]:
    with closing(sqlite3.connect(store)) as conn:
        sql = "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        return {row[0] for row in conn.execute(sql)}


def test_every_table_of_the_stores_has_a_decision(tmp_path: Path) -> None:
    """The decided tables are exactly those the present migrations make."""
    with closing(build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))) as store:
        store.follow.list_active()
    app = AppStore(tmp_path / "app.db")
    app.accounts.accounts()
    app.close()

    assert _tables(tmp_path / "acquire.db") == set(tables.ACQUIRE)
    assert _tables(tmp_path / "app.db") == set(tables.APP)
    decisions = {decision for decision, _why in (*tables.ACQUIRE.values(), *tables.APP.values())}
    assert decisions == {tables.CARRIED, tables.REBUILT, tables.LEFT}
