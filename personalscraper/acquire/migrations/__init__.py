"""Acquisition schema: one baseline, then ordinary migrations (k9 P17b, DESIGN § 2.6).

``acquire.db`` starts at a baseline, ``037_baseline.sql``, which builds the whole schema at version 37 in one
script: the schema the old chain 001-037 produced. The chain is gone from here (git keeps it, and
``tests/fixtures/store_chains/acquire/`` holds a copy for the tests): ``apply_migrations`` gives an empty store
the baseline, takes a store at 37 as it is, and refuses a store below it (``SqliteBaselineError``, the store
unchanged, its path and the two numbers in the message).

A later migration is a script ``NNN_*.sql`` numbered above 37, each in one ``BEGIN``...``COMMIT`` with its
``schema_version`` row and its ``PRAGMA user_version`` bump. See
``personalscraper/core/sqlite/_migrate.py:apply_migrations`` and ``tests/core/test_store_baselines.py``.
"""
