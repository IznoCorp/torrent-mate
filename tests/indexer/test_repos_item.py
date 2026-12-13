"""Repo-specific tests for item_repo: find_by_tmdb_id, upsert_attr, cascade delete.

Focuses on behaviors not covered by the round-trip tests in test_schema.py:
- find_by_tmdb_id lookup
- upsert_attr (insert + conflict-update)
- cascade delete: deleting a media_item removes its item_attribute rows
- find_on_disk query helper (7.4)
- find_items_needing_rescrape query helper (7.4)
"""

from __future__ import annotations

import dataclasses
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Literal

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.schema import ItemAttributeRow, MediaItemRow
from tests._legacy_ids import legacy_external_ids_json
from tests._provider_ids import fixture_ids

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """Open an in-memory SQLite DB seeded with the full migration chain.

    Returns:
        An open :class:`sqlite3.Connection` with the full schema applied.
    """
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    return c


def _make_item(tmdb_id: int | None = None, kind: Literal["movie", "show"] = "movie") -> MediaItemRow:
    """Return a minimal MediaItemRow.

    Args:
        tmdb_id: Optional TMDB numeric ID.
        kind: Media kind: ``'movie'`` or ``'show'``.

    Returns:
        Populated :class:`MediaItemRow` ready for insertion.
    """
    now = int(time.time())
    return MediaItemRow(
        id=0,
        kind=kind,
        title="Test Item",
        title_sort="Test Item",
        original_title=None,
        year=2024,
        category_id="movies",
        external_ids_json=legacy_external_ids_json(tmdb_id=tmdb_id),
        ratings_json=None,
        canonical_provider=None,
        nfo_status=None,
        artwork_json=None,
        date_created=now,
        date_modified=now,
        date_metadata_refreshed=None,
        is_locked=0,
        preferred_lang="en",
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_insert_item_returns_rowid(conn: sqlite3.Connection) -> None:
    """Insert returns a positive rowid on success."""
    rowid = item_repo.insert(conn, _make_item())
    assert isinstance(rowid, int)
    assert rowid > 0


def test_find_by_tmdb_id_returns_matching_row(conn: sqlite3.Connection) -> None:
    """find_by_tmdb_id returns the inserted row when the TMDB ID matches."""
    item_repo.insert(conn, _make_item(tmdb_id=99001))
    row = item_repo.find_by_tmdb_id(conn, 99001)
    assert row is not None
    import json as _json  # noqa: PLC0415

    assert _json.loads(row.external_ids_json)["tmdb"]["series_id"] == "99001"
    assert row.title == "Test Item"


def test_find_by_tmdb_id_returns_none_when_not_found(conn: sqlite3.Connection) -> None:
    """find_by_tmdb_id returns None when no row matches the given TMDB ID."""
    result = item_repo.find_by_tmdb_id(conn, 99999)
    assert result is None


def test_upsert_attr_inserts_new_attribute(conn: sqlite3.Connection) -> None:
    """upsert_attr inserts a new item_attribute row."""
    item_id = item_repo.insert(conn, _make_item())
    attr = ItemAttributeRow(item_id=item_id, key="rating", value="8.5")
    rowid = item_repo.upsert_attr(conn, attr)
    assert rowid > 0

    fetched = item_repo.get_attr(conn, item_id, "rating")
    assert fetched is not None
    assert fetched.value == "8.5"


def test_upsert_attr_updates_existing_value_on_conflict(conn: sqlite3.Connection) -> None:
    """upsert_attr replaces the value when (item_id, key) already exists."""
    item_id = item_repo.insert(conn, _make_item())
    attr_v1 = ItemAttributeRow(item_id=item_id, key="rating", value="7.0")
    item_repo.upsert_attr(conn, attr_v1)

    attr_v2 = ItemAttributeRow(item_id=item_id, key="rating", value="9.1")
    item_repo.upsert_attr(conn, attr_v2)

    fetched = item_repo.get_attr(conn, item_id, "rating")
    assert fetched is not None
    assert fetched.value == "9.1"


def test_cascade_delete_item_removes_attributes(conn: sqlite3.Connection) -> None:
    """Deleting a media_item cascades to remove its item_attribute rows (ON DELETE CASCADE)."""
    item_id = item_repo.insert(conn, _make_item())
    item_repo.upsert_attr(conn, ItemAttributeRow(item_id=item_id, key="k1", value="v1"))
    item_repo.upsert_attr(conn, ItemAttributeRow(item_id=item_id, key="k2", value="v2"))

    # Verify attributes exist before deletion
    assert item_repo.get_attr(conn, item_id, "k1") is not None
    assert item_repo.get_attr(conn, item_id, "k2") is not None

    # Delete the parent item
    deleted = item_repo.delete(conn, item_id)
    assert deleted is True

    # Attributes should have been removed by CASCADE
    assert item_repo.get_attr(conn, item_id, "k1") is None
    assert item_repo.get_attr(conn, item_id, "k2") is None


def test_delete_nonexistent_item_returns_false(conn: sqlite3.Connection) -> None:
    """Delete returns False when the given id does not exist."""
    result = item_repo.delete(conn, 9999)
    assert result is False


# ---------------------------------------------------------------------------
# Helpers for find_on_disk / find_items_needing_rescrape tests
# ---------------------------------------------------------------------------


def _insert_disk(conn: sqlite3.Connection, mount: str, uuid: str = "disk-uuid-1") -> int:
    """Insert a mounted disk row and return its PK.

    Args:
        conn: Open SQLite connection.
        mount: Mount-path string for the disk.
        uuid: Unique volume UUID string.

    Returns:
        PK of the inserted disk row.
    """
    cursor = conn.execute(
        "INSERT INTO disk (uuid, label, mount_path, last_seen_at, is_mounted, unreachable_strikes) "
        "VALUES (?, ?, ?, ?, 1, 0)",
        (uuid, "TestDisk", mount, int(time.time())),
    )
    return cursor.lastrowid  # type: ignore[return-value]


def _insert_path(conn: sqlite3.Connection, disk_id: int, rel_path: str) -> int:
    """Insert a path row and return its PK.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the owning disk.
        rel_path: Relative directory path string.

    Returns:
        PK of the inserted path row.
    """
    cursor = conn.execute(
        "INSERT INTO path (disk_id, rel_path) VALUES (?, ?)",
        (disk_id, rel_path),
    )
    return cursor.lastrowid  # type: ignore[return-value]


def _insert_release_and_file(conn: sqlite3.Connection, item_id: int, path_id: int) -> None:
    """Insert a minimal media_release + media_file chain for an item.

    Args:
        conn: Open SQLite connection.
        item_id: PK of the owning media_item.
        path_id: PK of the path row for the file.
    """
    cursor = conn.execute(
        "INSERT INTO media_release (item_id, quality) VALUES (?, '1080p')",
        (item_id,),
    )
    release_id: int = cursor.lastrowid  # type: ignore[assignment]
    conn.execute(
        "INSERT INTO media_file "
        "(release_id, path_id, filename, size_bytes, mtime_ns, oshash, scan_generation, last_verified_at) "
        "VALUES (?, ?, 'video.mkv', 1000000, 1000000000, 'aabbccddeeff0011', 1, ?)",
        (release_id, path_id, int(time.time())),
    )


def _make_item_with_nfo(
    nfo_status: Literal["valid", "invalid", "missing"] | None = None,
    date_metadata_refreshed: int | None = None,
    is_locked: int = 0,
    title: str = "Test Movie",
) -> MediaItemRow:
    """Return a MediaItemRow with configurable NFO status and refresh date.

    Args:
        nfo_status: One of ``'valid'``, ``'invalid'``, ``'missing'``, or ``None``.
        date_metadata_refreshed: Unix epoch seconds, or ``None``.
        is_locked: 0 (default) or 1.
        title: Display title to store (default ``'Test Movie'``).

    Returns:
        Populated :class:`MediaItemRow` ready for insertion.
    """
    now = int(time.time())
    return MediaItemRow(
        id=0,
        kind="movie",
        title=title,
        title_sort=title,
        original_title=None,
        year=2024,
        category_id="movies",
        external_ids_json="{}",
        ratings_json=None,
        canonical_provider=None,
        nfo_status=nfo_status,
        artwork_json=None,
        date_created=now,
        date_modified=now,
        date_metadata_refreshed=date_metadata_refreshed,
        is_locked=is_locked,
        preferred_lang="fr",
    )


# ---------------------------------------------------------------------------
# find_on_disk tests
# ---------------------------------------------------------------------------


class TestFindOnDisk:
    """Tests for item_repo.find_on_disk."""

    def test_returns_items_linked_to_disk(self, conn: sqlite3.Connection) -> None:
        """Items with files on the target disk are returned."""
        disk_id = _insert_disk(conn, "/Volumes/Disk1")
        path_id = _insert_path(conn, disk_id, "MOVIES/Movie A (2024)")
        item_id = item_repo.insert(conn, _make_item_with_nfo(nfo_status="valid"))
        _insert_release_and_file(conn, item_id, path_id)

        results = item_repo.find_on_disk(conn, disk_id)

        assert len(results) == 1
        item_row, mount, rel = results[0]
        assert item_row.id == item_id
        assert mount == "/Volumes/Disk1"
        assert rel == "MOVIES/Movie A (2024)"

    def test_does_not_return_items_on_other_disk(self, conn: sqlite3.Connection) -> None:
        """Items whose files reside on a different disk are excluded."""
        disk1_id = _insert_disk(conn, "/Volumes/Disk1", uuid="uuid-1")
        disk2_id = _insert_disk(conn, "/Volumes/Disk2", uuid="uuid-2")
        path1_id = _insert_path(conn, disk1_id, "MOVIES/Movie A (2024)")
        path2_id = _insert_path(conn, disk2_id, "MOVIES/Movie B (2023)")
        item_a = item_repo.insert(conn, _make_item_with_nfo(nfo_status="valid", title="Movie A"))
        item_b = item_repo.insert(conn, _make_item_with_nfo(nfo_status="valid", title="Movie B"))
        _insert_release_and_file(conn, item_a, path1_id)
        _insert_release_and_file(conn, item_b, path2_id)

        results = item_repo.find_on_disk(conn, disk1_id)

        ids = [r[0].id for r in results]
        assert item_a in ids
        assert item_b not in ids

    def test_empty_result_when_disk_has_no_files(self, conn: sqlite3.Connection) -> None:
        """Returns an empty list when no media_file rows link to the disk."""
        disk_id = _insert_disk(conn, "/Volumes/Disk1")
        # Insert item and path but NO media_file row.
        item_repo.insert(conn, _make_item_with_nfo(nfo_status="valid"))

        results = item_repo.find_on_disk(conn, disk_id)

        assert results == []


# ---------------------------------------------------------------------------
# find_items_needing_rescrape tests
# ---------------------------------------------------------------------------


class TestFindItemsNeedingRescrape:
    """Tests for item_repo.find_items_needing_rescrape."""

    def _setup_item_on_disk(
        self,
        conn: sqlite3.Connection,
        disk_id: int,
        nfo_status: Literal["valid", "invalid", "missing"] | None,
        date_refreshed: int | None = None,
        is_locked: int = 0,
    ) -> int:
        """Insert a media_item with a file on disk_id; return item PK.

        Args:
            conn: Open SQLite connection.
            disk_id: PK of the disk row.
            nfo_status: NFO status string.
            date_refreshed: Optional metadata refresh timestamp.
            is_locked: Whether the item is locked.

        Returns:
            PK of the inserted media_item.
        """
        rel = f"MOVIES/Item-{nfo_status}-{date_refreshed}"
        path_id = _insert_path(conn, disk_id, rel)
        item_id = item_repo.insert(
            conn,
            _make_item_with_nfo(
                nfo_status=nfo_status,
                date_metadata_refreshed=date_refreshed,
                is_locked=is_locked,
            ),
        )
        _insert_release_and_file(conn, item_id, path_id)
        return item_id

    def test_returns_item_with_invalid_nfo(self, conn: sqlite3.Connection) -> None:
        """Items with nfo_status='invalid' are returned."""
        disk_id = _insert_disk(conn, "/Volumes/Disk1")
        item_id = self._setup_item_on_disk(conn, disk_id, nfo_status="invalid")

        results = item_repo.find_items_needing_rescrape(conn)

        ids = [r[0].id for r in results]
        assert item_id in ids

    def test_returns_item_with_missing_nfo(self, conn: sqlite3.Connection) -> None:
        """Items with nfo_status='missing' are returned."""
        disk_id = _insert_disk(conn, "/Volumes/Disk1")
        item_id = self._setup_item_on_disk(conn, disk_id, nfo_status="missing")

        results = item_repo.find_items_needing_rescrape(conn)

        ids = [r[0].id for r in results]
        assert item_id in ids

    def test_returns_item_with_null_refresh_date(self, conn: sqlite3.Connection) -> None:
        """Items with date_metadata_refreshed=NULL are returned even if nfo='valid'."""
        disk_id = _insert_disk(conn, "/Volumes/Disk1")
        # nfo_status='valid' but never refreshed — must still appear
        item_id = self._setup_item_on_disk(conn, disk_id, nfo_status="valid", date_refreshed=None)

        results = item_repo.find_items_needing_rescrape(conn)

        ids = [r[0].id for r in results]
        assert item_id in ids

    def test_excludes_valid_and_refreshed_item(self, conn: sqlite3.Connection) -> None:
        """Items with nfo_status='valid' AND a refresh date are excluded."""
        disk_id = _insert_disk(conn, "/Volumes/Disk1")
        item_id = self._setup_item_on_disk(conn, disk_id, nfo_status="valid", date_refreshed=int(time.time()))

        results = item_repo.find_items_needing_rescrape(conn)

        ids = [r[0].id for r in results]
        assert item_id not in ids

    def test_excludes_locked_items(self, conn: sqlite3.Connection) -> None:
        """Locked items (is_locked=1) are excluded regardless of NFO status."""
        disk_id = _insert_disk(conn, "/Volumes/Disk1")
        item_id = self._setup_item_on_disk(conn, disk_id, nfo_status="invalid", is_locked=1)

        results = item_repo.find_items_needing_rescrape(conn)

        ids = [r[0].id for r in results]
        assert item_id not in ids

    def test_result_includes_mount_path_and_rel_path(self, conn: sqlite3.Connection) -> None:
        """Each result triple includes the correct mount and rel path."""
        disk_id = _insert_disk(conn, "/Volumes/Disk1")
        self._setup_item_on_disk(conn, disk_id, nfo_status="missing")

        results = item_repo.find_items_needing_rescrape(conn)

        assert len(results) == 1
        _, mount, rel = results[0]
        assert mount == "/Volumes/Disk1"
        assert "MOVIES" in rel


# ---------------------------------------------------------------------------
# _canonical_title whitespace handling (11.5 S3)
# ---------------------------------------------------------------------------


def test_canonical_title_strips_double_space_year() -> None:
    """``"Movie  (2020)"`` (double space) canonicalises to ``"Movie"``."""
    assert item_repo._canonical_title("Movie  (2020)") == "Movie"


def test_canonical_title_strips_no_space_year() -> None:
    """``"Movie(2020)"`` (no space) canonicalises to ``"Movie"``."""
    assert item_repo._canonical_title("Movie(2020)") == "Movie"


# ---------------------------------------------------------------------------
# RT-1 regression: upsert UPDATE branch must persist date_metadata_refreshed
# ---------------------------------------------------------------------------


class TestUpsertUpdatePersistsDateMetadataRefreshed:
    """Regression tests for the upsert UPDATE branch writing date_metadata_refreshed.

    Before the fix, both UPDATE statements in ``item_repo.upsert`` omitted the
    ``date_metadata_refreshed`` column, so the column kept its original value
    (NULL) even when the incoming row carried a non-NULL epoch.  This caused
    1909 NULL rows to remain un-backfilled across re-scans, breaking the
    incremental rescrape predicate (``date_metadata_refreshed IS NULL`` matched
    the whole library).
    """

    def test_upsert_update_branch_backfills_date_metadata_refreshed(self, conn: sqlite3.Connection) -> None:
        """UPDATE branch of upsert overwrites NULL date_metadata_refreshed with the new epoch.

        Sequence:
        1. Insert a row with ``date_metadata_refreshed=None`` (initial scan).
        2. Upsert the SAME logical item (same title/kind/year → UPDATE branch)
           with ``date_metadata_refreshed=<epoch>``.
        3. Assert the persisted row now carries ``<epoch>``, not ``None``.
        """
        epoch = int(time.time())

        # Step 1: insert — date_metadata_refreshed starts as NULL.
        initial = _make_item_with_nfo(
            nfo_status="valid",
            date_metadata_refreshed=None,
            title="Refresh Target",
        )
        item_id = item_repo.insert(conn, initial)

        # Confirm the inserted row has NULL.
        row_before = item_repo.get_by_id(conn, item_id)
        assert row_before is not None
        assert row_before.date_metadata_refreshed is None, (
            "Precondition: row must start with NULL date_metadata_refreshed"
        )

        # Step 2: upsert the same logical item with a non-NULL refresh epoch.
        updated = _make_item_with_nfo(
            nfo_status="valid",
            date_metadata_refreshed=epoch,
            title="Refresh Target",  # same canonical title → UPDATE branch
        )
        returned_id = item_repo.upsert(conn, updated)

        # The upsert must have taken the UPDATE path (same id returned).
        assert returned_id == item_id, f"Expected upsert to UPDATE row {item_id}, got new id {returned_id}"

        # Step 3: verify the column was written.
        row_after = item_repo.get_by_id(conn, item_id)
        assert row_after is not None
        assert row_after.date_metadata_refreshed == epoch, (
            f"upsert UPDATE branch did not persist date_metadata_refreshed: "
            f"expected {epoch}, got {row_after.date_metadata_refreshed}"
        )

    def test_upsert_update_year_heal_branch_also_backfills_date_metadata_refreshed(
        self, conn: sqlite3.Connection
    ) -> None:
        """Year-heal UPDATE path also writes date_metadata_refreshed.

        The year-heal branch (existing.year is None, incoming row carries an
        explicit year) is a second UPDATE statement.  This test confirms it too
        persists ``date_metadata_refreshed`` — previously it was also missing
        the column.
        """
        epoch = int(time.time())

        # Insert a year-less row.
        initial = MediaItemRow(
            id=0,
            kind="movie",
            title="Ageless Movie",
            title_sort="Ageless Movie",
            original_title=None,
            year=None,  # year-less → stored as NULL
            category_id="movies",
            external_ids_json="{}",
            ratings_json=None,
            canonical_provider=None,
            nfo_status="valid",
            artwork_json=None,
            date_created=int(time.time()),
            date_modified=int(time.time()),
            date_metadata_refreshed=None,
            is_locked=0,
            preferred_lang="fr",
        )
        item_id = item_repo.insert(conn, initial)

        # Upsert an incoming row that carries an explicit year (triggers year-heal path).
        updated = MediaItemRow(
            id=0,
            kind="movie",
            title="Ageless Movie",
            title_sort="Ageless Movie",
            original_title=None,
            year=2020,  # explicit year triggers the year-heal UPDATE branch
            category_id="movies",
            external_ids_json="{}",
            ratings_json=None,
            canonical_provider=None,
            nfo_status="valid",
            artwork_json=None,
            date_created=int(time.time()),
            date_modified=int(time.time()),
            date_metadata_refreshed=epoch,
            is_locked=0,
            preferred_lang="fr",
        )
        returned_id = item_repo.upsert(conn, updated)
        assert returned_id == item_id

        row_after = item_repo.get_by_id(conn, item_id)
        assert row_after is not None
        assert row_after.date_metadata_refreshed == epoch, (
            f"Year-heal UPDATE branch did not persist date_metadata_refreshed: "
            f"expected {epoch}, got {row_after.date_metadata_refreshed}"
        )

    def test_upsert_update_preserves_date_metadata_refreshed_on_none(self, conn: sqlite3.Connection) -> None:
        """UPDATE with date_metadata_refreshed=None PRESERVES the existing epoch (COALESCE).

        The dispatch re-index path (``media_index.py``) calls ``build_item_row``
        WITHOUT a scan epoch, so a re-dispatch of an already-scanned item carries
        ``None``. A plain ``= ?`` UPDATE would clobber the scan's backfill to NULL;
        ``COALESCE(?, date_metadata_refreshed)`` preserves it. (Invalid items stay
        rescrape candidates via the ``nfo_status != 'valid'`` arm regardless.)
        Sequence: insert with <epoch>, re-upsert the same item with None → <epoch>.
        """
        epoch = int(time.time())
        initial = _make_item_with_nfo(
            nfo_status="valid",
            date_metadata_refreshed=epoch,
            title="Preserve Target",
        )
        item_id = item_repo.insert(conn, initial)

        redispatch = _make_item_with_nfo(
            nfo_status="valid",
            date_metadata_refreshed=None,  # dispatch re-index: no scan epoch
            title="Preserve Target",  # same canonical title → UPDATE branch
        )
        returned_id = item_repo.upsert(conn, redispatch)
        assert returned_id == item_id

        row_after = item_repo.get_by_id(conn, item_id)
        assert row_after is not None
        assert row_after.date_metadata_refreshed == epoch, (
            f"UPDATE with None clobbered the existing date_metadata_refreshed: "
            f"expected {epoch} preserved, got {row_after.date_metadata_refreshed}"
        )


# ---------------------------------------------------------------------------
# The folder's owner — find_id_by_dispatch_path and upsert(existing_id=…)
# ---------------------------------------------------------------------------


def _owned_item(conn: sqlite3.Connection, title: str, kind: str, year: int | None, path: str) -> int:
    """Insert an item carrying *path* as its ``dispatch_path``; return its id."""
    item_id = conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, year, category_id, external_ids_json,"
        " date_created, date_modified) VALUES (?, ?, ?, ?, 'movies', '{}', 1, 1)",
        (kind, title, title, year),
    ).lastrowid
    conn.execute("INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)", (item_id, path))
    return int(item_id)  # type: ignore[arg-type]


def _incoming(title: str, kind: Literal["movie", "show"], year: int | None) -> MediaItemRow:
    """Return the row a scan of a folder upserts."""
    return dataclasses.replace(_make_item(kind=kind), title=title, year=year)


@pytest.mark.parametrize(
    ("owner_kind", "owner_year"),
    [("show", 2019), ("movie", 1990)],
    ids=["other_kind", "other_year"],
)
def test_upsert_does_not_take_over_a_folder_owner_of_another_work(
    conn: sqlite3.Connection, owner_kind: str, owner_year: int
) -> None:
    """An owner of another kind or another explicit year is not the incoming work's row.

    ``find_id_by_dispatch_path`` ignores the kind and takes the oldest id: reusing
    it blindly overwrote that row with the incoming work. The title lookup decides.
    """
    owner = _owned_item(conn, "Dune", owner_kind, owner_year, "/m/films/Dune")
    incoming = dataclasses.replace(_incoming("Dune (2021)", "movie", 2021), external_ids_json=fixture_ids("Dune"))

    item_id = item_repo.upsert(conn, incoming, existing_id=owner)

    assert item_id != owner
    row = conn.execute("SELECT kind, year FROM media_item WHERE id = ?", (owner,)).fetchone()
    assert tuple(row) == (owner_kind, owner_year), "the other work's row is untouched"


@pytest.mark.parametrize("owner_year", [2021, None], ids=["same_year", "yearless_owner"])
def test_upsert_reuses_a_compatible_folder_owner(conn: sqlite3.Connection, owner_year: int | None) -> None:
    """Same kind and an equal (or unknown) year: the owner is updated and its title healed."""
    owner = _owned_item(conn, "Dune (2021)", "movie", owner_year, "/m/films/Dune (2021)")

    item_id = item_repo.upsert(conn, _incoming("Dune (2021)", "movie", 2021), existing_id=owner)

    assert item_id == owner
    assert tuple(conn.execute("SELECT title FROM media_item WHERE id = ?", (owner,)).fetchone()) == ("Dune",)


# Spelled with escapes: the accent is what the NFC/NFD and case tests turn on,
# and the test-prose ratchet counts an accented literal as French.
_E_ACUTE = "\N{LATIN SMALL LETTER E WITH ACUTE}"
_POKEMON_NFC = f"/m/s{_E_ACUTE}ries/Pok{_E_ACUTE}mon (1997)"


@pytest.mark.parametrize(
    "variant",
    [
        _POKEMON_NFC,  # NFC, as the dispatch wrote it
        unicodedata.normalize("NFD", _POKEMON_NFC),  # NFD, as an HFS+ walk reads it
        f"/m/S{_E_ACUTE.upper()}RIES/pok{_E_ACUTE}mon (1997)",  # a case variant
    ],
    ids=["nfc", "nfd", "case"],
)
def test_find_id_by_dispatch_path_matches_nfc_nfd_and_case_variants(conn: sqlite3.Connection, variant: str) -> None:
    """The folder's owner is found whatever the normalisation or the case of the path."""
    owner = _owned_item(conn, f"Pok{_E_ACUTE}mon", "show", 1997, _POKEMON_NFC)
    _owned_item(conn, "Other", "show", 1997, _POKEMON_NFC.replace("1997", "1998"))

    assert item_repo.find_id_by_dispatch_path(conn, variant) == owner


def test_find_id_by_dispatch_path_takes_like_wildcards_literally(conn: sqlite3.Connection) -> None:
    """``%`` and ``_`` in a folder name are characters, not patterns."""
    _owned_item(conn, "A", "movie", 2000, "/m/films/100xA")

    assert item_repo.find_id_by_dispatch_path(conn, "/m/films/100%A") is None
    assert item_repo.find_id_by_dispatch_path(conn, "/m/films/100_A") is None
