"""Unit tests for the decision writer's tunnel-path acts and P13a's carries (K4b P13b, DESIGN § 2.10).

A row back to ``pending`` is settled by no one (``settled_by`` cleared on every way back); a dismiss
is the operator's verdict; a row the engine settled is no operator verdict — the automatic enqueue
re-queues it, its choice kept, and the engine settles it again; an operator's verdict is never
overwritten, and the engine's no-op names no row. « Corriger » re-opens a settled row with fresh
candidates, its choice kept, onto the folder the medium is filed in; the resolve's inverse undoes
an operator's resolve only; a decision follows the folder its scrape renamed. The store is built
from every migration, as the indexer leaves it.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import apply_migrations, open_db
from personalscraper.indexer.migrations import MIGRATIONS_DIR
from personalscraper.scraper.decision_writer import DecisionFolderTaken, DecisionWriteError, DecisionWriter, SettledRow

_CANDIDATES = json.dumps([{"provider": "tmdb", "provider_id": 27205, "title": "Inception", "score": 0.95}])
_FRESH = json.dumps([{"provider": "tmdb", "provider_id": 1, "title": "Inception 2", "score": 0.5}])
_FOLDER = "/staging/Inception"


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


def _row(db_path: Path, staging_path: str = _FOLDER) -> dict[str, object]:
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


def _resolved(writer: DecisionWriter) -> int:
    """Enqueue the folder's decision and resolve it by the operator's hand.

    Args:
        writer: The writer.

    Returns:
        The decision's id.
    """
    decision_id = writer.upsert(_FOLDER, "movie", "Inception", 2010, "mid_band", _CANDIDATES, "run-1")
    assert decision_id is not None
    assert writer.resolve(decision_id, "tmdb", 27205) is True
    return decision_id


def test_a_manual_reopen_clears_who_settled_the_row(db_path: Path) -> None:
    """``upsert(reopen=True)`` over an operator's resolve leaves the row settled by no one."""
    writer = DecisionWriter(db_path)
    _resolved(writer)

    writer.upsert(_FOLDER, "movie", "Inception", 2010, "manual", _FRESH, None, reopen=True)

    row = _row(db_path)
    assert row["status"] == "pending"
    assert row["settled_by"] is None


def test_a_dismiss_is_settled_by_the_operator(db_path: Path) -> None:
    """Leaving the folder as it is is the operator's verdict."""
    writer = DecisionWriter(db_path)
    decision_id = writer.upsert(_FOLDER, "movie", "Inception", 2010, "mid_band", _CANDIDATES, "run-1")
    assert decision_id is not None

    assert writer.dismiss(decision_id) is True

    assert _row(db_path)["settled_by"] == "operator"


def test_the_engine_s_no_op_over_an_operator_verdict_names_no_row(db_path: Path) -> None:
    """The engine's match over an operator's verdict writes nothing and returns no id."""
    writer = DecisionWriter(db_path)
    _resolved(writer)

    assert writer.record_engine_match(_FOLDER, "movie", "Inception", 2010, _CANDIDATES, "tmdb", 1, "run-2") is None


def test_the_engine_settles_its_own_row_again(db_path: Path) -> None:
    """A row the engine settled is settled again by its next match, the new identity written."""
    writer = DecisionWriter(db_path)
    first = writer.record_engine_match(_FOLDER, "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, "run-1")

    again = writer.record_engine_match(_FOLDER, "movie", "Inception", 2010, _FRESH, "tmdb", 1, "run-2")

    assert again == first
    row = _row(db_path)
    assert json.loads(str(row["resolution_json"]))["provider_id"] == 1
    assert row["settled_by"] == "engine"


def test_the_automatic_enqueue_requeues_an_engine_row_its_choice_kept(db_path: Path) -> None:
    """The engine doubting its own match re-queues the row; its choice stays as the kept one."""
    writer = DecisionWriter(db_path)
    writer.record_engine_match(_FOLDER, "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, "run-1")

    writer.upsert(_FOLDER, "movie", "Inception", 2010, "ambiguous", _FRESH, "run-2")

    row = _row(db_path)
    assert row["status"] == "pending"
    assert row["settled_by"] is None
    assert row["resolved_at"] is None
    assert row["candidates_json"] == _FRESH
    assert json.loads(str(row["resolution_json"])) == {"provider": "tmdb", "provider_id": 27205, "via": "auto_match"}


def test_the_automatic_enqueue_still_leaves_an_operator_resolve_alone(db_path: Path) -> None:
    """F07 stands for the operator: the automatic enqueue never re-queues his resolve."""
    writer = DecisionWriter(db_path)
    _resolved(writer)
    before = _row(db_path)

    writer.upsert(_FOLDER, "movie", "Inception", 2010, "ambiguous", _FRESH, "run-2")

    assert _row(db_path) == before


@pytest.mark.parametrize("verdict", ["resolve", "dismiss"])
def test_a_reopen_puts_a_settled_row_back_with_fresh_candidates_its_choice_kept(db_path: Path, verdict: str) -> None:
    """« Corriger »: pending again, the fresh candidates, settled by no one, the choice kept.

    Args:
        db_path: The index.
        verdict: The operator's verdict re-opened.
    """
    writer = DecisionWriter(db_path)
    decision_id = writer.upsert(_FOLDER, "movie", "Inception", 2010, "mid_band", _CANDIDATES, "run-1")
    assert decision_id is not None
    if verdict == "resolve":
        writer.resolve(decision_id, "tmdb", 27205)
    else:
        writer.dismiss(decision_id)
    kept = _row(db_path)["resolution_json"]

    assert writer.reopen(decision_id, _FRESH) is True

    row = _row(db_path)
    assert row["status"] == "pending"
    assert row["candidates_json"] == _FRESH
    assert row["settled_by"] is None
    assert row["resolved_at"] is None
    assert row["resolution_json"] == kept


def test_a_reopen_moves_the_row_onto_the_filed_folder(db_path: Path) -> None:
    """A filed medium is corrected on its library folder: the row moves there."""
    writer = DecisionWriter(db_path)
    decision_id = _resolved(writer)

    assert writer.reopen(decision_id, _FRESH, "/library/Inception (2010)") is True

    assert _row(db_path, "/library/Inception (2010)")["id"] == decision_id


def test_a_reopen_of_a_pending_row_is_refused(db_path: Path) -> None:
    """Only a settled decision is re-opened."""
    writer = DecisionWriter(db_path)
    decision_id = writer.upsert(_FOLDER, "movie", "Inception", 2010, "mid_band", _CANDIDATES, "run-1")
    assert decision_id is not None

    assert writer.reopen(decision_id, _FRESH) is False


def test_a_reopen_onto_a_folder_another_row_holds_fails_loud(db_path: Path) -> None:
    """The folder is another decision's: nothing reports a re-open that did not happen."""
    writer = DecisionWriter(db_path)
    decision_id = _resolved(writer)
    writer.upsert("/library/Inception (2010)", "movie", "Inception", 2010, "mid_band", "[]", "run-1")

    with pytest.raises(DecisionWriteError):
        writer.reopen(decision_id, _FRESH, "/library/Inception (2010)")


def test_an_unresolve_puts_the_operator_s_resolve_back_to_pending(db_path: Path) -> None:
    """The resolve's inverse: pending, with the candidates it offered, nothing of the choice kept."""
    writer = DecisionWriter(db_path)
    decision_id = _resolved(writer)

    assert writer.unresolve(decision_id) is True

    row = _row(db_path)
    assert row["status"] == "pending"
    assert row["candidates_json"] == _CANDIDATES
    assert row["resolution_json"] is None
    assert row["settled_by"] is None


def test_an_unresolve_of_an_engine_row_is_refused(db_path: Path) -> None:
    """A match the engine made alone was resolved by no one's hand: nothing to undo."""
    writer = DecisionWriter(db_path)
    decision_id = writer.record_engine_match(_FOLDER, "movie", "Inception", 2010, _CANDIDATES, "tmdb", 1, None)
    assert decision_id is not None

    assert writer.unresolve(decision_id) is False
    assert _row(db_path)["status"] == "resolved"


def test_a_decision_follows_its_renamed_folder(db_path: Path) -> None:
    """The scrape renamed the folder: its decision moves with it."""
    writer = DecisionWriter(db_path)
    decision_id = _resolved(writer)

    writer.follow(_FOLDER, "/staging/Inception (2010)")

    assert _row(db_path, "/staging/Inception (2010)")["id"] == decision_id


def test_a_decision_does_not_follow_onto_a_folder_another_holds(db_path: Path) -> None:
    """A row already at the new path keeps it; the moved decision stays where it was."""
    writer = DecisionWriter(db_path)
    decision_id = _resolved(writer)
    writer.upsert("/staging/Inception (2010)", "movie", "Inception", 2010, "mid_band", "[]", "run-1")

    writer.follow(_FOLDER, "/staging/Inception (2010)")

    assert _row(db_path)["id"] == decision_id


def test_a_decision_follows_onto_a_folder_a_settled_decision_held(db_path: Path) -> None:
    """A settled row at the new path named a medium that left it: the moving decision replaces it."""
    writer = DecisionWriter(db_path)
    stale = writer.record_engine_match(
        "/staging/Inception (2010)", "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, None
    )
    decision_id = _resolved(writer)

    writer.follow(_FOLDER, "/staging/Inception (2010)")

    assert _row(db_path, "/staging/Inception (2010)")["id"] == decision_id
    assert stale is not None and stale != decision_id


def test_a_reopen_given_back_stands_as_before(db_path: Path) -> None:
    """``undo_reopen``: the row's settled state, folder and candidates as they stood before the reopen."""
    writer = DecisionWriter(db_path)
    decision_id = _resolved(writer)
    before = _row(db_path)
    writer.reopen(decision_id, _FRESH, "/library/Inception (2010)")

    assert writer.undo_reopen(
        decision_id,
        SettledRow(
            status=str(before["status"]),
            staging_path=str(before["staging_path"]),
            candidates_json=str(before["candidates_json"]),
            created_at=float(before["created_at"]),
            resolved_at=before["resolved_at"],
            settled_by=before["settled_by"],
        ),
    )

    after = _row(db_path)
    for column in ("status", "staging_path", "candidates_json", "created_at", "resolved_at", "settled_by"):
        assert after[column] == before[column], column


def test_a_reopen_onto_a_folder_another_row_holds_names_the_clash(db_path: Path) -> None:
    """The clash is its own error, which the service words ``decision.folder_taken``."""
    writer = DecisionWriter(db_path)
    decision_id = _resolved(writer)
    writer.upsert("/library/Inception (2010)", "movie", "Inception", 2010, "mid_band", "[]", "run-1")

    with pytest.raises(DecisionFolderTaken):
        writer.reopen(decision_id, _FRESH, "/library/Inception (2010)")
