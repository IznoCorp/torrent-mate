"""A medium's background, under the one name Plex reads.

Read on the real server on 2026-12-30: a bare ``fanart.jpg`` is the background Plex shows, a film whose title has an
accent included; a ``landscape`` is read by nothing.
"""

from __future__ import annotations

import errno
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from personalscraper.core.image_file import ImageState, PlaceKept, image_state
from personalscraper.lock import FolderBusy
from personalscraper.maintenance.rescraper import RescrapeAction, _detect_needs, _rescrape_item
from personalscraper.naming_patterns import PATTERNS
from personalscraper.reports.reasons import MissingPart
from personalscraper.scraper import artwork, found_poster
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


def _rescrape(
    folder: Path, kind: str, title: str, web: _Web, monkeypatch: pytest.MonkeyPatch, seasons: tuple[int, ...] = ()
) -> RescrapeAction:
    """Rescrape a medium's images whole, the provider giving a background and a poster at the web's addresses.

    Args:
        folder: Its folder.
        kind: ``movie`` or ``tvshow``.
        title: Its title.
        web: What the addresses give.
        monkeypatch: Pytest's patcher.
        seasons: The show's seasons.

    Returns:
        What the rescrape did.
    """
    details: dict[str, Any] = {
        "id": 7,
        "title": title,
        "name": title,
        "release_date": "1962-01-01",
        "first_air_date": "1962-01-01",
        "images": {"posters": [{"file_path": "/p.jpg"}], "backdrops": [{"file_path": "/b.jpg"}]},
        "seasons": [{"season_number": one} for one in seasons],
    }
    sheet, root = (f"{title}.nfo", "movie") if kind == "movie" else ("tvshow.nfo", "tvshow")
    (folder / sheet).write_text(
        f'<{root}><title>{title}</title><uniqueid type="imdb">tt7</uniqueid>'
        f'<uniqueid type="tmdb">7</uniqueid><uniqueid type="tvdb">7</uniqueid></{root}>'
    )
    monkeypatch.setattr("personalscraper.scraper._tvdb_convert.fetch_show_data", lambda *_a, **_k: (details, None))
    registry = MagicMock()
    registry.get.return_value.get_movie.return_value = details
    action = _rescrape_item(
        media_dir=folder,
        media_type=kind,
        disk="Disk1",
        category="any",
        title=title,
        year=1962,
        registry=registry,
        nfo_gen=MagicMock(),
        artwork_dl=_downloader(web),
        patterns=PATTERNS,
        only="artwork",
        interactive=False,
        dry_run=False,
    )
    assert action is not None
    return action


def _said(action: RescrapeAction) -> list[tuple[object, ...]]:
    """What a rescrape says of each image it could not put in place: the part, the season and the cause."""
    return [(one.params.get("part"), one.params.get("season"), one.params.get("cause")) for one in action.failures]


@pytest.fixture
def full(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fill the disk: no image is copied to another name."""

    def refuse(*_: object, **__: object) -> None:
        """Refuse the write."""
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(found_poster, "place_image", refuse)


@pytest.mark.usefixtures("full")
@pytest.mark.parametrize("poster", [True, False], ids=["the background alone", "another image came"])
@_KINDS
def test_a_background_the_disk_refuses_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, title: str, poster: bool
) -> None:
    """It went to the log alone: « no image anywhere », or a success when the poster came."""
    folder = _medium(tmp_path, kind, title, landscape=_HELD)
    if not poster:
        next(folder.glob("*poster.jpg")).unlink()

    action = _rescrape(folder, kind, title, _Web({"p.jpg": jpeg(120)}), monkeypatch)

    assert _said(action) == [("landscape", None, "full")]
    assert action.errors and action.actions_skipped == []
    assert action.actions_taken == ([] if poster else ["artwork_downloaded"])


@pytest.mark.usefixtures("full")
def test_a_film_s_poster_the_disk_refuses_is_said_when_none_comes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one held has a name Plex does not find, and no other came in its stead."""
    folder = _medium(tmp_path, "movie", _ACCENTED)
    (folder / "poster.jpg").rename(folder / f"{_ACCENTED}-poster.jpg")
    (folder / "fanart.jpg").write_bytes(_HELD)

    action = _rescrape(folder, "movie", _ACCENTED, _Web({}), monkeypatch)
    assert _said(action) == [("poster", None, "full")]
    assert action.errors and action.actions_skipped == []

    action = _rescrape(folder, "movie", _ACCENTED, _Web({"p.jpg": jpeg(120)}), monkeypatch)
    assert (_said(action), action.errors) == ([], []), "one came all the same: Plex finds it"


@pytest.mark.parametrize("refused", [(1,), (1, 2)], ids=["one of two", "both"])
def test_each_season_s_poster_the_disk_refuses_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refused: tuple[int, ...]
) -> None:
    """One refused beside another written was in the log alone, as both were."""
    folder = _medium(tmp_path, "tvshow")
    (folder / "fanart.jpg").write_bytes(_HELD)
    for season in (1, 2):
        (folder / f"Saison {season:02d}").mkdir()
        (folder / f"Saison{season:02d}-poster.jpg").write_bytes(jpeg(40))
    write = found_poster.place_image

    def place(dest: Path, *args: Any, **kwargs: Any) -> None:
        """Refuse some seasons'."""
        if dest.name in {f"season{one:02d}-poster.jpg" for one in refused}:
            raise OSError(errno.EACCES, "denied")
        write(dest, *args, **kwargs)

    monkeypatch.setattr(found_poster, "place_image", place)

    action = _rescrape(folder, "tvshow", "Plain", _Web({}), monkeypatch, seasons=(1, 2))

    assert _said(action) == [("season_poster", one, "denied") for one in refused]
    assert action.errors and action.actions_skipped == []


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_a_download_that_fails_over_a_broken_fanart_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The real landscape beside it hid the failure, and Plex went on reading the broken one."""
    folder = _medium(tmp_path, kind, landscape=_HELD)
    (folder / "fanart.jpg").write_bytes(b"broken")
    down = _Web({"b.jpg": requests.exceptions.ConnectionError("down")})

    action = _rescrape(folder, kind, "Plain", down, monkeypatch)

    assert _said(action) == [("landscape", None, "failed")]
    assert action.errors and action.actions_skipped == []
    assert (folder / "fanart.jpg").read_bytes() == b"broken"


def test_a_download_that_fails_over_a_broken_poster_is_said(tmp_path: Path) -> None:
    """The same beside a real poster whose name has an accent, which Plex does not find."""
    folder, said = _medium(tmp_path, "movie", _ACCENTED), list[Any]()
    (folder / "poster.jpg").rename(folder / f"{_ACCENTED}-poster.jpg")
    (folder / "poster.jpg").write_bytes(b"broken")
    details = {"id": 7, "title": _ACCENTED, "images": {"posters": [{"file_path": "/p.jpg"}]}}

    _downloader(_Web({})).download_movie_artwork(details, folder, PATTERNS, reasons=said, only=MissingPart.POSTER)

    assert [(one.params["part"], one.params["cause"]) for one in said] == [("poster", "failed")]


def test_a_fanart_that_came_while_one_was_copied_is_no_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A person put a real one in the meantime: Plex has its background."""
    folder = _medium(tmp_path, "movie", landscape=_HELD)

    def late(dest: Path, *_: object, **__: object) -> None:
        """Find the place taken."""
        dest.write_bytes(_FETCHED)
        raise PlaceKept(dest, ImageState.REAL)

    monkeypatch.setattr(found_poster, "place_image", late)

    action = _rescrape(folder, "movie", "Plain", _Web({}), monkeypatch)

    assert (_said(action), action.errors) == ([], [])
