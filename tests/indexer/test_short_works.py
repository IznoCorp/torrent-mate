"""The library's videos far shorter than their work are found: a bonus sat there as the film, and nothing said so."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.commands.library.doctor import CheckStatus, _check_empty_parts, _check_short_works
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.short_works import _VIDEOS, short_works, with_empty_parts
from tests.indexer.test_enrich_optimizations import MIGRATIONS_DIR


@pytest.fixture
def index(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """An index of one mounted disk, the test's directory.

    Args:
        tmp_path: The test's directory.

    Yields:
        The connection.
    """
    conn = sqlite3.connect(tmp_path / "library.db")
    apply_migrations(conn, MIGRATIONS_DIR)
    conn.execute(
        "INSERT INTO disk (id, uuid, label, mount_path, is_mounted) VALUES (1, 'u', 'd', ?, 1)", (str(tmp_path),)
    )
    yield conn
    conn.close()


def _insert(conn: sqlite3.Connection, table: str, **values: object) -> int:
    """Insert a row.

    Args:
        conn: The index.
        table: The table.
        values: Its columns.

    Returns:
        Its id.
    """
    marks = ", ".join("?" * len(values))
    done = conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})", tuple(values.values()))
    return int(done.lastrowid or 0)


def _item(conn: sqlite3.Connection, kind: str, title: str) -> int:
    """Index a medium.

    Args:
        conn: The index.
        kind: A film or a show.
        title: Its title.

    Returns:
        Its id.
    """
    return _insert(
        conn, "media_item", kind=kind, title=title, title_sort=title, category_id="x", date_created=1, date_modified=1
    )


def _video(conn: sqlite3.Connection, folder: str, name: str, minutes: int, release: int) -> None:
    """Index a video.

    Args:
        conn: The index.
        folder: Its folder, below the disk.
        name: Its name.
        minutes: Its length.
        release: Its release.
    """
    known = conn.execute("SELECT id FROM path WHERE rel_path = ?", (folder,)).fetchone()
    path = known[0] if known else _insert(conn, "path", disk_id=1, rel_path=folder)
    file = _insert(
        conn,
        "media_file",
        release_id=release,
        path_id=path,
        filename=name,
        size_bytes=1,
        mtime_ns=1,
        scan_generation=1,
        last_verified_at=1,
    )
    _insert(conn, "media_stream", file_id=file, idx=0, kind="video", duration_ms=minutes * 60_000)


def _film(conn: sqlite3.Connection, disk: Path, title: str, runtime: int, files: dict[str, int]) -> None:
    """Put a film in the library.

    Args:
        conn: The index.
        disk: The disk.
        title: The film's.
        runtime: What its sheet says; 0 for nothing.
        files: Its videos' lengths, by name.
    """
    (disk / title).mkdir()
    said = f"<runtime>{runtime}</runtime>" if runtime else ""
    (disk / title / f"{title}.nfo").write_text(f"<movie><title>{title}</title>{said}</movie>", encoding="utf-8")
    release = _insert(conn, "media_release", item_id=_item(conn, "movie", title))
    for name, minutes in files.items():
        _video(conn, title, name, minutes, release)


def _season(conn: sqlite3.Connection, show: str, number: int, lengths: list[int]) -> None:
    """Put a season in the library.

    Args:
        conn: The index.
        show: The show's title.
        number: The season's.
        lengths: Its episodes' lengths, in order.
    """
    season = _insert(conn, "season", item_id=_item(conn, "show", show), number=number)
    for one, minutes in enumerate(lengths, start=1):
        release = _insert(conn, "media_release", episode_id=_insert(conn, "episode", season_id=season, number=one))
        _video(conn, f"{show}/Saison {number:02d}", f"S{number:02d}E{one:02d} - T.mkv", minutes, release)


def test_a_bonus_held_as_the_film_and_a_cut_off_episode_are_found(index: sqlite3.Connection, tmp_path: Path) -> None:
    """The bonus named « 1917.mkv » and the one short episode, and nothing else."""
    _film(index, tmp_path, "1917", 119, {"1917.mkv": 24})
    _film(index, tmp_path, "Stand-up", 120, {"Stand-up.mkv": 86})
    _film(index, tmp_path, "No runtime", 0, {"No runtime.mkv": 3})
    _film(index, tmp_path, "Amadeus", 160, {"Amadeus - cd1.avi": 80, "Amadeus - cd2.avi": 80})
    _season(index, "Luther", 1, [52, 20, 52, 53])
    _season(index, "Specials", 0, [52, 5, 52])
    _season(index, "Two", 1, [52, 5])

    assert short_works(index) == [tmp_path / "1917" / "1917.mkv", tmp_path / "Luther/Saison 01/S01E02 - T.mkv"]
    result = _check_short_works(index)
    assert (result.status, result.count) == (CheckStatus.WARN, 2)
    assert "1917.mkv" in result.detail


def test_a_sheet_in_an_unknown_encoding_says_nothing_and_stops_nothing(
    index: sqlite3.Connection, tmp_path: Path
) -> None:
    """The one sheet stopped the whole check."""
    _film(index, tmp_path, "1917", 119, {"1917.mkv": 24})
    for title, encoding in (("Broken", "klingon"), ("Wide", "utf-7")):
        _film(index, tmp_path, title, 119, {f"{title}.mkv": 24})
        sheet = f'<?xml version="1.0" encoding="{encoding}"?><movie><runtime>119</runtime></movie>'
        (tmp_path / title / f"{title}.nfo").write_text(sheet, encoding="utf-8")

    assert short_works(index) == [tmp_path / "1917" / "1917.mkv"]


def test_a_whole_library_is_ok_and_an_old_database_is_skipped(index: sqlite3.Connection, tmp_path: Path) -> None:
    """No false word, and no failure without the tables."""
    _film(index, tmp_path, "1917", 119, {"1917.mkv": 119})

    assert _check_short_works(index).status is CheckStatus.OK
    old = sqlite3.connect(":memory:")
    assert _check_short_works(old).status is CheckStatus.SKIP
    old.close()


def test_the_videos_with_an_empty_part_are_named_only_when_asked(index: sqlite3.Connection, tmp_path: Path) -> None:
    """Every one of them, and what could not be read is counted; the files stay as they are."""
    for number in (1, 2, 3):
        film = _item(index, "movie", f"Film {number}")
        release = _insert(index, "media_release", item_id=film)
        _video(index, f"Film {number}", f"film {number}.mkv", 90, release)
    held = [Path(mount) / below / name for mount, below, name in index.execute(_VIDEOS)]
    block = 1024 * 1024
    for one in held:
        one.parent.mkdir(parents=True, exist_ok=True)
        one.write_bytes(b"\7" * 4 * block)
    held[0].write_bytes(b"\7" * 2 * block + bytes(block) + b"\7" * block)
    held[1].unlink()

    assert _check_empty_parts(index, read_videos=False).status is CheckStatus.SKIP
    said = _check_empty_parts(index, read_videos=True)
    assert (said.status, said.count, said.detail) == (CheckStatus.WARN, 1, str(held[0]))
    assert with_empty_parts(index) == ([held[0]], 1)
    assert held[0].stat().st_size == 4 * block
