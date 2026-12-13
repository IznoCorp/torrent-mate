"""Tests for ``acquire.db`` migration 033: the cross-seed publications."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import get_args

import pytest

from personalscraper.acquire.domain import CrossSeedPublicationState, CrossSeedUploadIssue
from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.core.sqlite import apply_migrations

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "acquire" / "migrations"

_KEPT_TABLES = ("cross_seed_pair", "cross_seed_exclusion", "cross_seed_history")


def test_a_032_store_opens_at_033_unchanged(tmp_path: Path) -> None:
    """Pairs, exclusions and history written under 032 read the same once migrated."""
    before = tmp_path / "scripts"
    before.mkdir()
    for script in MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_")[0]) <= 32:
            shutil.copy(script, before / script.name)
    db_path = tmp_path / "acquire.db"
    old = sqlite3.connect(str(db_path))
    apply_migrations(old, before)
    old.execute(
        "INSERT INTO cross_seed_pair (source_hash, tracker, state, via, at, entry_hash)"
        " VALUES ('aa', 'v3x', 'active', 'search', 10.5, 'bb')"
    )
    old.execute("INSERT INTO cross_seed_exclusion (scope, key, tracker, excluded_at) VALUES ('pair', 'cc', 'v3x', 11)")
    old.execute("INSERT INTO cross_seed_history (source_hash, tracker, searched_at) VALUES ('aa', 'v3x', 12)")
    old.commit()
    held = {table: old.execute(f"SELECT * FROM {table}").fetchall() for table in _KEPT_TABLES}  # noqa: S608
    assert old.execute("PRAGMA user_version").fetchone()[0] == 32
    old.close()

    store = ConcreteAcquireStore(db_path)
    pair = store.cross_seed_pairs.get("aa", "v3x")
    publication = store.publications.get("aa", "v3x")
    store.close()

    assert pair is not None
    assert (pair.state, pair.entry_hash, pair.tracker_reason, pair.upload_issue) == ("active", "bb", None, None)
    assert publication is None
    new = sqlite3.connect(str(db_path))
    assert new.execute("PRAGMA user_version").fetchone()[0] >= 33
    assert new.execute("SELECT 1 FROM schema_version WHERE version = 33").fetchone() is not None
    for table, rows in held.items():
        read = new.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608
        assert [row[: len(rows[0])] for row in read] == rows
    new.close()


@pytest.fixture
def base(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A database migrated to the latest version, written to without the store.

    Args:
        tmp_path: Pytest's temporary directory.

    Yields:
        The connection, closed afterwards.
    """
    conn = sqlite3.connect(str(tmp_path / "acquire.db"))
    apply_migrations(conn, MIGRATIONS_DIR)
    yield conn
    conn.close()


def _insert_publication(conn: sqlite3.Connection, tracker: str, state: str | None) -> None:
    """Insert a publication row in a given state.

    Args:
        conn: The database.
        tracker: The row's tracker, which makes it distinct.
        state: The state written.
    """
    conn.execute(
        "INSERT INTO cross_seed_publication (source_hash, tracker, state, sheet_digest, asked_by, prepared_at)"
        " VALUES ('aa', ?, ?, 'digest', 'account', 1.0)",
        (tracker, state),
    )


@pytest.mark.parametrize("state", get_args(CrossSeedPublicationState))
def test_the_base_takes_each_publication_state(base: sqlite3.Connection, state: str) -> None:
    """Each listed state is stored."""
    _insert_publication(base, "v3x", state)


@pytest.mark.parametrize("state", ["published", "pending", "", None])
def test_the_base_refuses_any_other_publication_state(base: sqlite3.Connection, state: str | None) -> None:
    """A state outside the list is refused."""
    with pytest.raises(sqlite3.IntegrityError):
        _insert_publication(base, "v3x", state)


@pytest.mark.parametrize("issue", get_args(CrossSeedUploadIssue))
def test_the_base_takes_each_upload_issue(base: sqlite3.Connection, issue: str) -> None:
    """Each listed issue is stored on a pair."""
    base.execute(
        "INSERT INTO cross_seed_pair (source_hash, tracker, upload_issue) VALUES ('aa', 'v3x', ?)",
        (issue,),
    )


@pytest.mark.parametrize("issue", ["fetch_failed", "other", ""])
def test_the_base_refuses_any_other_upload_issue(base: sqlite3.Connection, issue: str) -> None:
    """An issue outside the list is refused."""
    with pytest.raises(sqlite3.IntegrityError):
        base.execute(
            "INSERT INTO cross_seed_pair (source_hash, tracker, upload_issue) VALUES ('aa', 'v3x', ?)",
            (issue,),
        )


def test_the_lists_are_those_of_the_design() -> None:
    """The states and the issue codes are the design's closed lists."""
    assert set(get_args(CrossSeedPublicationState)) == {
        "prepared",
        "sending",
        "unanswered",
        "refused",
        "sent",
        "listed",
        "draft",
        "draft_missing",
    }
    assert set(get_args(CrossSeedUploadIssue)) == {
        "medium_unidentified",
        "kind_unsupported",
        "category_unknown",
        "language_unknown",
        "quality_unknown",
        "audio_codec_unknown",
        "archive_files",
        "forbidden_source",
        "banned_team",
        "several_seasons",
        "file_too_large",
        "upload_key_missing",
        "tracker_unsupported",
        "sheet_changed",
        "rules_unread",
        "already_there",
        "conditions_changed",
        "interrupted",
        "drafts_full",
        "draft_there",
    }
