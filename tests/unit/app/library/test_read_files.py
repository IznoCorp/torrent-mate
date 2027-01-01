"""``LibraryReads.read_files``: the files a deletion of one medium would remove, measured on the disk.

The deletion confirmation and the sheet's « Fichier » row used to state figures nobody had read
(``files * 0.41``, a name built from the title). The read measures the medium's media folder as it
stands: its videos by name and size, and every other file it holds, counted and summed.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from personalscraper.app.errors import AppNotFound, RefusalCode
from personalscraper.app.library.copies import AudioTrack, FolderContent, SubtitleTrack, VideoTracks, tracks_of
from personalscraper.app.library.reads import LibraryReads
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.duplicates import IndexCopy, IndexFile, IndexStream
from personalscraper.indexer.library_view import LibraryIndex
from tests.unit.app.library.world import World


@pytest.fixture(autouse=True)
def _first_disk_is_a_mount_point(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the first disk's folder a mount point, as the deletion's own tests do (the system root stays one).

    Args:
        tmp_path: Pytest's temporary directory.
        monkeypatch: Pytest's patcher, faking the mount points.
    """
    mounts = {(tmp_path / "d1").resolve(), Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)


def _write(path: Path, size: int) -> None:
    """Create a file of an exact size, its folders included.

    Args:
        path: The file.
        size: Its byte size.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def _disk(world: World, tmp_path: Path) -> Path:
    """Point the first disk at a real directory.

    Args:
        world: The service world.
        tmp_path: Pytest's temporary directory.

    Returns:
        The disk's mount point.
    """
    root = tmp_path / "d1"
    root.mkdir()
    world.index.mount(1, root)
    return root


def test_a_film_reads_its_video_by_name_and_the_files_beside_it(world: World, tmp_path: Path) -> None:
    """One video named as it is filed, its trailer apart, and the three others it sits with counted and summed."""
    root = _disk(world, tmp_path)
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")
    folder = root / "movies" / "Nosferatu"
    _write(folder / "Nosferatu.mkv", 9000)
    _write(folder / "Nosferatu.nfo", 10)
    _write(folder / "poster.jpg", 20)
    _write(folder / "Nosferatu-trailer.mkv", 300)
    _write(folder / ".plexmatch", 5)

    files = world.library.read_files(world.actor, MediaRef(tmdb_id=653))

    assert [(video.name, video.size_bytes) for video in files.videos] == [("Nosferatu.mkv", 9000)]
    assert (files.trailer_files, files.trailer_bytes) == (1, 300)
    assert (files.side_files, files.side_bytes) == (3, 35)
    assert files.unread == 0


def test_a_film_reads_its_quality_its_audio_and_its_subtitles(world: World, tmp_path: Path) -> None:
    """A film just filed states what its file holds and the subtitle beside it; renamed since, it still does.

    Killed by: answering the names and sizes alone, which left the sheet of a film just filed without its quality.
    """
    root = _disk(world, tmp_path)
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")
    video = root / "movies" / "Nosferatu" / "Nosferatu.mkv"
    _write(video, 9000)
    _write(video.with_name("Nosferatu.fr.forced.srt"), 10)
    conn = world.index.conn
    file_id = conn.execute("SELECT id FROM media_file").fetchone()[0]
    mtime = video.stat().st_mtime_ns
    conn.execute(
        "UPDATE media_file SET filename = ?, mtime_ns = ?, enriched_at = ?, ctime_ns = ? WHERE id = ?",
        (video.name, mtime, mtime // 10**9 + 1, mtime + 60 * 10**9, file_id),
    )
    conn.executemany(
        "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, is_atmos, forced)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
        [
            (file_id, 0, "video", "V_MPEGH/ISO/HEVC", "und", None, 1920, 800, 0),
            (file_id, 1, "audio", "A_EAC3", "fre", 6, None, None, 1),
            (file_id, 2, "audio", "FF-2", None, 2, None, None, 0),
            (file_id, 3, "subtitle", "S_TEXT/UTF8", "eng", None, None, None, 0),
        ],
    )
    conn.commit()

    (read,) = world.library.read_files(world.actor, MediaRef(tmdb_id=653)).videos

    assert read.tracks == VideoTracks(
        resolution="1080p",
        codec="HEVC",
        audio=(AudioTrack("fr", "DDP", 6, True), AudioTrack(None, "AAC", 2, False)),
        subtitles=(SubtitleTrack("en", False, external=False), SubtitleTrack("fr", True, external=True)),
    )

    conn.execute("UPDATE media_file SET enriched_at = NULL")
    conn.commit()
    (unread,) = world.library.read_files(world.actor, MediaRef(tmdb_id=653)).videos
    assert unread.tracks is None


@pytest.mark.parametrize("kind", ["audio", "subtitle"])
def test_a_track_whose_language_is_left_out_is_shown_in_what_its_file_says_else(
    world: World, tmp_path: Path, kind: str
) -> None:
    """The sheet said « langue non précisée » of a track titled « Anglais VO ».

    Killed by: a title read over a written field; « VO » taken for English; a reader's « en » taken for a field.
    """
    root = _disk(world, tmp_path)
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")
    video = root / "movies" / "Nosferatu" / "Nosferatu.mkv"
    _write(video, 9000)
    conn = world.index.conn
    mtime = video.stat().st_mtime_ns
    conn.execute(
        "UPDATE media_file SET filename = ?, mtime_ns = ?, enriched_at = ?", (video.name, mtime, mtime // 10**9 + 1)
    )
    tracks = [
        ("fre", None, "English AC3"),
        (None, None, "Anglais VO"),
        ("und", None, "Français"),
        (None, "en-US", "Français"),
        (None, None, "VO"),
        ("en", None, ""),
        (None, None, "Stereo"),
    ]
    conn.executemany(
        "INSERT INTO media_stream (file_id, idx, kind, lang, lang_ietf, title)"
        " VALUES ((SELECT id FROM media_file), ?, ?, ?, ?, ?)",
        [(number, kind, *track) for number, track in enumerate(tracks)],
    )
    conn.commit()

    def said(library: LibraryReads) -> list[tuple[str | None, bool]]:
        (read,) = library.read_files(world.actor, MediaRef(tmdb_id=653)).videos
        assert read.tracks is not None
        shown = read.tracks.audio if kind == "audio" else read.tracks.subtitles
        return [(one.language, one.original) for one in shown]

    fields = [("fr", False), ("en", False), ("fr", False), ("en", False)]
    assert said(world.library) == [*fields, (None, True), (None, False), (None, False)]

    recorded = LibraryReads(
        index=LibraryIndex(world.index.path),
        view=world.view,
        sheets=world.sheets,
        original_languages=lambda: {("movie", "tmdb", "653"): "de", ("show", "tmdb", "653"): "ja"},
    )
    assert said(recorded) == [*fields, ("de", False), (None, False), (None, False)]


@pytest.mark.parametrize(
    ("stored", "said"),
    [
        # Each name was read with ffprobe on the files that carry it (2026-12-30).
        (("7", "10-2"), ("x264", "AAC")),
        (("4", "2"), ("VP6", "MP3")),
        (("MPEG Video", "MPEG Audio"), ("MPEG1", "MP2")),
        (("V_MPEG4/ISO/AVC\0", "A_AAC\0"), ("x264", "AAC")),
        (("V_MPEG4/ISO/AVC", "161"), ("x264", "WMA")),
        (("V_MPEG4/ISO/AVC", "E-AC-3"), ("x264", "DDP")),
        (("V_MS/VFW/FOURCC / MP43", "A_AAC"), ("DivX", "AAC")),
        (("V_UNKNOWN\0", "A_UNKNOWN\0"), ("V_UNKNOWN", "A_UNKNOWN")),
    ],
)
def test_a_codec_is_named_as_a_person_names_it(
    world: World, tmp_path: Path, stored: tuple[str, str], said: tuple[str, str]
) -> None:
    """An AVI's or an FLV's number, and an id its container ended with a null byte, are read as what they name."""
    root = _disk(world, tmp_path)
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")
    video = root / "movies" / "Nosferatu" / "Nosferatu.mkv"
    _write(video, 9000)
    conn = world.index.conn
    mtime = video.stat().st_mtime_ns
    conn.execute(
        "UPDATE media_file SET filename = ?, mtime_ns = ?, enriched_at = ?, ctime_ns = ?",
        (video.name, mtime, mtime // 10**9 + 1, mtime + 60 * 10**9),
    )
    conn.executemany(
        "INSERT INTO media_stream (file_id, idx, kind, codec, lang, channels, width, height, is_atmos, forced)"
        " SELECT id, ?, ?, ?, 'fre', 2, 640, 480, 0, 0 FROM media_file",
        [(0, "video", stored[0]), (1, "audio", stored[1])],
    )
    conn.commit()

    (read,) = world.library.read_files(world.actor, MediaRef(tmdb_id=653)).videos

    assert read.tracks is not None
    assert (read.tracks.codec, read.tracks.audio[0].codec) == said


@pytest.mark.parametrize(
    ("name", "lang", "said"),
    [("Film.mkv", "en", None), ("Film.mkv", "eng", "en"), ("Film.WEBM", "en", None), ("Film.mp4", "en", "en")],
)
def test_an_english_nobody_wrote_is_no_english(name: str, lang: str, said: str | None) -> None:
    """MediaInfo gives « en » to a Matroska track that names no language: the sheet does not call it English."""
    streams = (IndexStream("audio", "A_AC3", lang, None, None, False, False, None, 2),)
    file = IndexFile(1, name, 1, None, None, streams, mtime_ns=0, stale=False)
    copy = IndexCopy(1, "d1", "/d1", True, "films/Film", ("films/Film",), (file,))
    content = FolderContent(videos={name: 1}, subtitles=(), modified={name: 0}, others=())

    (track,) = tracks_of(copy, content, "movie")[name].audio

    assert track.language == said


def test_a_show_reads_every_episode_under_its_seasons(world: World, tmp_path: Path) -> None:
    """The episodes of every season are videos; the trailers folder and the show's own files are not."""
    root = _disk(world, tmp_path)
    show = world.index.item("Silo", kind="show", tvdb="403245")
    world.index.episodes(show, 1, [1, 2], folder="series/Silo/Saison 01")
    folder = root / "series" / "Silo"
    _write(folder / "Saison 01" / "Silo.S01E01.mkv", 100)
    _write(folder / "Saison 01" / "Silo.S01E02.mkv", 200)
    _write(folder / "Saison 01" / "Trailers" / "teaser.mkv", 40)
    _write(folder / "tvshow.nfo", 7)

    files = world.library.read_files(world.actor, MediaRef(tvdb_id=403245))

    assert [(video.name, video.size_bytes) for video in files.videos] == [
        ("Silo.S01E01.mkv", 100),
        ("Silo.S01E02.mkv", 200),
    ]
    assert (files.trailer_files, files.trailer_bytes) == (1, 40)
    assert (files.side_files, files.side_bytes) == (1, 7)


def test_a_subtitle_no_episode_is_known_to_go_with_is_said(world: World, tmp_path: Path) -> None:
    """Named after no episode, it is said apart; named after one, it is that episode's and no longer apart.

    Killed by: dropping it, which had the sheet say the show has no subtitles.
    """
    root = _disk(world, tmp_path)
    show = world.index.item("Silo", kind="show", tvdb="403245")
    world.index.episodes(show, 1, [1], folder="series/Silo/Saison 01")
    season = root / "series" / "Silo" / "Saison 01"
    _write(season / "Silo.S01E01.mkv", 100)
    _write(season / "Silo.S01E01.en.srt", 5)
    _write(season / "sous-titres.fr.srt", 5)  # french-ok: a file's own name
    _write(season / "Subs" / "Silo.S01E01.sdh.en.srt", 5)

    files = world.library.read_files(world.actor, MediaRef(tvdb_id=403245))

    assert files.unplaced_subtitles == (SubtitleTrack("fr", False, external=True),)


def test_a_video_no_episode_holds_is_named(world: World, tmp_path: Path) -> None:
    """A video whose name says no episode counts nowhere: the sheet is told which it is. A trailer is not one."""
    root = _disk(world, tmp_path)
    show = world.index.item("Silo", kind="show", tvdb="403245")
    world.index.episodes(show, 1, [1], folder="series/Silo/Saison 01")
    season = root / "series" / "Silo" / "Saison 01"
    _write(season / "Silo.S01E01.mkv", 100)
    for name in ("JEUX.avi", "Silo-trailer.mkv"):
        world.index.movie_file(show, "series/Silo/Saison 01", name=name)
        _write(season / name, 9)

    files = world.library.read_files(world.actor, MediaRef(tvdb_id=403245))

    assert files.unplaced_videos == ("JEUX.avi",)


def test_a_bonus_is_no_video_without_an_episode(world: World, tmp_path: Path) -> None:
    """Maintenance leaves the bonuses out of its count of the misnamed videos: the sheet counted 40 where it said 15."""
    root = _disk(world, tmp_path)
    show = world.index.item("Silo", kind="show", tvdb="403245")
    world.index.episodes(show, 1, [1], folder="series/Silo/Saison 01")
    _write(root / "series" / "Silo" / "Saison 01" / "Silo.S01E01.mkv", 100)
    for folder in ("Bonus", "Saison 01"):
        world.index.movie_file(show, f"series/Silo/{folder}", name=f"{folder} - Making of.mkv")
        _write(root / "series" / "Silo" / folder / f"{folder} - Making of.mkv", 9)

    files = world.library.read_files(world.actor, MediaRef(tvdb_id=403245))

    assert files.unplaced_videos == ("Saison 01 - Making of.mkv",)


def test_a_folder_on_an_unmounted_disk_is_unread_not_empty(world: World) -> None:
    """Nothing is measured on a disk that is not there, and the read says so rather than answering « no file »."""
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")
    world.index.mount(1, None)

    files = world.library.read_files(world.actor, MediaRef(tmdb_id=653))

    assert (files.videos, files.side_files, files.side_bytes, files.unread) == ((), 0, 0, 1)


def test_a_medium_no_row_holds_is_not_found(world: World) -> None:
    """``media.not_found``, as the deletion of the same id would answer."""
    with pytest.raises(AppNotFound) as refused:
        world.library.read_files(world.actor, MediaRef(tmdb_id=1))

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND


def test_a_symlinked_media_folder_is_unread_as_the_deletion_refuses_it(world: World, tmp_path: Path) -> None:
    """The deletion never reaches through a link, so the read states no figure for the folder behind it."""
    root = _disk(world, tmp_path)
    # The link stays INSIDE the disk: it resolves, and only the deletion's own rule refuses it.
    real = root / "movies" / "Real"
    _write(real / "Nosferatu.mkv", 9000)
    (root / "movies" / "Nosferatu").symlink_to(real, target_is_directory=True)
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")

    files = world.library.read_files(world.actor, MediaRef(tmdb_id=653))

    assert (files.videos, files.side_files, files.unread) == ((), 0, 1)


def test_a_symlinked_category_is_unread_as_the_deletion_refuses_it(world: World, tmp_path: Path) -> None:
    """A category that is a link leads elsewhere: the deletion refuses the folder below it, so does the read."""
    root = _disk(world, tmp_path)
    real = root / "real"
    _write(real / "Nosferatu" / "Nosferatu.mkv", 9000)
    (root / "movies").symlink_to(real, target_is_directory=True)
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")

    files = world.library.read_files(world.actor, MediaRef(tmdb_id=653))

    assert (files.videos, files.side_files, files.unread) == ((), 0, 1)


def test_a_disk_root_on_no_mounted_volume_is_unread(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk that dropped off leaves a plain folder on the system root: the deletion refuses it, so does the read."""
    root = _disk(world, tmp_path)
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")
    _write(root / "movies" / "Nosferatu" / "Nosferatu.mkv", 9000)
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) == Path("/"))

    files = world.library.read_files(world.actor, MediaRef(tmdb_id=653))

    assert (files.videos, files.side_files, files.unread) == ((), 0, 1)


def test_a_symlink_to_a_directory_is_counted_as_the_link_it_is(tmp_path: Path) -> None:
    """The deletion removes the link, never what it points to: the read counts the link as a side file."""
    from personalscraper.app.library.files import measure_folders

    folder = tmp_path / "Nosferatu"
    _write(folder / "Nosferatu.mkv", 100)
    (folder / "extras").symlink_to(tmp_path, target_is_directory=True)

    files = measure_folders([folder])

    assert files.side_files == 1
    assert files.side_bytes == (folder / "extras").lstat().st_size
