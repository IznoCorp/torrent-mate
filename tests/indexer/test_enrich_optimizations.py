"""Unit tests for the enrich-mode performance optimisations.

Covers:
- Extension-based skip: ``_scan_disk_enrich`` passes ``wrapper=None`` to
  ``_enrich_one_file`` for non-video files so libmediainfo is not invoked
  on the ~84 % of library files that are sidecars (jpg / nfo / srt / ...).
- Per-directory NFO + artwork cache: each parent dir is FS-scanned once
  per pass even when it contains a video + many sidecars.
- Backfill mode: ``_scan_disk_enrich_backfill`` targets only already-
  enriched files whose ``media_stream`` rows are missing
  migration-004 columns; UPDATEs in place; never touches NFO / artwork /
  ``enriched_at`` / linker.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.duplicates import item_copies
from personalscraper.indexer.scanner._modes import (
    _purge_non_video_stream_rows,
    _scan_disk_enrich,
    _scan_disk_enrich_backfill,
)
from personalscraper.indexer.schema import DiskRow, MediaStreamRow, StreamKind
from personalscraper.indexer.unread_videos import MAX_TRIES, UnreadVideos, count_unread

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """Open an in-memory SQLite DB seeded with the full migration chain."""
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    return c


def _seed_disk(c: sqlite3.Connection, mount: str) -> DiskRow:
    cur = c.execute(
        "INSERT INTO disk (uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes) "
        "VALUES (?, ?, ?, ?, NULL, 1, 0)",
        ("u-1", "TestDisk", mount, int(time.time())),
    )
    disk_id = cur.lastrowid
    assert disk_id is not None
    return DiskRow(
        id=disk_id,
        uuid="u-1",
        label="TestDisk",
        mount_path=mount,
        last_seen_at=int(time.time()),
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )


def _seed_file(c: sqlite3.Connection, *, disk_id: int, rel_path: str, filename: str, size: int = 100) -> int:
    existing = c.execute("SELECT id FROM path WHERE disk_id = ? AND rel_path = ?", (disk_id, rel_path)).fetchone()
    if existing is not None:
        path_id = existing[0]
    else:
        path_cur = c.execute(
            "INSERT INTO path (disk_id, rel_path, dir_mtime_ns, last_walked_at) VALUES (?, ?, NULL, NULL)",
            (disk_id, rel_path),
        )
        path_id = path_cur.lastrowid
    file_cur = c.execute(
        "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns, "
        " oshash, xxh3_partial, xxh3_full, scan_generation, last_verified_at, enriched_at, "
        " miss_strikes, deleted_at) "
        "VALUES (NULL, ?, ?, ?, ?, NULL, NULL, NULL, NULL, 1, ?, NULL, 0, NULL)",
        (path_id, filename, size, int(time.time()) * 1_000_000_000, int(time.time())),
    )
    assert file_cur.lastrowid is not None
    return file_cur.lastrowid


def test_enrich_skips_pymediainfo_for_non_video_extensions(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """``.jpg`` / ``.nfo`` / ``.srt`` files reach _enrich_one_file with wrapper=None.

    The video file alone receives the real wrapper. Saves the per-file
    pymediainfo cost (~500 ms-1 s) on the ~84 % of typical library files
    that are sidecars.
    """
    mount = str(tmp_path / "TestDisk")
    Path(mount).mkdir()
    for name in ("Inception.mkv", "Inception.nfo", "Inception-poster.jpg", "Inception.srt"):
        Path(mount, name).write_bytes(b"X" * 200)

    disk = _seed_disk(conn, mount)
    file_ids: dict[str, int] = {}
    for name in ("Inception.mkv", "Inception.nfo", "Inception-poster.jpg", "Inception.srt"):
        file_ids[name] = _seed_file(conn, disk_id=disk.id, rel_path=".", filename=name)

    captured_wrappers: dict[str, object] = {}

    def _fake_enrich_one_file(conn_arg, file_id, file_path, item_id, wrapper, media_dir, nfo_artwork_cache=None):
        # Map back to filename for assertion clarity.
        for name, fid in file_ids.items():
            if fid == file_id:
                captured_wrappers[name] = wrapper
                break
        # Mark the file as enriched so the loop progresses.
        conn_arg.execute("UPDATE media_file SET enriched_at = ? WHERE id = ?", (int(time.time()), file_id))

    sentinel_wrapper = object()
    with (
        patch("personalscraper.indexer.scanner._modes._enrich_one_file", side_effect=_fake_enrich_one_file),
        patch("personalscraper.indexer.scanner._modes.MediaInfoWrapper", return_value=sentinel_wrapper),
    ):
        budget_exhausted = [False]
        _scan_disk_enrich(
            conn,
            disk,
            budget_seconds=None,
            started_at_monotonic=time.monotonic(),
            budget_exhausted=budget_exhausted,
            scan_run_id=0,
        )

    # Video file: real wrapper passed through.
    assert captured_wrappers["Inception.mkv"] is sentinel_wrapper

    # Sidecars: wrapper is replaced by None to short-circuit pymediainfo.
    assert captured_wrappers["Inception.nfo"] is None
    assert captured_wrappers["Inception-poster.jpg"] is None
    assert captured_wrappers["Inception.srt"] is None


# ---------------------------------------------------------------------------
# Per-directory NFO + artwork cache
# ---------------------------------------------------------------------------


def test_enrich_caches_nfo_artwork_per_directory(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """All files sharing a parent directory share one NFO + artwork FS scan.

    A typical media folder is one ``.mkv`` + several sidecars. Without the
    cache, ``_check_nfo_status`` and ``_inventory_artwork`` are called once
    per file; with the cache, exactly once per directory per pass.
    """
    mount = str(tmp_path / "TestDisk")
    media_dir = Path(mount, "Inception (2010)")
    media_dir.mkdir(parents=True)
    for name in ("Inception.mkv", "Inception.nfo", "Inception-poster.jpg", "Inception-fanart.jpg"):
        (media_dir / name).write_bytes(b"X" * 200)

    disk = _seed_disk(conn, mount)
    # Insert + link every file to a real release so item_id is non-None
    # (the cache only kicks in when item_id is set).
    cur = conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, original_title, year, category_id, "
        " external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, date_created, date_modified, "
        " date_metadata_refreshed, is_locked, preferred_lang) "
        "VALUES ('movie', 'Inception', 'Inception', NULL, 2010, 'movies', '{}', NULL, NULL, "
        "        NULL, NULL, ?, ?, NULL, 0, 'fr')",
        (int(time.time()), int(time.time())),
    )
    item_id = cur.lastrowid
    rel_cur = conn.execute(
        "INSERT INTO media_release (item_id, episode_id, quality, edition, primary_lang) "
        "VALUES (?, NULL, NULL, NULL, NULL)",
        (item_id,),
    )
    release_id = rel_cur.lastrowid
    file_ids: list[int] = []
    for name in ("Inception.mkv", "Inception.nfo", "Inception-poster.jpg", "Inception-fanart.jpg"):
        fid = _seed_file(conn, disk_id=disk.id, rel_path="Inception (2010)", filename=name)
        conn.execute("UPDATE media_file SET release_id = ? WHERE id = ?", (release_id, fid))
        file_ids.append(fid)

    nfo_calls: list[str] = []
    artwork_calls: list[str] = []

    def _spy_nfo(parent_dir: str) -> str:
        nfo_calls.append(parent_dir)
        return "valid"

    def _spy_artwork(parent_dir: str) -> object:
        artwork_calls.append(parent_dir)
        # Return a minimal object that responds to model_dump_json so the
        # downstream UPDATE statement does not crash.
        from personalscraper.indexer.schema import ArtworkInventory

        return ArtworkInventory()

    with (
        patch("personalscraper.indexer.scanner._modes._check_nfo_status", side_effect=_spy_nfo),
        patch("personalscraper.indexer.scanner._modes._inventory_artwork", side_effect=_spy_artwork),
        patch("personalscraper.indexer.scanner._modes.MediaInfoWrapper", return_value=object()),
    ):
        budget_exhausted = [False]
        _scan_disk_enrich(
            conn,
            disk,
            budget_seconds=None,
            started_at_monotonic=time.monotonic(),
            budget_exhausted=budget_exhausted,
            scan_run_id=0,
        )

    # Four files in the same directory → exactly one FS scan each.
    assert len(nfo_calls) == 1, f"Expected 1 NFO scan (cached), got {len(nfo_calls)}"
    assert len(artwork_calls) == 1, f"Expected 1 artwork scan (cached), got {len(artwork_calls)}"


# ---------------------------------------------------------------------------
# Stream rows of a file that changed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("outcome", "mode", "widths", "stamped"),
    [
        pytest.param([], 0o644, [], False, id="nothing-extracted"),
        pytest.param(RuntimeError("corrupt"), 0o644, [], False, id="corrupt-file"),
        pytest.param(OSError("disk gone"), 0o644, [3840], False, id="disk-error-stays-pending"),
        pytest.param(RuntimeError("not opened"), 0o000, [3840], False, id="refused-read-stays-pending"),
    ],
)
def test_enrich_never_stamps_a_file_wearing_old_streams(
    conn: sqlite3.Connection,
    tmp_path: Path,
    outcome: list[MediaStreamRow] | Exception,
    mode: int,
    widths: list[int],
    stamped: bool,
) -> None:
    """A changed file that yields no stream loses the replaced file's rows, or stays pending."""
    mount = tmp_path / "TestDisk"
    mount.mkdir()
    (mount / "Movie.mkv").write_bytes(b"X" * 200)
    (mount / "Movie.mkv").chmod(mode)
    disk = _seed_disk(conn, str(mount))
    file_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="Movie.mkv", size=200)
    conn.execute("UPDATE media_file SET enriched_at = NULL WHERE id = ?", (file_id,))
    conn.execute("INSERT INTO media_stream (file_id, idx, kind, width) VALUES (?, 0, 'video', 3840)", (file_id,))

    class _StubWrapper:
        def extract_streams(self, path: Path) -> list[MediaStreamRow]:
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    with patch("personalscraper.indexer.scanner._modes.MediaInfoWrapper", return_value=_StubWrapper()):
        _scan_disk_enrich(
            conn,
            disk,
            budget_seconds=None,
            started_at_monotonic=time.monotonic(),
            budget_exhausted=[False],
            scan_run_id=0,
        )

    rows = conn.execute("SELECT width FROM media_stream WHERE file_id = ?", (file_id,)).fetchall()
    enriched_at = conn.execute("SELECT enriched_at FROM media_file WHERE id = ?", (file_id,)).fetchone()[0]
    assert [row[0] for row in rows] == widths
    assert (enriched_at is not None) == stamped


def _stream(kind: StreamKind) -> MediaStreamRow:
    """One track, of which only the kind matters."""
    return MediaStreamRow(
        id=0,
        file_id=0,
        idx=0,
        kind=kind,
        codec="h264",
        lang=None,
        channels=None,
        width=None,
        height=None,
        duration_ms=None,
        bitrate=None,
    )


class _Tries:
    """A reader that fails until told otherwise, and counts its reads."""

    def __init__(self) -> None:
        """Read nothing yet."""
        self.reads = 0
        self.rows: list[MediaStreamRow] = []

    def extract_streams(self, path: Path) -> list[MediaStreamRow]:
        """Answer the rows set, or fail."""
        self.reads += 1
        if not self.rows:
            raise RuntimeError("could not be opened")
        return self.rows


def _pass(conn: sqlite3.Connection, disk: DiskRow, reader: object) -> None:
    """Run one enrich pass of a disk with a reader."""
    with patch("personalscraper.indexer.scanner._modes.MediaInfoWrapper", return_value=reader):
        _scan_disk_enrich(
            conn,
            disk,
            budget_seconds=None,
            started_at_monotonic=time.monotonic(),
            budget_exhausted=[False],
            scan_run_id=0,
        )


@pytest.fixture
def stamped_unread(conn: sqlite3.Connection, tmp_path: Path) -> tuple[DiskRow, int]:
    """A video an older pass stamped as enriched with no track read, as production's index holds 3,399."""
    mount = tmp_path / "TestDisk"
    mount.mkdir()
    (mount / "\u00c9pisode.avi").write_bytes(b"X" * 200)
    disk = _seed_disk(conn, str(mount))
    file_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="\u00c9pisode.avi", size=200)
    conn.execute("UPDATE media_file SET enriched_at = ? WHERE id = ?", (int(time.time()) + 60, file_id))
    return disk, file_id


def test_a_video_stamped_with_no_track_is_read_by_the_next_pass_by_itself(
    conn: sqlite3.Connection, stamped_unread: tuple[DiskRow, int]
) -> None:
    """The stamp said « enriched » and no pass took the file again: the day's step repaired nothing."""
    disk, file_id = stamped_unread
    reader = _Tries()
    reader.rows = [_stream("video")]

    _pass(conn, disk, reader)
    _pass(conn, disk, reader)

    assert conn.execute("SELECT COUNT(*) FROM media_stream WHERE file_id = ?", (file_id,)).fetchone()[0] == 1
    assert reader.reads == 1, "once read, it is left alone"
    assert count_unread(conn) == UnreadVideos(0, 0)


def test_the_length_of_a_damaged_video_goes_with_it_when_a_whole_one_takes_its_place(
    conn: sqlite3.Connection, stamped_unread: tuple[DiskRow, int]
) -> None:
    """Its reader had stopped at the damage; while the file stays, no pass reads it again."""
    disk, file_id = stamped_unread
    conn.execute("INSERT INTO media_stream (file_id, idx, kind, duration_ms) VALUES (?, 0, 'video', 18120)", (file_id,))
    conn.execute("UPDATE media_stream SET codec = 'h264' WHERE file_id = ?", (file_id,))
    reader = _Tries()
    reader.rows = [replace(_stream("video"), duration_ms=1_227_904)]
    _pass(conn, disk, reader)
    assert reader.reads == 0

    later = int(time.time()) + 3600
    conn.execute("UPDATE media_file SET size_bytes = 400, mtime_ns = ? WHERE id = ?", (later * 10**9, file_id))
    _pass(conn, disk, reader)

    lengths = conn.execute("SELECT duration_ms FROM media_stream WHERE file_id = ?", (file_id,)).fetchall()
    assert lengths == [(1_227_904,)]


def test_a_video_whose_codec_is_the_name_of_its_wrapper_is_read_again(
    conn: sqlite3.Connection, stamped_unread: tuple[DiskRow, int]
) -> None:
    """348 stored rows say « V_MS/VFW/FOURCC »: the next pass asks their codec, and stops asking after a bound."""
    disk, file_id = stamped_unread
    conn.execute(
        "INSERT INTO media_stream (file_id, idx, kind, codec) VALUES (?, 0, 'video', 'V_MS/VFW/FOURCC')", (file_id,)
    )
    reader = _Tries()
    reader.rows = [replace(_stream("video"), codec="V_MS/VFW/FOURCC")]
    for _ in range(MAX_TRIES + 1):
        _pass(conn, disk, reader)
    assert reader.reads == MAX_TRIES
    assert conn.execute("SELECT enriched_at FROM media_file WHERE id = ?", (file_id,)).fetchone()[0] is not None

    conn.execute("DELETE FROM unread_video")
    reader.rows = [replace(_stream("video"), codec="V_MS/VFW/FOURCC / XVID")]
    _pass(conn, disk, reader)
    _pass(conn, disk, reader)
    assert reader.reads == MAX_TRIES + 1
    assert conn.execute("SELECT codec FROM media_stream").fetchall() == [("V_MS/VFW/FOURCC / XVID",)]


def test_an_unnamed_track_s_title_is_looked_for_once_and_in_those_files_alone(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Files read before titles were kept take one more read; a disk that is not there leaves its own to be read."""
    mount = tmp_path / "TestDisk"
    mount.mkdir()
    disk = _seed_disk(conn, str(mount))
    for name, kind, lang in (
        ("unnamed.mkv", "audio", None),
        ("made-up.mkv", "subtitle", "en"),
        ("named.mkv", "audio", "fre"),
        ("other.avi", "audio", None),
        ("gone.mkv", "audio", "und"),
    ):
        if name != "gone.mkv":
            (mount / name).write_bytes(b"X" * 200)
        file_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename=name, size=200)
        conn.execute("UPDATE media_file SET enriched_at = ? WHERE id = ?", (int(time.time()) + 60, file_id))
        conn.execute("INSERT INTO media_stream (file_id, idx, kind, lang) VALUES (?, 0, ?, ?)", (file_id, kind, lang))
    read: list[str] = []

    class _Reader:
        def extract_streams(self, path: Path) -> list[MediaStreamRow]:
            read.append(path.name)
            titled = replace(_stream("audio"), title="Anglais VO", lang_ietf="en")
            return [titled if path.name == "unnamed.mkv" else _stream("subtitle")]

    _pass(conn, disk, _Reader())
    _pass(conn, disk, _Reader())

    assert sorted(read) == ["made-up.mkv", "unnamed.mkv"], "each once, a track with no title included"
    kept = dict(
        (name, (title, ietf))
        for name, title, ietf in conn.execute(
            "SELECT f.filename, s.title, s.lang_ietf FROM media_stream s JOIN media_file f ON f.id = s.file_id"
        )
    )
    assert kept["unnamed.mkv"] == ("Anglais VO", "en")
    assert kept["made-up.mkv"] == ("", None)
    (mount / "gone.mkv").write_bytes(b"X" * 200)
    _pass(conn, disk, _Reader())
    assert read[-1] == "gone.mkv", "its disk is back"


def test_a_video_no_reader_opens_is_said_and_tried_again_up_to_a_bound(
    conn: sqlite3.Connection, stamped_unread: tuple[DiskRow, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never stamped, its cause logged at each try, left alone after the last one until its content changes."""
    disk, file_id = stamped_unread
    reader = _Tries()
    # Its logger is replaced: ``capture_logs`` hears nothing of one another test has already used.
    heard = MagicMock()
    monkeypatch.setattr("personalscraper.indexer.scanner._modes.enrich.log", heard)

    for _ in range(MAX_TRIES + 2):
        _pass(conn, disk, reader)

    told = [call.kwargs for call in heard.warning.call_args_list if call.args[0] == "indexer.enrich.tracks_unread"]
    assert reader.reads == len(told) == MAX_TRIES
    assert {line["cause"] for line in told} == {"RuntimeError: could not be opened"}
    assert [line["given_up"] for line in told] == [False] * (MAX_TRIES - 1) + [True]
    assert conn.execute("SELECT enriched_at FROM media_file WHERE id = ?", (file_id,)).fetchone()[0] is None
    assert count_unread(conn) == UnreadVideos(1, 1)

    conn.execute("UPDATE media_file SET size_bytes = 201 WHERE id = ?", (file_id,))
    assert count_unread(conn) == UnreadVideos(1, 0)
    reader.rows = [_stream("video")]
    _pass(conn, disk, reader)
    assert count_unread(conn) == UnreadVideos(0, 0)
    assert conn.execute("SELECT COUNT(*) FROM unread_video").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# Backfill mode
# ---------------------------------------------------------------------------


def test_backfill_targets_only_files_with_null_columns(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """Files whose stream rows have every migration-004 column populated are skipped.

    The query joins ``media_stream`` with a NULL-on-any-new-column
    predicate; a fully populated row produces no match and the wrapper
    is not called.
    """
    mount = str(tmp_path / "TestDisk")
    Path(mount).mkdir()
    Path(mount, "Already.mkv").write_bytes(b"X" * 200)

    disk = _seed_disk(conn, mount)
    file_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="Already.mkv", size=10_000_000)
    # Mark enriched + insert a stream that has every new column populated:
    # hdr_format='HDR10' (not NULL), is_default=1 (not NULL).
    conn.execute("UPDATE media_file SET enriched_at = ? WHERE id = ?", (int(time.time()), file_id))
    conn.execute(
        "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, "
        " duration_ms, bitrate, hdr_format, is_atmos, is_default, forced, format) "
        "VALUES (?, 0, 'video', 'hevc', 'eng', NULL, 1920, 1080, NULL, NULL, 'HDR10', NULL, 1, NULL, NULL)",
        (file_id,),
    )

    extract_calls: list[Path] = []

    class _StubWrapper:
        def extract_streams(self, path: Path) -> list[MediaStreamRow]:
            extract_calls.append(path)
            return []

    with patch("personalscraper.indexer.scanner._modes.MediaInfoWrapper", return_value=_StubWrapper()):
        budget_exhausted = [False]
        _scan_disk_enrich_backfill(
            conn,
            disk,
            budget_seconds=None,
            started_at_monotonic=time.monotonic(),
            budget_exhausted=budget_exhausted,
            scan_run_id=0,
        )

    assert extract_calls == [], "Files with all migration-004 columns set must not be re-extracted"


def test_backfill_updates_in_place_only_missing_columns(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """Backfill writes only ``COALESCE``-d new columns, never DELETEs / re-INSERTs."""
    mount = str(tmp_path / "TestDisk")
    Path(mount).mkdir()
    Path(mount, "Movie.mkv").write_bytes(b"X" * 200)

    disk = _seed_disk(conn, mount)
    file_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="Movie.mkv", size=10_000_000)
    conn.execute("UPDATE media_file SET enriched_at = ? WHERE id = ?", (int(time.time()), file_id))
    # Stream row missing hdr_format and is_default; codec / dimensions already set.
    conn.execute(
        "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, "
        " duration_ms, bitrate, hdr_format, is_atmos, is_default, forced, format) "
        "VALUES (?, 0, 'video', 'hevc', 'eng', NULL, 3840, 2160, NULL, NULL, NULL, NULL, NULL, NULL, NULL)",
        (file_id,),
    )
    # Also a stale enriched_at so we can verify it does NOT change.
    enriched_at_before = conn.execute("SELECT enriched_at FROM media_file WHERE id = ?", (file_id,)).fetchone()[0]

    extracted_row = MediaStreamRow(
        id=0,
        file_id=0,
        idx=0,
        kind="video",
        codec="OVERWRITE-IGNORED",  # backfill does not touch codec
        lang=None,
        channels=None,
        width=None,
        height=None,
        duration_ms=None,
        bitrate=None,
        hdr_format="Dolby Vision",
        is_atmos=None,
        is_default=True,
        forced=None,
        format=None,
    )

    class _StubWrapper:
        def extract_streams(self, path: Path) -> list[MediaStreamRow]:
            return [extracted_row]

    with patch("personalscraper.indexer.scanner._modes.MediaInfoWrapper", return_value=_StubWrapper()):
        budget_exhausted = [False]
        _scan_disk_enrich_backfill(
            conn,
            disk,
            budget_seconds=None,
            started_at_monotonic=time.monotonic(),
            budget_exhausted=budget_exhausted,
            scan_run_id=0,
        )

    row = conn.execute(
        "SELECT codec, height, hdr_format, is_default FROM media_stream WHERE file_id = ? AND idx = 0",
        (file_id,),
    ).fetchone()
    # codec untouched, height untouched, hdr_format + is_default backfilled.
    assert row[0] == "hevc"
    assert row[1] == 2160
    assert row[2] == "Dolby Vision"
    assert row[3] == 1

    # enriched_at must not be rewritten — backfill is non-destructive.
    enriched_at_after = conn.execute("SELECT enriched_at FROM media_file WHERE id = ?", (file_id,)).fetchone()[0]
    assert enriched_at_after == enriched_at_before


def test_backfill_skips_non_video_extensions(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """A ``.nfo`` file with NULL stream columns is silently skipped (sidecar)."""
    mount = str(tmp_path / "TestDisk")
    Path(mount).mkdir()
    Path(mount, "junk.nfo").write_bytes(b"X" * 200)

    disk = _seed_disk(conn, mount)
    file_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="junk.nfo", size=200)
    conn.execute("UPDATE media_file SET enriched_at = ? WHERE id = ?", (int(time.time()), file_id))
    # An anomalous stream row (rare, but possible from a previous mediainfo
    # parse on a junk file). Still must not trigger re-extraction since the
    # extension is not a video container.
    conn.execute(
        "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, "
        " duration_ms, bitrate, hdr_format, is_atmos, is_default, forced, format) "
        "VALUES (?, 0, 'video', 'junk', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL)",
        (file_id,),
    )

    extract_calls: list[Path] = []

    class _StubWrapper:
        def extract_streams(self, path: Path) -> list[MediaStreamRow]:
            extract_calls.append(path)
            return []

    with patch("personalscraper.indexer.scanner._modes.MediaInfoWrapper", return_value=_StubWrapper()):
        budget_exhausted = [False]
        _scan_disk_enrich_backfill(
            conn,
            disk,
            budget_seconds=None,
            started_at_monotonic=time.monotonic(),
            budget_exhausted=budget_exhausted,
            scan_run_id=0,
        )

    assert extract_calls == [], "Sidecar .nfo files must never trigger pymediainfo in backfill"


# ---------------------------------------------------------------------------
# Legacy stream cleanup
# ---------------------------------------------------------------------------


def test_purge_non_video_stream_rows_removes_only_sidecars(conn: sqlite3.Connection) -> None:
    """Legacy stream rows on .jpg / .srt are dropped; .mkv stream rows survive."""
    disk = _seed_disk(conn, "/Volumes/X")
    mkv_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="Movie.mkv")
    jpg_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="poster.jpg")
    srt_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="subs.srt")
    nfo_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="meta.nfo")
    for fid in (mkv_id, jpg_id, srt_id, nfo_id):
        conn.execute(
            "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, "
            " duration_ms, bitrate) VALUES (?, 0, 'video', 'codec', NULL, NULL, NULL, NULL, NULL, NULL)",
            (fid,),
        )

    purged = _purge_non_video_stream_rows(conn)
    assert purged == 3, f"Expected 3 rows purged (jpg + srt + nfo), got {purged}"

    survivors = conn.execute("SELECT file_id FROM media_stream").fetchall()
    assert {r[0] for r in survivors} == {mkv_id}, "Only the .mkv stream row must survive"


def test_purge_non_video_stream_rows_is_idempotent(conn: sqlite3.Connection) -> None:
    """Running the purge twice returns 0 the second time."""
    disk = _seed_disk(conn, "/Volumes/Y")
    jpg_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename="poster.jpg")
    conn.execute(
        "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, "
        " duration_ms, bitrate) VALUES (?, 0, 'video', 'JPEG', NULL, NULL, NULL, NULL, NULL, NULL)",
        (jpg_id,),
    )
    assert _purge_non_video_stream_rows(conn) == 1
    assert _purge_non_video_stream_rows(conn) == 0


def test_a_video_renamed_since_it_was_read_is_read_again(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """What holds a medium's copies whole as out of date is what the pass reads again.

    A rename moves the change time alone. The duplicates ask streams read since that time, so a pass that
    looked at the modification time alone never read the video again. Nothing but a video is read for it.
    """
    mount = tmp_path / "TestDisk"
    mount.mkdir()
    disk = _seed_disk(conn, str(mount))
    conn.execute(
        "INSERT INTO media_item (id, kind, title, title_sort, category_id, date_created, date_modified) "
        "VALUES (1, 'movie', 'Film', 'film', 'movies', 1, 1)"
    )
    conn.execute("INSERT INTO media_release (id, item_id) VALUES (1, 1)")
    read_at = int(time.time()) - 100
    for name in ("Film.mkv", "Film.fr.srt"):
        (mount / name).write_bytes(b"X" * 200)
        file_id = _seed_file(conn, disk_id=disk.id, rel_path=".", filename=name)
        conn.execute(
            "UPDATE media_file SET release_id = 1, enriched_at = ?, mtime_ns = ?, ctime_ns = ? WHERE id = ?",
            (read_at, (read_at - 100) * 1_000_000_000, (read_at + 50) * 1_000_000_000, file_id),
        )
    conn.execute(
        "INSERT INTO media_stream (file_id, idx, kind, codec, title) "
        "SELECT id, 0, 'video', 'V_MPEG4/ISO/AVC', '' FROM media_file WHERE filename = 'Film.mkv'"
    )
    [before] = item_copies(conn, 1)
    assert {one.name: one.stale for one in before.files}["Film.mkv"]
    wrapper = MagicMock()
    wrapper.extract_streams.return_value = [_stream("video")]

    with patch("personalscraper.indexer.scanner._modes.MediaInfoWrapper", return_value=wrapper):
        _scan_disk_enrich(conn, disk, None, time.monotonic(), [False], 0)

    assert [call.args[0] for call in wrapper.extract_streams.call_args_list] == [mount / "Film.mkv"]
    [after] = item_copies(conn, 1)
    assert not {one.name: one.stale for one in after.files}["Film.mkv"]
