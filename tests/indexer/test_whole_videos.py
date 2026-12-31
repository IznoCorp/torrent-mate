"""The library's videos that are not whole are found, by what the files prove and never by the index alone."""

from __future__ import annotations

import sqlite3
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from personalscraper.commands.library.doctor import CheckStatus, DoctorReport, _check_whole_videos
from personalscraper.core.video_length import Damage
from personalscraper.i18n import Language, use_language
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.whole_videos import Fault, Left, NotWhole, videos_not_whole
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

    monkeypatch.setattr(
        "personalscraper.indexer.whole_videos.video_minutes", lambda video: said.minutes.get(video.name, 0)
    )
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
    tracks: bool = True,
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
        tracks: Whether the index holds a track of it.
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
    length = None if minutes is None else int(minutes * 60_000)
    if tracks:
        _insert(conn, "media_stream", file_id=file, idx=0, kind="video", duration_ms=length)
    if length is not None:
        _insert(conn, "media_stream", file_id=file, idx=1, kind="audio", duration_ms=length + 40 * measured)


def _film(
    conn: sqlite3.Connection,
    disk: Path,
    title: str,
    runtime: int,
    *names: str,
    size: int,
    minutes: float | None = None,
    sizes: dict[str, int] | None = None,
) -> None:
    """Put a film in the library.

    Args:
        conn: The index.
        disk: The disk.
        title: The film's.
        runtime: What its sheet says; 0 for nothing.
        names: Its videos.
        size: The weight of each.
        minutes: The length the index holds of each.
        sizes: Another weight, by name.
    """
    release = _insert(conn, "media_release", item_id=_item(conn, "movie", title))
    for name in names:
        _video(conn, disk, f"{title}/{name}", release, size=(sizes or {}).get(name, size), minutes=minutes)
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


@pytest.mark.parametrize("known", [True, False], ids=["lengths-indexed", "lengths-read"])
def test_a_few_seconds_of_an_episode_are_named_with_what_they_are_left_of(
    index: sqlite3.Connection, tmp_path: Path, files: _Files, known: bool
) -> None:
    """Twenty-nine of the library play to their own end: said held, never searched again, and Plex plays nothing."""
    usual: dict[str, object] = {"minutes": 48} if known else {}
    _season(index, tmp_path, "S", [usual, usual, usual, {"size": 500_000}, {"size": 20_000}])
    release = index.execute("SELECT release_id FROM media_file WHERE filename = 'S E5.mkv'").fetchone()[0]
    _video(index, tmp_path, "S/Saison 01/S E5 - Whole.mkv", release, **usual)  # type: ignore[arg-type]
    whole = {f"S E{one}.mkv": 48.0 for one in (1, 2, 3)}
    files.minutes = {**whole, "S E4.mkv": 4.9 / 60, "S E5.mkv": 0.16 / 60, "S E5 - Whole.mkv": 47}
    four, five = (tmp_path / "S/Saison 01" / name for name in ("S E4.mkv", "S E5.mkv"))

    found = videos_not_whole(index)
    with use_language(Language.FR):
        said = (_check_whole_videos(index, False).detail or "").splitlines()

    assert found.faults == {four: Fault.SECONDS, five: Fault.SECONDS}
    assert (found.left[four].minutes, found.left[four].beside) == (48, None)
    assert found.left[five] == Left(pytest.approx(0.16), 48, five.with_name("S E5 - Whole.mkv"))  # type: ignore[arg-type]
    assert "5 s" in said[0] and "48 min" in said[0]
    assert "1 s" in said[1] and "S E5 - Whole.mkv" in said[1]


def test_a_sketch_a_special_and_a_season_of_clips_are_no_leftovers(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """The shortest sketch of the library lasts 23 seconds, a jingle among the specials 12."""
    _season(index, tmp_path, "Sketches", [{"minutes": 4}, {"minutes": 4}, {"minutes": 4}, {"size": 900_000}])
    _season(index, tmp_path, "Specials", [{"minutes": 40}, {"minutes": 40}, {"minutes": 40}, {"size": 900_000}])
    index.execute("UPDATE season SET number = 0 WHERE id = (SELECT MAX(id) FROM season)")
    _season(index, tmp_path, "Clips", [{"size": 900_000}] * 4)
    files.minutes = {"Sketches E4.mkv": 23 / 60, "Specials E4.mkv": 12 / 60}
    files.minutes |= {f"Clips E{one}.mkv": 15 / 60 for one in range(1, 5)}

    assert videos_not_whole(index, every=True) == NotWhole()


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


def test_a_film_far_shorter_by_the_index_is_read_whatever_its_weight(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """A bonus in high quality weighs as much as a film; one whole at 0.72 of its runtime is never named."""
    _film(index, tmp_path, "Snow", 119, "Snow.mkv", size=2_000_000_000, minutes=24)
    _film(index, tmp_path, "Extended", 100, "Extended.mkv", size=2_000_000_000, minutes=72)
    files.minutes = {"Snow.mkv": 24, "Extended.mkv": 72}

    assert videos_not_whole(index) == NotWhole({tmp_path / "Snow/Snow.mkv": Fault.SHORT_FILM})
    assert videos_not_whole(index, every=True) == NotWhole({tmp_path / "Snow/Snow.mkv": Fault.SHORT_FILM})


def test_a_light_film_that_is_cut_is_read_though_it_announces_its_whole_length(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """And one whose length cannot be read is counted, never left out in silence."""
    _film(index, tmp_path, "Cut", 119, "Cut.mkv", size=200_000_000)
    _film(index, tmp_path, "Slow", 119, "Slow.mkv", size=200_000_000)
    files.minutes = {"Cut.mkv": 119, "Slow.mkv": None}
    files.damages = {"Cut.mkv": Damage.CUT, "Slow.mkv": Damage.UNREAD}

    assert videos_not_whole(index) == NotWhole({tmp_path / "Cut/Cut.mkv": Fault.CUT}, unread=1)


def test_a_part_or_a_copy_that_is_no_video_is_named_beside_a_sound_one(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """Too light beside the other, or with no track known: the sound one hid it."""
    parts = ("Two - cd1.avi", "Two - cd2.avi")
    _film(index, tmp_path, "Two", 0, *parts, size=700_000_000, sizes={"Two - cd2.avi": 4000})
    release = _insert(index, "media_release", item_id=_item(index, "movie", "Copy"))
    for name, tracks in (("Copy.mkv", True), ("Copy 720p.mkv", False)):
        _video(index, tmp_path, f"Copy/{name}", release, tracks=tracks)
    files.damages = {"Two - cd2.avi": Damage.NO_VIDEO, "Copy 720p.mkv": Damage.NO_VIDEO}

    assert videos_not_whole(index).faults == {
        tmp_path / "Copy/Copy 720p.mkv": Fault.NO_VIDEO,
        tmp_path / "Two/Two - cd2.avi": Fault.NO_VIDEO,
    }


def test_the_unnumbered_videos_of_a_show_are_no_films(index: sqlite3.Connection, tmp_path: Path, files: _Files) -> None:
    """A folder of cartoons, one lighter than another, had every one of them read."""
    release = _insert(index, "media_release", item_id=_item(index, "show", "Cartoons"))
    for name, size in (("One.mkv", 90_000_000), ("Two.mkv", 9_000_000)):
        _video(index, tmp_path, f"Cartoons/1937/{name}", release, size=size)

    assert videos_not_whole(index) == NotWhole()
    assert files.read == {}


def test_a_file_that_fails_or_a_disk_that_leaves_is_counted_and_loses_nothing_of_the_rest(
    index: sqlite3.Connection, tmp_path: Path, files: _Files, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report was lost whole at the first error of the disk, and the videos of a disk gone were said by nobody."""
    away = tmp_path / "away"
    _insert(index, "disk", id=2, uuid="v", label="gone", mount_path=str(away), is_mounted=1)
    _season(index, tmp_path, "S", [{}, {}, {}])
    release = _insert(index, "media_release", item_id=_item(index, "movie", "F"))
    path = _insert(index, "path", disk_id=2, rel_path="F")
    seen = {"scan_generation": 1, "last_verified_at": 1, "mtime_ns": 1}
    _insert(index, "media_file", release_id=release, path_id=path, filename="F.mkv", size_bytes=9, **seen)
    files.damages = {"S E3.mkv": Damage.CUT}
    real = Path.stat

    def stat(self: Path, **how: bool) -> object:
        if self.name == "S E1.mkv":
            raise OSError(5, "Input/output error")
        return real(self, **how)

    monkeypatch.setattr(Path, "stat", stat)

    found = videos_not_whole(index, every=True)
    result = _check_whole_videos(index, True)

    assert found == NotWhole({tmp_path / "S/Saison 01/S E3.mkv": Fault.CUT}, unread=2, away=("gone",))
    assert "gone" in result.message
    assert DoctorReport([result]).for_interface() == {
        "checks": [{"check": "whole_videos", "status": "warn", "count": 1, "disks": ["gone"], "filesUnread": 2}]
    }


def test_a_sheet_in_an_unknown_encoding_says_nothing_and_stops_nothing(
    index: sqlite3.Connection, tmp_path: Path, files: _Files
) -> None:
    """The one sheet stopped the whole check."""
    for title, encoding in (("1917", "utf-8"), ("Broken", "klingon"), ("Wide", "utf-7")):
        _film(index, tmp_path, title, 119, f"{title}.mkv", size=200_000_000)
        files.minutes[f"{title}.mkv"] = 24
        sheet = f'<?xml version="1.0" encoding="{encoding}"?><movie><runtime>119</runtime></movie>'
        (tmp_path / title / f"{title}.nfo").write_text(sheet, encoding="utf-8")

    # UTF-7 IS READ, by the reader every step shares: only an encoding nobody knows says nothing.
    assert set(videos_not_whole(index).faults) == {tmp_path / "1917/1917.mkv", tmp_path / "Wide/Wide.mkv"}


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


@pytest.mark.real_lengths
def test_a_real_file_with_an_empty_part_is_named(ffmpeg: None, index: sqlite3.Connection, tmp_path: Path) -> None:
    """Its size, its header and its end are right."""
    _season(index, tmp_path, "S", [{}, {}, {}])
    source = "testsrc=size=640x360:rate=5:duration=120,noise=alls=60:allf=t"
    made = tmp_path / "S/Saison 01/S E1.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, "-c:v", "mpeg4", "-q:v", "3", str(made)],
        check=True,
    )
    data = made.read_bytes()
    hole = len(data) // 3
    for name in ("S E2.mkv", "S E3.mkv"):
        made.with_name(name).write_bytes(data)
    made.write_bytes(data[:hole] + bytes(3 * 1024 * 1024) + data[hole + 3 * 1024 * 1024 :])

    assert videos_not_whole(index, every=True) == NotWhole({made: Fault.EMPTY_PART})
