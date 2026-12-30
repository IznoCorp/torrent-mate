"""A poster in the medium's own language first: a French one for a French film, an American one for an American film.

The network is never reached: the providers are stubbed as they answer, their language codes included.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import ArtworkItem, MediaDetails, SeasonInfo
from personalscraper.conf.models.scraper import ScraperConfig
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.naming_patterns import PATTERNS
from personalscraper.reports.reasons import MissingPart
from personalscraper.scraper import missing_images
from personalscraper.scraper._movie_convert import _coerce_to_movie_data, _coerce_to_show_data
from personalscraper.scraper._tvdb_convert import _tvdb_series_to_show_data
from personalscraper.scraper.artwork import ArtworkDownloader, poster_to_file
from tests._destruction_journal import RecordingJournal
from tests._images import jpeg


def _image(name: str, language: str | None, vote: float = 0.0, kind: Any = "poster", season: int | None = None) -> Any:
    """An image as a client gives it: no language is an empty text.

    Args:
        name: Its name.
        language: The provider's code.
        vote: Its vote.
        kind: What it shows.
        season: Its season.

    Returns:
        It.
    """
    return ArtworkItem(
        url=f"https://i.test/{name}", type=kind, language=language or "", vote_average=vote, season=season
    )


@pytest.fixture(autouse=True)
def _decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have every image decode, where ``ffmpeg`` is not installed too."""
    monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *asked: True)


class _Web:
    """The images' server, which has every one."""

    def __init__(self) -> None:
        """Nothing is asked yet."""
        self.asked: list[str] = []

    def get(self, url: str, timeout: int) -> SimpleNamespace:
        """Give an upright image, or a wide one for a background."""
        self.asked.append(url.rsplit("/", 1)[-1])
        return SimpleNamespace(content=jpeg(size=(16, 8)) if "wide" in url else jpeg(), raise_for_status=lambda: None)


def _provider(name: str, *images: ArtworkItem) -> MagicMock:
    """A provider's client.

    Args:
        name: Its name.
        *images: All it lists.

    Returns:
        It.
    """
    client = MagicMock(provider_name=name)
    client.get_artwork_urls.return_value = list(images)
    client.find_movie_id.return_value = "99"
    return client


def _downloader(*providers: MagicMock, language: str | None = None) -> tuple[ArtworkDownloader, _Web]:
    """The downloader of the settings, over the stubs.

    Args:
        *providers: The settings' providers, in order.
        language: The value of ``scraper.artwork_language``; ``None`` for its default.

    Returns:
        It, and the images' server.
    """
    registry = MagicMock()
    registry.providers_for.return_value = list(providers)
    registry.get.side_effect = {one.provider_name: one for one in providers}.__getitem__
    held = ScraperConfig() if language is None else ScraperConfig(artwork_language=language)
    downloader = ArtworkDownloader(
        artwork_language=held.artwork_language, registry=registry, journal=RecordingJournal()
    )
    web = _Web()
    downloader._session = web  # type: ignore[assignment]
    return downloader, web


def _film(language: str | None, *carried: ArtworkItem) -> dict[str, Any]:
    """A film's details, as TMDB's client gives them.

    Args:
        language: Its original language, as the client says it.
        *carried: The images a details read lists: French, English and textless ones alone.

    Returns:
        Them, in the shape the images are chosen from.
    """
    details = MediaDetails(
        provider="tmdb", provider_id="7", title="Film", original_language=language, images=list(carried)
    )
    return _coerce_to_movie_data(details)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A medium's empty folder."""
    made = tmp_path / "Film (2020)"
    made.mkdir()
    return made


_CARRIED = (_image("none", None, 9), _image("en", "en", 8), _image("fr", "fr", 3), _image("fr-best", "fr", 5))


@pytest.mark.parametrize(
    ("original", "taken"),
    [("fr", "fr-best"), ("en", "en"), ("lt", "en"), (None, "en"), ("xx", "en")],
    ids=["french", "american", "no-poster-in-its-language", "unknown", "wordless"],
)
def test_a_film_s_poster_is_in_its_own_language(folder: Path, original: str | None, taken: str) -> None:
    """The best voted in its language; with none in it, or no language said, the order of before: English first.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a poster in the medium's own language comes first.
    """
    downloader, web = _downloader(_provider("tmdb", *_CARRIED), _provider("tvdb"))

    downloader.download_movie_artwork(_film(original, *_CARRIED), folder, PATTERNS, only=MissingPart.POSTER)

    assert web.asked == [taken]


@pytest.mark.parametrize(
    ("original", "listed"),
    [("ja", "ja"), ("cn", "zh"), ("no", "nb"), ("sv", "swe"), ("ko", "kor")],
    ids=["japanese", "cantonese", "norwegian", "tvdb-swedish", "tvdb-korean"],
)
def test_a_language_the_details_do_not_carry_is_asked_for(folder: Path, original: str, listed: str) -> None:
    """The English poster at hand is not settled for: the provider's whole list has the film's, whatever its code."""
    providers = _provider("tmdb", *_CARRIED), _provider("tvdb", _image("own", listed))

    downloader, web = _downloader(*providers)
    downloader.download_movie_artwork(_film(original, *_CARRIED), folder, PATTERNS, only=MissingPart.POSTER)

    assert web.asked == ["own"]


def test_the_provider_asked_first_gives_the_poster_of_its_language(folder: Path) -> None:
    """The second one is not asked once the first has it, nor any for a film whose details carry it."""
    tmdb, tvdb = _provider("tmdb", _image("ko", "ko")), _provider("tvdb", _image("other-ko", "kor", 99))
    downloader, web = _downloader(tmdb, tvdb)

    downloader.download_movie_artwork(_film("ko", *_CARRIED), folder, PATTERNS, only=MissingPart.POSTER)

    assert (web.asked, tvdb.get_artwork_urls.called) == (["ko"], False)


def test_a_background_does_not_follow_the_film_s_language(folder: Path) -> None:
    """The ruling is of posters: a background is taken as before."""
    wide = (_image("wide-ja", "ja", 9, "backdrop"), _image("wide-none", None, 1, "backdrop"))
    downloader, web = _downloader(_provider("tmdb", *wide))

    downloader.download_movie_artwork(_film("ja", *wide), folder, PATTERNS, only=MissingPart.LANDSCAPE)

    assert web.asked == ["wide-none"]


def test_a_language_set_by_hand_is_every_film_s(folder: Path) -> None:
    """« en », which the overlays hold, goes on meaning English for a French film."""
    downloader, web = _downloader(_provider("tmdb", *_CARRIED), language="en")

    downloader.download_movie_artwork(_film("fr", *_CARRIED), folder, PATTERNS, only=MissingPart.POSTER)

    assert web.asked == ["en"]


def _show(language: str) -> MediaDetails:
    """A show of two seasons, whose picks are English."""
    seasons = [SeasonInfo(season_number=n, episode_count=1, poster_url=f"https://i.test/pick-{n}") for n in (1, 2)]
    return MediaDetails(
        provider="tvdb", provider_id="5", title="Show", original_language=language, seasons=seasons, images=[]
    )


def test_a_show_and_its_seasons_are_in_the_show_s_language(folder: Path) -> None:
    """TVDB's picks were in English: a season with a poster in the show's language takes it, one with none its pick."""
    tvdb = _provider(
        "tvdb",
        _image("show-en", "eng"),
        _image("show-fr", "fra"),
        _image("s1-en", "eng", 5, "season_poster", 1),
        _image("s1-fr", "fra", 1, "season_poster", 1),
        _image("s2-en", "eng", 5, "season_poster", 2),
    )
    for number in (1, 2):
        (folder / f"Saison {number:02d}").mkdir()
    downloader, web = _downloader(tvdb)

    details = _tvdb_series_to_show_data(_show("fr"), 5, tvdb)
    for part in (MissingPart.POSTER, MissingPart.SEASON_POSTER):
        downloader.download_tvshow_artwork(details, folder, PATTERNS, only=part)

    assert web.asked == ["show-fr", "s1-fr", "pick-2"]


@pytest.mark.parametrize("answers", [True, False], ids=["answers", "does-not"])
def test_a_show_known_at_tmdb_alone_asks_it_for_the_season_s(folder: Path, answers: bool) -> None:
    """TMDB's details name one poster a season, in the interface's language; when its list fails, that one is taken."""
    tmdb = _provider("tmdb")
    tmdb.get_season_posters.return_value = [_image("s1-en", "en", 1, "season_poster", 1)]
    tmdb.get_season_posters.side_effect = None if answers else ConnectionError("away")
    (folder / "Saison 01").mkdir()
    downloader, web = _downloader(tmdb)

    downloader.download_tvshow_artwork(
        _coerce_to_show_data(_show("en")), folder, PATTERNS, only=MissingPart.SEASON_POSTER
    )

    tmdb.get_season_posters.assert_called_once_with("5", 1)
    assert web.asked == (["s1-en"] if answers else ["pick-1"])


def test_a_poster_in_place_stays_whatever_its_language(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """« Posters already in place do not move »: neither a scrape nor the pass over what is missing touches one."""
    held = {name: jpeg(shade) for name, shade in (("Film-poster.jpg", 40), ("fanart.jpg", 60))}
    for name, content in held.items():
        (folder / name).write_bytes(content)
    (folder / "Film.nfo").write_text('<movie><uniqueid type="tmdb">7</uniqueid></movie>', encoding="utf-8")
    downloader, web = _downloader(_provider("tmdb", _image("fr", "fr")))
    monkeypatch.setattr(missing_images, "ArtworkDownloader", lambda **_: downloader)
    monkeypatch.setattr(missing_images, "assert_all_within_sandbox", lambda config, *paths: None)
    registry = MagicMock()
    registry.get.return_value.get_movie.return_value = MediaDetails(
        provider="tmdb", provider_id="7", title="Film", original_language="fr", images=[_image("fr", "fr")]
    )

    downloader.download_movie_artwork(_film("fr", _image("fr", "fr")), folder, PATTERNS)
    said = missing_images.repair_missing_image(
        folder, MissingPart.POSTER, config=MagicMock(), registry=registry, journal=RecordingJournal()
    )

    assert (said, web.asked) == (None, [])
    assert {name: (folder / name).read_bytes() for name in held} == held
    assert image_state(folder / "Film-poster.jpg") is ImageState.REAL


def test_the_medium_is_asked_by_its_kind(folder: Path) -> None:
    """The whole list is asked once for a film's two images, as a film's."""
    tmdb = _provider("tmdb", _image("ja", "ja"), _image("wide", None, 0, "backdrop"))
    downloader, web = _downloader(tmdb)

    downloader.download_movie_artwork(_film("ja"), folder, PATTERNS)

    assert (web.asked, tmdb.get_artwork_urls.call_count) == (["ja", "wide"], 1)
    tmdb.get_artwork_urls.assert_called_with("7", MediaType.MOVIE)


_FR, _EN = _image("fr.jpg", "fr", 5), _image("en.jpg", "en", 9)


@pytest.mark.parametrize(
    ("spoken", "setting", "listed", "chosen", "requests"),
    [
        ("fr", "original", (_EN, _FR), "fr.jpg", 0),
        ("en", "original", (_FR, _EN), "en.jpg", 0),
        ("ja", "original", (_FR, _EN, _image("ja.jpg", "ja", 1)), "ja.jpg", 1),
        ("ko", "original", (_FR, _EN), "en.jpg", 1),
        (None, "original", (_FR, _EN), "en.jpg", 0),
        ("ja", "fr", (_EN, _FR, _image("ja.jpg", "ja", 1)), "fr.jpg", 0),
    ],
)
def test_the_poster_of_a_medium_not_filed_yet_is_the_one_its_scrape_files(
    tmp_path: Path, spoken: str | None, setting: str, listed: tuple[Any, ...], chosen: str, requests: int
) -> None:
    """What the follow keeps is what the folder then holds, for one more request at most."""
    carried = [one for one in listed if one.language in ("fr", "en")]
    details = MediaDetails(
        provider="tmdb", provider_id="7", title="Invented", year=2000, images=carried, original_language=spoken
    )
    provider = _provider("tmdb", *listed)

    kept = poster_to_file(provider, details, "movie", artwork_language=setting)

    assert kept == f"https://i.test/{chosen}"
    assert provider.get_artwork_urls.call_count == requests
    downloader, web = _downloader(_provider("tmdb", *listed), language=setting)
    downloader.download_movie_artwork(_coerce_to_movie_data(details), tmp_path, PATTERNS)
    assert web.asked[0] == chosen
