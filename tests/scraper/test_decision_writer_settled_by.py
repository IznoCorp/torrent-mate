"""Unit tests for ``scrape_decision.settled_by`` as :class:`DecisionWriter` writes it (K4b P13a).

An operator's resolve is settled by ``operator``; the engine's clean match, recorded by
:meth:`DecisionWriter.record_engine_match`, is a ``resolved`` row settled by ``engine`` with its
candidates. The engine never overwrites an operator's verdict. The store is built from every
migration, as the indexer leaves it.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import apply_migrations, open_db
from personalscraper.indexer.migrations import MIGRATIONS_DIR
from personalscraper.scraper.decision_writer import DecisionWriter

_CANDIDATES = json.dumps([{"provider": "tmdb", "provider_id": 27205, "title": "Inception", "score": 0.95}])


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """A library index migrated to the latest version.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The index's path.
    """
    path = tmp_path / "lib.db"
    conn = open_db(path, event_bus=EventBus())
    apply_migrations(conn, MIGRATIONS_DIR)
    conn.close()
    return path


def _row(db_path: Path, staging_path: str) -> dict[str, object]:
    """Read one decision row by its staging path.

    Args:
        db_path: The index.
        staging_path: The row's staging path.

    Returns:
        The row, column name to value.
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM scrape_decision WHERE staging_path = ?", (staging_path,)).fetchone()
    finally:
        conn.close()
    assert row is not None
    return dict(row)


def test_a_resolve_is_settled_by_the_operator(db_path: Path) -> None:
    """``resolve`` of a pending decision writes ``settled_by = operator``."""
    writer = DecisionWriter(db_path)
    decision_id = writer.upsert("/staging/Inception", "movie", "Inception", 2010, "mid_band", _CANDIDATES, "run-1")
    assert decision_id is not None
    assert _row(db_path, "/staging/Inception")["settled_by"] is None

    assert writer.resolve(decision_id, "tmdb", 27205) is True

    row = _row(db_path, "/staging/Inception")
    assert row["status"] == "resolved"
    assert row["settled_by"] == "operator"


def test_the_engine_match_is_a_resolved_row_settled_by_the_engine(db_path: Path) -> None:
    """``record_engine_match`` writes a resolved row with its candidates and the identity, ``engine``."""
    writer = DecisionWriter(db_path)

    decision_id = writer.record_engine_match(
        "/staging/Inception", "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, "run-1"
    )

    assert decision_id is not None
    row = _row(db_path, "/staging/Inception")
    assert row["id"] == decision_id
    assert row["status"] == "resolved"
    assert row["settled_by"] == "engine"
    assert row["candidates_json"] == _CANDIDATES
    assert json.loads(str(row["resolution_json"])) == {"provider": "tmdb", "provider_id": 27205, "via": "auto_match"}
    assert row["resolved_at"] is not None
    assert row["run_uid"] == "run-1"


def test_the_engine_match_settles_a_pending_decision(db_path: Path) -> None:
    """A pending row of the same folder is settled by the engine's match."""
    writer = DecisionWriter(db_path)
    writer.upsert("/staging/Inception", "movie", "Inception", 2010, "mid_band", "[]", "run-1")

    writer.record_engine_match("/staging/Inception", "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, "run-2")

    row = _row(db_path, "/staging/Inception")
    assert row["status"] == "resolved"
    assert row["settled_by"] == "engine"
    assert row["candidates_json"] == _CANDIDATES


def test_the_engine_match_settles_a_superseded_decision(db_path: Path, tmp_path: Path) -> None:
    """A row superseded while its folder was gone is settled by the engine's match.

    Args:
        db_path: The index.
        tmp_path: The test's temporary directory.
    """
    writer = DecisionWriter(db_path)
    folder = str(tmp_path / "Inception")  # never created, so the orphan sweep supersedes its row
    writer.upsert(folder, "movie", "Inception", 2010, "mid_band", "[]", "run-1")
    writer.mark_superseded_orphans()
    assert _row(db_path, folder)["status"] == "superseded"

    writer.record_engine_match(folder, "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, "run-2")

    row = _row(db_path, folder)
    assert row["status"] == "resolved"
    assert row["settled_by"] == "engine"
    assert json.loads(str(row["resolution_json"])) == {"provider": "tmdb", "provider_id": 27205, "via": "auto_match"}


@pytest.mark.parametrize("verdict", ["resolve", "dismiss"])
def test_the_engine_never_overwrites_an_operator_verdict(db_path: Path, verdict: str) -> None:
    """A row the operator resolved or dismissed keeps its verdict.

    Args:
        db_path: The index.
        verdict: The operator's verdict.
    """
    writer = DecisionWriter(db_path)
    decision_id = writer.upsert("/staging/Inception", "movie", "Inception", 2010, "mid_band", "[]", "run-1")
    assert decision_id is not None
    if verdict == "resolve":
        writer.resolve(decision_id, "tmdb", 1)
    else:
        writer.dismiss(decision_id)
    before = _row(db_path, "/staging/Inception")

    writer.record_engine_match("/staging/Inception", "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, "run-2")

    assert _row(db_path, "/staging/Inception") == before


def test_the_engine_match_is_fail_soft(tmp_path: Path) -> None:
    """On the pipeline's side: a store that cannot be written logs and returns ``None``."""
    writer = DecisionWriter(tmp_path / "missing" / "lib.db")

    assert writer.record_engine_match("/staging/x", "movie", "X", None, "[]", "tmdb", 1, None) is None
