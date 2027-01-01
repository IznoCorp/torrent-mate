"""Tests for personalscraper.insights.analytics.

Migrated from ``tests/library/test_analyzer.py`` (lib-fold Phase 4). The
ffprobe ``analyze_library`` / ``_analyze_video_file`` suites were dropped —
those functions were deleted with the library ffprobe re-scan.

Three test suites remain:

1. ``TestDeduceAudioProfile`` — pure-logic unit tests for the audio-profile
   deduction helper (no DB required).

2. ``TestAnalyze`` — DB-query tests for :func:`analyze`.
   Seeds an in-memory SQLite DB with known ``media_item`` and ``season`` rows,
   then asserts that :func:`analyze` returns the expected :class:`AnalysisResult`
   counts.  No JSON file is written or read.

3. ``TestAnalyzeFromIndexExtraBranches`` — targeted branch tests for
   :func:`analyze_from_index` (reads ``media_stream``).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.insights.analytics import AnalysisResult, analyze, deduce_audio_profile

# ---------------------------------------------------------------------------
# Shared artwork JSON fixtures
# ---------------------------------------------------------------------------

_ARTWORK_ALL_ABSENT = (
    '{"poster":false,"fanart":false,"landscape":false,"banner":false,'
    '"clearlogo":false,"clearart":false,"discart":false,"characterart":false}'
)
_ARTWORK_POSTER_PRESENT = (
    '{"poster":true,"fanart":false,"landscape":false,"banner":false,'
    '"clearlogo":false,"clearart":false,"discart":false,"characterart":false}'
)

# ---------------------------------------------------------------------------
# Paths to migration scripts
# ---------------------------------------------------------------------------

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


# ---------------------------------------------------------------------------
# DB helper
# ---------------------------------------------------------------------------


def _make_conn() -> sqlite3.Connection:
    """Return an in-memory SQLite connection with the full schema applied.

    Returns:
        Open :class:`sqlite3.Connection` with migrations applied and FK checks on.
    """
    conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys=ON")
    apply_migrations(conn, MIGRATIONS_DIR)
    return conn


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


def _seed_media_item(
    conn: sqlite3.Connection,
    *,
    kind: str = "movie",
    title: str = "Test",
    category_id: str = "movies",
    nfo_status: str = "valid",
    artwork_json: str | None = None,
) -> int:
    """Insert a minimal ``media_item`` row and return its PK.

    Args:
        conn: Open SQLite connection.
        kind: ``'movie'`` or ``'show'``.
        title: Item title.
        category_id: Category ID string.
        nfo_status: ``'valid'``, ``'invalid'``, or ``'missing'``.
        artwork_json: Raw JSON string or None.

    Returns:
        PK of the inserted row.
    """
    import time

    now = int(time.time())
    if artwork_json is None:
        artwork_json = _ARTWORK_ALL_ABSENT
    cur = conn.execute(
        """
        INSERT INTO media_item
            (kind, title, title_sort, original_title, year, category_id,
             external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json,
             date_created, date_modified, date_metadata_refreshed,
             is_locked, preferred_lang)
        VALUES (?, ?, ?, NULL, NULL, ?, '{}', NULL, NULL, ?, ?, ?, ?, NULL, 0, 'fr')
        """,
        (kind, title, title, category_id, nfo_status, artwork_json, now, now),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


def _seed_season(conn: sqlite3.Connection, *, item_id: int, number: int = 1, has_poster: int = 1) -> int:
    """Insert a minimal ``season`` row and return its PK.

    Args:
        conn: Open SQLite connection.
        item_id: FK to the owning ``media_item`` row (must be ``kind='show'``).
        number: Season number.
        has_poster: 1 if poster present, 0 otherwise.

    Returns:
        PK of the inserted row.
    """
    cur = conn.execute(
        "INSERT INTO season (item_id, number, episode_count, has_poster, episodes_with_nfo) VALUES (?, ?, 0, ?, 0)",
        (item_id, number, has_poster),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


# ---------------------------------------------------------------------------
# Suite 1 — pure-logic audio profile tests
# ---------------------------------------------------------------------------


class TestDeduceAudioProfile:
    """Tests for audio profile detection logic."""

    def test_multi_two_languages(self) -> None:
        """Two different audio languages = multi."""
        tracks = [
            {"language": "fra", "is_default": True},
            {"language": "eng", "is_default": False},
        ]
        assert deduce_audio_profile(tracks, []) == "multi"

    def test_vf_single_french(self) -> None:
        """Single French audio = vf."""
        tracks = [{"language": "fra", "is_default": True}]
        assert deduce_audio_profile(tracks, []) == "vf"

    def test_vostfr_eng_audio_french_sub(self) -> None:
        """English audio + French subtitle = vostfr."""
        audio = [{"language": "eng", "is_default": True}]
        subs = [{"language": "fra"}]
        assert deduce_audio_profile(audio, subs) == "vostfr"

    def test_vostfr_japanese_audio_french_sub(self) -> None:
        """Japanese audio + French subtitle = vostfr (anime)."""
        audio = [{"language": "jpn", "is_default": True}]
        subs = [{"language": "fra"}]
        assert deduce_audio_profile(audio, subs) == "vostfr"

    def test_vo_english_no_french_subs(self) -> None:
        """English audio without French subtitles = vo."""
        audio = [{"language": "eng", "is_default": True}]
        subs = [{"language": "eng"}]
        assert deduce_audio_profile(audio, subs) == "vo"

    def test_vo_no_tracks(self) -> None:
        """No audio tracks = vo (unknown)."""
        assert deduce_audio_profile([], []) == "vo"

    def test_multi_three_languages(self) -> None:
        """Three different languages = multi."""
        tracks = [
            {"language": "fra", "is_default": True},
            {"language": "eng", "is_default": False},
            {"language": "jpn", "is_default": False},
        ]
        assert deduce_audio_profile(tracks, []) == "multi"

    @pytest.mark.parametrize("tag", ["fr", "fre", "fra", "fr-FR", "fr-CA", "Français"])
    def test_every_spelling_of_french_is_french(self, tag: str) -> None:
        """French is read whichever way the file writes it, and two spellings are one language."""
        assert deduce_audio_profile([{"language": tag}], []) == "vf"
        assert deduce_audio_profile([{"language": tag}, {"language": "fra"}], []) == "vf"
        assert deduce_audio_profile([{"language": "eng"}], [{"language": tag}]) == "vostfr"

    def test_vf_fre_iso639_2b(self) -> None:
        """ISO 639-2/B 'fre' should be recognized as French (VF)."""
        tracks = [{"language": "fre", "is_default": True}]
        assert deduce_audio_profile(tracks, []) == "vf"

    def test_vostfr_fre_subtitle(self) -> None:
        """ISO 639-2/B 'fre' in subtitles should be recognized as VOSTFR."""
        audio = [{"language": "eng", "is_default": True}]
        subs = [{"language": "fre"}]
        assert deduce_audio_profile(audio, subs) == "vostfr"

    def test_vf_fra_with_subs(self) -> None:
        """French audio with French subtitle should still be VF (not VOSTFR)."""
        audio = [{"language": "fra", "is_default": True}]
        subs = [{"language": "fra"}]
        assert deduce_audio_profile(audio, subs) == "vf"

    def test_vo_und_language(self) -> None:
        """'und' (undefined) language without French subtitles = vo."""
        audio = [{"language": "und", "is_default": True}]
        assert deduce_audio_profile(audio, []) == "vo"

    def test_vo_empty_subs(self) -> None:
        """English audio without subtitles = vo."""
        audio = [{"language": "eng", "is_default": True}]
        assert deduce_audio_profile(audio, []) == "vo"

    def test_vostfr_via_second_sub(self) -> None:
        """Should detect VOSTFR even with multiple subtitle tracks."""
        audio = [{"language": "eng", "is_default": True}]
        subs = [{"language": "eng"}, {"language": "fra"}]
        assert deduce_audio_profile(audio, subs) == "vostfr"


# ---------------------------------------------------------------------------
# Suite 2 — analyze(conn) DB-query tests
# ---------------------------------------------------------------------------


class TestAnalyze:
    """Tests for analyze(conn) — DB-query health summary."""

    def test_empty_db_returns_zero_counts(self) -> None:
        """analyze() on an empty DB returns all-zero AnalysisResult."""
        conn = _make_conn()
        result = analyze(conn)

        assert isinstance(result, AnalysisResult)
        assert result.total_items == 0
        assert result.movies_count == 0
        assert result.shows_count == 0
        assert result.nfo.valid == 0
        assert result.nfo.invalid == 0
        assert result.nfo.missing == 0
        assert result.artwork.poster_present == 0
        assert result.artwork.poster_missing == 0
        assert result.seasons_missing_poster == 0
        assert result.items_needing_rescrape == 0
        assert result.analyzed_at != ""

    def test_total_and_kind_counts(self) -> None:
        """total_items, movies_count, shows_count are correct."""
        conn = _make_conn()
        _seed_media_item(conn, kind="movie", title="Film A")
        _seed_media_item(conn, kind="movie", title="Film B")
        show_id = _seed_media_item(conn, kind="show", title="Serie A")
        _seed_season(conn, item_id=show_id)

        result = analyze(conn)

        assert result.total_items == 3
        assert result.movies_count == 2
        assert result.shows_count == 1

    def test_nfo_status_breakdown(self) -> None:
        """NFO valid/invalid/missing counts match seeded rows."""
        conn = _make_conn()
        _seed_media_item(conn, title="Valid NFO", nfo_status="valid")
        _seed_media_item(conn, title="Invalid NFO", nfo_status="invalid")
        _seed_media_item(conn, title="Missing NFO", nfo_status="missing")

        result = analyze(conn)

        assert result.nfo.valid == 1
        assert result.nfo.invalid == 1
        assert result.nfo.missing == 1

    def test_poster_presence_counts(self) -> None:
        """poster_present and poster_missing counts match artwork_json content."""
        conn = _make_conn()
        # Item with poster=true
        _seed_media_item(
            conn,
            title="Has Poster",
            artwork_json='{"poster":true,"fanart":false,"landscape":false,"banner":false,"clearlogo":false,"clearart":false,"discart":false,"characterart":false}',
        )
        # Item with poster=false
        _seed_media_item(
            conn,
            title="No Poster",
            artwork_json='{"poster":false,"fanart":false,"landscape":false,"banner":false,"clearlogo":false,"clearart":false,"discart":false,"characterart":false}',
        )

        result = analyze(conn)

        assert result.artwork.poster_present == 1
        assert result.artwork.poster_missing == 1

    def test_seasons_missing_poster_count(self) -> None:
        """seasons_missing_poster counts season rows with has_poster=0."""
        conn = _make_conn()
        show_id = _seed_media_item(conn, kind="show", title="ShowX")
        _seed_season(conn, item_id=show_id, number=1, has_poster=1)
        _seed_season(conn, item_id=show_id, number=2, has_poster=0)
        _seed_season(conn, item_id=show_id, number=3, has_poster=0)

        result = analyze(conn)

        assert result.seasons_missing_poster == 2

    def test_nfo_invalid_by_category(self) -> None:
        """nfo_invalid_by_category groups invalid-NFO items per category."""
        conn = _make_conn()
        _seed_media_item(conn, title="A", category_id="movies", nfo_status="invalid")
        _seed_media_item(conn, title="B", category_id="movies", nfo_status="missing")
        _seed_media_item(conn, kind="show", title="C", category_id="tv_shows", nfo_status="invalid")
        _seed_media_item(conn, title="D", category_id="movies", nfo_status="valid")

        result = analyze(conn)

        assert result.nfo_invalid_by_category.get("movies", 0) == 2
        assert result.nfo_invalid_by_category.get("tv_shows", 0) == 1
        # Valid item must not appear under invalid breakdown
        assert result.nfo_invalid_by_category.get("movies", 0) != 3

    def test_poster_missing_by_category(self) -> None:
        """poster_missing_by_category groups poster-missing items per category."""
        conn = _make_conn()
        poster_absent = _ARTWORK_ALL_ABSENT
        poster_present = _ARTWORK_POSTER_PRESENT
        _seed_media_item(conn, title="A", category_id="movies", artwork_json=poster_absent)
        _seed_media_item(conn, title="B", category_id="movies", artwork_json=poster_present)
        _seed_media_item(conn, kind="show", title="C", category_id="tv_shows", artwork_json=poster_absent)

        result = analyze(conn)

        assert result.poster_missing_by_category.get("movies", 0) == 1
        assert result.poster_missing_by_category.get("tv_shows", 0) == 1

    def test_items_needing_rescrape(self) -> None:
        """items_needing_rescrape counts rows with invalid NFO or no metadata refresh."""
        import time

        conn = _make_conn()
        # Valid NFO and has been scraped → NOT a rescrape candidate
        now = int(time.time())
        conn.execute(
            """
            INSERT INTO media_item
                (kind, title, title_sort, original_title, year, category_id,
                 external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json,
                 date_created, date_modified, date_metadata_refreshed,
                 is_locked, preferred_lang)
            VALUES ('movie','Scraped','Scraped',NULL,NULL,'movies','{}',NULL,NULL,'valid',NULL,?,?,?,0,'fr')
            """,
            (now, now, now),
        )
        # Invalid NFO, no metadata refresh → rescrape candidate
        _seed_media_item(conn, title="Needs Rescrape", nfo_status="invalid")
        # Valid NFO but never scraped → also a candidate
        _seed_media_item(conn, title="Never Scraped", nfo_status="valid")

        result = analyze(conn)

        # "Scraped" is NOT a candidate (valid NFO + refreshed); the other 2 are
        assert result.items_needing_rescrape == 2

    def test_no_file_written(self, tmp_path: Path) -> None:
        """analyze() writes no files to disk."""
        conn = _make_conn()
        _seed_media_item(conn, title="Movie X")

        analyze(conn)

        assert list(tmp_path.iterdir()) == []

    def test_analyzed_at_is_iso8601(self) -> None:
        """analyzed_at field is a non-empty ISO 8601 string."""
        conn = _make_conn()
        result = analyze(conn)

        assert result.analyzed_at != ""
        # Should parse without raising
        from datetime import datetime

        dt = datetime.fromisoformat(result.analyzed_at)
        assert dt.tzinfo is not None

    def test_scan_issues_aggregated_from_item_issue(self) -> None:
        """``analyze()`` reports per-type counts sourced from the item_issue table."""
        conn = _make_conn()
        item_a = _seed_media_item(conn, kind="movie", title="A")
        item_b = _seed_media_item(conn, kind="movie", title="B")
        item_c = _seed_media_item(conn, kind="movie", title="C")
        # Two .actors offenders, one junk_files offender, plus an
        # additional issue type that should also surface in the dict.
        rows = [
            (item_a, "actors_dir_present", 1),
            (item_b, "actors_dir_present", 1),
            (item_c, "junk_files", 1),
            (item_a, "bad_dir_naming", 1),
        ]
        for item_id, issue_type, ts in rows:
            conn.execute(
                "INSERT INTO item_issue (item_id, type, detail, detected_at) VALUES (?, ?, NULL, ?)",
                (item_id, issue_type, ts),
            )
        result = analyze(conn)

        assert result.scan_issues == {
            "actors_dir_present": 2,
            "junk_files": 1,
            "bad_dir_naming": 1,
        }
        assert result.actors_dir_count == 2

    def test_scan_issues_empty_when_table_clean(self) -> None:
        """Without any item_issue rows the report fields stay empty/zero."""
        conn = _make_conn()
        _seed_media_item(conn, kind="movie", title="Clean")
        result = analyze(conn)

        assert result.scan_issues == {}
        assert result.actors_dir_count == 0


# ---------------------------------------------------------------------------
# Suite 3 — analyze_from_index branch tests
# ---------------------------------------------------------------------------


class TestAnalyzeFromIndexExtraBranches:
    """Targeted tests for branches missed by the broader suite."""

    def test_category_filter_excludes_other_categories(self) -> None:
        """``category_filter`` skips items in other categories."""
        import time

        from personalscraper.insights.analytics import analyze_from_index

        conn = _make_conn()

        # Movie in 'movies' category — should be excluded by category_filter.
        cur = conn.execute(
            "INSERT INTO disk (uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes) "
            "VALUES (?, ?, ?, ?, NULL, 1, 0)",
            ("Disk1", "Disk1", "/Volumes/Disk1", int(time.time())),
        )
        disk_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO path (disk_id, rel_path, dir_mtime_ns, last_walked_at) VALUES (?, 'films/A', NULL, NULL)",
            (disk_id,),
        )
        path_id = cur.lastrowid
        now = int(time.time())
        cur = conn.execute(
            "INSERT INTO media_item (kind, title, title_sort, original_title, year, category_id, "
            " external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, "
            " date_created, date_modified, "
            " date_metadata_refreshed, is_locked, preferred_lang) "
            "VALUES ('movie', 'A', 'A', NULL, NULL, 'movies', '{}', NULL, NULL, 'valid', NULL, ?, ?, NULL, 0, 'fr')",
            (now, now),
        )
        item_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO media_release (item_id, episode_id, quality, edition, primary_lang) "
            "VALUES (?, NULL, NULL, NULL, NULL)",
            (item_id,),
        )
        release_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns, "
            " oshash, xxh3_partial, xxh3_full, scan_generation, last_verified_at, enriched_at, "
            " miss_strikes, deleted_at) "
            "VALUES (?, ?, 'A.mkv', 1000, 0, NULL, NULL, NULL, NULL, 1, ?, ?, 0, NULL)",
            (release_id, path_id, now, now),
        )
        file_id = cur.lastrowid
        conn.execute(
            "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, "
            " duration_ms, bitrate, hdr_format, is_atmos, is_default, forced, format) "
            "VALUES (?, 0, 'video', 'h264', NULL, NULL, 1920, 1080, NULL, NULL, NULL, NULL, NULL, NULL, NULL)",
            (file_id,),
        )

        result = analyze_from_index(conn, category_filter="anime")
        assert result.item_count == 0
        # And same DB without the filter returns the item.
        result_all = analyze_from_index(conn)
        assert result_all.item_count == 1

    def _seed_full_item(
        self,
        conn: sqlite3.Connection,
        *,
        title: str,
        category_id: str = "movies",
        dispatch_disk: str | None = None,
    ) -> int:
        """Seed a fully enriched item (disk → path → item → release → file → video stream).

        Returns the media_item PK. When ``dispatch_disk`` is given an
        ``item_attribute(dispatch_disk)`` row is added so ``analyze_from_index``
        resolves the item's ``disk_label`` for the ``disk_filter`` branch.
        """
        import time

        cur = conn.execute(
            "INSERT INTO disk (uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes) "
            "VALUES (?, ?, ?, ?, NULL, 1, 0)",
            (f"uuid-{title}", title, f"/Volumes/{title}", int(time.time())),
        )
        disk_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO path (disk_id, rel_path, dir_mtime_ns, last_walked_at) VALUES (?, ?, NULL, NULL)",
            (disk_id, f"films/{title}"),
        )
        path_id = cur.lastrowid
        now = int(time.time())
        cur = conn.execute(
            "INSERT INTO media_item (kind, title, title_sort, original_title, year, category_id, "
            " external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, "
            " date_created, date_modified, date_metadata_refreshed, is_locked, preferred_lang) "
            "VALUES ('movie', ?, ?, NULL, NULL, ?, '{}', NULL, NULL, 'valid', NULL, ?, ?, NULL, 0, 'fr')",
            (title, title, category_id, now, now),
        )
        item_id = cur.lastrowid
        if dispatch_disk is not None:
            conn.execute(
                "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_disk', ?)",
                (item_id, dispatch_disk),
            )
        cur = conn.execute(
            "INSERT INTO media_release (item_id, episode_id, quality, edition, primary_lang) "
            "VALUES (?, NULL, NULL, NULL, NULL)",
            (item_id,),
        )
        release_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns, "
            " oshash, xxh3_partial, xxh3_full, scan_generation, last_verified_at, enriched_at, "
            " miss_strikes, deleted_at) "
            "VALUES (?, ?, ?, 1000, 0, NULL, NULL, NULL, NULL, 1, ?, ?, 0, NULL)",
            (release_id, path_id, f"{title}.mkv", now, now),
        )
        file_id = cur.lastrowid
        conn.execute(
            "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, "
            " duration_ms, bitrate, hdr_format, is_atmos, is_default, forced, format) "
            "VALUES (?, 0, 'video', 'h264', NULL, NULL, 1920, 1080, NULL, NULL, NULL, NULL, NULL, NULL, NULL)",
            (file_id,),
        )
        return item_id  # type: ignore[return-value]

    def test_disk_filter_excludes_other_disks(self) -> None:
        """``disk_filter`` skips items whose dispatch_disk attribute differs.

        L6 — additive coverage of a pre-existing ``analyze_from_index`` filter
        branch (re-adds the ``disk_filter`` test dropped during the analyzer
        migration); not a pin of a cycle-1 code change.
        """
        from personalscraper.insights.analytics import analyze_from_index

        conn = _make_conn()
        self._seed_full_item(conn, title="OnDiskX", dispatch_disk="diskX")
        self._seed_full_item(conn, title="OnDiskY", dispatch_disk="diskY")

        result = analyze_from_index(conn, disk_filter="diskX")
        assert result.item_count == 1
        assert result.items[0].disk == "diskX"
        # Same DB without the filter returns both items.
        assert analyze_from_index(conn).item_count == 2

    def test_max_items_caps_returned_items(self) -> None:
        """``max_items=N`` caps the returned items at N.

        L6 — additive coverage of a pre-existing ``analyze_from_index`` cap
        branch (re-adds the ``max_items`` test dropped during the analyzer
        migration); not a pin of a cycle-1 code change.
        """
        from personalscraper.insights.analytics import analyze_from_index

        conn = _make_conn()
        for i in range(3):
            self._seed_full_item(conn, title=f"Item{i}", dispatch_disk="diskA")

        result = analyze_from_index(conn, max_items=2)
        assert result.item_count == 2
        # Unbounded returns all three.
        assert analyze_from_index(conn).item_count == 3

    def test_item_with_no_files_skipped(self) -> None:
        """Items without any media_file rows do not appear."""
        import time

        from personalscraper.insights.analytics import analyze_from_index

        conn = _make_conn()
        # Item with no release, no files at all.
        now = int(time.time())
        conn.execute(
            "INSERT INTO media_item (kind, title, title_sort, original_title, year, category_id, "
            " external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, "
            " date_created, date_modified, "
            " date_metadata_refreshed, is_locked, preferred_lang) "
            "VALUES ('movie', 'Empty', 'Empty', NULL, NULL, 'movies', '{}', NULL, NULL, "
            "'valid', NULL, ?, ?, NULL, 0, 'fr')",
            (now, now),
        )

        result = analyze_from_index(conn)
        assert result.item_count == 0

    def test_file_with_only_audio_streams_skipped(self) -> None:
        """A file row that has streams but no video stream is skipped.

        Covers the ``video_row is None`` early return inside
        ``_file_analysis_from_index``.
        """
        import time

        from personalscraper.insights.analytics import analyze_from_index

        conn = _make_conn()
        cur = conn.execute(
            "INSERT INTO disk (uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes) "
            "VALUES ('Disk1', 'Disk1', '/Volumes/Disk1', ?, NULL, 1, 0)",
            (int(time.time()),),
        )
        disk_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO path (disk_id, rel_path, dir_mtime_ns, last_walked_at) VALUES (?, 'films/A', NULL, NULL)",
            (disk_id,),
        )
        path_id = cur.lastrowid
        now = int(time.time())
        cur = conn.execute(
            "INSERT INTO media_item (kind, title, title_sort, original_title, year, category_id, "
            " external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, "
            " date_created, date_modified, "
            " date_metadata_refreshed, is_locked, preferred_lang) "
            "VALUES ('movie', 'A', 'A', NULL, NULL, 'movies', '{}', NULL, NULL, 'valid', NULL, ?, ?, NULL, 0, 'fr')",
            (now, now),
        )
        item_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO media_release (item_id, episode_id, quality, edition, primary_lang) "
            "VALUES (?, NULL, NULL, NULL, NULL)",
            (item_id,),
        )
        release_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns, "
            " oshash, xxh3_partial, xxh3_full, scan_generation, last_verified_at, enriched_at, "
            " miss_strikes, deleted_at) "
            "VALUES (?, ?, 'A.mkv', 1000, 0, NULL, NULL, NULL, NULL, 1, ?, ?, 0, NULL)",
            (release_id, path_id, now, now),
        )
        file_id = cur.lastrowid
        # ONLY audio stream — no video → file is skipped.
        conn.execute(
            "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, "
            " duration_ms, bitrate, hdr_format, is_atmos, is_default, forced, format) "
            "VALUES (?, 0, 'audio', 'aac', 'fra', 2, NULL, NULL, NULL, 128000, NULL, NULL, NULL, NULL, NULL)",
            (file_id,),
        )

        result = analyze_from_index(conn)
        assert result.item_count == 0


class TestTopLargestCountsEpisodeFiles:
    """A TV show's size is its EPISODES, and the ranking never counted them.

    ``top_largest``'s first branch joins ``media_release mr ON mr.item_id = m.id``
    — item-level releases only. An episode file's release carries ``episode_id``
    and, by the table's own CHECK, a NULL ``item_id``: it can never satisfy that
    join. The fallback branch cannot rescue it either, being guarded on
    ``NOT EXISTS (media_release WHERE item_id = m.id)`` — and a show almost always
    HAS an item-level release, because its root sidecars (``tvshow.nfo``,
    ``poster.jpg``) link to one.

    So every series in the library was ranked by the weight of its sidecars.
    The defect stayed invisible for four months because a dispatch write-through
    bug happened to file one row per media folder carrying that folder's whole
    recursive size, at ITEM level — accidentally supplying the number the query
    could not compute. Removing the phantom rows is what exposed this.
    """

    @staticmethod
    def _seed_show_with_episode_file(conn: sqlite3.Connection, *, title: str, size_bytes: int) -> None:
        """Seed a show whose only media file hangs off an EPISODE-level release."""
        import time

        now = int(time.time())
        cur = conn.execute(
            "INSERT INTO disk (uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes) "
            "VALUES (?, ?, ?, ?, NULL, 1, 0)",
            (f"uuid-{title}", f"D-{title}", f"/Volumes/{title}", now),
        )
        disk_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO path (disk_id, rel_path, dir_mtime_ns, last_walked_at) VALUES (?, ?, NULL, NULL)",
            (disk_id, f"series/{title}/Saison 01"),
        )
        path_id = cur.lastrowid

        item_id = _seed_media_item(conn, kind="show", title=title, category_id="tv_shows")
        season_id = _seed_season(conn, item_id=item_id, number=1)
        cur = conn.execute("INSERT INTO episode (season_id, number, title) VALUES (?, 1, 'E1')", (season_id,))
        episode_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO media_release (item_id, episode_id, quality, edition, primary_lang) "
            "VALUES (NULL, ?, NULL, NULL, NULL)",
            (episode_id,),
        )
        release_id = cur.lastrowid
        conn.execute(
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns, "
            " oshash, xxh3_partial, xxh3_full, scan_generation, last_verified_at, enriched_at, "
            " miss_strikes, deleted_at) "
            "VALUES (?, ?, 'S01E01.mkv', ?, 0, NULL, NULL, NULL, NULL, 1, ?, ?, 0, NULL)",
            (release_id, path_id, size_bytes, now, now),
        )

    def test_a_show_is_ranked_by_its_episodes(self) -> None:
        """The ranking must carry the show, at the weight of its episode files."""
        conn = _make_conn()
        self._seed_show_with_episode_file(conn, title="Silo", size_bytes=8 * 1024**3)

        result = analyze(conn)

        ranked = dict(result.top_largest)
        assert "Silo" in ranked, (
            f"a show whose files hang off EPISODE-level releases must be ranked, got {result.top_largest}"
        )
        assert ranked["Silo"] == 8.0, f"expected the episode file's 8.0 GiB, got {ranked['Silo']}"

    def test_a_small_show_keeps_its_exact_bytes(self) -> None:
        """No rounding to a tenth of a gigabyte: the interface words the bytes, and 3 MB is not nothing."""
        conn = _make_conn()
        self._seed_show_with_episode_file(conn, title="Silo", size_bytes=3_000_000)

        result = analyze(conn)

        assert dict(result.top_largest)["Silo"] * 1024**3 == 3_000_000
        assert result.total_size_gb * 1024**3 == 3_000_000
        assert [size * 1024**3 for size in result.size_per_disk_gb.values()] == [3_000_000]

    def test_a_movie_is_still_ranked_by_its_item_level_release(self) -> None:
        """The movie path is untouched — item-level releases keep counting once."""
        import time

        conn = _make_conn()
        now = int(time.time())
        cur = conn.execute(
            "INSERT INTO disk (uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes) "
            "VALUES ('uuid-m', 'D-m', '/Volumes/M', ?, NULL, 1, 0)",
            (now,),
        )
        disk_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO path (disk_id, rel_path, dir_mtime_ns, last_walked_at) VALUES (?, 'films/F', NULL, NULL)",
            (disk_id,),
        )
        path_id = cur.lastrowid
        item_id = _seed_media_item(conn, kind="movie", title="Dune", category_id="movies")
        cur = conn.execute(
            "INSERT INTO media_release (item_id, episode_id, quality, edition, primary_lang) "
            "VALUES (?, NULL, NULL, NULL, NULL)",
            (item_id,),
        )
        release_id = cur.lastrowid
        conn.execute(
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns, "
            " oshash, xxh3_partial, xxh3_full, scan_generation, last_verified_at, enriched_at, "
            " miss_strikes, deleted_at) "
            "VALUES (?, ?, 'Dune.mkv', ?, 0, NULL, NULL, NULL, NULL, 1, ?, ?, 0, NULL)",
            (release_id, path_id, 4 * 1024**3, now, now),
        )

        ranked = dict(analyze(conn).top_largest)

        assert ranked["Dune"] == 4.0, f"a movie must be counted exactly once, got {ranked.get('Dune')}"

    def test_a_show_counts_its_episodes_AND_its_root_sidecars_exactly_once(self) -> None:
        """Both release levels belong to the same show; neither may be double-counted."""
        import time

        conn = _make_conn()
        self._seed_show_with_episode_file(conn, title="Silo", size_bytes=8 * 1024**3)
        now = int(time.time())
        item_id = conn.execute("SELECT id FROM media_item WHERE title = 'Silo'").fetchone()[0]
        disk_id = conn.execute("SELECT id FROM disk WHERE label = 'D-Silo'").fetchone()[0]
        cur = conn.execute(
            "INSERT INTO path (disk_id, rel_path, dir_mtime_ns, last_walked_at) VALUES (?, 'series/Silo', NULL, NULL)",
            (disk_id,),
        )
        root_path_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO media_release (item_id, episode_id, quality, edition, primary_lang) "
            "VALUES (?, NULL, NULL, NULL, NULL)",
            (item_id,),
        )
        sidecar_release = cur.lastrowid
        conn.execute(
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns, "
            " oshash, xxh3_partial, xxh3_full, scan_generation, last_verified_at, enriched_at, "
            " miss_strikes, deleted_at) "
            "VALUES (?, ?, 'tvshow.nfo', ?, 0, NULL, NULL, NULL, NULL, 1, ?, ?, 0, NULL)",
            (sidecar_release, root_path_id, 1024**3, now, now),
        )

        ranked = dict(analyze(conn).top_largest)

        assert ranked["Silo"] == 9.0, f"expected 8 GiB of episodes + 1 GiB of sidecar, got {ranked.get('Silo')}"

    def test_a_soft_deleted_episode_file_is_not_ranked(self) -> None:
        """The tombstoned half of the library never counts, at either level."""
        conn = _make_conn()
        self._seed_show_with_episode_file(conn, title="Silo", size_bytes=8 * 1024**3)
        conn.execute("UPDATE media_file SET deleted_at = 1 WHERE filename = 'S01E01.mkv'")

        ranked = dict(analyze(conn).top_largest)

        assert "Silo" not in ranked, f"a show with only tombstoned files must not be ranked, got {ranked}"

    def test_the_two_branches_stay_disjoint(self) -> None:
        """Widening branch 1 must not make branch 2 count the same bytes again.

        The fallback branch matches files by ``dispatch_path`` and is guarded on
        the absence of an ITEM-level release. A show with only EPISODE-level
        releases now passes that guard AND is reached by branch 1, so the two
        must touch disjoint files: branch 1 the episodes (which live under
        ``Saison NN``), branch 2 the unlinked root sidecar.
        """
        import time

        conn = _make_conn()
        self._seed_show_with_episode_file(conn, title="Silo", size_bytes=8 * 1024**3)
        now = int(time.time())
        item_id = conn.execute("SELECT id FROM media_item WHERE title = 'Silo'").fetchone()[0]
        disk_id = conn.execute("SELECT id FROM disk WHERE label = 'D-Silo'").fetchone()[0]
        mount = conn.execute("SELECT mount_path FROM disk WHERE id = ?", (disk_id,)).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO path (disk_id, rel_path, dir_mtime_ns, last_walked_at) VALUES (?, 'series/Silo', NULL, NULL)",
            (disk_id,),
        )
        root_path_id = cur.lastrowid
        # The two attributes the fallback branch joins on.
        conn.execute(
            "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)",
            (item_id, f"{mount}/series/Silo"),
        )
        conn.execute(
            "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_disk', 'D-Silo')",
            (item_id,),
        )
        # A root sidecar the linker never attached to any release.
        conn.execute(
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns, "
            " oshash, xxh3_partial, xxh3_full, scan_generation, last_verified_at, enriched_at, "
            " miss_strikes, deleted_at) "
            "VALUES (NULL, ?, 'tvshow.nfo', ?, 0, NULL, NULL, NULL, NULL, 1, ?, ?, 0, NULL)",
            (root_path_id, 1024**3, now, now),
        )

        ranked = dict(analyze(conn).top_largest)

        assert ranked["Silo"] == 9.0, (
            f"expected 8 GiB of episodes (branch 1) + 1 GiB of unlinked sidecar (branch 2), got {ranked.get('Silo')}"
        )


@pytest.mark.parametrize(
    ("beside", "held"),
    [
        (("Film.fr.srt",), ["fr"]),
        (("Film.VOSTFR.ass",), ["fr"]),
        (("Subs/French.srt",), ["fr"]),
        (("Film.en.srt",), ["en"]),
        # A forced one subtitles the foreign lines alone: it is no French subtitle of the film.
        (("Film.fr.forced.srt",), []),
        (("Film.nfo",), []),
        ((), []),
    ],
)
def test_the_subtitle_files_beside_a_video_are_counted(beside: tuple[str, ...], held: list[str]) -> None:
    """A film holding « .fr.srt » beside its video is not said to lack French subtitles."""
    from personalscraper.insights.analytics import analyze_from_index

    conn = _make_conn()
    item = TestAnalyzeFromIndexExtraBranches()._seed_full_item(conn, title="Film")
    (disk_id,) = conn.execute("SELECT disk_id FROM path").fetchone()
    for name in beside:
        folder, _, filename = f"films/Film/{name}".rpartition("/")
        conn.execute("INSERT OR IGNORE INTO path (disk_id, rel_path) VALUES (?, ?)", (disk_id, folder))
        conn.execute(
            "INSERT INTO media_file (path_id, filename, size_bytes, mtime_ns, scan_generation, last_verified_at) "
            "SELECT id, ?, 1, 0, 1, 1 FROM path WHERE rel_path = ?",
            (filename, folder),
        )

    [analysed] = analyze_from_index(conn).items

    assert item and analysed.files[0].subtitle_languages == held
