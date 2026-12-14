"""Regression test for ``_upsert_media_item`` dedup logic (DEV #53).

Covers the scenario where stored ``media_item.title`` contains a trailing
`` (YYYY)`` suffix (from a directory name like ``Inception (2010)``) while
the upsert caller passes a cleaned title, or vice-versa.  Before the fix,
exact-match ``WHERE title = ?`` failed → a duplicate row was inserted.

Also pins that no index makes ``(title, kind, year)`` unique (k9 P17a, K2). The forward-apply tests of
the old migration 007 went with the chain; ``library.db`` starts from a baseline.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.schema import MediaItemKind, MediaItemRow
from tests._provider_ids import fixture_ids

_MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """Open an in-memory SQLite DB with all migrations applied (including 007).

    Returns:
        An open :class:`sqlite3.Connection`.
    """
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, _MIGRATIONS_DIR)
    return c


def _make_item(
    title: str = "Test Item",
    kind: MediaItemKind = "movie",
    year: int | None = 2024,
    category_id: str = "movies",
    external_ids_json: str = "{}",
) -> MediaItemRow:
    """Return a minimal :class:`MediaItemRow`.

    Args:
        title: Display title to store.
        kind: ``'movie'`` or ``'show'``.
        year: Release year; ``None`` if unknown.
        category_id: Logical category from config.
        external_ids_json: Provider ids; a row an upsert creates needs one.

    Returns:
        Populated :class:`MediaItemRow` ready for insertion.
    """
    now = int(time.time())
    return MediaItemRow(
        id=0,
        kind=kind,
        title=title,
        title_sort=title,
        original_title=None,
        year=year,
        category_id=category_id,
        external_ids_json=external_ids_json,
        ratings_json=None,
        canonical_provider=None,
        nfo_status=None,
        artwork_json=None,
        date_created=now,
        date_modified=now,
        date_metadata_refreshed=None,
        is_locked=0,
        preferred_lang="fr",
    )


# ---------------------------------------------------------------------------
# Core dedup scenarios
# ---------------------------------------------------------------------------


def test_upsert_with_year_suffix_matches_clean_title(conn: sqlite3.Connection) -> None:
    """Upsert with ``title="Foo (2020)"`` matches stored ``title="Foo"``."""
    # Seed: insert a row with clean title.
    item_repo.insert(conn, _make_item(title="Foo", year=2020))

    # Upsert: same kind, title WITH year suffix.
    row = _make_item(title="Foo (2020)", year=2020)
    item_id = item_repo.upsert(conn, row)

    # Must be the SAME row (updated), not a new one.
    count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'movie'").fetchone()[0]
    assert count == 1, f"Expected 1 row, got {count} (duplicate created)"
    assert item_id == 1

    # Stored title must be canonicalised.
    stored = item_repo.get_by_id(conn, item_id)
    assert stored is not None
    assert stored.title == "Foo"


def test_upsert_different_titles_with_different_years_no_collision(
    conn: sqlite3.Connection,
) -> None:
    """Two movies with different base titles must NOT collide."""
    item_repo.insert(conn, _make_item(title="Alpha (2020)", year=2020))
    item_repo.insert(conn, _make_item(title="Beta (2020)", year=2020))

    count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'movie'").fetchone()[0]
    assert count == 2, f"Expected 2 distinct rows, got {count}"


def test_upsert_same_title_different_kind_no_collision(conn: sqlite3.Connection) -> None:
    """Same title with different kind (movie vs show) must NOT collide."""
    item_repo.insert(conn, _make_item(title="Foo", kind="movie"))
    item_repo.insert(conn, _make_item(title="Foo", kind="show"))

    count_movies = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'movie'").fetchone()[0]
    count_shows = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'show'").fetchone()[0]
    assert count_movies == 1
    assert count_shows == 1


# ---------------------------------------------------------------------------
# Same-title different-year (remake / revival) dedup — dispatch_path collision.
# A remake and its original share a base title but carry *different explicit*
# years (e.g. "Scrubs (2001)" tvdb 76156 vs "Scrubs (2026)" tvdb 465690). The
# year-blind dedup (migration 007) collapsed them into ONE media_item row whose
# dispatch_path attribute pointed at the *other* show's folder, so a dispatch
# would merge the revival into the original. They MUST stay distinct rows while
# the DEV #53 merge (one side has no year) is preserved.
# ---------------------------------------------------------------------------


def test_upsert_same_title_different_year_no_collision(conn: sqlite3.Connection) -> None:
    """A remake (different explicit year) must NOT collapse into the original's row."""
    first = item_repo.upsert(
        conn,
        _make_item(
            title="Scrubs (2001)",
            kind="show",
            year=2001,
            category_id="tv_shows",
            external_ids_json=fixture_ids("Scrubs 2001"),
        ),
    )
    second = item_repo.upsert(
        conn,
        _make_item(
            title="Scrubs (2026)",
            kind="show",
            year=2026,
            category_id="tv_shows",
            external_ids_json=fixture_ids("Scrubs 2026"),
        ),
    )

    assert first != second, "the 2026 revival must be a distinct row from the 2001 original"
    count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'show'").fetchone()[0]
    assert count == 2, f"expected 2 distinct rows (original + revival), got {count}"
    years = {r[0] for r in conn.execute("SELECT year FROM media_item WHERE kind = 'show'").fetchall()}
    assert years == {2001, 2026}


def test_upsert_same_title_year_none_still_merges(conn: sqlite3.Connection) -> None:
    """DEV #53 preserved: same title where one side has no year still merges (no split)."""
    first = item_repo.upsert(
        conn, _make_item(title="Inception (2010)", kind="movie", year=2010, external_ids_json=fixture_ids("Inception"))
    )
    # A later scan that could not parse a year (year=None) must MERGE, not split.
    second = item_repo.upsert(conn, _make_item(title="Inception", kind="movie", year=None))

    assert first == second, "a year-less re-scan of the same movie must merge (DEV #53)"
    count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'movie'").fetchone()[0]
    assert count == 1, f"expected 1 merged row, got {count}"


def test_upsert_same_title_same_year_merges(conn: sqlite3.Connection) -> None:
    """Same title + same explicit year is the same item — must merge into one row."""
    first = item_repo.upsert(
        conn, _make_item(title="Dune (2021)", kind="movie", year=2021, external_ids_json=fixture_ids("Dune"))
    )
    second = item_repo.upsert(conn, _make_item(title="Dune", kind="movie", year=2021))

    assert first == second
    count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'movie'").fetchone()[0]
    assert count == 1


def test_upsert_same_title_both_years_none_still_merges(conn: sqlite3.Connection) -> None:
    """Two year-less upserts of the same title merge.

    The ``UNIQUE(title, kind, year)`` index cannot enforce this (SQLite treats
    NULL years as distinct), so the upsert SELECT-first path is the only
    safeguard against duplicate year-less rows — this pins it.
    """
    first = item_repo.upsert(
        conn, _make_item(title="NoYearMovie", kind="movie", year=None, external_ids_json=fixture_ids("NoYear"))
    )
    second = item_repo.upsert(conn, _make_item(title="NoYearMovie", kind="movie", year=None))

    assert first == second
    count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'movie'").fetchone()[0]
    assert count == 1


def test_upsert_year_none_first_then_two_explicit_years_split(conn: sqlite3.Connection) -> None:
    """A year-less row backfills its year on first explicit merge, so a later remake splits.

    Regression for the NULL-year "merge magnet": before the backfill, a year-less
    ``"Scrubs"`` row (``year IS NULL`` matches any incoming year) absorbed BOTH
    ``"Scrubs (2001)"`` and ``"Scrubs (2026)"`` into one row, re-introducing the
    dispatch_path collision the fix targets.
    """
    yearless = item_repo.upsert(
        conn,
        _make_item(
            title="Scrubs", kind="show", year=None, category_id="tv_shows", external_ids_json=fixture_ids("Scrubs 2001")
        ),
    )
    # First explicit year heals the year-less row in place (backfills year=2001).
    first_explicit = item_repo.upsert(
        conn, _make_item(title="Scrubs (2001)", kind="show", year=2001, category_id="tv_shows")
    )
    assert first_explicit == yearless, "the first explicit year must heal the year-less row, not insert a new one"
    # A different explicit year must now split into its own row, not re-merge.
    second_explicit = item_repo.upsert(
        conn,
        _make_item(
            title="Scrubs (2026)",
            kind="show",
            year=2026,
            category_id="tv_shows",
            external_ids_json=fixture_ids("Scrubs 2026"),
        ),
    )
    assert second_explicit != yearless, "a different-year remake must not be absorbed by the (now-2001) row"

    count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'show'").fetchone()[0]
    assert count == 2, f"expected the 2001 original and 2026 revival as 2 rows, got {count}"
    years = {r[0] for r in conn.execute("SELECT year FROM media_item WHERE kind = 'show'").fetchall()}
    assert years == {2001, 2026}


def test_upsert_yearless_match_with_multiple_remakes_warns(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """A year-less upsert that matches one of several explicit-year remakes logs the ambiguity.

    When two explicit-year rows share a canonical title (``Scrubs`` 2001 + 2026)
    and a later year-less ``Scrubs`` arrives, the merge target is non-deterministic
    (it could belong to either remake). The upsert must surface this with
    ``indexer.item.ambiguous_yearless_match`` rather than merge silently.
    """
    import logging

    item_repo.upsert(
        conn,
        _make_item(
            title="Scrubs (2001)",
            kind="show",
            year=2001,
            category_id="tv_shows",
            external_ids_json=fixture_ids("Scrubs 2001"),
        ),
    )
    item_repo.upsert(
        conn,
        _make_item(
            title="Scrubs (2026)",
            kind="show",
            year=2026,
            category_id="tv_shows",
            external_ids_json=fixture_ids("Scrubs 2026"),
        ),
    )

    with caplog.at_level(logging.WARNING):
        item_repo.upsert(conn, _make_item(title="Scrubs", kind="show", year=None, category_id="tv_shows"))

    events = [
        r.msg
        for r in caplog.records
        if isinstance(r.msg, dict) and r.msg.get("event") == "indexer.item.ambiguous_yearless_match"
    ]
    assert events, f"expected ambiguous_yearless_match warning; got {[r.msg for r in caplog.records]}"
    assert events[0]["candidates"] == 2
    assert events[0]["title"] == "Scrubs"
    assert events[0]["kind"] == "show"

    # The ambiguity is logged but the year-less row still merges (no 3rd row).
    count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = 'show'").fetchone()[0]
    assert count == 2, f"the year-less upsert must merge into an existing remake, not insert; got {count}"


# ---------------------------------------------------------------------------
# No UNIQUE constraint on (title, kind, year)
# ---------------------------------------------------------------------------


def test_two_films_of_the_same_title_kind_and_year_are_two_rows(conn: sqlite3.Connection) -> None:
    """A direct INSERT of the same (title, kind, year) is accepted: no index makes it unique (k9 P17a, K2).

    ``UNIQUE(title, kind, year)`` went with the baseline: two films may share a title and a year, and
    are told apart by their external ids. A DIFFERENT year (a remake) was never a conflict.
    """
    item_repo.insert(conn, _make_item(title="UniqueMovie", year=2024))

    # Same (title, kind, year): a second row, no IntegrityError.
    conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, year, category_id, "
        "date_created, date_modified, is_locked, preferred_lang) "
        "VALUES ('movie', 'UniqueMovie', 'UniqueMovie', 2024, 'movies', 1, 1, 0, 'fr')"
    )

    # Same (title, kind) but a DIFFERENT year (remake / revival): a third row.
    conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, year, category_id, "
        "date_created, date_modified, is_locked, preferred_lang) "
        "VALUES ('movie', 'UniqueMovie', 'UniqueMovie (1990)', 1990, 'movies', 1, 1, 0, 'fr')"
    )
    count = conn.execute("SELECT COUNT(*) FROM media_item WHERE title = 'UniqueMovie'").fetchone()[0]
    assert count == 3


def _movie_with_tmdb(title: str, year: int | None, tmdb: int) -> MediaItemRow:
    """Return a movie row holding one TMDB id.

    Args:
        title: Display title.
        year: Release year, or ``None``.
        tmdb: The TMDB id.

    Returns:
        The row.
    """
    return _make_item(
        title=title, year=year, external_ids_json=f'{{"tmdb": {{"series_id": "{tmdb}", "episode_id": null}}}}'
    )


def test_upsert_keeps_two_films_of_the_same_title_and_year_apart_by_their_ids(conn: sqlite3.Connection) -> None:
    """Two films of one title and year with different TMDB ids are two rows, through ``upsert`` (K2).

    The title path used to fold the second into the first: it matched on title, kind and year alone,
    whatever the ids said. Two works whose provider names a different id are two works.
    """
    first = item_repo.upsert(conn, _movie_with_tmdb("Dune", 1984, 11))
    second = item_repo.upsert(conn, _movie_with_tmdb("Dune", 1984, 22))

    assert first != second
    assert conn.execute("SELECT COUNT(*) FROM media_item WHERE title = 'Dune'").fetchone()[0] == 2


def test_upsert_still_folds_a_rescan_of_the_same_film(conn: sqlite3.Connection) -> None:
    """The same title, year and id is the same row: a rescan updates, it never doubles."""
    first = item_repo.upsert(conn, _movie_with_tmdb("Dune", 1984, 11))
    again = item_repo.upsert(conn, _movie_with_tmdb("Dune", 1984, 11))

    assert first == again


def test_upsert_folds_an_id_less_dispatch_re_index_into_the_row_it_names(conn: sqlite3.Connection) -> None:
    """An incoming row with no id conflicts with nothing: the title path still finds its row."""
    first = item_repo.upsert(conn, _movie_with_tmdb("Dune", 1984, 11))
    again = item_repo.upsert(conn, _make_item(title="Dune", year=1984, external_ids_json="{}"))

    assert first == again


# ---------------------------------------------------------------------------
# _canonical_title helper
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "input_title, expected",
    [
        ("Inception (2010)", "Inception"),
        ("Inception", "Inception"),
        ("The Matrix (1999)", "The Matrix"),
        ("Year (2020) (2020)", "Year (2020)"),  # edge case: only last suffix stripped
        (" (2020)", ""),  # degenerate: just a year suffix
        ("Avatar (2009)", "Avatar"),
        ("", ""),
        ("NoYearSuffix", "NoYearSuffix"),
        ("A Beautiful Mind (2001)", "A Beautiful Mind"),
    ],
)
def test_canonical_title(input_title: str, expected: str) -> None:
    """_canonical_title strips trailing `` (YYYY)`` only."""
    assert item_repo._canonical_title(input_title) == expected
