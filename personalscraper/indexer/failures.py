"""The indexer's failures as a closed code set, worded at the CLI boundary.

Every ``Indexer*Error`` carries a ``code`` (:class:`IndexerFailure`) and its ``facts`` (the values a
sentence needs: a PID, a path, a byte count). The exception's ``str()`` stays the English diagnostic
the logs read; the operator's words come from the ``cli_failures`` catalogue through
:func:`failure_words`, in the process's language.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from personalscraper.core.sqlite.errors import SqliteSchemaNewerError
from personalscraper.i18n import Param, t_code


class IndexerFailure(StrEnum):
    """Why an indexer command cannot proceed; each member is a key of the ``cli_failures`` catalogue."""

    LOCK_HELD = "lock_held"
    CORRUPT = "corrupt"
    INVALID_PATH = "invalid_path"
    DISK_FULL = "disk_full"
    FK_ORPHANS = "fk_orphans"
    MIGRATION_FAILED = "migration_failed"
    SCHEMA_NEWER = "schema_newer"
    NO_SUCH_DISK = "no_such_disk"
    SCAN_ACTIVE = "scan_active"
    UNEXPECTED = "unexpected"


def failure_of(exc: BaseException) -> tuple[IndexerFailure, Mapping[str, Param]]:
    """Return the code and the facts of a failure.

    The ``Indexer*Error`` classes carry both themselves. The core's newer-schema refusal carries
    its facts but cannot name an indexer code (the core imports nothing from the indexer), so it is
    mapped here; any other exception is ``UNEXPECTED`` with its diagnostic as the one fact.

    Args:
        exc: The failure an indexer command caught.

    Returns:
        The failure's code and the values its sentence needs.
    """
    code = getattr(exc, "code", None)
    facts = getattr(exc, "facts", None)
    if isinstance(code, IndexerFailure) and isinstance(facts, Mapping):
        return code, facts
    if isinstance(exc, SqliteSchemaNewerError):
        return IndexerFailure.SCHEMA_NEWER, {"db_path": exc.db_path, "found": exc.found, "known": exc.known}
    return IndexerFailure.UNEXPECTED, {"error": str(exc)}


def failure_words(exc: BaseException) -> str:
    """Word a failure in the current language.

    Args:
        exc: The failure an indexer command caught.

    Returns:
        The sentence, with the failure's facts in it and the remedy where there is one.
    """
    code, facts = failure_of(exc)
    params: dict[str, Any] = dict(facts)
    return t_code("cli_failures", code, **params)
