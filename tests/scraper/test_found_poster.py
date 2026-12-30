"""The poster of a film whose title has an accent, under a name Plex finds.

Plex keeps the video's path composed and compares it with what the disk lists; the library's disks list every name
decomposed. The files of these tests are written decomposed, as such a disk holds them, so that they say the same on
any disk the tests run on.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.core.artwork_naming import ARTWORK_KIND_RES, artwork_inventory
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.lock import FolderBusy
from personalscraper.maintenance.rescraper import _detect_needs, _rescrape_item
from personalscraper.naming_patterns import PATTERNS
from personalscraper.scraper.found_poster import give_found_poster, give_found_season_posters
from personalscraper.written_files import WrittenFiles
from tests._images import jpeg, stand_in
from tests.scraper.test_reliable_images import _downloader, _Web

_TITLE = "Caf\u00e9 N\u00f4tre"


def _on_the_disk(name: str) -> str:
    """Spell a name as an HFS+ disk lists it."""
    return unicodedata.normalize("NFD", name)


def _film(root: Path, title: str = _TITLE, **images: bytes) -> Path:
    """File a film.

    Args:
        root: Its category's folder.
        title: Its title.
        **images: Its images, by what ends their name.

    Returns:
        Its folder.
    """
    folder = root / _on_the_disk(f"{title} (1962)")
    folder.mkdir()
    (folder / _on_the_disk(f"{title}.mkv")).write_bytes(b"film")
    for ending, content in images.items():
        (folder / _on_the_disk(f"{title}-{ending}.jpg")).write_bytes(content)
    return folder


def _shown_by_plex(folder: Path) -> bytes | None:
    """Say which poster Plex shows, by the rule read on the real server on 2026-12-29.

    Of 189 films with an accent, none had its « {video}-poster.jpg » read; the two that also held a ``poster.jpg`` had
    that one; every one of 148 films without an accent had its own.

    Args:
        folder: The film's folder.

    Returns:
        Its bytes; ``None`` when Plex shows its own agent's.
    """
    [video] = folder.glob("*.mkv")
    held = unicodedata.normalize("NFC", video.stem).encode()
    for image in sorted(folder.glob("*.jpg")):
        if ARTWORK_KIND_RES["poster"].match(image.name) and (
            "-" not in image.name or _on_the_disk(image.stem).encode() == held + b"-poster"
        ):
            return image.read_bytes()
    return None


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_the_poster_of_an_accented_title_has_a_bare_name(form: str) -> None:
    """One name, whichever form the title comes in; a title without an accent keeps the names it had."""
    title = unicodedata.normalize(form, _TITLE)  # type: ignore[arg-type]

    assert PATTERNS.format("movie_poster", Title=title) == "poster.jpg"
    assert PATTERNS.format("movie_landscape", Title=title) == f"{title}-landscape.jpg"
    assert PATTERNS.format("movie_poster", Title="Plain") == "Plain-poster.jpg"


@pytest.mark.parametrize("title", [_TITLE, "Plain"])
def test_the_poster_a_scrape_fetches_is_the_one_plex_shows(tmp_path: Path, title: str) -> None:
    """Plex showed its agent's poster for every film with an accent, whatever the application had put beside it."""
    folder, fetched = _film(tmp_path, title), jpeg(120)
    details: dict[str, Any] = {"id": 7, "title": title, "images": {"posters": [{"file_path": "/p.jpg"}]}}

    _downloader(_Web({"p.jpg": fetched})).download_movie_artwork(details, folder, PATTERNS)

    assert _shown_by_plex(folder) == fetched


def test_a_poster_already_there_is_not_fetched_again(tmp_path: Path) -> None:
    """A person's poster, or an earlier version's, named by the title: it is the one shown, and no other is asked."""
    mine, web = jpeg(40, comment=b"mine"), _Web({"p.jpg": jpeg(120)})
    folder = _film(tmp_path, poster=mine)
    details: dict[str, Any] = {"id": 7, "title": _TITLE, "images": {"posters": [{"file_path": "/p.jpg"}]}}

    _downloader(web).download_movie_artwork(details, folder, PATTERNS)

    assert _shown_by_plex(folder) == mine
    assert not [one for one in web.asked if one.endswith("p.jpg")]


def test_a_filed_poster_is_written_again_and_nothing_else_moves(tmp_path: Path) -> None:
    """A torrent may seed from the folder: every file keeps its name, its bytes and its inode."""
    folder = _film(tmp_path, poster=jpeg(40), landscape=jpeg(50, (160, 90)))
    before = {one.name: (one.stat().st_ino, one.read_bytes()) for one in folder.iterdir()}
    assert _shown_by_plex(folder) is None

    assert give_found_poster(folder) == folder / "poster.jpg"

    assert _shown_by_plex(folder) == jpeg(40)
    after = {one.name: (one.stat().st_ino, one.read_bytes()) for one in folder.iterdir()}
    assert {name: after[name] for name in before} == before
    assert after.keys() - before.keys() == {"poster.jpg"}
    assert (folder / "poster.jpg").stat().st_nlink == 1
    assert give_found_poster(folder) is None


@pytest.mark.parametrize("bare", ["poster.jpg", "Folder.JPG", "cover.png"])
def test_a_bare_poster_in_place_is_left_as_it_is(tmp_path: Path, bare: str) -> None:
    """Plex reads it already, and it may be a person's."""
    folder = _film(tmp_path, poster=jpeg(40))
    (folder / bare).write_bytes(b"a person's")

    assert give_found_poster(folder) is None
    assert (folder / bare).read_bytes() == b"a person's"


def test_a_film_without_an_accent_a_broken_poster_and_none_at_all_are_left(tmp_path: Path) -> None:
    """Nothing is written for a name Plex finds, nor from an image that shows nothing."""
    plain = _film(tmp_path, "Plain", poster=jpeg(40))
    broken = _film(tmp_path, "Caf\u00e9", poster=jpeg(40)[:-20])
    none = _film(tmp_path, "Th\u00e9")

    assert [give_found_poster(one) for one in (plain, broken, none)] == [None, None, None]
    assert not list(tmp_path.glob("*/poster.jpg"))


def test_a_folder_at_work_is_not_written_in(tmp_path: Path) -> None:
    """A filing, a correction or a deletion holds it."""
    folder = _film(tmp_path, poster=jpeg(40))

    def busy() -> Any:
        """Refuse the folder."""
        raise FolderBusy("in use")

    with pytest.raises(FolderBusy):
        give_found_poster(folder, holding=busy)
    assert not (folder / "poster.jpg").exists()


def test_the_copy_of_the_application_s_own_poster_is_its_own(tmp_path: Path) -> None:
    """A correction removes it with the former medium's files, as it does the first."""
    from personalscraper.app.store.store import AppStore

    store = AppStore(tmp_path / "app.db")
    store.owed.rows()
    folder = _film(tmp_path, poster=jpeg(40))
    (folder / _on_the_disk(f"{_TITLE}.nfo")).write_text(
        '<movie><title>X</title><uniqueid type="tmdb" default="true">7</uniqueid></movie>'
    )
    written = WrittenFiles(tmp_path / "app.db")
    written.note(folder / _on_the_disk(f"{_TITLE}-poster.jpg"))

    found = give_found_poster(folder)

    assert found is not None and written.wrote(found)
    store.close()


def test_a_real_poster_replaces_the_stand_in_plex_shows_and_the_application_shows_the_same(tmp_path: Path) -> None:
    """The one of the video stays under the title: neither Plex nor the sheet shows it any more."""
    folder = _film(tmp_path, poster=stand_in())
    give_found_poster(folder)
    assert image_state(folder / "poster.jpg") is ImageState.STAND_IN
    details: dict[str, Any] = {"id": 7, "title": _TITLE, "images": {"posters": [{"file_path": "/p.jpg"}]}}

    _downloader(_Web({"p.jpg": jpeg(120)})).download_movie_artwork(details, folder, PATTERNS)

    assert _shown_by_plex(folder) == jpeg(120)
    assert artwork_inventory(folder)["poster"] == "poster.jpg"


def test_a_rescrape_that_only_names_the_poster_wrote_something(tmp_path: Path) -> None:
    """The poster was written and the rescrape said it did nothing: Plex, told of what a rescrape wrote, was not.

    Were Plex away then, the hourly retry tells it: the word is owed from before the poster is written.
    """
    from personalscraper.app.store.store import AppStore

    store = AppStore(tmp_path / "app.db")
    store.owed.rows()
    folder = _film(tmp_path, poster=jpeg(40))
    (folder / _on_the_disk(f"{_TITLE}.nfo")).write_text(
        '<movie><title>X</title><uniqueid type="imdb">tt7</uniqueid><uniqueid type="tmdb">7</uniqueid></movie>'
    )
    details = {"id": 7, "title": _TITLE, "release_date": "1962-01-01", "images": {}}
    downloader = _downloader(_Web({}))
    downloader._written = WrittenFiles(tmp_path / "app.db")
    registry = MagicMock()
    registry.get.return_value.get_movie.return_value = details

    action = _rescrape_item(
        media_dir=folder,
        media_type="movie",
        disk="Disk1",
        category="movies",
        title=_on_the_disk(_TITLE),  # as the application reads it, from the folder's name
        year=1962,
        registry=registry,
        nfo_gen=MagicMock(),
        artwork_dl=downloader,
        patterns=PATTERNS,
        only="artwork",
        interactive=False,
        dry_run=False,
    )

    assert _shown_by_plex(folder) == jpeg(40)
    assert action.actions_taken == ["artwork_downloaded"]
    assert [(row.medium, row.kind) for row in store.owed.rows()] == [("movie:tmdb:7", "poster_untold")]
    store.close()


def test_the_copy_bears_the_one_name_a_correction_moves(tmp_path: Path) -> None:
    """Copied as ``poster.png``, it stayed in the folder once corrected, and Plex showed the former film's poster."""
    folder = _film(tmp_path)
    (folder / _on_the_disk(f"{_TITLE}-poster.png")).write_bytes(jpeg(40))

    assert give_found_poster(folder) == folder / "poster.jpg"


def test_another_film_s_poster_is_not_given_for_this_one(tmp_path: Path) -> None:
    """A folder corrected into another film may still hold an image of the former one no correction moves."""
    folder = _film(tmp_path)
    (folder / _on_the_disk("Th\u00e9-poster.png")).write_bytes(jpeg(40))

    assert give_found_poster(folder) is None
    assert not (folder / "poster.jpg").exists()


def _show(root: Path, *names: str) -> Path:
    """File a show of a first season and specials.

    Args:
        root: Its category's folder.
        *names: Its images, each of a content of its own.

    Returns:
        Its folder.
    """
    folder = root / "Show (2020)"
    for season in ("Saison 00", "Saison 01"):
        (folder / season).mkdir(parents=True, exist_ok=True)
    for rank, name in enumerate(names):
        (folder / name).write_bytes(jpeg(40 + rank))
    return folder


@pytest.mark.parametrize(
    ("held", "found"),
    [
        ("Saison01-poster.jpg", "season01-poster.jpg"),
        ("saison01-poster.jpg", "season01-poster.jpg"),
        ("Saison 01/saison01-poster.jpg", "season01-poster.jpg"),
        ("saison-specials-poster.jpg", "season-specials-poster.jpg"),
    ],
)
def test_a_season_s_poster_named_in_french_is_written_again_and_nothing_else_moves(
    tmp_path: Path, held: str, found: str
) -> None:
    """Plex read none of 46 of production's, and nobody would have asked for another."""
    folder = _show(tmp_path, held, "poster.jpg")
    before = {one: one.read_bytes() for one in folder.rglob("*") if one.is_file()}

    assert give_found_season_posters(folder) == [folder / found]

    after = {one: one.read_bytes() for one in folder.rglob("*") if one.is_file()}
    assert after == {**before, folder / found: jpeg(40)}
    assert give_found_season_posters(folder) == []


@pytest.mark.parametrize(
    "names",
    [
        ("Saison01-poster.jpg", "season01-poster.jpg"),
        ("Saison01-poster.jpg", "season1.png"),
        ("Saison01-poster.jpg", "Saison 01/Season01-poster.jpg"),
        ("saison-specials-poster.jpg", "season00-poster.jpg"),
        ("Saison05-poster.jpg", "poster.jpg"),
        ("Saison01-banner.jpg", "Show Saison 1-poster.jpg"),
        (),
    ],
    ids=["ours", "a person's", "in its folder", "the specials'", "no such season", "no poster of a season", "none"],
)
def test_a_season_plex_has_a_poster_of_is_left(tmp_path: Path, names: tuple[str, ...]) -> None:
    """Nothing is written over, nor for a season the show does not hold."""
    folder = _show(tmp_path, *names)
    before = sorted(folder.rglob("*"))

    assert give_found_season_posters(folder) == []
    assert sorted(folder.rglob("*")) == before


def test_a_rescrape_of_a_show_keeps_the_season_s_poster_it_holds(tmp_path: Path) -> None:
    """It is given its name before any is asked for, and Plex is owed the word under the show's own key."""
    from personalscraper.app.store.store import AppStore

    store = AppStore(tmp_path / "app.db")
    store.owed.rows()
    folder, web = _show(tmp_path, "Saison01-poster.jpg", "poster.jpg"), _Web({"s.jpg": jpeg(120)})
    (folder / "tvshow.nfo").write_text(
        '<tvshow><title>X</title><uniqueid type="tmdb">8</uniqueid><uniqueid type="tvdb">7</uniqueid></tvshow>'
    )
    details: dict[str, Any] = {"id": 8, "name": "Show", "seasons": [{"season_number": 1, "poster_path": "/s.jpg"}]}
    downloader = _downloader(web)
    downloader._written = WrittenFiles(tmp_path / "app.db")

    came = downloader.download_tvshow_artwork(details, folder, PATTERNS)

    assert folder / "season01-poster.jpg" in came
    assert (folder / "season01-poster.jpg").read_bytes() == jpeg(40)
    assert not [one for one in web.asked if one.endswith("s.jpg")]
    assert [(row.medium, row.kind) for row in store.owed.rows()] == [("tvshow:tvdb:7", "poster_untold")]
    store.close()


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_a_medium_that_lacks_only_a_name_plex_finds_is_rescraped(tmp_path: Path, kind: str) -> None:
    """Every image is there: a rescrape answered « already in order », and the poster waited for the daily look."""
    if kind == "movie":
        folder = _film(tmp_path, poster=jpeg(40))
        (folder / "fanart.jpg").write_bytes(jpeg(50, (160, 90)))
    else:
        folder = _show(tmp_path, "poster.jpg", "fanart.jpg", "Saison01-poster.jpg", "season00-poster.jpg")
        (folder / "fanart.jpg").write_bytes(jpeg(50, (160, 90)))
    assert _detect_needs(folder, kind, "artwork") == (False, True, False)

    _ = give_found_poster(folder) if kind == "movie" else give_found_season_posters(folder)

    assert _detect_needs(folder, kind, "artwork") == (False, False, False)
