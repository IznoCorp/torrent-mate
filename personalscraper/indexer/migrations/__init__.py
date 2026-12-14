"""Library schema: one baseline, then ordinary migrations (k9 P17a, DESIGN § 2.6).

``library.db`` is the index alone. Its schema starts at a baseline, ``019_baseline.sql``, which builds
the whole schema at version 19 in one script: the schema the old chain 001-018 produced, less the three
tables that moved to ``app.db`` (``pipeline_run``, ``scrape_decision``, ``destructive_op``), their
indexes, the ``UNIQUE(title, kind, year)`` index and the ``_migration_007_changes`` scratch table. The
chain is gone: ``apply_migrations`` gives an empty store the baseline, leaves a store at 19 alone and
refuses any other (``SqliteBaselineError``, the store unchanged): a store made by the chain is rebuilt.

A later migration is a script ``NNN_*.sql`` numbered above 19. Each script must:

1. Apply its DDL changes (``CREATE TABLE``, ``ALTER TABLE``, ``CREATE INDEX``).
2. ``INSERT INTO schema_version(version) VALUES (N);``.
3. ``PRAGMA user_version = N;`` in lockstep — the runtime gates further migrations on this PRAGMA.

See ``personalscraper/core/sqlite/_migrate.py:apply_migrations`` for the applier and
``tests/core/test_sqlite_baseline.py`` for the baseline's contract.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

#: The directory of the library store's scripts: what a raw ``library.db`` writer hands
#: :func:`personalscraper.core.sqlite.refuse_newer_schema`.
MIGRATIONS_DIR: Final = Path(__file__).resolve().parent
