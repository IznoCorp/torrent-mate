"""The indexer's failures carry a code and their facts; the CLI words them in French and in English.

``str(exc)`` stays the English diagnostic the logs read (log parity); the catalogue's words are what
the operator reads at the CLI boundary.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from personalscraper.core.sqlite.errors import SqliteMigrationError, SqliteSchemaNewerError
from personalscraper.i18n import Language, t_code, use_language
from personalscraper.indexer.db import (
    IndexerCorruptError,
    IndexerDiskFullError,
    IndexerFKOrphansError,
    IndexerInvalidPathError,
    IndexerLockError,
    IndexerMigrationError,
)
from personalscraper.indexer.failures import IndexerFailure, failure_of, failure_words
from personalscraper.indexer.scanner._types import IndexerConfigError, IndexerScanActiveError

_DB = Path("/data/library.db")
_QUARANTINE = Path("/data/library.db.corrupt-1")

# (exception, its code, its facts, its English diagnostic — the exact text the logs have always read)
_CASES = [
    (
        IndexerLockError(4242),
        IndexerFailure.LOCK_HELD,
        {"pid": 4242},
        "Indexer writer lock held by PID 4242",
    ),
    (
        IndexerCorruptError(_DB, _QUARANTINE),
        IndexerFailure.CORRUPT,
        {"db_path": str(_DB), "quarantine_path": str(_QUARANTINE)},
        f"Database at {_DB} is corrupt; quarantined to {_QUARANTINE}. Pass rebuild=True to create a fresh database.",
    ),
    (
        IndexerInvalidPathError(_DB, "/Volumes/Disk1"),
        IndexerFailure.INVALID_PATH,
        {"db_path": str(_DB), "mount_point": "/Volumes/Disk1"},
        f"db_path {_DB} is on a macFUSE/NTFS mount (/Volumes/Disk1). "
        "The indexer database must reside on the internal APFS disk.",
    ),
    (
        IndexerDiskFullError(_DB, 100, 2000),
        IndexerFailure.DISK_FULL,
        {"directory": str(_DB.parent), "free_bytes": 100, "required_bytes": 2000},
        f"Insufficient free space at {_DB.parent}: 100 bytes available, 2000 bytes required.",
    ),
    (
        IndexerFKOrphansError(_DB, 3),
        IndexerFailure.FK_ORPHANS,
        {"db_path": str(_DB), "orphan_count": 3},
        f"Database at {_DB} has 3 foreign-key orphan(s) (PRAGMA foreign_key_check returned 3 row(s)). "
        f"Run `sqlite3 {_DB} 'PRAGMA foreign_key_check;'` to inspect, then clean up the orphan rows before retrying.",
    ),
    (
        IndexerMigrationError(42),
        IndexerFailure.MIGRATION_FAILED,
        {"version": "042"},
        "Migration 042 failed; database restored from snapshot",
    ),
    (
        IndexerConfigError("no disk with label 'Z'", disk_label="Z"),
        IndexerFailure.NO_SUCH_DISK,
        {"label": "Z"},
        "no disk with label 'Z'",
    ),
    (
        IndexerScanActiveError(777),
        IndexerFailure.SCAN_ACTIVE,
        {"pid": 777},
        "scan already running, PID 777",
    ),
]


@pytest.mark.parametrize(("exc", "code", "facts", "diagnostic"), _CASES, ids=lambda v: type(v).__name__)
def test_a_failure_carries_its_code_its_facts_and_keeps_its_english_diagnostic(
    exc: Exception, code: IndexerFailure, facts: dict[str, object], diagnostic: str
) -> None:
    """``code`` and ``facts`` are on the exception; ``str(exc)`` is the unchanged English diagnostic."""
    assert exc.code == code  # type: ignore[attr-defined]
    assert exc.facts == facts  # type: ignore[attr-defined]
    assert str(exc) == diagnostic
    assert failure_of(exc) == (code, facts)


@pytest.mark.parametrize("language", [Language.FR, Language.EN])
@pytest.mark.parametrize(("exc", "code", "facts", "_diagnostic"), _CASES, ids=lambda v: type(v).__name__)
def test_a_failure_is_worded_with_every_fact_and_no_placeholder_left(
    exc: Exception, code: IndexerFailure, facts: dict[str, object], _diagnostic: str, language: Language
) -> None:
    """Each failure's words hold its facts, in both languages, with no ``{{…}}`` left over."""
    with use_language(language):
        words = failure_words(exc)
    assert words == t_code("cli_failures", code, language=language, **facts)
    assert "{{" not in words
    for value in facts.values():
        assert str(value) in words


@pytest.mark.parametrize(("exc", "code", "facts", "_diagnostic"), _CASES, ids=lambda v: type(v).__name__)
def test_a_failure_reads_differently_in_french_and_in_english(
    exc: Exception, code: IndexerFailure, facts: dict[str, object], _diagnostic: str
) -> None:
    """The two languages word every failure differently."""
    with use_language(Language.FR):
        fr = failure_words(exc)
    with use_language(Language.EN):
        en = failure_words(exc)
    assert fr != en
    assert re.search(r"[éèàêç]|\b(le|la|les|une?|des|est|sur)\b", fr)


def test_a_newer_schema_carries_its_facts() -> None:
    """The core's newer-schema refusal names the store, the version found and the one the code knows."""
    exc = SqliteSchemaNewerError("newer", db_path="/data/library.db", found=9, known=7)
    code, facts = failure_of(exc)
    assert code == IndexerFailure.SCHEMA_NEWER
    assert facts == {"db_path": "/data/library.db", "found": 9, "known": 7}
    with use_language(Language.EN):
        words = failure_words(exc)
    assert "9" in words and "7" in words


def test_an_unrecognised_migration_failure_is_worded_with_its_diagnostic() -> None:
    """A core marker with no code of its own still prints a sentence, never a bare ``str(exc)``."""
    exc = SqliteMigrationError("some core failure")
    assert failure_of(exc) == (IndexerFailure.UNEXPECTED, {"error": "some core failure"})
    with use_language(Language.FR):
        assert "some core failure" in failure_words(exc)
