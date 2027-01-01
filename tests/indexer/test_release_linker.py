"""Tests for the release linker.

Bridges Stage A (file walk) and Stage B (enrich) by populating
``media_release`` rows from the dispatch_path attribute chain. Covers
``parse_season_dir`` (FR + EN), ``parse_episode_number`` (SxxEyy +
xxXyy), ``find_item_for_path`` traversal through ``Saison NN``
intermediates, and ``link_file_to_release`` creating the
season/episode/release rows on demand with idempotent re-linking.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.release_linker import (
    find_item_for_path,
    get_or_create_default_release,
    get_or_create_episode,
    get_or_create_season,
    link_file_to_release,
    parse_episode_number,
    parse_season_dir,
    recompute_season_episode_counts,
    settle_spans,
)
from personalscraper.indexer.repos import disk_repo, file_repo, item_repo
from personalscraper.indexer.repos.item_repo import _ATTR_DISPATCH_PATH
from personalscraper.indexer.schema import (
    DiskRow,
    ItemAttributeRow,
    MediaFileRow,
    MediaItemRow,
    PathRow,
)

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """Open an in-memory SQLite DB with the full migration chain applied."""
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    return c


def _seed_movie(conn: sqlite3.Connection, *, title: str, dispatch_path: str | None) -> int:
    """Insert a movie media_item with a dispatch_path attribute. Returns item_id.

    When ``dispatch_path`` is ``None``, the item is inserted without the
    attribute — useful for testing fallback resolution paths.
    """
    now = int(time.time())
    item_id = item_repo.insert(
        conn,
        MediaItemRow(
            id=0,
            kind="movie",
            title=title,
            title_sort=title,
            original_title=None,
            year=None,
            category_id="movies",
            external_ids_json="{}",
            ratings_json=None,
            canonical_provider=None,
            nfo_status=None,
            artwork_json=None,
            date_created=now,
            date_modified=now,
            date_metadata_refreshed=None,
            is_locked=0,
            preferred_lang="fr",
        ),
    )
    if dispatch_path is not None:
        item_repo.upsert_attr(
            conn,
            ItemAttributeRow(item_id=item_id, key=_ATTR_DISPATCH_PATH, value=dispatch_path),
        )
    return item_id


def _seed_show(conn: sqlite3.Connection, *, title: str, dispatch_path: str) -> int:
    """Insert a show media_item with a dispatch_path attribute. Returns item_id."""
    now = int(time.time())
    item_id = item_repo.insert(
        conn,
        MediaItemRow(
            id=0,
            kind="show",
            title=title,
            title_sort=title,
            original_title=None,
            year=None,
            category_id="tv_shows",
            external_ids_json="{}",
            ratings_json=None,
            canonical_provider=None,
            nfo_status=None,
            artwork_json=None,
            date_created=now,
            date_modified=now,
            date_metadata_refreshed=None,
            is_locked=0,
            preferred_lang="fr",
        ),
    )
    item_repo.upsert_attr(
        conn,
        ItemAttributeRow(item_id=item_id, key=_ATTR_DISPATCH_PATH, value=dispatch_path),
    )
    return item_id


def _seed_disk_and_file(conn: sqlite3.Connection, *, mount_path: str, rel_path: str, filename: str) -> int:
    """Insert disk + path + media_file rows. Returns the file_id."""
    now = int(time.time())
    known = conn.execute("SELECT id FROM disk").fetchone()
    disk_id = (
        int(known[0])
        if known
        else disk_repo.insert(
            conn,
            DiskRow(
                id=0,
                uuid="test-disk-uuid",
                label="TestDisk",
                mount_path=mount_path,
                last_seen_at=now,
                merkle_root=None,
                is_mounted=1,
                unreachable_strikes=0,
            ),
        )
    )
    path_id = disk_repo.upsert_path(
        conn,
        PathRow(id=0, disk_id=disk_id, rel_path=rel_path, dir_mtime_ns=None, last_walked_at=None),
    )
    file_id = file_repo.insert(
        conn,
        MediaFileRow(
            id=0,
            release_id=None,
            path_id=path_id,
            filename=filename,
            size_bytes=1024,
            mtime_ns=now * 1_000_000_000,
            ctime_ns=None,
            oshash=None,
            xxh3_partial=None,
            xxh3_full=None,
            scan_generation=1,
            last_verified_at=now,
            enriched_at=None,
            miss_strikes=0,
            deleted_at=None,
        ),
    )
    return file_id


# ---------------------------------------------------------------------------
# parse_season_dir
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Saison 01", 1),
        ("Saison 12", 12),
        ("Saison 1", 1),
        ("Season 03", 3),
        ("season 5", 5),
        ("Inception (2010)", None),
        ("Saison", None),
        ("S01", None),
    ],
)
def test_parse_season_dir(name: str, expected: int | None) -> None:
    """``parse_season_dir`` recognises French + English variants and rejects others."""
    assert parse_season_dir(name) == expected


# ---------------------------------------------------------------------------
# parse_episode_number
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("S01E01 - Pilot.mkv", 1),
        ("S02E15.mp4", 15),
        ("Show.S03E007.mkv", 7),
        ("Show.1x02.mkv", 2),
        ("S01E25-26 - Double feature.avi", 25),
        ("Inception.mkv", None),
        ("season01.mkv", None),
    ],
)
def test_parse_episode_number(filename: str, expected: int | None) -> None:
    """``parse_episode_number`` handles SxxEyy + xxXyy + multi-episode markers."""
    assert parse_episode_number(filename) == expected


# ---------------------------------------------------------------------------
# find_item_for_path
# ---------------------------------------------------------------------------


def test_find_item_for_path_movie(conn: sqlite3.Connection) -> None:
    """Movie file directly inside the item directory resolves to the movie."""
    item_id = _seed_movie(conn, title="Inception (2010)", dispatch_path="/Volumes/D/films/Inception (2010)")

    result = find_item_for_path(conn, "/Volumes/D/films/Inception (2010)")
    assert result == (item_id, "movie", None)


def test_find_item_for_path_tvshow_episode(conn: sqlite3.Connection) -> None:
    """File inside ``Saison NN`` resolves to the show with season_num set."""
    item_id = _seed_show(conn, title="H (1998)", dispatch_path="/Volumes/D/series/H (1998)")

    result = find_item_for_path(conn, "/Volumes/D/series/H (1998)/Saison 02")
    assert result == (item_id, "show", 2)


def test_find_item_for_path_tvshow_root(conn: sqlite3.Connection) -> None:
    """File at the show root (e.g. tvshow.nfo, poster.jpg) has no season_num."""
    item_id = _seed_show(conn, title="H (1998)", dispatch_path="/Volumes/D/series/H (1998)")

    result = find_item_for_path(conn, "/Volumes/D/series/H (1998)")
    assert result == (item_id, "show", None)


def test_find_item_for_path_no_match(conn: sqlite3.Connection) -> None:
    """File outside any indexed item returns None."""
    _seed_movie(conn, title="Other (2020)", dispatch_path="/Volumes/D/films/Other (2020)")

    result = find_item_for_path(conn, "/Volumes/E/random/dir")
    assert result is None


def test_find_item_for_path_falls_back_to_title_match(conn: sqlite3.Connection) -> None:
    """When dispatch_path is absent, the linker matches the folder name to media_item.title.

    Post-migration 007, stored titles are canonicalised (no year suffix),
    so the folder ``Inception (2010)`` matches stored title ``Inception``
    via ``_canonical_title``.  Dispatch-style items inserted through a path
    other than ``dispatch.MediaIndex`` are still found.
    """
    item_id = _dated(conn, _seed_movie(conn, title="Inception", dispatch_path=None), 2010)

    result = find_item_for_path(conn, "/Volumes/D/films/Inception (2010)")
    assert result == (item_id, "movie", None)


def test_find_item_for_path_title_canonicalised(conn: sqlite3.Connection) -> None:
    """Folder ``Inception (2010)`` matches stored canonical title ``Inception``.

    After migration 007, stored titles are canonicalised (no `` (YYYY)`` suffix).
    A folder name like ``Inception (2010)`` must still match via _canonical_title.
    Pre-fix: ``WHERE title = 'Inception (2010)'`` returned 0 rows silently.
    """
    now = int(time.time())
    cur = conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, original_title, year, category_id, "
        " external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, "
        " date_created, date_modified, date_metadata_refreshed, is_locked, preferred_lang) "
        "VALUES ('movie', 'Inception', 'Inception', NULL, 2010, 'movies', '{}', NULL, NULL, "
        "        NULL, NULL, ?, ?, NULL, 0, 'fr')",
        (now, now),
    )
    item_id = cur.lastrowid

    result = find_item_for_path(conn, "/Volumes/D/films/Inception (2010)")
    assert result == (item_id, "movie", None)


@pytest.mark.parametrize(
    ("folder", "season"), [("films/Dune (2021)", None), ("series/Dune (2021)/Saison 01", 1)], ids=["movie", "episode"]
)
def test_find_item_for_path_never_takes_a_homonym_of_another_year(
    conn: sqlite3.Connection, folder: str, season: int | None
) -> None:
    """A folder no row owns is not given to a row of the same title and another year, nor to one of no year."""
    kind = "movie" if season is None else "show"
    seed = _seed_movie if season is None else _seed_show
    _dated(conn, seed(conn, title="Dune", dispatch_path="/Volumes/D/films/Dune (1984)"), 1984)
    seed(conn, title="Dune", dispatch_path="/Volumes/D/films/Dune")
    assert find_item_for_path(conn, f"/Volumes/D/{folder}") is None

    own = _dated(conn, seed(conn, title="Dune", dispatch_path="/Volumes/D/elsewhere"), 2021)

    assert find_item_for_path(conn, f"/Volumes/D/{folder}") == (own, kind, season)


def test_find_item_for_path_falls_back_to_title_year_pair(conn: sqlite3.Connection) -> None:
    """Library-scanner-style items (stripped title + separate year) are matched too.

    When neither dispatch_path nor an exact title match the folder name,
    the linker parses ``Title (Year)`` from the folder and matches against
    ``media_item.(title, year)``.
    """
    now = int(time.time())
    cur = conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, original_title, year, category_id, "
        " external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, date_created, date_modified, "
        " date_metadata_refreshed, is_locked, preferred_lang) "
        "VALUES ('movie', 'Inception', 'Inception', NULL, 2010, 'movies', '{}', NULL, NULL, "
        "        NULL, NULL, ?, ?, NULL, 0, 'fr')",
        (now, now),
    )
    item_id = cur.lastrowid

    result = find_item_for_path(conn, "/Volumes/D/films/Inception (2010)")
    assert result == (item_id, "movie", None)


# ---------------------------------------------------------------------------
# get_or_create helpers — idempotent
# ---------------------------------------------------------------------------


def test_get_or_create_season_idempotent(conn: sqlite3.Connection) -> None:
    """Re-creating the same season returns the same id; different number → new row."""
    item_id = _seed_show(conn, title="Show", dispatch_path="/x")

    s1 = get_or_create_season(conn, item_id, 1)
    s2 = get_or_create_season(conn, item_id, 1)
    s3 = get_or_create_season(conn, item_id, 2)

    assert s1 == s2
    assert s3 != s1


def test_get_or_create_episode_idempotent(conn: sqlite3.Connection) -> None:
    """Re-creating the same episode returns the same id."""
    item_id = _seed_show(conn, title="Show", dispatch_path="/x")
    season_id = get_or_create_season(conn, item_id, 1)

    e1 = get_or_create_episode(conn, season_id, 5)
    e2 = get_or_create_episode(conn, season_id, 5)
    e3 = get_or_create_episode(conn, season_id, 6)

    assert e1 == e2
    assert e3 != e1


def test_get_or_create_default_release_movie(conn: sqlite3.Connection) -> None:
    """Movie default release is keyed by ``(item_id, NULL, NULL, NULL, NULL)``."""
    item_id = _seed_movie(conn, title="Movie", dispatch_path="/x")

    r1 = get_or_create_default_release(conn, item_id=item_id)
    r2 = get_or_create_default_release(conn, item_id=item_id)
    assert r1 == r2

    row = conn.execute("SELECT item_id, episode_id, quality FROM media_release WHERE id = ?", (r1,)).fetchone()
    assert row == (item_id, None, None)


def test_get_or_create_default_release_episode(conn: sqlite3.Connection) -> None:
    """Episode default release is keyed by episode_id with NULL item_id."""
    item_id = _seed_show(conn, title="Show", dispatch_path="/x")
    season_id = get_or_create_season(conn, item_id, 1)
    episode_id = get_or_create_episode(conn, season_id, 1)

    r1 = get_or_create_default_release(conn, episode_id=episode_id)
    r2 = get_or_create_default_release(conn, episode_id=episode_id)
    assert r1 == r2

    row = conn.execute("SELECT item_id, episode_id FROM media_release WHERE id = ?", (r1,)).fetchone()
    assert row == (None, episode_id)


def test_get_or_create_default_release_requires_exclusive_args(conn: sqlite3.Connection) -> None:
    """``get_or_create_default_release`` rejects both-or-neither arg combos."""
    with pytest.raises(ValueError):
        get_or_create_default_release(conn)
    with pytest.raises(ValueError):
        get_or_create_default_release(conn, item_id=1, episode_id=1)


# ---------------------------------------------------------------------------
# link_file_to_release — end-to-end
# ---------------------------------------------------------------------------


def test_link_file_to_release_movie_creates_release(conn: sqlite3.Connection) -> None:
    """Movie file gets a brand-new default release pointing at the item."""
    item_id = _seed_movie(conn, title="Inception (2010)", dispatch_path="/Volumes/D/films/Inception (2010)")
    file_id = _seed_disk_and_file(
        conn,
        mount_path="/Volumes/D",
        rel_path="films/Inception (2010)",
        filename="Inception.mkv",
    )

    release_id = link_file_to_release(conn, file_id, "/Volumes/D/films/Inception (2010)/Inception.mkv")

    assert release_id is not None
    file_row = conn.execute("SELECT release_id FROM media_file WHERE id = ?", (file_id,)).fetchone()
    assert file_row[0] == release_id

    release_row = conn.execute("SELECT item_id, episode_id FROM media_release WHERE id = ?", (release_id,)).fetchone()
    assert release_row == (item_id, None)


def test_link_file_to_release_tv_episode(conn: sqlite3.Connection) -> None:
    """TV file inside Saison NN creates season + episode + episode-level release."""
    item_id = _seed_show(conn, title="H (1998)", dispatch_path="/Volumes/D/series/H (1998)")
    file_id = _seed_disk_and_file(
        conn,
        mount_path="/Volumes/D",
        rel_path="series/H (1998)/Saison 02",
        filename="S02E15 - Pilot.mkv",
    )

    release_id = link_file_to_release(conn, file_id, "/Volumes/D/series/H (1998)/Saison 02/S02E15 - Pilot.mkv")

    assert release_id is not None
    release_row = conn.execute("SELECT item_id, episode_id FROM media_release WHERE id = ?", (release_id,)).fetchone()
    assert release_row[0] is None
    episode_id = release_row[1]
    assert episode_id is not None

    episode_row = conn.execute("SELECT season_id, number FROM episode WHERE id = ?", (episode_id,)).fetchone()
    season_id, episode_num = episode_row
    assert episode_num == 15

    season_row = conn.execute("SELECT item_id, number FROM season WHERE id = ?", (season_id,)).fetchone()
    assert season_row == (item_id, 2)


def test_link_file_to_release_year_numbered_season(conn: sqlite3.Connection) -> None:
    """A year-numbered season file (``Saison 1934/S1934E06``) binds to its episode.

    Staging rehearsal (2026-12-22): Looney Tunes, Tom et Jerry and the Disney shorts
    number their seasons by year; the two-digit season of the marker regex missed
    ``S1934E06``, every file fell back to an item-level release and the incomplete list
    read 0/1076 while the files were indexed.
    """
    item_id = _seed_show(conn, title="Looney Tunes", dispatch_path="/Volumes/D/series/Looney Tunes")
    path = "/Volumes/D/series/Looney Tunes/Saison 1934/S1934E06 - Beauty and the Beast.mkv"
    file_id = _seed_disk_and_file(
        conn,
        mount_path="/Volumes/D",
        rel_path="series/Looney Tunes/Saison 1934",
        filename="S1934E06 - Beauty and the Beast.mkv",
    )

    release_id = link_file_to_release(conn, file_id, path)

    release_row = conn.execute("SELECT item_id, episode_id FROM media_release WHERE id = ?", (release_id,)).fetchone()
    assert release_row[0] is None
    episode_row = conn.execute(
        "SELECT s.item_id, s.number, e.number FROM episode e JOIN season s ON s.id = e.season_id WHERE e.id = ?",
        (release_row[1],),
    ).fetchone()
    assert episode_row == (item_id, 1934, 6)


def test_link_file_to_release_idempotent(conn: sqlite3.Connection) -> None:
    """Re-linking the same file returns the same release without duplicates."""
    _seed_show(conn, title="H (1998)", dispatch_path="/Volumes/D/series/H (1998)")
    file_id = _seed_disk_and_file(
        conn,
        mount_path="/Volumes/D",
        rel_path="series/H (1998)/Saison 01",
        filename="S01E01.mkv",
    )

    r1 = link_file_to_release(conn, file_id, "/Volumes/D/series/H (1998)/Saison 01/S01E01.mkv")
    r2 = link_file_to_release(conn, file_id, "/Volumes/D/series/H (1998)/Saison 01/S01E01.mkv")
    assert r1 == r2

    season_count = conn.execute("SELECT COUNT(*) FROM season").fetchone()[0]
    episode_count = conn.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
    release_count = conn.execute("SELECT COUNT(*) FROM media_release").fetchone()[0]
    assert season_count == 1
    assert episode_count == 1
    assert release_count == 1


def test_link_file_to_release_no_match(conn: sqlite3.Connection) -> None:
    """File not under any indexed item returns None and does not write."""
    file_id = _seed_disk_and_file(
        conn,
        mount_path="/Volumes/D",
        rel_path="orphan/dir",
        filename="thing.mkv",
    )

    result = link_file_to_release(conn, file_id, "/Volumes/D/orphan/dir/thing.mkv")
    assert result is None

    file_row = conn.execute("SELECT release_id FROM media_file WHERE id = ?", (file_id,)).fetchone()
    assert file_row[0] is None


def test_link_file_to_release_tv_no_episode_marker_falls_back(conn: sqlite3.Connection) -> None:
    """Show file in Saison NN with unparseable filename falls back to item-level release."""
    item_id = _seed_show(conn, title="Show", dispatch_path="/Volumes/D/series/Show")
    file_id = _seed_disk_and_file(
        conn,
        mount_path="/Volumes/D",
        rel_path="series/Show/Saison 01",
        filename="random.jpg",
    )

    release_id = link_file_to_release(conn, file_id, "/Volumes/D/series/Show/Saison 01/random.jpg")
    assert release_id is not None

    release_row = conn.execute("SELECT item_id, episode_id FROM media_release WHERE id = ?", (release_id,)).fetchone()
    assert release_row == (item_id, None)


# ---------------------------------------------------------------------------
# recompute_season_episode_counts
# ---------------------------------------------------------------------------


def test_recompute_season_episode_counts_resyncs_stale_counter(conn: sqlite3.Connection) -> None:
    """``recompute_season_episode_counts`` resyncs the cached counter to actual episodes.

    With migration 008 triggers, episode_count is auto-maintained on INSERT —
    no drift exists after normal operations.  To test the recompute path we
    manually force a stale counter.
    """
    item_id = _seed_show(conn, title="Show", dispatch_path="/x")
    season_id = get_or_create_season(conn, item_id, 1)

    for ep in (1, 2, 3):
        get_or_create_episode(conn, season_id, ep)

    # Trigger auto-maintains: count should already be 3.
    fresh = conn.execute("SELECT episode_count FROM season WHERE id = ?", (season_id,)).fetchone()
    assert fresh[0] == 3

    # Force staleness by writing an incorrect value directly.
    conn.execute("UPDATE season SET episode_count = 0 WHERE id = ?", (season_id,))
    stale = conn.execute("SELECT episode_count FROM season WHERE id = ?", (season_id,)).fetchone()
    assert stale[0] == 0

    updated = recompute_season_episode_counts(conn)
    assert updated == 1

    fresh2 = conn.execute("SELECT episode_count FROM season WHERE id = ?", (season_id,)).fetchone()
    assert fresh2[0] == 3


def test_recompute_season_episode_counts_idempotent(conn: sqlite3.Connection) -> None:
    """Running the recompute twice returns 0 the second time.

    With migration 008 triggers, episode_count is already correct after
    get_or_create_episode — force staleness first, then verify idempotence.
    """
    item_id = _seed_show(conn, title="Show", dispatch_path="/x")
    season_id = get_or_create_season(conn, item_id, 1)
    get_or_create_episode(conn, season_id, 1)

    # Force staleness.
    conn.execute("UPDATE season SET episode_count = 99 WHERE id = ?", (season_id,))

    assert recompute_season_episode_counts(conn) == 1
    assert recompute_season_episode_counts(conn) == 0


# ---------------------------------------------------------------------------
# parse_episode_span — multi-episode files (2026-07-15, Friends S9E23-24)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("S09E23-24 - Celui qui allait à la Barbade (1).mkv", (23, 24)),
        ("S10E17-18 - Ceux qui s'en allaient (1).mkv", (17, 18)),
        ("S01E25-E26 - Double feature.avi", (25, 26)),
        ("Show.S01E01-E22.INTEGRALE.mkv", (1, 22)),
        ("S09E23–24 - en dash.mkv", (23, 24)),
        # A ` - ` separated title must NOT read the title's leading number as a span.
        ("S09E23 - 24 heures chrono.mkv", (23, 23)),
        ("S02E15.mp4", (15, 15)),
        ("Show.1x02.mkv", (2, 2)),
        # Reversed or absurd spans degrade to single-episode.
        ("S09E24-23 - reversed.mkv", (24, 24)),
        ("S01E01-999 - absurd.mkv", (1, 1)),
        # A season held in one file, as the scraper names it: its last episode is marked, so it is believed whole.
        ("S02E01-E151 - Episode 1.mkv", (1, 151)),
        # A year glued to the marker is read whole, never as a span to its first digits.
        ("S01E150-2023 - Exode.mkv", (150, 150)),
        ("S01E01-E2023.mkv", (1, 1)),
        ("Inception.mkv", None),
    ],
)
def test_parse_episode_span(filename: str, expected: tuple[int, int] | None) -> None:
    """``parse_episode_span`` returns the full (start, end) coverage of a file."""
    from personalscraper.indexer.release_linker import parse_episode_span

    assert parse_episode_span(filename) == expected


def test_link_file_to_release_multi_episode_span(conn: sqlite3.Connection) -> None:
    """An SxxEyy-zz file creates episode rows for the WHOLE span and stores the end.

    Live incident (2026-07-15): « Friends S09E23-24 » linked only episode 23 —
    ownership missed E24, the wanted row stayed pending forever, and grab kept
    searching for an episode already on disk.
    """
    _seed_show(conn, title="Friends (1994)", dispatch_path="/Volumes/D/series/Friends (1994)")
    file_id = _seed_disk_and_file(
        conn,
        mount_path="/Volumes/D",
        rel_path="series/Friends (1994)/Saison 09",
        filename="S09E23-24 - Barbade.mkv",
    )

    release_id = link_file_to_release(
        conn, file_id, "/Volumes/D/series/Friends (1994)/Saison 09/S09E23-24 - Barbade.mkv"
    )

    assert release_id is not None
    row = conn.execute("SELECT episode_id, episode_end_id FROM media_release WHERE id = ?", (release_id,)).fetchone()
    start_id, end_id = row
    assert start_id is not None and end_id is not None
    start = conn.execute("SELECT number FROM episode WHERE id = ?", (start_id,)).fetchone()[0]
    end = conn.execute("SELECT number FROM episode WHERE id = ?", (end_id,)).fetchone()[0]
    assert (start, end) == (23, 24)
    # Both episode rows exist under the same season.
    nums = [r[0] for r in conn.execute("SELECT number FROM episode ORDER BY number")]
    assert nums == [23, 24]


def test_link_file_to_release_single_episode_has_null_end(conn: sqlite3.Connection) -> None:
    """A plain SxxEyy file keeps episode_end_id NULL (no span)."""
    _seed_show(conn, title="H (1998)", dispatch_path="/Volumes/D/series/H (1998)")
    file_id = _seed_disk_and_file(
        conn,
        mount_path="/Volumes/D",
        rel_path="series/H (1998)/Saison 01",
        filename="S01E05.mkv",
    )

    release_id = link_file_to_release(conn, file_id, "/Volumes/D/series/H (1998)/Saison 01/S01E05.mkv")

    row = conn.execute("SELECT episode_end_id FROM media_release WHERE id = ?", (release_id,)).fetchone()
    assert row[0] is None


_SPANS = {"S02E06-E08 - X.mkv": (6, 8), "S02E06-E07 - Y.mkv": (6, 7), "S02E06 - Z.mkv": (6, 6)}
_SPAN_FOLDER = "series/Orbit (2020)/Saison 02"


def _spans(conn: sqlite3.Connection) -> dict[str, tuple[int, int]]:
    """What the index says each live file holds.

    Args:
        conn: The index.

    Returns:
        Its first and last episode, by name.
    """
    return {
        name: (first, last)
        for name, first, last in conn.execute(
            "SELECT f.filename, e.number, COALESCE(ee.number, e.number) FROM media_file f"
            " JOIN media_release r ON r.id = f.release_id JOIN episode e ON e.id = r.episode_id"
            " LEFT JOIN episode ee ON ee.id = r.episode_end_id WHERE f.deleted_at IS NULL"
        )
    }


@pytest.mark.parametrize("order", [list(_SPANS), list(reversed(_SPANS)), [*list(_SPANS)[1:], list(_SPANS)[0]]])
def test_files_starting_at_one_episode_each_keep_their_own_span(conn: sqlite3.Connection, order: list[str]) -> None:
    """The last one linked used to give its span to every file that starts there, whatever their names say."""
    _seed_show(conn, title="Orbit (2020)", dispatch_path="/Volumes/D/series/Orbit (2020)")
    for name in order:
        file_id = _seed_disk_and_file(conn, mount_path="/Volumes/D", rel_path=_SPAN_FOLDER, filename=name)
        link_file_to_release(conn, file_id, f"/Volumes/D/{_SPAN_FOLDER}/{name}")

    assert _spans(conn) == _SPANS


def test_a_span_another_file_wrote_is_settled_from_the_name(conn: sqlite3.Connection) -> None:
    """An index written before holds one release for the three: each file goes back to what its name says, once."""
    _seed_show(conn, title="Orbit (2020)", dispatch_path="/Volumes/D/series/Orbit (2020)")
    ids = {
        name: _seed_disk_and_file(conn, mount_path="/Volumes/D", rel_path=_SPAN_FOLDER, filename=name)
        for name in _SPANS
    }
    shared = link_file_to_release(conn, ids["S02E06-E07 - Y.mkv"], f"/Volumes/D/{_SPAN_FOLDER}/S02E06-E07 - Y.mkv")
    conn.execute("UPDATE media_file SET release_id = ?", (shared,))
    assert set(_spans(conn).values()) == {(6, 7)}

    assert settle_spans(conn) == 2

    assert _spans(conn) == _SPANS
    assert settle_spans(conn) == 0


# ---------------------------------------------------------------------------
# a title alone is no identity
# ---------------------------------------------------------------------------


def _dated(conn: sqlite3.Connection, item_id: int, year: int | None) -> int:
    """Give a seeded item its year."""
    conn.execute("UPDATE media_item SET year = ? WHERE id = ?", (year, item_id))
    return item_id


def test_a_folder_without_a_year_takes_no_item_by_its_title(conn: sqlite3.Connection) -> None:
    """Two films of one title: a folder saying no year is neither's."""
    _dated(conn, _seed_movie(conn, title="Amber Tide", dispatch_path="/Volumes/D/films/Amber Tide (1980)"), 1980)

    assert find_item_for_path(conn, "/Volumes/E/films/Amber Tide") is None


def test_two_items_of_one_title_and_year_give_a_folder_neither(conn: sqlite3.Connection) -> None:
    """Title and year two items bear: not known, the files stay unlinked."""
    _dated(conn, _seed_movie(conn, title="Amber Tide", dispatch_path="/Volumes/D/films/a"), 2001)
    _dated(conn, _seed_movie(conn, title="Amber Tide", dispatch_path="/Volumes/D/films/b"), 2001)

    assert find_item_for_path(conn, "/Volumes/E/films/Amber Tide (2001)") is None


def test_a_film_and_a_show_of_one_title_and_year(conn: sqlite3.Connection) -> None:
    """A season's folder is a show's; outside one, a film and a show of one title are not told apart."""
    _dated(conn, _seed_movie(conn, title="Amber Tide", dispatch_path="/Volumes/D/films/a"), 2001)
    show = _dated(conn, _seed_show(conn, title="Amber Tide", dispatch_path="/Volumes/D/series/b"), 2001)

    assert find_item_for_path(conn, "/Volumes/E/x/Amber Tide (2001)/Saison 01") == (show, "show", 1)
    assert find_item_for_path(conn, "/Volumes/E/x/Amber Tide (2001)") is None


def test_a_folder_without_an_episode_is_never_a_show_s_by_its_title(conn: sqlite3.Connection) -> None:
    """A film's files linked to the show of its title and year would leave with that show's deletion."""
    _dated(conn, _seed_show(conn, title="Amber Tide", dispatch_path="/Volumes/D/series/b"), 2001)
    _seed_disk_and_file(conn, mount_path="/Volumes/E", rel_path="films/Amber Tide (2001)", filename="Amber Tide.mkv")

    assert find_item_for_path(conn, "/Volumes/E/films/Amber Tide (2001)") is None


@pytest.mark.parametrize(
    ("below", "filename"), [("/Saison 01", "a.mkv"), ("", "Amber Tide S01E01.mkv")], ids=["season", "flat"]
)
def test_a_folder_holding_an_episode_is_never_a_film_s_by_its_title(
    conn: sqlite3.Connection, below: str, filename: str
) -> None:
    """The same the other way round; the show of that title and year is then the one named."""
    folder = "/Volumes/E/x/Amber Tide (2001)"
    _dated(conn, _seed_movie(conn, title="Amber Tide", dispatch_path="/Volumes/D/films/a"), 2001)
    _seed_disk_and_file(conn, mount_path="/Volumes/E", rel_path=f"x/Amber Tide (2001){below}", filename=filename)
    assert find_item_for_path(conn, folder) is None

    show = _dated(conn, _seed_show(conn, title="Amber Tide", dispatch_path="/Volumes/D/series/b"), 2001)
    assert find_item_for_path(conn, folder) == (show, "show", None)
