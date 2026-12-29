"""A trailer download writes nothing but the finished trailer in the media folder (row 650).

yt-dlp writes its fragments, its ``.part`` files and the streams it merges beside its output. Run in
the media folder, a failed download left a second video there (which blocks the film's filing), and the
sweep that removed them by name removed a trailer already there under another extension. The download
runs in a work folder outside the library, removed on every way out; the media folder receives the
finished trailer alone, never over a file that is there.

yt-dlp is replaced by a stand-in that writes where it is told (``outtmpl``), as yt-dlp does.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.trailers.discovery import ytdlp_downloader
from personalscraper.trailers.discovery.ytdlp_downloader import DownloadStatus, YtdlpDownloader

URL = "https://www.youtube.com/watch?v=test"


def _ydl(act: Callable[[Path], None]) -> Callable[[dict[str, Any]], MagicMock]:
    """Build a ``YoutubeDL`` stand-in whose download runs *act* on the stem yt-dlp was told to write.

    Args:
        act: Receives ``outtmpl`` without its ``.%(ext)s``: the path yt-dlp writes its files from.

    Returns:
        The factory to patch ``yt_dlp.YoutubeDL`` with.
    """

    def factory(opts: dict[str, Any]) -> MagicMock:
        stem = Path(str(opts["outtmpl"]).removesuffix(".%(ext)s"))
        mock = MagicMock()
        mock.__enter__ = MagicMock(return_value=mock)
        mock.__exit__ = MagicMock(return_value=False)
        mock.download.side_effect = lambda urls: act(stem)
        return mock

    return factory


def _intermediates(stem: Path) -> None:
    """Write what yt-dlp leaves while it works: a part file, a fragment, the raw video stream.

    Args:
        stem: The path yt-dlp writes from.
    """
    Path(f"{stem}.f137.mp4.part").write_bytes(b"part")
    Path(f"{stem}.f251.webm.part-Frag3").write_bytes(b"fragment")
    Path(f"{stem}.webm").write_bytes(b"raw stream")


def _finished(stem: Path) -> None:
    """Write the intermediates, then the merged trailer.

    Args:
        stem: The path yt-dlp writes from.
    """
    _intermediates(stem)
    Path(f"{stem}.mp4").write_bytes(b"trailer")


@pytest.fixture()
def work(tmp_path: Path) -> Path:
    """The root the downloads make their work folders in, outside the media folder."""
    root = tmp_path / "work"
    root.mkdir()
    return root


@pytest.fixture()
def film(tmp_path: Path) -> Path:
    """A film's folder of the library, holding the film."""
    folder = tmp_path / "library" / "Dune (2021)"
    folder.mkdir(parents=True)
    (folder / "Dune (2021).mkv").write_bytes(b"film")
    return folder


@pytest.fixture()
def downloader(work: Path) -> YtdlpDownloader:
    """A downloader with no cookies, working under ``work``."""
    return YtdlpDownloader(
        output_dir=work, ytdlp_format="best", socket_timeout_sec=30, retries=1, cookie_config=None, work_root=work
    )


def _names(folder: Path) -> list[str]:
    """The names a folder lists, sorted.

    Args:
        folder: The folder.

    Returns:
        Them.
    """
    return sorted(child.name for child in folder.iterdir())


def test_the_media_folder_receives_the_finished_trailer_alone(
    downloader: YtdlpDownloader, film: Path, work: Path
) -> None:
    """While yt-dlp works the media folder holds the film alone; afterwards the film and its trailer."""
    seen_while_working: list[list[str]] = []

    def act(stem: Path) -> None:
        _finished(stem)
        seen_while_working.append(_names(film))
        assert film not in stem.parents

    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(act)):
        result = downloader.download(URL, film / "Dune (2021)-trailer.mp4")

    assert result.status is DownloadStatus.SUCCESS
    assert result.output_path == film / "Dune (2021)-trailer.mp4"
    assert seen_while_working == [["Dune (2021).mkv"]]
    assert _names(film) == ["Dune (2021)-trailer.mp4", "Dune (2021).mkv"]
    assert (film / "Dune (2021)-trailer.mp4").read_bytes() == b"trailer"
    assert _names(work) == []


def test_a_failed_download_leaves_no_second_video_and_keeps_the_trailer_already_there(
    downloader: YtdlpDownloader, film: Path, work: Path
) -> None:
    """A trailer of another extension survives a failed download, and no intermediate reaches the folder.

    The old sweep removed every ``<name>-trailer.*`` but the ``.mp4``: the ``.mkv`` trailer went with it.

    Design: docs/reference/trailers.md#where-yt-dlp-works
    Contract: The media folder receives the finished trailer alone; a file already there stays.
    """
    held = film / "Dune (2021)-trailer.mkv"
    held.write_bytes(b"the trailer already there")

    def act(stem: Path) -> None:
        _intermediates(stem)
        raise RuntimeError("Connection reset by peer")

    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(act)):
        result = downloader.download(URL, film / "Dune (2021)-trailer.mp4")

    assert result.status is DownloadStatus.YTDLP_ERROR
    assert held.read_bytes() == b"the trailer already there"
    assert _names(film) == ["Dune (2021)-trailer.mkv", "Dune (2021).mkv"]
    assert _names(work) == []


def test_a_merge_that_did_not_produce_the_trailer_leaves_the_media_folder_as_it_was(
    downloader: YtdlpDownloader, film: Path, work: Path
) -> None:
    """yt-dlp ends without an error and leaves the raw stream alone: nothing is placed, nothing is left."""
    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(_intermediates)):
        result = downloader.download(URL, film / "Dune (2021)-trailer.mp4")

    assert result.status is DownloadStatus.YTDLP_ERROR
    assert _names(film) == ["Dune (2021).mkv"]
    assert _names(work) == []


def test_a_timed_out_download_removes_its_work_folder(downloader: YtdlpDownloader, film: Path, work: Path) -> None:
    """The wall-clock timeout is a way out like the others."""

    def act(stem: Path) -> None:
        _intermediates(stem)
        raise ytdlp_downloader._WallClockTimeout()

    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(act)):
        result = downloader.download(URL, film / "Dune (2021)-trailer.mp4")

    assert result.status is DownloadStatus.YTDLP_ERROR
    assert _names(film) == ["Dune (2021).mkv"]
    assert _names(work) == []


def test_an_interrupted_download_removes_its_work_folder(downloader: YtdlpDownloader, film: Path, work: Path) -> None:
    """A raise the downloader does not catch (the run stopped) still removes the work folder."""

    def act(stem: Path) -> None:
        _intermediates(stem)
        raise KeyboardInterrupt

    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(act)), pytest.raises(KeyboardInterrupt):
        downloader.download(URL, film / "Dune (2021)-trailer.mp4")

    assert _names(film) == ["Dune (2021).mkv"]
    assert _names(work) == []


def test_a_file_already_at_the_output_is_never_overwritten(downloader: YtdlpDownloader, film: Path, work: Path) -> None:
    """The finished trailer is created exclusively: what stands at its place stays as it is."""
    held = film / "Dune (2021)-trailer.mp4"
    held.write_bytes(b"the trailer already there")

    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(_finished)):
        result = downloader.download(URL, held)

    assert result.status is DownloadStatus.YTDLP_ERROR
    assert held.read_bytes() == b"the trailer already there"
    assert _names(film) == ["Dune (2021)-trailer.mp4", "Dune (2021).mkv"]
    assert _names(work) == []


def test_a_copy_that_fails_removes_what_it_created_and_nothing_else(
    downloader: YtdlpDownloader, tmp_path: Path, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy stopped part-way leaves neither a partial trailer nor the empty ``Trailers`` folder it made."""
    show = tmp_path / "library" / "Silo"
    show.mkdir(parents=True)
    (show / "tvshow.nfo").write_text("<tvshow/>")

    def short_copy(source: Any, target: Any) -> None:
        target.write(b"half")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shutil, "copyfileobj", short_copy)
    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(_finished)):
        result = downloader.download(URL, show / "Trailers" / "Silo.mp4")

    assert result.status is DownloadStatus.YTDLP_ERROR
    assert _names(show) == ["tvshow.nfo"]
    assert _names(work) == []


def test_a_copy_that_fails_keeps_a_trailers_folder_that_was_there(
    downloader: YtdlpDownloader, tmp_path: Path, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``Trailers`` folder and the trailer another download put in it are not this download's to remove."""
    trailers = tmp_path / "library" / "Silo" / "Trailers"
    trailers.mkdir(parents=True)
    (trailers / "Silo-teaser.mp4").write_bytes(b"another trailer")

    def short_copy(source: Any, target: Any) -> None:
        target.write(b"half")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shutil, "copyfileobj", short_copy)
    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(_finished)):
        result = downloader.download(URL, trailers / "Silo.mp4")

    assert result.status is DownloadStatus.YTDLP_ERROR
    assert _names(trailers) == ["Silo-teaser.mp4"]
    assert (trailers / "Silo-teaser.mp4").read_bytes() == b"another trailer"
    assert _names(work) == []


def test_a_work_folder_that_cannot_be_made_downloads_nothing(film: Path, tmp_path: Path) -> None:
    """No work folder, no download: the media folder is never the fallback."""
    downloader = YtdlpDownloader(
        output_dir=tmp_path,
        ytdlp_format="best",
        socket_timeout_sec=30,
        retries=1,
        cookie_config=None,
        work_root=tmp_path / "absent",
    )
    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(_finished)) as ydl:
        result = downloader.download(URL, film / "Dune (2021)-trailer.mp4")

    assert result.status is DownloadStatus.YTDLP_ERROR
    assert ydl.call_count == 0
    assert _names(film) == ["Dune (2021).mkv"]


def test_a_placement_that_fails_before_creating_anything_keeps_the_file_at_the_output(
    downloader: YtdlpDownloader, film: Path, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A finished trailer that cannot be read is not placed, and what stands at the output is not this call's.

    The read of the staged file failed before the exclusive create: the failure was answered by removing
    whatever was at the output, a file this download never created.
    """
    held = film / "Dune (2021)-trailer.mp4"
    held.write_bytes(b"the trailer already there")
    real_open = Path.open

    def unreadable_in_work(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.is_relative_to(work) and args[:1] == ("rb",):
            raise PermissionError(13, "Permission denied")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", unreadable_in_work)
    with patch("yt_dlp.YoutubeDL", side_effect=_ydl(_finished)):
        result = downloader.download(URL, held)

    assert result.status is DownloadStatus.YTDLP_ERROR
    assert held.read_bytes() == b"the trailer already there"
    assert _names(film) == ["Dune (2021)-trailer.mp4", "Dune (2021).mkv"]
    assert _names(work) == []
