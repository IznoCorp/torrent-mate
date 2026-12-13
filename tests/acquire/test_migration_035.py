"""Tests for ``acquire.db`` migration 035: a publication kept as a draft."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import get_args

import pytest

from personalscraper.acquire.domain import (
    CrossSeedPublicationAct,
    CrossSeedPublicationState,
    CrossSeedUploadIssue,
)
from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.core.sqlite import apply_migrations

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "acquire" / "migrations"

_STATES_BEFORE = ("prepared", "sending", "unanswered", "refused", "sent", "listed")
_PUBLICATION_BEFORE = (
    "source_hash, tracker, state, info_hash, site_hash, site_id, title, sheet_digest, asked_by, "
    "prepared_at, sent_at, answered_at, followed_at"
)
_PAIR_BEFORE = (
    "source_hash, tracker, state, reason, candidate, via, at, stopped_at, stop_cause, entry_hash, "
    "attempt_hash, attempt_at, absent_since, tracker_reason, upload_issue"
)


def test_a_store_before_035_opens_unchanged(tmp_path: Path) -> None:
    """Pairs and publications in each state read the same once migrated."""
    before = tmp_path / "scripts"
    before.mkdir()
    for script in MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_")[0]) < 35:
            shutil.copy(script, before / script.name)
    db_path = tmp_path / "acquire.db"
    old = sqlite3.connect(str(db_path))
    apply_migrations(old, before)
    for index, state in enumerate(_STATES_BEFORE):
        old.execute(
            f"INSERT INTO cross_seed_publication ({_PUBLICATION_BEFORE})"  # noqa: S608
            " VALUES (?, 'c411', ?, 'ih', 'sh', '7', 'Title', 'digest', 'account', 1.0, 2.0, 3.0, 4.0)",
            (f"s{index}", state),
        )
        old.execute(
            "INSERT INTO cross_seed_pair (source_hash, tracker, state, reason, upload_issue, tracker_reason)"
            " VALUES (?, 'c411', 'error', 'creation_failed', 'interrupted', 'words')",
            (f"s{index}",),
        )
    old.execute(
        "INSERT INTO cross_seed_pair (source_hash, tracker, attempt_hash, attempt_at) VALUES ('z', 'x', 'h', 1)"
    )
    old.commit()
    publications = old.execute(f"SELECT {_PUBLICATION_BEFORE} FROM cross_seed_publication").fetchall()  # noqa: S608
    pairs = old.execute(f"SELECT {_PAIR_BEFORE} FROM cross_seed_pair ORDER BY source_hash").fetchall()  # noqa: S608
    old.close()

    store = ConcreteAcquireStore(db_path)
    for index, state in enumerate(_STATES_BEFORE):
        publication = store.publications.get(f"s{index}", "c411")
        assert publication is not None
        assert (publication.state, publication.act, publication.draft_id, publication.draft_at) == (
            state,
            "publication",
            None,
            None,
        )
    store.close()

    new = sqlite3.connect(str(db_path))
    assert new.execute("SELECT 1 FROM schema_version WHERE version = 35").fetchone() is not None
    assert new.execute(f"SELECT {_PUBLICATION_BEFORE} FROM cross_seed_publication").fetchall() == publications  # noqa: S608
    assert new.execute(f"SELECT {_PAIR_BEFORE} FROM cross_seed_pair ORDER BY source_hash").fetchall() == pairs  # noqa: S608
    assert new.execute("SELECT name FROM sqlite_master WHERE name = 'cross_seed_publication_new'").fetchone() is None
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


def _insert(conn: sqlite3.Connection, state: str | None = "draft", act: str | None = None) -> None:
    """Insert a publication row.

    Args:
        conn: The database.
        state: The state written.
        act: The act written; ``None`` leaves the column to its default.
    """
    columns, values = "source_hash, tracker, state, sheet_digest, asked_by, prepared_at", ["aa", "v3x", state]
    marks = "?, ?, ?, 'digest', 'account', 1.0"
    if act is not None:
        columns, marks, values = f"{columns}, act", f"{marks}, ?", [*values, act]
    conn.execute(f"INSERT INTO cross_seed_publication ({columns}) VALUES ({marks})", values)  # noqa: S608


@pytest.mark.parametrize("state", get_args(CrossSeedPublicationState))
def test_the_base_takes_each_publication_state(base: sqlite3.Connection, state: str) -> None:
    """Each listed state is stored."""
    _insert(base, state)


@pytest.mark.parametrize("state", ["drafted", "missing", "", None])
def test_the_base_refuses_any_other_publication_state(base: sqlite3.Connection, state: str | None) -> None:
    """A state outside the list is refused."""
    with pytest.raises(sqlite3.IntegrityError):
        _insert(base, state)


@pytest.mark.parametrize("act", get_args(CrossSeedPublicationAct))
def test_the_base_takes_each_act(base: sqlite3.Connection, act: str) -> None:
    """Each listed act is stored."""
    _insert(base, act=act)


@pytest.mark.parametrize("act", ["publish", ""])
def test_the_base_refuses_any_other_act(base: sqlite3.Connection, act: str) -> None:
    """An act outside the list is refused."""
    with pytest.raises(sqlite3.IntegrityError):
        _insert(base, act=act)


def test_an_unsaid_act_is_a_publication(base: sqlite3.Connection) -> None:
    """The column's default."""
    _insert(base)

    assert base.execute("SELECT act FROM cross_seed_publication").fetchone()[0] == "publication"


@pytest.mark.parametrize("issue", get_args(CrossSeedUploadIssue))
def test_the_base_takes_each_upload_issue(base: sqlite3.Connection, issue: str) -> None:
    """Each listed issue is stored on a pair."""
    base.execute("INSERT INTO cross_seed_pair (source_hash, tracker, upload_issue) VALUES ('aa', 'v3x', ?)", (issue,))


@pytest.mark.parametrize("issue", ["drafts", "fetch_failed", ""])
def test_the_base_refuses_any_other_upload_issue(base: sqlite3.Connection, issue: str) -> None:
    """An issue outside the list is refused."""
    with pytest.raises(sqlite3.IntegrityError):
        base.execute(
            "INSERT INTO cross_seed_pair (source_hash, tracker, upload_issue) VALUES ('aa', 'v3x', ?)", (issue,)
        )
