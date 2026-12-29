"""Unit tests for :class:`DecisionWriter` (scrape-arbiter feature).

Covers the scenarios required by DESIGN §4 and sub-phase 1.3 plan:

- ``upsert`` → row present with pending status and epoch timestamps.
- NFC dedup — same path in NFD form updates the SAME row (no duplicate).
- Refresh pending — ``candidates_json``, ``run_uid``, ``updated_at`` updated.
- Non-resurrection — a dismissed row is never revived by upsert.
- ``mark_superseded_orphans`` → rows with missing paths become superseded.
- ``resolve`` → status resolved, ``resolution_json`` set, ``resolved_at`` set.
- ``dismiss`` → status dismissed, ``updated_at`` refreshed.
- Fail-soft: a broken DB path never raises — the method logs a warning and returns.

The DB is created from **every** real migration of
``personalscraper/app/store/migrations/``, as the application leaves ``app.db``.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from pathlib import Path

import pytest

from personalscraper.core.app_store import APP_MIGRATIONS_DIR, ensure_app_schema
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.scraper import decision_writer
from personalscraper.scraper.decision_writer import DecisionWriteError, DecisionWriter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _create_db(db_path: Path) -> None:
    """Create an ``app.db`` migrated to the latest version, ``scrape_decision`` included.

    Args:
        db_path: Path to the on-disk SQLite database file to create.
    """
    ensure_app_schema(db_path)


def _unusable_store(tmp_path: Path) -> Path:
    """A store path the writer can neither open nor create: its parent is a file.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The path of an ``app.db`` under a regular file.
    """
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    return blocker / "app.db"


def _select_row(db_path: Path, decision_id: int) -> dict | None:
    """Return the ``scrape_decision`` row as a dict, or ``None``.

    Args:
        db_path: Path to the SQLite database file.
        decision_id: Primary key of the row to fetch.

    Returns:
        A dict of column-name → value, or ``None`` if not found.
    """
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    apply_pragmas(conn)
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM scrape_decision WHERE id = ?", (decision_id,)).fetchone()
    conn.close()
    if row is None:
        return None
    return dict(row)


def _count_rows(db_path: Path, where: str = "", params: tuple = ()) -> int:
    """Return the number of rows in ``scrape_decision``, optionally filtered.

    Args:
        db_path: Path to the SQLite database file.
        where: Optional ``WHERE`` clause fragment (without the ``WHERE`` keyword).
        params: Query parameters for the ``WHERE`` clause.

    Returns:
        The row count.
    """
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    apply_pragmas(conn)
    sql = "SELECT COUNT(*) FROM scrape_decision"
    if where:
        sql += f" WHERE {where}"
    count = conn.execute(sql, params).fetchone()[0]
    conn.close()
    return count


# ---------------------------------------------------------------------------
# Tests — upsert
# ---------------------------------------------------------------------------


class TestDecisionWriterUpsert:
    """``upsert()`` tests."""

    def test_upsert_inserts_pending_row_with_epoch_timestamps(self, tmp_path: Path) -> None:
        """After ``upsert()`` a new row exists with ``status='pending'`` and epoch timestamps."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Inception (2010)"
        staging.mkdir(parents=True)
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Inception",
            extracted_year=2010,
            trigger="mid_band",
            candidates_json='[{"provider":"tmdb","provider_id":27205,"title":"Inception","year":2010,"score":0.85}]',
            run_uid="run-001",
        )

        assert _count_rows(db_path) == 1
        row = _select_row(db_path, 1)
        assert row is not None
        assert row["staging_path"] == str(staging)
        assert row["media_kind"] == "movie"
        assert row["extracted_title"] == "Inception"
        assert row["extracted_year"] == 2010
        assert row["trigger"] == "mid_band"
        assert row["status"] == "pending"
        assert row["run_uid"] == "run-001"
        assert row["created_at"] > 0
        assert row["updated_at"] > 0
        assert row["created_at"] == row["updated_at"]  # equal on insert
        assert row["resolution_json"] is None
        assert row["resolved_at"] is None

    def test_upsert_returns_the_affected_row_id(self, tmp_path: Path) -> None:
        """``upsert()`` returns the affected ``scrape_decision.id`` (C18).

        The web enqueue path uses this id to open the resolution deck on the
        freshly enqueued decision.
        """
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Inception (2010)"
        staging.mkdir(parents=True)
        first_id = writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Inception",
            extracted_year=2010,
            trigger="manual",
            candidates_json="[]",
            run_uid=None,
        )
        assert first_id == 1
        # Refreshing the same path returns the SAME id, not a new row.
        same_id = writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Inception",
            extracted_year=2010,
            trigger="manual",
            candidates_json="[]",
            run_uid=None,
        )
        assert same_id == first_id
        assert _count_rows(db_path) == 1

    def test_upsert_with_nullable_fields_none(self, tmp_path: Path) -> None:
        """``extracted_year=None`` and ``run_uid=None`` are stored as NULL."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Unknown Year"
        staging.mkdir(parents=True)
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Unknown Year",
            extracted_year=None,
            trigger="below_threshold",
            candidates_json="[]",
            run_uid=None,
        )

        row = _select_row(db_path, 1)
        assert row is not None
        assert row["extracted_year"] is None
        assert row["run_uid"] is None

    def test_upsert_nfc_dedup_same_row_no_duplicate(self, tmp_path: Path) -> None:
        """Same path supplied in NFD form updates the SAME row (NFC normalization)."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        # macOS filesystem uses NFD, so construct both forms explicitly.
        # "Pokémon" NFC = U+00E9 (LATIN SMALL LETTER E WITH ACUTE)
        # "Pokémon" NFD = "e" + U+0301 (COMBINING ACUTE ACCENT)
        nfc_name = "Pokémon"  # NFC — the normalised form the writer enforces
        nfd_name = unicodedata.normalize("NFD", nfc_name)  # NFD — what macFUSE yields
        assert nfc_name != nfd_name  # different code point sequences
        staging_nfc = tmp_path / "001-TVSHOWS" / nfc_name
        staging_nfc.mkdir(parents=True)

        # First upsert with NFC path.
        writer.upsert(
            staging_path=staging_nfc,
            media_kind="tvshow",
            extracted_title=nfc_name,
            extracted_year=2020,
            trigger="ambiguous",
            candidates_json='[{"provider":"tvdb","provider_id":100,"title":"Pokemon","year":2020,"score":0.82}]',
            run_uid="run-001",
        )
        assert _count_rows(db_path) == 1

        # Second upsert with NFD path — must update the SAME row, not insert a new one.
        # Use the full path so that NFC normalization produces the same stored value.
        staging_nfd = tmp_path / "001-TVSHOWS" / nfd_name
        writer.upsert(
            staging_path=staging_nfd,  # NFD form — writer normalizes to NFC internally
            media_kind="tvshow",
            extracted_title=nfd_name,
            extracted_year=2020,
            trigger="mid_band",
            candidates_json='[{"provider":"tvdb","provider_id":999,"title":"Pokemon","year":2020,"score":0.75}]',
            run_uid="run-002",
        )
        assert _count_rows(db_path) == 1  # still one row, no duplicate

        row = _select_row(db_path, 1)
        assert row["run_uid"] == "run-002"  # refreshed
        assert row["trigger"] == "mid_band"  # refreshed

    def test_upsert_refreshes_pending_row(self, tmp_path: Path) -> None:
        """Calling ``upsert()`` on an existing pending row refreshes its fields."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Refresh Test"
        staging.mkdir(parents=True)

        # Initial insert.
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Old Title",
            extracted_year=1999,
            trigger="below_threshold",
            candidates_json='[{"provider":"tmdb","provider_id":1,"title":"Old","year":1999,"score":0.3}]',
            run_uid="run-old",
        )
        row1 = _select_row(db_path, 1)
        created_at_1 = row1["created_at"]
        updated_at_1 = row1["updated_at"]
        assert row1["candidates_json"].startswith('[{"provider":"tmdb","provider_id":1')

        # Refresh with new data.
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="New Title",
            extracted_year=2000,
            trigger="mid_band",
            candidates_json='[{"provider":"tmdb","provider_id":2,"title":"New","year":2000,"score":0.7}]',
            run_uid="run-new",
        )
        row2 = _select_row(db_path, 1)
        assert row2["created_at"] == created_at_1  # unchanged
        assert row2["updated_at"] >= updated_at_1  # refreshed
        # Only candidates_json, trigger, run_uid, updated_at are refreshed
        # per DESIGN §4 — extracted_title/media_kind/extracted_year stay unchanged.
        assert row2["extracted_title"] == "Old Title"  # NOT refreshed
        assert row2["trigger"] == "mid_band"  # refreshed
        assert row2["run_uid"] == "run-new"
        assert row2["status"] == "pending"


class TestDecisionWriterUpsertNonResurrection:
    """``upsert()`` must never resurrect a non-pending row."""

    def test_upsert_does_not_resurrect_dismissed_row(self, tmp_path: Path) -> None:
        """A dismissed row is NOT revived — status stays dismissed, candidates unchanged."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Dismissed Movie"
        staging.mkdir(parents=True)

        # Insert, then dismiss.
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Dismissed Movie",
            extracted_year=2021,
            trigger="mid_band",
            candidates_json='[{"provider":"tmdb","provider_id":100,"title":"Dismissed Movie","year":2021,"score":0.6}]',
            run_uid="run-001",
        )
        writer.dismiss(1)

        # Verify dismissed.
        row = _select_row(db_path, 1)
        assert row["status"] == "dismissed"
        original_candidates = row["candidates_json"]

        # Try to upsert again — must NOT resurrect.
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Dismissed Movie (Revived)",
            extracted_year=2021,
            trigger="ambiguous",
            candidates_json='[{"provider":"tmdb","provider_id":999,"title":"Revived","year":2021,"score":0.9}]',
            run_uid="run-002",
        )

        row = _select_row(db_path, 1)
        assert row["status"] == "dismissed"  # still dismissed
        assert row["candidates_json"] == original_candidates  # unchanged
        assert row["run_uid"] == "run-001"  # unchanged

    def test_upsert_does_not_resurrect_resolved_row(self, tmp_path: Path) -> None:
        """A resolved row is NOT overwritten by a subsequent upsert."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Resolved Movie"
        staging.mkdir(parents=True)

        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Resolved Movie",
            extracted_year=2022,
            trigger="mid_band",
            candidates_json='[{"provider":"tmdb","provider_id":200,"title":"Resolved Movie","year":2022,"score":0.7}]',
            run_uid="run-001",
        )
        writer.resolve(1, provider="tmdb", provider_id=200)

        # Verify resolved.
        row = _select_row(db_path, 1)
        assert row["status"] == "resolved"

        # Try to upsert again — must NOT resurrect.
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Resolved Movie (Again)",
            extracted_year=2022,
            trigger="ambiguous",
            candidates_json='[{"provider":"tmdb","provider_id":999,"title":"Again","year":2022,"score":0.9}]',
            run_uid="run-002",
        )

        row = _select_row(db_path, 1)
        assert row["status"] == "resolved"  # still resolved

    def test_upsert_reopen_resurrects_resolved_row(self, tmp_path: Path) -> None:
        """``reopen=True`` re-opens a RESOLVED row to pending with fresh candidates.

        Root-cause regression (operator report): a legacy item resolved long ago but
        still non-identified (no NFO) must stay re-resolvable. The manual enqueue passes
        ``reopen=True`` so the resolved verdict is re-opened; without it the upsert
        no-ops (``WHERE status IN ('pending','superseded')``) and the item never
        re-enters the ``À résoudre`` deck. The pipeline's automatic upsert (reopen=False,
        the default) keeps the F07 protection — asserted by
        ``test_upsert_does_not_resurrect_resolved_row``.
        """
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Legacy Movie (2020)"
        staging.mkdir(parents=True)

        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Legacy Movie",
            extracted_year=2020,
            trigger="ambiguous",
            candidates_json='[{"provider":"tmdb","provider_id":1,"title":"Legacy Movie","year":2020,"score":0.7}]',
            run_uid="run-001",
        )
        writer.resolve(1, provider="tmdb", provider_id=1)
        assert _select_row(db_path, 1)["status"] == "resolved"

        # Operator explicitly re-resolves via the manual enqueue → reopen re-opens it.
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Legacy Movie",
            extracted_year=2020,
            trigger="manual",
            candidates_json='[{"provider":"tmdb","provider_id":42,"title":"Legacy Movie","year":2020,"score":0.95}]',
            run_uid=None,
            reopen=True,
        )

        row = _select_row(db_path, 1)
        assert row["status"] == "pending"  # re-opened
        assert "42" in row["candidates_json"]  # fresh candidates persisted
        assert row["resolution_json"] is None  # stale verdict cleared
        assert row["resolved_at"] is None

    def test_upsert_revives_superseded_row(self, tmp_path: Path) -> None:
        """F07 — a superseded row IS revived to pending when re-enqueued.

        A folder re-created at a path a previous run superseded (re-download,
        retry after a failed grab) must re-enter the queue rather than being
        permanently blacklisted.  The revive resets created_at and clears the
        stale resolution fields; resolved/dismissed rows (operator verdicts)
        are still never resurrected (separate tests above).
        """
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Superseded Movie"
        staging.mkdir(parents=True)

        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Superseded Movie",
            extracted_year=2023,
            trigger="mid_band",
            candidates_json=(
                '[{"provider":"tmdb","provider_id":300,"title":"Superseded Movie","year":2023,"score":0.7}]'
            ),
            run_uid="run-001",
        )

        # Simulate a prior GC + stale resolution artifacts on the row.
        conn = sqlite3.connect(str(db_path), isolation_level=None)
        apply_pragmas(conn)
        conn.execute(
            "UPDATE scrape_decision SET status = 'superseded', "
            'resolution_json = \'{"provider":"tmdb","provider_id":1,"via":"pick"}\', '
            "resolved_at = 1.0 WHERE id = 1"
        )
        conn.commit()
        conn.close()

        # Re-enqueue (the path exists again) — must revive to pending.
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Superseded Movie (Revived)",
            extracted_year=2023,
            trigger="ambiguous",
            candidates_json='[{"provider":"tmdb","provider_id":999,"title":"Revived","year":2023,"score":0.9}]',
            run_uid="run-002",
        )

        row = _select_row(db_path, 1)
        assert row["status"] == "pending"  # revived
        assert row["trigger"] == "ambiguous"  # refreshed
        assert row["run_uid"] == "run-002"
        assert row["resolution_json"] is None  # stale artifacts cleared
        assert row["resolved_at"] is None


# ---------------------------------------------------------------------------
# Tests — mark_superseded_orphans
# ---------------------------------------------------------------------------


class TestDecisionWriterMarkSupersededOrphans:
    """``mark_superseded_orphans()`` tests."""

    def test_orphans_superseded_missing_paths(self, tmp_path: Path) -> None:
        """Pending rows whose staging path is gone are marked superseded."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        # Row 1 — path exists.
        existing = tmp_path / "001-MOVIES" / "Exists"
        existing.mkdir(parents=True)
        writer.upsert(
            staging_path=existing,
            media_kind="movie",
            extracted_title="Exists",
            extracted_year=2020,
            trigger="mid_band",
            candidates_json="[]",
            run_uid="run-001",
        )

        # Row 2 — path does not exist (never created).
        writer.upsert(
            staging_path=tmp_path / "001-MOVIES" / "Gone",
            media_kind="movie",
            extracted_title="Gone",
            extracted_year=2021,
            trigger="below_threshold",
            candidates_json="[]",
            run_uid="run-001",
        )

        # Row 3 — path created then deleted.
        deleted = tmp_path / "001-MOVIES" / "Deleted"
        deleted.mkdir(parents=True)
        writer.upsert(
            staging_path=deleted,
            media_kind="movie",
            extracted_title="Deleted",
            extracted_year=2022,
            trigger="ambiguous",
            candidates_json="[]",
            run_uid="run-001",
        )
        deleted.rmdir()  # now gone

        writer.mark_superseded_orphans()

        # Row 1 — still pending (path exists).
        row1 = _select_row(db_path, 1)
        assert row1["status"] == "pending"

        # Row 2 — superseded (path never existed).
        row2 = _select_row(db_path, 2)
        assert row2["status"] == "superseded"

        # Row 3 — superseded (path deleted).
        row3 = _select_row(db_path, 3)
        assert row3["status"] == "superseded"

    def test_orphans_keeps_a_folder_on_an_unmounted_volume(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A folder missing from an unmounted volume is out of sight, not gone: its decision stays pending."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)
        writer.upsert(
            staging_path="/Volumes/Away/staging/Film (2001)",
            media_kind="movie",
            extracted_title="Film",
            extracted_year=2001,
            trigger="mid_band",
            candidates_json="[]",
            run_uid="run-001",
        )
        monkeypatch.setattr("personalscraper.scraper.decision_writer.is_mounted", lambda volume: False)

        writer.mark_superseded_orphans()

        assert _select_row(db_path, 1)["status"] == "pending"

    def test_orphans_leaves_non_pending_alone(self, tmp_path: Path) -> None:
        """Only pending rows are tested; resolved/dismissed rows are untouched."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        # Row 1 — resolved, path exists.
        existing = tmp_path / "001-MOVIES" / "ResolvedExists"
        existing.mkdir(parents=True)
        writer.upsert(
            staging_path=existing,
            media_kind="movie",
            extracted_title="ResolvedExists",
            extracted_year=2020,
            trigger="mid_band",
            candidates_json="[]",
            run_uid="run-001",
        )
        writer.resolve(1, provider="tmdb", provider_id=1)

        # Row 2 — dismissed, path gone.
        writer.upsert(
            staging_path=tmp_path / "001-MOVIES" / "DismissedGone",
            media_kind="movie",
            extracted_title="DismissedGone",
            extracted_year=2021,
            trigger="below_threshold",
            candidates_json="[]",
            run_uid="run-001",
        )
        writer.dismiss(2)

        writer.mark_superseded_orphans()

        # Row 1 — still resolved (not touched by orphan GC).
        row1 = _select_row(db_path, 1)
        assert row1["status"] == "resolved"

        # Row 2 — still dismissed (not touched by orphan GC).
        row2 = _select_row(db_path, 2)
        assert row2["status"] == "dismissed"


# ---------------------------------------------------------------------------
# Tests — resolve
# ---------------------------------------------------------------------------


class TestDecisionWriterResolve:
    """``resolve()`` tests."""

    def test_resolve_sets_status_and_resolution_json(self, tmp_path: Path) -> None:
        """After ``resolve()`` the row has status resolved and resolution_json populated.

        Design: docs/reference/indexer-json-shapes.md#scrape_decisionresolution_json
        Contract: Calling resolve() on a pending decision row sets status to
        'resolved', populates resolution_json with a dict containing provider,
        provider_id, and via, and sets resolved_at to a positive epoch timestamp.
        """
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Resolve Me"
        staging.mkdir(parents=True)
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Resolve Me",
            extracted_year=2024,
            trigger="mid_band",
            candidates_json="[]",
            run_uid="run-001",
        )

        writer.resolve(1, provider="tmdb", provider_id=27205, via="pick")

        row = _select_row(db_path, 1)
        assert row["status"] == "resolved"
        assert row["resolved_at"] is not None
        assert row["resolved_at"] > 0
        resolution = json.loads(row["resolution_json"])
        assert resolution["provider"] == "tmdb"
        assert resolution["provider_id"] == 27205
        assert resolution["via"] == "pick"

    def test_resolve_default_via(self, tmp_path: Path) -> None:
        """When ``via`` is omitted, it defaults to ``'pick'``."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-TVSHOWS" / "Default Via"
        staging.mkdir(parents=True)
        writer.upsert(
            staging_path=staging,
            media_kind="tvshow",
            extracted_title="Default Via",
            extracted_year=2024,
            trigger="ambiguous",
            candidates_json="[]",
            run_uid="run-001",
        )

        writer.resolve(1, provider="tvdb", provider_id=78901)

        row = _select_row(db_path, 1)
        resolution = json.loads(row["resolution_json"])
        assert resolution["via"] == "pick"

    def test_resolve_search_override(self, tmp_path: Path) -> None:
        """``via='search_override'`` is recorded correctly."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Search Override"
        staging.mkdir(parents=True)
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Search Override",
            extracted_year=2024,
            trigger="mid_band",
            candidates_json="[]",
            run_uid="run-001",
        )

        writer.resolve(1, provider="tmdb", provider_id=999, via="search_override")

        row = _select_row(db_path, 1)
        resolution = json.loads(row["resolution_json"])
        assert resolution["via"] == "search_override"


# ---------------------------------------------------------------------------
# Tests — dismiss
# ---------------------------------------------------------------------------


class TestDecisionWriterDismiss:
    """``dismiss()`` tests."""

    def test_dismiss_sets_status(self, tmp_path: Path) -> None:
        """After ``dismiss()`` the row has ``status='dismissed'``."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Dismiss Me"
        staging.mkdir(parents=True)
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Dismiss Me",
            extracted_year=2024,
            trigger="mid_band",
            candidates_json="[]",
            run_uid="run-001",
        )

        writer.dismiss(1)

        row = _select_row(db_path, 1)
        assert row["status"] == "dismissed"
        assert row["updated_at"] > 0

    def test_dismiss_preserves_other_fields(self, tmp_path: Path) -> None:
        """Dismissing does not alter ``created_at``, ``candidates_json``, etc."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)

        staging = tmp_path / "001-MOVIES" / "Dismiss Preserve"
        staging.mkdir(parents=True)
        writer.upsert(
            staging_path=staging,
            media_kind="movie",
            extracted_title="Dismiss Preserve",
            extracted_year=2024,
            trigger="below_threshold",
            candidates_json='[{"provider":"tmdb","provider_id":42,"title":"DP","year":2024,"score":0.4}]',
            run_uid="run-001",
        )

        row_before = _select_row(db_path, 1)
        writer.dismiss(1)
        row_after = _select_row(db_path, 1)

        assert row_after["created_at"] == row_before["created_at"]
        assert row_after["candidates_json"] == row_before["candidates_json"]
        assert row_after["extracted_title"] == "Dismiss Preserve"


# ---------------------------------------------------------------------------
# Tests — fail-soft
# ---------------------------------------------------------------------------


class TestDecisionWriterFailSoft:
    """Fail-soft tests — the writer must never raise."""

    def test_upsert_bad_db_path_does_not_raise(self, tmp_path: Path) -> None:
        """Pointing at a non-existent directory does not raise."""
        writer = DecisionWriter(tmp_path / "nonexistent" / "app.db")
        # Must not raise.
        writer.upsert(
            staging_path="/some/path",
            media_kind="movie",
            extracted_title="Test",
            extracted_year=2020,
            trigger="mid_band",
            candidates_json="[]",
            run_uid="run-fs",
        )

    def test_upsert_dropped_table_does_not_raise(self, tmp_path: Path) -> None:
        """Dropping the table before upsert does not raise."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        # Drop the table to simulate schema mismatch.
        conn = sqlite3.connect(str(db_path), isolation_level=None)
        apply_pragmas(conn)
        conn.execute("DROP TABLE scrape_decision")
        conn.commit()
        conn.close()

        writer = DecisionWriter(db_path)
        # Must not raise.
        writer.upsert(
            staging_path="/some/path",
            media_kind="movie",
            extracted_title="Test",
            extracted_year=2020,
            trigger="mid_band",
            candidates_json="[]",
            run_uid="run-fs",
        )

    def test_mark_superseded_orphans_bad_db_path_does_not_raise(self, tmp_path: Path) -> None:
        """Pointing at a non-existent directory does not raise."""
        writer = DecisionWriter(tmp_path / "nonexistent" / "app.db")
        # Must not raise.
        writer.mark_superseded_orphans()

    def test_resolve_bad_db_path_raises(self, tmp_path: Path) -> None:
        """F05/F29 — resolve is fail-loud: a DB error raises DecisionWriteError.

        The operator-verdict path must never silently report success when the
        status write could not land.
        """
        writer = DecisionWriter(_unusable_store(tmp_path))
        with pytest.raises(DecisionWriteError):
            writer.resolve(1, provider="tmdb", provider_id=1)

    def test_dismiss_bad_db_path_raises(self, tmp_path: Path) -> None:
        """F29 — dismiss is fail-loud: a DB error raises DecisionWriteError."""
        writer = DecisionWriter(_unusable_store(tmp_path))
        with pytest.raises(DecisionWriteError):
            writer.dismiss(1)

    def test_resolve_non_pending_returns_false(self, tmp_path: Path) -> None:
        """F28/F34 — resolve of a non-pending row returns False, leaves it unchanged."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)
        writer.upsert("/p", "movie", "T", 2020, "mid_band", "[]", None)
        assert writer.resolve(1, "tmdb", 1) is True  # first resolve wins
        # Second resolve on the now-resolved row: no-op, returns False.
        assert writer.resolve(1, "tmdb", 2) is False
        row = _select_row(db_path, 1)
        assert row["status"] == "resolved"
        assert '"provider_id": 1' in row["resolution_json"]  # not overwritten to 2

    def test_dismiss_non_pending_returns_false(self, tmp_path: Path) -> None:
        """F28/F33 — dismiss of a resolved row returns False, preserves resolution."""
        db_path = tmp_path / "app.db"
        _create_db(db_path)
        writer = DecisionWriter(db_path)
        writer.upsert("/p", "movie", "T", 2020, "mid_band", "[]", None)
        assert writer.resolve(1, "tmdb", 1, via="pick") is True
        # Dismiss on a resolved row must not flip it.
        assert writer.dismiss(1) is False
        row = _select_row(db_path, 1)
        assert row["status"] == "resolved"
        assert row["resolution_json"] is not None

    def test_insert_on_path_that_is_a_file_not_a_db_does_not_raise(self, tmp_path: Path) -> None:
        """Pointing at a regular file that is not a SQLite DB does not raise."""
        not_a_db = tmp_path / "not_a_db.txt"
        not_a_db.write_text("hello")
        writer = DecisionWriter(not_a_db)
        # Must not raise (sqlite3 will complain but we catch it).
        writer.upsert(
            staging_path="/some/path",
            media_kind="movie",
            extracted_title="Test",
            extracted_year=2020,
            trigger="mid_band",
            candidates_json="[]",
            run_uid="run-fs",
        )


def test_upsert_writes_nothing_on_a_newer_store(tmp_path: Path) -> None:
    """An ``app.db`` past the last app migration gets no decision row and keeps its version."""
    db_path = tmp_path / "app.db"
    _create_db(db_path)
    newer = max(int(p.name.split("_")[0]) for p in APP_MIGRATIONS_DIR.glob("*.sql")) + 1
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(f"PRAGMA user_version = {newer}")
    conn.close()

    result = DecisionWriter(db_path).upsert(
        tmp_path / "Some.Show", "tv", "Some Show", None, "pipeline", "[]", run_uid=None
    )

    assert result is None
    with sqlite3.connect(str(db_path)) as check:
        assert check.execute("SELECT COUNT(*) FROM scrape_decision").fetchone()[0] == 0
        assert check.execute("PRAGMA user_version").fetchone()[0] == newer
    check.close()


def _refusing(monkeypatch: pytest.MonkeyPatch, times: int) -> list[float]:
    """Have the store refuse its first opens as busy, and the waits between two tries pass at once.

    Args:
        monkeypatch: The test's monkeypatch.
        times: How many opens are refused.

    Returns:
        The waits asked.
    """
    opened = decision_writer.connect_for_write
    refused = iter(range(times))
    waited: list[float] = []

    def busy(db_path: Path) -> sqlite3.Connection:
        if next(refused, None) is not None:
            raise sqlite3.OperationalError("database is locked")
        return opened(db_path)

    monkeypatch.setattr(decision_writer, "connect_for_write", busy)
    monkeypatch.setattr(decision_writer.time, "sleep", waited.append)
    return waited


def test_a_question_refused_by_a_busy_store_is_written_at_a_later_try(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two tries refused, the third writes: the person is asked."""
    db_path = tmp_path / "app.db"
    _create_db(db_path)
    waited = _refusing(monkeypatch, 2)

    decision_id = DecisionWriter(db_path).upsert("/s/Heat", "movie", "Heat", None, "mid_band", "[]", None)

    assert decision_id is not None
    row = _select_row(db_path, decision_id)
    assert row is not None and row["status"] == "pending"
    assert waited == list(decision_writer.WRITE_RETRY_WAITS_S)


def test_a_question_no_try_could_write_is_said_unwritten_as_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The caller is told by ``None``, and the line is an error, which the health check pushes."""
    db_path = tmp_path / "app.db"
    _create_db(db_path)
    _refusing(monkeypatch, 9)

    assert DecisionWriter(db_path).upsert("/s/Heat", "movie", "Heat", None, "mid_band", "[]", None) is None

    assert [r.levelname for r in caplog.records if "upsert_failed" in r.getMessage()] == ["ERROR"]


def test_a_decision_follows_its_folder_at_a_later_try(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rename whose record was refused once is not lost: the decision is found by the new name."""
    db_path = tmp_path / "app.db"
    _create_db(db_path)
    writer = DecisionWriter(db_path)
    decision_id = writer.upsert("/s/Heat", "movie", "Heat", None, "mid_band", "[]", None)
    assert decision_id is not None
    _refusing(monkeypatch, 1)

    writer.follow("/s/Heat", "/s/Heat (1995)")

    row = _select_row(db_path, decision_id)
    assert row is not None and row["staging_path"] == "/s/Heat (1995)"
