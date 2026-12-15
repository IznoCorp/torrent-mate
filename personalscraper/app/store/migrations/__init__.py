"""Application schema: one baseline (k9 P17b, DESIGN § 2.6).

``app.db`` starts at a baseline, ``028_baseline.sql``, which builds the whole schema at version 28 in one
script, seeds included: the schema the old chain 001-028 produced. The chain is gone from here (git keeps it, and
``tests/fixtures/store_chains/app/`` holds a copy for the tests): ``apply_migrations`` gives an empty store
the baseline, takes a store at 28 as it is, and refuses a store below it (``SqliteBaselineError``, the store
unchanged).

A later migration is a script ``NNN_*.sql`` numbered above 28, each in one ``BEGIN``...``COMMIT`` with its
``PRAGMA user_version`` bump. See ``personalscraper/core/sqlite/_migrate.py:apply_migrations`` and
``tests/core/test_store_baselines.py``.
"""
