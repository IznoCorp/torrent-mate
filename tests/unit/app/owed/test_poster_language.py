"""The poster filed in another language while a provider was down: its own comes later, over that very file alone.

The real filing's downloader, the real pass and the real ``app.db``; the providers and the images' server are stubs.
"""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import ArtworkItem
from personalscraper.app.owed.poster_language import POSTER_LANGUAGE
from personalscraper.lock import FolderBusy
from personalscraper.naming_patterns import PATTERNS
from personalscraper.owed import OwedKindId
from personalscraper.scraper import missing_images
from personalscraper.scraper.artwork import ArtworkDownloader
from personalscraper.written_files import WrittenFiles
from tests._destruction_journal import RecordingJournal
from tests._images import jpeg

from .conftest import DAY, HOUR, Library

_ENGLISH = jpeg(size=(60, 90))
_FRENCH = jpeg(size=(62, 93))
_PERSON = jpeg(size=(64, 96))


class _World:
    """The providers, the images' server, and what a filing and a pass do with them.

    Attributes:
        library: The library.
        listed: The posters the second provider lists, by language; ``None`` when it does not answer.
        served: What the images' server gives, by address; what is not there is refused.
        asked: How many times the second provider was asked.
        down: Whether the first provider does not answer.
        details: The medium's details, the first provider's.
    """

    def __init__(self, library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
        """Stand every outside in.

        Args:
            library: The library.
            monkeypatch: Undoes it.
        """
        self.library = library
        library.store.owed.rows()  # opens ``app.db``, without which a filing notes nothing
        self.listed: list[str] | None = None
        self.served = {"en": _ENGLISH, "fr": _FRENCH, "wide": jpeg(size=(160, 90))}
        self.asked = 0
        self.down = False
        self.details: dict[str, Any] = {
            "id": 593,
            "title": "Solaris",
            "original_language": "fr",
            "images": {"posters": [_poster("en")], "backdrops": [{**_poster("wide"), "iso_639_1": "en"}]},
        }
        provider = MagicMock(provider_name="fanart")
        provider.get_artwork_urls.side_effect = self._answer
        provider.find_movie_id.return_value = "7"
        library.registry = MagicMock()
        library.registry.providers_for.return_value = [provider]
        monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *_asked: True)
        monkeypatch.setattr("requests.Session.get", lambda _session, url, timeout: self._serve(url))
        monkeypatch.setattr(missing_images, "canonical_details", self._read)

    def _read(self, *_args: object, **_named: object) -> dict[str, Any]:
        """The first provider's details."""
        if self.down:
            raise ConnectionError("503")
        return self.details

    def _answer(self, *_asked: object) -> list[ArtworkItem]:
        """The second provider's list."""
        self.asked += 1
        if self.listed is None:
            raise ConnectionError("503")
        return [ArtworkItem(url=f"https://i.test/{one}", type="poster", language=one) for one in self.listed]

    def _serve(self, url: str) -> SimpleNamespace:
        """The images' server."""
        import requests  # noqa: PLC0415 — its error alone

        name = url.rsplit("/", 1)[-1]
        if name not in self.served:
            raise requests.exceptions.HTTPError("404")
        return SimpleNamespace(content=self.served[name], raise_for_status=lambda: None)

    def file(self, folder: Path) -> None:
        """Download a film's images, as its filing does.

        Args:
            folder: Its folder.
        """
        self.details["title"] = folder.name
        self._downloader().download_movie_artwork(self.details, folder, PATTERNS)

    def file_show(self, folder: Path) -> None:
        """Download a show's images, as its filing does.

        Args:
            folder: Its folder.
        """
        self._downloader().download_tvshow_artwork(self.details, folder, PATTERNS)

    def _downloader(self) -> ArtworkDownloader:
        """The filing's downloader."""
        config = self.library.config
        return ArtworkDownloader(
            artwork_language=config.scraper.artwork_language,
            written=WrittenFiles(config.app_db_path),
            registry=self.library.registry,
            journal=RecordingJournal(),
        )

    def owed(self) -> list[str]:
        """The media owed a poster in their language."""
        return [row.medium for row in self.library.store.owed.rows() if row.kind == OwedKindId.POSTER_LANGUAGE]

    def retry(self) -> None:
        """Run a pass, on a clock past everything due."""
        import time  # noqa: PLC0415 — the filing notes on the real clock

        self.library.now = max(self.library.now, time.time()) + DAY
        self.library.work(POSTER_LANGUAGE).run()


def _poster(language: str) -> dict[str, Any]:
    """An image as the details carry it."""
    return {"file_path": f"https://i.test/{language}", "iso_639_1": language, "vote_average": 5.0}


@pytest.fixture
def world(library: Library, monkeypatch: pytest.MonkeyPatch) -> _World:
    """The stand-ins over an empty library."""
    return _World(library, monkeypatch)


@pytest.fixture
def filed(world: _World) -> Path:
    """The folder of a French film whose second provider was down as it was filed: its poster is English."""
    _item, folder = world.library.movie("Solaris", "593")
    world.file(folder)
    assert (folder / _name(folder)).read_bytes() == _ENGLISH
    return folder


def _name(folder: Path) -> str:
    """The name of a film's poster."""
    return PATTERNS.format("movie_poster", Title=folder.name)


def test_the_poster_in_the_medium_s_language_comes_once_the_provider_answers(world: _World, filed: Path) -> None:
    """Owed from the filing, asked again while the provider is down, then put in place and told to Plex."""
    assert world.owed() == ["movie:tmdb:593"]

    world.retry()
    assert (filed / _name(filed)).read_bytes() == _ENGLISH
    assert world.owed() == ["movie:tmdb:593"], "still down: still owed"
    assert world.library.plex == []

    world.listed = ["fr"]
    world.retry()

    assert (filed / _name(filed)).read_bytes() == _FRENCH
    assert world.owed() == []
    assert world.library.plex == ["Solaris"]
    assert WrittenFiles(world.library.config.app_db_path).wrote(filed / _name(filed))


def test_a_provider_that_is_down_is_not_taken_for_the_disk(world: _World, filed: Path) -> None:
    """The medium's own provider does not answer: the poster stays owed, with nothing said of the disk."""
    world.down, world.listed = True, ["fr"]

    world.retry()

    [row] = [row for row in world.library.store.owed.rows() if row.kind == OwedKindId.POSTER_LANGUAGE]
    assert row.cause == "failed"
    world.down = False
    world.retry()
    assert (filed / _name(filed)).read_bytes() == _FRENCH


def test_a_poster_a_person_chose_since_is_never_replaced(world: _World, filed: Path) -> None:
    """Another image in that place is a choice: nothing is owed any more."""
    (filed / _name(filed)).write_bytes(_PERSON)
    world.listed = ["fr"]

    world.retry()

    assert (filed / _name(filed)).read_bytes() == _PERSON
    assert world.owed() == []


def test_a_medium_no_provider_has_one_for_keeps_its_poster(world: _World, filed: Path) -> None:
    """Every provider answered, none in its language: the English one is right, and nothing is owed."""
    world.listed = ["en"]

    world.retry()

    assert (filed / _name(filed)).read_bytes() == _ENGLISH
    assert world.owed() == []


def test_a_poster_that_does_not_come_is_asked_again(world: _World, filed: Path) -> None:
    """Listed, but refused by the images' server: what is there stays until it comes."""
    world.listed, french = ["fr"], world.served.pop("fr")
    world.retry()
    assert (filed / _name(filed)).read_bytes() == _ENGLISH
    assert world.owed() == ["movie:tmdb:593"]

    world.served["fr"] = french
    world.library.now += HOUR
    world.retry()

    assert (filed / _name(filed)).read_bytes() == _FRENCH


def test_only_a_poster_filed_for_want_of_an_answer_is_owed(world: _World) -> None:
    """Not one in place before, nor one taken when every provider answered, nor one in the medium's language."""
    _item, held = world.library.movie("Held", "1")
    (held / _name(held)).write_bytes(_PERSON)
    world.file(held)
    world.listed = ["en"]
    _item, answered = world.library.movie("Answered", "2")
    world.file(answered)
    world.listed = None
    world.asked = 0
    world.details["images"]["posters"].append(_poster("fr"))
    _item, own = world.library.movie("Own", "3")
    world.file(own)

    assert world.owed() == []
    assert (held / _name(held)).read_bytes() == _PERSON
    assert (own / _name(own)).read_bytes() == _FRENCH
    assert world.asked == 0, "a poster in the medium's language asks nobody else"


def test_a_folder_in_use_waits_for_the_next_pass(world: _World, filed: Path) -> None:
    """Nothing is written beside a filing, and the poster stays owed."""
    world.listed = ["fr"]
    artwork = world._downloader()

    def busy() -> nullcontext[None]:
        raise FolderBusy("in use")

    artwork._holding = busy
    [row] = [row for row in world.library.store.owed.rows() if row.kind == OwedKindId.POSTER_LANGUAGE]
    import json  # noqa: PLC0415 — the row's own spelling

    noted = {name: tuple(one) for name, one in json.loads(row.progress or "{}").items()}
    with pytest.raises(FolderBusy):
        artwork.give_own_language(world.details, MediaType.MOVIE, filed, noted)
    assert (filed / _name(filed)).read_bytes() == _ENGLISH


def test_a_season_s_poster_comes_in_the_show_s_language_too(world: _World) -> None:
    """TMDB's list of a season's posters did not answer: the season's own comes later, its show's poster staying."""
    library = world.library
    item = library.index.item("Orbit", kind="show", tmdb="593", created=int(library.now))
    library.index.episodes(item, 1, [1], folder="series/Orbit/Saison 01")
    folder = library.root / "series" / "Orbit"
    (folder / "Saison 01").mkdir(parents=True)
    (folder / "tvshow.nfo").write_text('<tvshow><title>X</title><uniqueid type="tmdb">593</uniqueid></tvshow>')
    world.listed = []
    world.served["show"] = _PERSON
    world.details = {
        "id": 593,
        "name": "Orbit",
        "original_language": "fr",
        "images": {"posters": [{**_poster("fr"), "file_path": "https://i.test/show"}]},
        "seasons": [{"season_number": 1, "poster_path": "https://i.test/en"}],
    }
    tmdb = library.registry.get.return_value
    tmdb.get_season_posters.side_effect = ConnectionError("503")
    world.file_show(folder)
    assert (folder / "season01-poster.jpg").read_bytes() == _ENGLISH
    assert world.owed() == ["tvshow:tmdb:593"]

    tmdb.get_season_posters.side_effect = None
    tmdb.get_season_posters.return_value = [ArtworkItem(url="https://i.test/fr", type="poster", language="fr")]
    world.retry()

    assert (folder / "season01-poster.jpg").read_bytes() == _FRENCH
    assert (folder / "poster.jpg").read_bytes() == _PERSON
    assert world.owed() == []
