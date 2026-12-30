"""The library's videos that are not whole are found, by what the files prove and never by the index alone."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from personalscraper.commands.library.doctor import CheckStatus, _check_whole_videos
from personalscraper.core.video_length import Damage
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.whole_videos import Fault, NotWhole, videos_not_whole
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


@dataclass
class _Files:
    """What the files themselves say, by name, and which were read.

    Attributes:
        minutes: The length each announces.
        damages: What is wrong with some.
        read: Those whose content was read, and whether from end to end.
    """

    minutes: dict[str, float | None] = field(default_factory=dict)
    damages: dict[str, Damage] = field(default_factory=dict)
    read: dict[str, bool] = field(default_factory=dict)


@pytest.fixture
def files(monkeypatch: pytest.MonkeyPatch) -> _Files:
    """Stand for the reading of the files.

    Args:
        monkeypatch: The patcher.

    Returns:
        What they say.
    """
    said = _Files()

    def damage(video: Path, *, thorough: bool = False) -> Damage | None:
        said.read[video.name] = thorough
        found = said.damages.get(video.name)
        return found if thorough or found is not Damage.BROKEN else None

    monkeypatch.setattr("personalscraper.indexer.whole_videos.video_minutes", lambda video: said.minutes[video.name])
    monkeypatch.setattr("personalscraper.indexer.whole_videos.damage_of", damage)
    monkeypatch.setattr("personalscraper.indexer.whole_videos._REST_SECONDS", 0)
    return said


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


def _video(
    conn: sqlite3.Connection,
    disk: Path,
    below: str,
    release: int,
    *,
    size: int = 700_000_000,
    minutes: float | None = None,
    measured: bool = False,
) -> None:
    """Put a video on the disk and in the index.

    Args:
        conn: The index.
        disk: The disk.
        below: The file, below it.
        release: Its release.
        size: Its weight, for the index.
        minutes: The length the index holds.
        measured: By a reader that went through the file: its two tracks do not quite agree.
    """
    video = disk / below
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"x")
    folder = str(Path(below).parent)
    known = conn.execute("SELECT id FROM path WHERE rel_path = ?", (folder,)).fetchone()
    file = _insert(
        conn,
        "media_file",
        release_id=release,
        path_id=known[0] if known else _insert(conn, "path", disk_id=1, rel_path=folder),
        filename=video.name,
        size_bytes=size,
        mtime_ns=1,
        scan_generation=1,
        last_verified_at=1,
    )
    if minutes is not None:
        length = int(minutes * 60_000)
        _insert(conn, "media_stream", file_id=file, idx=0, kind="video", duration_ms=length)
        _insert(conn, "media_stream", file_id=file, idx=1, kind="audio", duration_ms=length + 40 * measured)


def _film(conn: sqlite3.Connection, disk: Path, title: str, runtime: int, *names: str, size: int) -> None:
    """Put a film in the library.

    Args:
        conn: The index.
        disk: The disk.
        title: The film's.
        runtime: What its sheet says; 0 for nothing.
        names: Its videos.
        size: The weight of each.
    """
    release = _insert(conn, "media_release", item_id=_item(conn, "movie", title))
    for name in names:
        _video(conn, disk, f"{title}/{name}", release, size=size)
    said = f"<runtime>{runtime}</runtime>" if runtime else ""
    (disk / title / f"{title}.nfo").write_text(f"<movie><title>{title}</title>{said}</movie>", encoding="utf-8")


def _season(conn: sqlite3.Connection, disk: Path, show: str, episodes: list[dict[str, object]]) -> None:
    """Put a season in the library.

    Args:
        conn: The index.
        disk: The disk.
        show: The show's title.
        episodes: What :func:`_video` takes of each, in order.
    """
    season = _insert(conn, "season", item_id=_item(conn, "show", show), number=1)
    for one, said in enumerate(episodes, start=1):
        release = _insert(conn, "media_release", episode_id=_insert(conn, "episode", season_id=season, number=one))
        _video(conn, disk, f"{show}/Saison 01/{show} E{one}.mkv", release, **said)  # type: ignore[arg-type]


def test_a_length_the_file_contradicts_is_no_fault_and_a_damage_it_points_at_is(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """The index says 18 s of both: one is whole, the other broke its reader on the way."""
    short, usual = {"minutes": 0.3, "measured": True}, {"minutes": 21, "measured": True}
    _season(index, tmp_path, "S", [short, short, usual, {"minutes": 21}, {}, usual])
    files.minutes = {"S E1.mkv": 21, "S E2.mkv": 21}  # the length of the others' files is not even asked
    files.damages = {"S E2.mkv": Damage.BROKEN, "S E4.mkv": Damage.CUT, "S E5.mkv": Damage.EMPTY_PART}

    assert videos_not_whole(index) == NotWhole({tmp_path / "S/Saison 01/S E2.mkv": Fault.BROKEN})
    assert files.read == {"S E1.mkv": True, "S E2.mkv": True}, "the others are not suspect"


def test_an_episode_far_lighter_than_its_season_is_read_and_named_only_when_damaged(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """Sketches of any length are whole; a file of a few bytes is not, whatever length the index holds of it."""
    _season(index, tmp_path, "S", [{}, {}, {}, {"size": 40_000_000}, {"size": 900_000}, {"size": 1500}])
    files.damages = {"S E5.mkv": Damage.CUT, "S E6.mkv": Damage.NO_VIDEO}

    found = videos_not_whole(index).faults

    assert {path.name: fault for path, fault in found.items()} == {"S E5.mkv": Fault.CUT, "S E6.mkv": Fault.NO_VIDEO}
    assert set(files.read) == {"S E4.mkv", "S E5.mkv", "S E6.mkv"}


def test_a_bonus_held_as_the_film_is_found_and_the_two_parts_of_one_are_not(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """A film is held against its sheet's runtime, by its own length."""
    _film(index, tmp_path, "1917", 119, "1917.mkv", size=200_000_000)
    _film(index, tmp_path, "Light", 120, "Light.mkv", size=300_000_000)
    _film(index, tmp_path, "No runtime", 0, "No runtime.mkv", size=1_000_000)
    _film(index, tmp_path, "Amadeus", 160, "Amadeus - cd1.avi", "Amadeus - cd2.avi", size=200_000_000)
    _film(index, tmp_path, "Slow", 119, "Slow.mkv", size=200_000_000)
    files.minutes = {"1917.mkv": 24, "Light.mkv": 120, "Amadeus - cd1.avi": 80, "Amadeus - cd2.avi": 80}
    files.minutes["Slow.mkv"] = None

    assert videos_not_whole(index).faults == {tmp_path / "1917/1917.mkv": Fault.SHORT_FILM}


def test_a_sheet_in_an_unknown_encoding_says_nothing_and_stops_nothing(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """The one sheet stopped the whole check."""
    for title, encoding in (("1917", "utf-8"), ("Broken", "klingon"), ("Wide", "utf-7")):
        _film(index, tmp_path, title, 119, f"{title}.mkv", size=200_000_000)
        files.minutes[f"{title}.mkv"] = 24
        sheet = f'<?xml version="1.0" encoding="{encoding}"?><movie><runtime>119</runtime></movie>'
        (tmp_path / title / f"{title}.nfo").write_text(sheet, encoding="utf-8")

    assert list(videos_not_whole(index).faults) == [tmp_path / "1917/1917.mkv"]


def test_asked_to_read_them_all_the_check_says_each_video_once_with_what_is_wrong(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """Those the index knows nothing of too; what could not be read is counted, and a file gone is not."""
    _season(index, tmp_path, "S", [{}, {}, {"size": 900}, {}, {}])
    (tmp_path / "S/Saison 01/S E5.mkv").unlink()
    files.damages = {"S E1.mkv": Damage.CUT, "S E2.mkv": Damage.UNREAD, "S E3.mkv": Damage.EMPTY_PART}

    light, full = _check_whole_videos(index, False), _check_whole_videos(index, True)

    assert (light.status, light.count) == (CheckStatus.WARN, 1) and "--read-videos" in light.message
    assert (full.status, full.count) == (CheckStatus.WARN, 2) and "--read-videos" not in full.message
    lines = full.detail.splitlines()
    assert ["S E1.mkv" in lines[0], "S E3.mkv" in lines[1], len(lines)] == [True, True, 2]
    assert videos_not_whole(index, every=True).unread == 1


def test_a_whole_library_is_ok_and_an_old_database_is_skipped(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """No false word, and no failure without the tables."""
    _film(index, tmp_path, "1917", 119, "1917.mkv", size=2_000_000_000)

    assert _check_whole_videos(index, False).status is CheckStatus.OK
    old = sqlite3.connect(":memory:")
    assert _check_whole_videos(old, False).status is CheckStatus.SKIP
    old.close()
