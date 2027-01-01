"""« Garder » deletes only on what the page showed: a fact of any folder that moved since refuses the act.

Real small videos made by ``ffmpeg`` and read by the real header reader, in temporary folders, over a temporary
index.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from personalscraper.api.tracker import RankingConfig
from personalscraper.app.errors import AppConflict, RefusalCode
from personalscraper.app.library.same_id import SameIdFolders, SameIdMedium
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.indexer.read_headers import read_headers
from tests.integration.test_kept_copy_is_sound import _a_second_passes, _encode, _replaced_by_a_480p
from tests.unit.app.library.test_delete_media import Shelf, as_read, shelf

__all__ = ["shelf"]

pytestmark = pytest.mark.real_lengths

_KEPT = "films/Heat"
_OTHER = "films/Heat 720p"


@pytest.fixture(scope="module")
def videos(tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    """The bytes of a 1080p, a 720p and a 480p video, made once."""
    if shutil.which("ffmpeg") is None:
        if os.environ.get("CI"):
            pytest.fail("ffmpeg is not installed")
        pytest.skip("ffmpeg is not installed")
    made = tmp_path_factory.mktemp("videos")
    sizes = {"1080p": "1920x1080", "720p": "1280x720", "480p": "854x480"}
    return {name: _encode(made / f"{name}.mkv", size).read_bytes() for name, size in sizes.items()}


def _held_twice(shelf: Shelf, videos: dict[str, bytes]) -> tuple[SameIdFolders, Path, Path]:
    """A film as a 1080p folder and a 720p folder, both read by the header reader.

    Returns:
        The service, the 1080p and the 720p.
    """
    item = shelf.index.item("Heat", tmdb="949")
    files = []
    for folder, name in ((_KEPT, "1080p"), (_OTHER, "720p")):
        shelf.index.movie_file(item, folder, name="movie.mkv")
        (shelf.root / folder).mkdir(parents=True)
        files.append(shelf.root / folder / "movie.mkv")
        files[-1].write_bytes(videos[name])
    as_read(shelf)
    ids = [row[0] for row in shelf.index.conn.execute("SELECT id FROM media_file ORDER BY id")]
    shelf.index.conn.commit()
    assert read_headers(shelf.index.path, list(zip(ids, files, strict=True))) == 2
    service = SameIdFolders(
        index=LibraryIndex(shelf.index.path),
        deletion=shelf.deletion,
        ranking=RankingConfig(),
        identify=lambda *_: pytest.fail("no identity is asked"),
    )
    return service, files[0], files[1]


def _page(service: SameIdFolders, shelf: Shelf) -> SameIdMedium:
    """What the page shows."""
    [medium] = service.read(shelf.actor)
    return medium


def _keep(service: SameIdFolders, shelf: Shelf, seen: str) -> object:
    """« Garder » the 1080p folder."""
    return service.keep(shelf.actor, "tmdb", "949", "movie", keep=f"Disk1:{_KEPT}", seen=seen)


def test_the_page_names_one_state_between_two_reads(shelf: Shelf, videos: dict[str, bytes]) -> None:
    """Nothing moved: the same fingerprint, and the act goes through."""
    service, best, lesser = _held_twice(shelf, videos)

    first = _page(service, shelf)
    assert _page(service, shelf).seen == first.seen
    assert [one.resolutions for one in first.folders] == [("1080p",), ("720p",)]
    _keep(service, shelf, first.seen)

    assert best.exists() and not lesser.exists()


def test_a_change_time_alone_moved_still_goes_through(shelf: Shelf, videos: dict[str, bytes]) -> None:
    """Read again, its facts are those the page showed."""
    service, best, lesser = _held_twice(shelf, videos)
    seen = _page(service, shelf).seen
    _a_second_passes()
    best.chmod(0o600)

    _keep(service, shelf, seen)

    assert best.exists() and not lesser.exists()


@pytest.mark.parametrize("replaced", ["the folder kept", "a folder that goes"])
def test_a_sound_video_of_other_facts_since_the_page_was_read_refuses_the_act(
    shelf: Shelf, videos: dict[str, bytes], replaced: str
) -> None:
    """Same size, same modification time: the person decided on « 1080p » and « 720p », which one no longer is."""
    service, best, lesser = _held_twice(shelf, videos)
    seen = _page(service, shelf).seen
    _replaced_by_a_480p(shelf, best if replaced == "the folder kept" else lesser, videos["480p"])

    with pytest.raises(AppConflict) as refused:
        _keep(service, shelf, seen)

    assert refused.value.code == RefusalCode.LIBRARY_FOLDERS_CHANGED
    assert best.exists() and lesser.exists() and shelf.journal() == []


@pytest.mark.parametrize(
    "moved",
    [
        "UPDATE media_stream SET height = 2160, width = 3840 WHERE kind = 'video'",
        "UPDATE media_stream SET codec = 'V_MPEGH/ISO/HEVC' WHERE kind = 'video'",
        "UPDATE media_stream SET duration_ms = duration_ms + 5000 WHERE kind = 'video'",
        "UPDATE media_stream SET lang = 'eng' WHERE kind = 'audio'",
        "INSERT INTO media_stream(file_id, idx, kind, codec, lang) VALUES (?, 9, 'subtitle', 'S_TEXT/UTF8', 'fre')",
    ],
    ids=["picture size", "codec", "duration", "audio", "subtitles"],
)
@pytest.mark.parametrize("folder", [0, 1], ids=["kept", "goes"])
def test_an_enrichment_since_the_page_was_read_refuses_the_act(
    shelf: Shelf, videos: dict[str, bytes], folder: int, moved: str
) -> None:
    """A page left open: any fact it showed of any folder, written since, refuses."""
    service, best, lesser = _held_twice(shelf, videos)
    seen = _page(service, shelf).seen
    file_id = [row[0] for row in shelf.index.conn.execute("SELECT id FROM media_file ORDER BY id")][folder]
    statement = moved if moved.startswith("INSERT") else f"{moved} AND file_id = ?"
    shelf.index.conn.execute(statement, (file_id,))
    shelf.index.conn.commit()

    with pytest.raises(AppConflict) as refused:
        _keep(service, shelf, seen)

    assert refused.value.code == RefusalCode.LIBRARY_FOLDERS_CHANGED
    assert best.exists() and lesser.exists() and shelf.journal() == []
