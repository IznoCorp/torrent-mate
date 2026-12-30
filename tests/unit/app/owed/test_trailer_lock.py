"""The retry of a trailer holds the medium's folder for its writes alone: a filing never waits behind a download."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.app.owed.trailer import TRAILER
from personalscraper.lock import is_library_folder_held, is_tunnel_lock_held, library_folder_lock, tunnel_locks_dir_for
from personalscraper.trailers.discovery.trailer_finder import TrailerFinder
from personalscraper.trailers.discovery.ytdlp_downloader import DownloadResult, DownloadStatus, YtdlpDownloader
from personalscraper.written_files import WrittenFiles

from .conftest import HOUR, Library

_TRAILER = b"t" * 200_000


@pytest.fixture
def meanwhile(library: Library, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[Callable[[], object]]:
    """The real download but for the network; what is in the list happens while it lasts.

    Args:
        library: The library.
        monkeypatch: Patches.
        tmp_path: Where the download keeps its state.

    Returns:
        The list.
    """
    acts: list[Callable[[], object]] = []
    library.registry = MagicMock()
    monkeypatch.setattr(library.config.trailers, "state_file", str(tmp_path / "state" / "trailers.json"))
    monkeypatch.setattr(TrailerFinder, "candidates", lambda *_args, **_kwargs: iter(["https://video.example/1"]))

    def staged(_self: object, _url: str, output: Path, _refuse: object) -> DownloadResult:
        for act in acts:
            act()
        output.write_bytes(_TRAILER)
        return DownloadResult(DownloadStatus.SUCCESS, output)

    monkeypatch.setattr(YtdlpDownloader, "_download_staged", staged)
    return acts


def _attempts(library: Library) -> int | None:
    """The tries spent on the only medium owed.

    Args:
        library: The library.

    Returns:
        Them; ``None`` when nothing is owed.
    """
    return next((row.attempts for row in library.store.owed.rows()), None)


def test_the_folder_is_free_during_the_download_and_held_for_the_writes(
    library: Library, meanwhile: list[Callable[[], object]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filing of the same medium waited for the end of the download."""
    _, folder = library.movie("Film", "1", age=2 * HOUR)
    data = Path(library.config.paths.data_dir)
    seen: list[tuple[str, bool]] = []

    def held() -> bool:
        return is_library_folder_held(folder, data) and is_tunnel_lock_held(folder, tunnel_locks_dir_for(data))

    meanwhile.append(lambda: seen.append(("download", held())))
    note = WrittenFiles.note
    monkeypatch.setattr(WrittenFiles, "note", lambda self, path: (seen.append(("write", held())), note(self, path))[1])

    library.work(TRAILER).run()

    assert (folder / "Film-trailer.mp4").read_bytes() == _TRAILER
    assert seen[:2] == [("download", False), ("write", True)]
    assert not held()
    assert _attempts(library) is None


def test_a_folder_taken_during_the_download_gets_no_trailer_and_is_asked_again(
    library: Library, meanwhile: list[Callable[[], object]]
) -> None:
    """The filing has the folder at once; no try is spent."""
    _, folder = library.movie("Film", "1", age=2 * HOUR)
    filing: Any = library_folder_lock(folder, Path(library.config.paths.data_dir), timeout=0)
    meanwhile.append(filing.__enter__)

    library.work(TRAILER).run()
    assert not (folder / "Film-trailer.mp4").exists()
    assert _attempts(library) == 0

    filing.__exit__(None, None, None)
    meanwhile.clear()
    library.work(TRAILER).run()
    assert (folder / "Film-trailer.mp4").exists()


def test_a_trailer_that_came_during_the_download_is_the_one_kept(
    library: Library, meanwhile: list[Callable[[], object]]
) -> None:
    """Under another name of the show's trailer folder, the download would have put a second one beside it."""
    item = library.index.item("Orbit", kind="show", tvdb="501", created=int(library.now - 2 * HOUR))
    library.index.episodes(item, 1, [1], folder="series/Orbit/Saison 01")
    folder = library.root / "series" / "Orbit"
    (folder / "Saison 01").mkdir(parents=True)
    (folder / "tvshow.nfo").write_text(
        '<tvshow><title>Orbit</title><uniqueid type="tvdb" default="true">501</uniqueid></tvshow>'
    )
    theirs = folder / "Trailers" / "from-a-filing.mp4"

    def filed() -> None:
        theirs.parent.mkdir()
        theirs.write_bytes(b"p" * 200_000)

    meanwhile.append(filed)
    library.work(TRAILER).run()

    assert [one.name for one in theirs.parent.iterdir()] == [theirs.name]
    assert _attempts(library) is None


def test_a_medium_deleted_during_the_download_is_not_made_again(
    library: Library, meanwhile: list[Callable[[], object]]
) -> None:
    """The trailer's place was made with its parents: the folder came back, with a trailer and no film."""
    _, folder = library.movie("Film", "1", age=2 * HOUR)
    meanwhile.append(lambda: shutil.rmtree(folder, ignore_errors=True))

    library.work(TRAILER).run()

    assert not folder.exists()
