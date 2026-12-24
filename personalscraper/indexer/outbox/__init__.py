"""Outbox drainer and publish_event helper for the media indexer sub-system.

Implements the best-effort write-through change log described in DESIGN §9.1–§9.4.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from personalscraper.indexer.config import IndexerConfig


def drain_library(db_path: Path, config: IndexerConfig | None = None) -> int:
    """Drain ``library.db``'s pending outbox rows on a connection of its own, closed on return.

    The connection is opened as :func:`~personalscraper.indexer.outbox._publish.publish_event` opens its
    own: autocommit, refused on a schema newer than this code, the indexer's pragmas (``busy_timeout``
    5 s). A caller holding no transaction on ``library.db`` (the web deletion, row 885) drains through it.

    Args:
        db_path: The ``library.db`` file.
        config: Indexer configuration; ``None`` for the default.

    Returns:
        How many rows were applied.

    Raises:
        sqlite3.Error: The store could not be opened or read.
        SqliteSchemaNewerError: The store's schema is newer than this code.
    """
    # Imported here: the package's modules import one another, and the package itself loads first.
    from personalscraper.core.sqlite import refuse_newer_schema  # noqa: PLC0415
    from personalscraper.indexer.db import _apply_pragmas  # noqa: PLC0415
    from personalscraper.indexer.migrations import MIGRATIONS_DIR  # noqa: PLC0415
    from personalscraper.indexer.outbox._drain import drain_if_present  # noqa: PLC0415

    conn = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False)
    try:
        refuse_newer_schema(conn, MIGRATIONS_DIR)
        _apply_pragmas(conn)
        return drain_if_present(conn, config)
    finally:
        conn.close()
