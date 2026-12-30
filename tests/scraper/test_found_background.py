"""A medium's background, under the one name Plex reads.

Read on the real server on 2026-12-30: a bare ``fanart.jpg`` is the background Plex shows, a film whose title has an
accent included; a ``landscape`` is read by nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from personalscraper.core.image_file import ImageState, image_state
from personalscraper.lock import FolderBusy
from personalscraper.maintenance.rescraper import _detect_needs
from personalscraper.naming_patterns import PATTERNS
from personalscraper.reports.reasons import MissingPart
from personalscraper.scraper import artwork
from personalscraper.scraper.found_poster import give_found_background, misses_background
from personalscraper.scraper.lacks import lacks_of_folder
from tests._images import jpeg, stand_in
from tests.scraper.test_reliable_images import _downloader, _Web

_WIDE = (160, 90)
_ACCENTED = "Café Nôtre"
#: What a provider gives, unlike any image held here.
_FETCHED = jpeg(120, _WIDE)
_HELD = jpeg(50, _WIDE)


def _medium(root: Path, kind: str, title: str = "Plain", **images: bytes) -> Path:
    """File a film, or a show without a season.

    Args:
        root: Its category's folder.
        kind: ``movie`` or ``tvshow``.
        title: Its title.
        **images: Its images: a poster by default, the others by their kind; a film's bear its title.

    Returns:
        Its folder.
    """
    folder = root / f"{title} (1962)"
    folder.mkdir()
    if kind == "movie":
        (folder / f"{title}.mkv").write_bytes(b"film")
    (folder / (PATTERNS.format("movie_poster", Title=title) if kind == "movie" else "poster.jpg")).write_bytes(jpeg(40))
    for name, content in images.items():
        (folder / (f"{title}-{name}.jpg" if kind == "movie" else f"{name}.jpg")).write_bytes(content)
    return folder


def _scrape(web: _Web, folder: Path, kind: str, title: str = "Plain", only: MissingPart | None = None) -> list[Path]:
    """Put a medium's images in place, as a scrape and a rescrape do.

    Args:
        web: What the addresses give.
        folder: Its folder.
        kind: ``movie`` or ``tvshow``.
        title: Its title.
        only: The one part asked.

    Returns:
        The images put in place.
    """
    details: dict[str, Any] = {
        "id": 7,
        "title": title,
        "name": title,
        "images": {"posters": [{"file_path": "/p.jpg"}], "backdrops": [{"file_path": "/b.jpg"}]},
    }
    downloader = _downloader(web)
    if kind == "movie":
        return downloader.download_movie_artwork(details, folder, PATTERNS, only=only)
    return downloader.download_tvshow_artwork(details, folder, PATTERNS, only=only)


def _files(folder: Path) -> dict[str, bytes]:
    """Read a folder whole."""
    return {one.name: one.read_bytes() for one in folder.iterdir()}


_KINDS = pytest.mark.parametrize(
    ("kind", "title"), [("movie", "Plain"), ("movie", _ACCENTED), ("tvshow", "Plain")], ids=["film", "accent", "show"]
)


@_KINDS
def test_the_background_fetched_is_the_one_plex_reads(tmp_path: Path, kind: str, title: str) -> None:
    """It was a ``landscape``: Plex showed its own, or none for a film its agent has no background of."""
    folder = _medium(tmp_path, kind, title)
    before = _files(folder)

    _scrape(_Web({"b.jpg": _FETCHED, "p.jpg": jpeg(120)}), folder, kind, title)

    assert {name: held for name, held in _files(folder).items() if name not in before} == {"fanart.jpg": _FETCHED}


@_KINDS
def test_a_rescrape_gives_plex_the_landscape_held(tmp_path: Path, kind: str, title: str) -> None:
    """The very image, whole, beside the first, and nothing asked: then nothing is left to do."""
    folder, web = _medium(tmp_path, kind, title, landscape=_HELD), _Web({"b.jpg": _FETCHED})
    before = _files(folder)
    assert _detect_needs(folder, kind, "artwork") == (False, True, False), "« already in order », and Plex without it"

    came = _scrape(web, folder, kind, title)

    assert came == [folder / "fanart.jpg"]
    assert _files(folder) == {**before, "fanart.jpg": _HELD}
    assert not [one for one in web.asked if one.endswith("b.jpg")]
    assert _detect_needs(folder, kind, "artwork") == (False, False, False)
    assert _scrape(web, folder, kind, title) == []


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_the_filed_media_are_left_until_a_rescrape(tmp_path: Path, kind: str) -> None:
    """The retry says nothing missing of a medium with a landscape alone, and its try for a poster leaves it so."""
    folder = _medium(tmp_path, kind, landscape=_HELD)
    assert lacks_of_folder(folder, show=kind == "tvshow") == ()
    for poster in folder.glob("*poster.jpg"):
        poster.unlink()

    _scrape(_Web({"p.jpg": jpeg(120), "b.jpg": _FETCHED}), folder, kind, only=MissingPart.POSTER)

    assert not (folder / "fanart.jpg").exists()


@pytest.mark.parametrize("name", ["fanart.jpg", "fanart.png", "Plain-fanart.jpg"])
def test_a_fanart_a_person_put_there_is_untouched(tmp_path: Path, name: str) -> None:
    """Beside a landscape or not, it is the background, and no other is asked for."""
    folder, web = _medium(tmp_path, "movie", landscape=_HELD), _Web({"b.jpg": _FETCHED})
    (folder / name).write_bytes(jpeg(90, _WIDE))
    before = _files(folder)

    assert _detect_needs(folder, "movie", "artwork") == (False, False, False)
    assert _scrape(web, folder, "movie") == []
    assert _files(folder) == before


def test_a_fanart_whose_name_has_an_accent_is_not_one_plex_reads(tmp_path: Path) -> None:
    """As its poster is not: it is written again under the bare name."""
    folder = _medium(tmp_path, "movie", _ACCENTED, fanart=_HELD)

    assert give_found_background(folder) == folder / "fanart.jpg"
    assert (folder / "fanart.jpg").read_bytes() == _HELD


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_a_broken_fanart_beside_a_real_landscape_is_repaired(tmp_path: Path, kind: str) -> None:
    """The landscape made the folder look whole, and Plex read the broken one for good."""
    folder = _medium(tmp_path, kind, landscape=_HELD)
    (folder / "fanart.jpg").write_bytes(b"broken")
    assert misses_background(folder)
    assert give_found_background(folder) is None, "what is there is written over by a download alone, which is traced"

    _scrape(_Web({"b.jpg": _FETCHED}), folder, kind)

    assert (folder / "fanart.jpg").read_bytes() == _FETCHED
    assert not misses_background(folder)


@_KINDS
def test_a_frame_of_the_video_never_hides_plex_s_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, title: str
) -> None:
    """No provider gives any: the frame has a name Plex does not read, and the real one that comes later has its own."""
    monkeypatch.setattr(artwork, "_find_video_file", lambda _folder: tmp_path / "video.mkv")
    monkeypatch.setattr(artwork, "frame_of", lambda _video, *, upright: stand_in())
    folder = _medium(tmp_path, kind, title)
    before = _files(folder)
    framed = {**before, (f"{title}-landscape.jpg" if kind == "movie" else "landscape.jpg"): stand_in()}

    _scrape(_Web({}), folder, kind, title)
    assert _files(folder) == framed

    _scrape(_Web({}), folder, kind, title)
    assert _files(folder) == framed, "a rescrape does not copy it to the name Plex reads, nor takes another"
    assert give_found_background(folder) is None
    assert not misses_background(folder)

    _scrape(_Web({"b.jpg": _FETCHED}), folder, kind, title)
    assert _files(folder) == {**framed, "fanart.jpg": _FETCHED}
    assert _detect_needs(folder, kind, "artwork") == (False, False, False)


def test_no_frame_is_put_beside_a_real_one_that_came_meanwhile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The video takes its time: a person's fanart that came while it was read is the background."""
    folder = _medium(tmp_path, "movie")
    before = _files(folder)

    def slow(_video: Path, *, upright: bool) -> bytes:
        """Take a frame while a person puts a background."""
        (folder / "fanart.jpg").write_bytes(_HELD)
        return stand_in()

    monkeypatch.setattr(artwork, "frame_of", slow)

    _scrape(_Web({}), folder, "movie", only=MissingPart.LANDSCAPE)

    assert _files(folder) == {**before, "fanart.jpg": _HELD}


def test_a_folder_in_use_is_left_for_later(tmp_path: Path) -> None:
    """Nothing is written without the folder's lock."""
    folder = _medium(tmp_path, "movie", landscape=_HELD)
    before = _files(folder)

    def busy() -> Any:
        """Refuse the folder."""
        raise FolderBusy("in use")

    with pytest.raises(FolderBusy):
        give_found_background(folder, holding=busy)
    assert _files(folder) == before


def test_a_broken_landscape_is_not_given(tmp_path: Path) -> None:
    """There is nothing to show: a real one is asked for."""
    folder = _medium(tmp_path, "movie", landscape=b"broken")

    assert give_found_background(folder) is None
    _scrape(_Web({"b.jpg": _FETCHED}), folder, "movie")

    assert image_state(folder / "fanart.jpg") is ImageState.REAL
