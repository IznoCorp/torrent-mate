"""The carried write of a destructive journal line: its own date, never an overwrite."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import personalscraper.indexer.migrations as _migrations_pkg
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.library.carried import carry_destruction
from personalscraper.core.carried import CarriedAnswer
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.destructive_journal import OP_DELETE, list_recent

TS = 1_600_000_000.25
PATH = "/disk/Invented (2020)"


def _db(tmp_path: Path) -> Path:
    """Create a migrated library.db and return its path."""
    db_path = tmp_path / "library.db"
    conn = sqlite3.connect(str(db_path))
    apply_migrations(conn, Path(_migrations_pkg.__file__).parent)
    conn.close()
    return db_path


def _carry(db_path: Path, **changes: object) -> CarriedAnswer:
    """Carry one invented line.

    Args:
        db_path: The index.
        **changes: Facts replaced.

    Returns:
        The answer.
    """
    facts: dict[str, object] = {
        "ts": TS,
        "op": OP_DELETE,
        "path": PATH,
        "actor": "disk-clean",
        "detail": "a stored sentence",
        "run_uid": None,
    }
    facts.update(changes)
    return carry_destruction(db_path, **facts)  # type: ignore[arg-type]


def test_a_carried_line_keeps_its_own_date(tmp_path: Path) -> None:
    """The line is stamped with the date given, not the present."""
    db_path = _db(tmp_path)

    assert _carry(db_path) is CarriedAnswer.CARRIED
    assert list_recent(db_path) == [
        {"ts": TS, "op": OP_DELETE, "path": PATH, "actor": "disk-clean", "detail": "a stored sentence", "run_uid": None}
    ]


def test_a_line_carried_twice_is_already_there(tmp_path: Path) -> None:
    """A second run appends nothing."""
    db_path = _db(tmp_path)
    _carry(db_path)

    assert _carry(db_path) is CarriedAnswer.ALREADY_THERE
    assert len(list_recent(db_path)) == 1


@pytest.mark.parametrize(
    "other",
    [{"ts": TS + 60}, {"path": "/disk/Other (2021)"}],
    ids=["same path, another date", "same date, another path"],
)
def test_two_lines_of_two_keys_are_both_carried(tmp_path: Path, other: dict[str, object]) -> None:
    """The date and the path are each part of the key."""
    db_path = _db(tmp_path)
    _carry(db_path)

    assert _carry(db_path, **other) is CarriedAnswer.CARRIED
    assert len(list_recent(db_path)) == 2


def test_a_line_with_another_actor_under_the_same_key_differs(tmp_path: Path) -> None:
    """The date, the operation and the path are the key: the line there is left as it is."""
    db_path = _db(tmp_path)
    _carry(db_path)

    assert _carry(db_path, actor="dispatch") is CarriedAnswer.DIFFERS
    assert [row["actor"] for row in list_recent(db_path)] == ["disk-clean"]


@pytest.mark.parametrize(
    ("changes", "field"),
    [({"op": "shred"}, "op"), ({"path": " "}, "path"), ({"ts": float("nan")}, "date"), ({"actor": ""}, "actor")],
)
def test_a_line_the_api_would_refuse_is_refused(tmp_path: Path, changes: dict[str, object], field: str) -> None:
    """An operation the journal does not know, no path, no date or no actor: nothing is written."""
    db_path = _db(tmp_path)

    with pytest.raises(AppRefusal) as refused:
        _carry(db_path, **changes)

    assert refused.value.code is RefusalCode.REQUEST_INVALID
    assert refused.value.params["fields"] == [field]
    assert list_recent(db_path) == []


def test_a_missing_index_is_an_error_not_a_new_file(tmp_path: Path) -> None:
    """Unlike the best-effort journal, the carried write says it could not write."""
    db_path = tmp_path / "library.db"

    with pytest.raises(sqlite3.Error):
        _carry(db_path)

    assert not db_path.exists()
