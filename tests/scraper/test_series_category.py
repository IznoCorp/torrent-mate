"""Each series goes to its category, whichever provider matched it and however it was identified.

``series_categories/corpus.json`` holds what TVDB and TMDB really answered for known series, and
``tvdb_genres.json`` TVDB's own list of genres. Every scrape here runs the scraper's real path over them.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata import _tmdb_parsers, _tvdb_parsers
from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails, SeasonDetails
from personalscraper.conf import ids as CID
from personalscraper.conf.classifier import classify_from_nfo
from personalscraper.conf.loader import load_config_dir
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import NoFiledRecords
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper._tvdb_convert import _tvdb_series_to_show_data
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.scraper.series_category import GenreAnswer, doubt_of
from tests._destruction_journal import RecordingJournal

_RECORDED = Path(__file__).parents[1] / "fixtures" / "series_categories"
_CORPUS: list[dict[str, Any]] = json.loads((_RECORDED / "corpus.json").read_text(encoding="utf-8"))
_BY_TITLE = {row["title"]: row for row in _CORPUS}
_TITLES = sorted(_BY_TITLE)


def _tvdb(row: dict[str, Any], **changes: Any) -> MediaDetails:
    """Read a row's recorded TVDB answer as the client does.

    Args:
        row: The corpus row.
        **changes: Fields of the recorded answer given another value.

    Returns:
        The details.
    """
    return _tvdb_parsers.parse_media_details({**row["tvdb"], **changes}, "tvdb")


def _tmdb(row: dict[str, Any], **changes: Any) -> MediaDetails:
    """Read a row's recorded TMDB answer as the client does.

    Args:
        row: The corpus row.
        **changes: Fields of the recorded answer given another value.

    Returns:
        The details.
    """
    return _tmdb_parsers.parse_media_details({**row["tmdb"], **changes}, "tmdb")


@pytest.fixture
def installed(test_config: Config) -> Config:
    """The configuration as it is installed: no rule on a genre's name, which would hide what the ids say.

    Args:
        test_config: The synthetic configuration, whose rules read the genres' names.

    Returns:
        The configuration without them.
    """
    mapping = test_config.genre_mapping
    return test_config.model_copy(
        update={
            "category_rules": [],
            "genre_mapping": mapping.model_copy(update={"tvdb": {**mapping.tvdb, 27: CID.TV_SHOWS_ANIMATION}}),
            "anime_rule": test_config.anime_rule.model_copy(update={"maps_to": CID.TV_SHOWS_ANIMATION}),
        }
    )


@pytest.fixture
def scraper(installed: Config, mock_registry: MagicMock) -> Scraper:
    """A scraper with a configuration and two clients that answer from the corpus.

    Args:
        installed: The configuration.
        mock_registry: The clients.

    Returns:
        The scraper.
    """
    made = Scraper(
        MagicMock(),
        NamingPatterns(),
        event_bus=EventBus(),
        registry=mock_registry,
        config=installed,
        journal=RecordingJournal(),
        filings=NoFiledRecords(),
    )
    for name, method in (("tvdb", "get_series_episodes"), ("tmdb", "get_tv_season")):
        season = SeasonDetails(name, "1", 1, [EpisodeInfo(1, "One", season_number=1)])
        getattr(mock_registry.get(name), method).return_value = season
    return made


def _answers(scraper: Scraper, tvdb: MediaDetails | Exception, tmdb: MediaDetails | Exception) -> None:
    """Set what the two providers answer.

    Args:
        scraper: The scraper.
        tvdb: TVDB's answer, or the error it raises.
        tmdb: TMDB's.
    """
    for client, method, said in (("tvdb", "get_series", tvdb), ("tmdb", "get_tv", tmdb)):
        call = getattr(scraper._registry.get(client), method)
        call.side_effect = said if isinstance(said, Exception) else None
        call.return_value = None if isinstance(said, Exception) else said


def _staged(tmp_path: Path, title: str) -> Path:
    """Stage one episode of a series.

    Args:
        tmp_path: The test's directory.
        title: The series.

    Returns:
        Its folder.
    """
    folder = tmp_path / title.replace(":", "").replace("/", " ")
    folder.mkdir()
    (folder / "Release.S01E01.1080p.mkv").write_bytes(b"video")
    return folder


def _scrape(scraper: Scraper, folder: Path, provider: str, provider_id: int, *, by_hand: bool) -> ScrapeResult:
    """Scrape a folder, its identity found by the application or given by a person.

    Args:
        scraper: The scraper.
        folder: The folder.
        provider: The provider that names it.
        provider_id: Its id there.
        by_hand: A person chose the identity: also the path of a correction and of a relaunch.

    Returns:
        The scrape's result.
    """
    with patch("personalscraper.scraper.artwork.ArtworkDownloader.download_image", return_value=False):
        if by_hand:
            result = scraper.scrape_tvshow_forced(folder, provider, provider_id)
        else:
            match = MatchResult(
                api_id=provider_id, api_title=folder.name, api_year=None, confidence=1.0, source=provider
            )
            with patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed", return_value=(match, [])
            ):
                result = scraper.scrape_tvshow(folder)
    assert result.action == "scraped", result.error
    return result


def _codes(result: ScrapeResult) -> list[str]:
    """List the codes a scrape says.

    Args:
        result: The scrape's result.

    Returns:
        The codes.
    """
    return [str(reason.code) for reason in result.reasons]


@pytest.mark.parametrize("by_hand", [False, True], ids=["found", "chosen"])
@pytest.mark.parametrize("provider", ["tvdb", "tmdb"])
@pytest.mark.parametrize("title", _TITLES)
def test_a_known_series_goes_to_its_category(
    scraper: Scraper, tmp_path: Path, title: str, provider: str, by_hand: bool
) -> None:
    """The category is the series' own, whichever provider named it, and its sheet tells the filing the same.

    Design: docs/reference/scraping.md#the-category-of-a-series
    Contract: The category is the series' own, whichever provider named it, and its sheet tells the filing the same.
    """
    row = _BY_TITLE[title]
    _answers(scraper, _tvdb(row), _tmdb(row))

    result = _scrape(scraper, _staged(tmp_path, title), provider, row[provider]["id"], by_hand=by_hand)

    assert result.category_id == row["category"]
    assert "step.scrape.category_defaulted" not in _codes(result)
    assert scraper.config is not None
    sheet = result.media_path / "tvshow.nfo"
    assert classify_from_nfo(scraper.config, sheet, media_type="tvshow")[0] == row["category"]


def test_the_corpus_covers_every_category_of_a_series() -> None:
    """The corpus holds at least three series of each category."""
    held = [row["category"] for row in _CORPUS]
    for category in (
        CID.TV_SHOWS_ANIMATION,
        CID.TV_SHOWS_DOCUMENTARY,
        CID.TV_PROGRAMS,
        CID.TV_SHOWS,
    ):
        assert held.count(category) >= 3, category


@pytest.mark.parametrize(
    ("genre", "category"),
    [
        ("Anime", CID.TV_SHOWS_ANIMATION),
        ("Animation", CID.TV_SHOWS_ANIMATION),
        ("Documentary", CID.TV_SHOWS_DOCUMENTARY),
        ("Reality", CID.TV_PROGRAMS),
        ("News", CID.TV_PROGRAMS),
        ("Game Show", CID.TV_PROGRAMS),
        ("Talk Show", CID.TV_PROGRAMS),
        ("Awards Show", CID.TV_PROGRAMS),
        ("Fantasy", None),
        ("Family", None),
        ("Drama", None),
    ],
)
def test_the_seeded_table_numbers_the_genres_as_tvdb_does(genre: str, category: str | None) -> None:
    """Each genre id of ``config.example/`` is the one TVDB's own list gives that genre."""
    listed = {one["name"]: one["id"] for one in json.loads((_RECORDED / "tvdb_genres.json").read_text("utf-8"))}
    table = load_config_dir(Path(__file__).parents[2] / "config.example").genre_mapping.tvdb

    assert table.get(listed[genre]) == category


def _untold(details: MediaDetails) -> MediaDetails:
    """The same answer without its genres.

    Args:
        details: The answer.

    Returns:
        The answer, no genre named.
    """
    return replace(details, genres=[], genre_ids=[])


@pytest.mark.parametrize("asked", ["tvdb", "tmdb"])
def test_missing_genres_are_asked_of_the_other_provider(scraper: Scraper, tmp_path: Path, asked: str) -> None:
    """A documentary its own provider gives no genre for is filed by what the other one says.

    Design: docs/reference/scraping.md#the-category-of-a-series
    Contract: A documentary its own provider gives no genre for is filed by what the other one says.
    """
    row = _BY_TITLE["Planet Earth II"]
    tvdb, tmdb = _tvdb(row), _tmdb(row)
    scraper._registry.get("tmdb").get_external_ids.return_value = _tmdb_parsers.parse_external_ids(
        row["tmdb"]["external_ids"]
    )
    _answers(scraper, _untold(tvdb) if asked == "tvdb" else tvdb, _untold(tmdb) if asked == "tmdb" else tmdb)

    result = _scrape(scraper, _staged(tmp_path, "Planet Earth II"), asked, row[asked]["id"], by_hand=False)

    assert result.category_id == CID.TV_SHOWS_DOCUMENTARY
    assert "step.scrape.category_defaulted" not in _codes(result)


def test_an_animation_of_no_known_country_asks_nobody(scraper: Scraper, tmp_path: Path) -> None:
    """Anime and cartoon are one category: the country decides nothing, the other provider is not asked."""
    row = _BY_TITLE["Cowboy Bebop"]
    bare = _tvdb(row, originalCountry=None, genres=[{"id": 17, "name": "Animation"}])
    _answers(scraper, bare, RuntimeError("never asked"))

    result = _scrape(scraper, _staged(tmp_path, "Cowboy Bebop"), "tvdb", row["tvdb"]["id"], by_hand=True)

    assert result.category_id == CID.TV_SHOWS_ANIMATION
    scraper._registry.get("tmdb").get_tv.assert_not_called()


@pytest.mark.parametrize("maps_to", [CID.ANIME, CID.TV_SHOWS_ANIMATION])
def test_a_western_cartoon_is_in_no_doubt(installed: Config, maps_to: str) -> None:
    """A country outside the rule's contradicts nothing, whichever of the two categories the rule names."""
    config = installed.model_copy(update={"anime_rule": installed.anime_rule.model_copy(update={"maps_to": maps_to})})

    assert doubt_of(config, GenreAnswer("tvdb", ("Animation",), (17,), ("US",))) is None


def test_genres_that_contradict_each_other_are_settled_by_the_other_provider(scraper: Scraper, tmp_path: Path) -> None:
    """A series TVDB calls a documentary and reality TV is what TMDB, clearer, says it is.

    Design: docs/reference/scraping.md#the-category-of-a-series
    Contract: A series TVDB calls a documentary and reality TV is what TMDB, clearer, says it is.
    """
    row = _BY_TITLE["Planet Earth II"]
    both = [{"id": 3, "name": "Reality"}, {"id": 13, "name": "Documentary"}]
    game = [{"id": 10764, "name": "Reality"}]
    _answers(scraper, _tvdb(row, genres=both), _tmdb(row, genres=game))

    result = _scrape(scraper, _staged(tmp_path, "Planet Earth II"), "tvdb", row["tvdb"]["id"], by_hand=False)

    assert result.category_id == CID.TV_PROGRAMS


@pytest.mark.parametrize("down", [False, True], ids=["no-genre-there", "does-not-answer"])
def test_a_default_category_is_said(scraper: Scraper, tmp_path: Path, down: bool) -> None:
    """No genre at either provider: the default category is taken, and the scrape says so.

    Design: docs/reference/scraping.md#the-category-of-a-series
    Contract: No genre at either provider: the default category is taken, and the scrape says so.
    """
    row = _BY_TITLE["Planet Earth II"]
    _answers(scraper, _untold(_tvdb(row)), RuntimeError("TMDB down") if down else _untold(_tmdb(row)))

    result = _scrape(scraper, _staged(tmp_path, "Planet Earth II"), "tvdb", row["tvdb"]["id"], by_hand=False)

    assert result.category_id == CID.TV_SHOWS
    said = [reason for reason in result.reasons if str(reason.code) == "step.scrape.category_defaulted"]
    assert scraper.config is not None
    assert [reason.params["folder"] for reason in said] == [scraper.config.category(CID.TV_SHOWS).folder_name]


def test_a_drama_takes_the_default_category_in_silence(scraper: Scraper, tmp_path: Path) -> None:
    """Genres none of which names a category are an answer: nobody else is asked, and nothing is said.

    Design: docs/reference/scraping.md#the-category-of-a-series
    Contract: Genres none of which names a category are an answer: nobody else is asked, and nothing is said.
    """
    row = _BY_TITLE["Breaking Bad"]
    _answers(scraper, _tvdb(row), _tmdb(row))

    result = _scrape(scraper, _staged(tmp_path, "Breaking Bad"), "tvdb", row["tvdb"]["id"], by_hand=False)

    assert result.category_id == CID.TV_SHOWS
    assert "step.scrape.category_defaulted" not in _codes(result)


def test_a_made_abroad_anime_is_told_by_the_country_tvdb_gives(scraper: Scraper, tmp_path: Path) -> None:
    """TVDB's « Anime » on an American series is in doubt for its country alone, and TMDB settles it."""
    row = _BY_TITLE["Castlevania"]
    tagged = _tvdb(row, originalCountry="usa", genres=[{"id": 17, "name": "Animation"}, {"id": 27, "name": "Anime"}])
    assert _tvdb_series_to_show_data(tagged, row["tvdb"]["id"])["origin_country"] == ["US"]
    _answers(scraper, tagged, _tmdb(row))

    result = _scrape(scraper, _staged(tmp_path, "Castlevania"), "tvdb", row["tvdb"]["id"], by_hand=True)

    assert result.category_id == CID.TV_SHOWS_ANIMATION


def _named(sheet: Path, category: str) -> None:
    """Write a category in a sheet.

    Args:
        sheet: The sheet.
        category: The category.
    """
    tree = ET.parse(sheet)
    named = tree.getroot().find("category")
    assert named is not None
    named.text = category
    tree.write(sheet, encoding="unicode")


@pytest.mark.parametrize("own", [True, False], ids=["the-application's", "a-person's"])
def test_a_rescrape_corrects_the_category_it_wrote_and_keeps_a_persons(
    installed: Config, scraper: Scraper, tmp_path: Path, own: bool
) -> None:
    """A category an earlier scrape found wrong is found again; one a person wrote is theirs.

    Design: docs/reference/scraping.md#the-category-of-a-series
    Contract: A category an earlier scrape found wrong is found again; one a person wrote is theirs.
    """
    installed.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(installed.app_db_path)
    row = _BY_TITLE["Cowboy Bebop"]
    _answers(scraper, _tvdb(row), _tmdb(row))
    first = _scrape(scraper, _staged(tmp_path, "Cowboy Bebop"), "tvdb", row["tvdb"]["id"], by_hand=True)
    sheet = first.media_path / "tvshow.nfo"
    _named(sheet, CID.TV_SHOWS)

    if own:
        scraper._written.note(sheet)

    again = _scrape(scraper, first.media_path, "tvdb", row["tvdb"]["id"], by_hand=True)

    assert again.category_id == (CID.TV_SHOWS_ANIMATION if own else CID.TV_SHOWS)


@pytest.mark.parametrize("by_hand", [False, True], ids=["found", "chosen"])
def test_a_category_a_person_wrote_outlives_every_rescrape(
    installed: Config, scraper: Scraper, tmp_path: Path, by_hand: bool
) -> None:
    """Written once in the sheet, it stays theirs though each rescrape writes the sheet again.

    Design: docs/reference/scraping.md#the-category-of-a-series
    Contract: Written once in the sheet, it stays theirs though each rescrape writes the sheet again.
    """
    installed.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(installed.app_db_path)
    row = _BY_TITLE["Cowboy Bebop"]
    _answers(scraper, _tvdb(row), _tmdb(row))
    provider_id = row["tvdb"]["id"]
    folder = _scrape(scraper, _staged(tmp_path, "Cowboy Bebop"), "tvdb", provider_id, by_hand=True).media_path
    sheet = folder / "tvshow.nfo"
    _named(sheet, CID.TV_SHOWS)
    assert not scraper._written.wrote(sheet)

    for number in range(1, 4):
        if not by_hand:
            # A sheet found drifted is set aside and written again: the category it held must not go with it.
            episode = folder / "Saison 01" / f"S01E0{number} - One.mkv"
            episode.parent.mkdir(exist_ok=True)
            episode.write_bytes(b"video")
        again = _scrape(scraper, folder, "tvdb", provider_id, by_hand=by_hand)
        assert again.category_id == CID.TV_SHOWS
        assert classify_from_nfo(installed, sheet, media_type="tvshow") == (CID.TV_SHOWS, "nfo_override")
        assert scraper._written.wrote(sheet)


@pytest.mark.parametrize(
    ("genres", "country", "category"),
    [
        (["Drama", "Anime"], None, CID.TV_SHOWS_ANIMATION),
        (["Animation"], "Japan", CID.TV_SHOWS_ANIMATION),
        (["Animation"], "JP", CID.TV_SHOWS_ANIMATION),
        (["Documentaire"], None, CID.TV_SHOWS_DOCUMENTARY),  # french-ok: TMDB's own genre name
        (["Reality"], None, CID.TV_PROGRAMS),
        (["Drama", "Fantasy"], None, CID.TV_SHOWS),
    ],
)
def test_a_sheet_that_names_no_category_is_read_by_its_genres(
    installed: Config, tmp_path: Path, genres: list[str], country: str | None, category: str
) -> None:
    """A show whose sheet holds genre names alone is not a plain series for want of their ids."""
    root = ET.Element("tvshow")
    for genre in genres:
        ET.SubElement(root, "genre").text = genre
    if country is not None:
        ET.SubElement(root, "country").text = country
    sheet = tmp_path / "tvshow.nfo"
    ET.ElementTree(root).write(sheet, encoding="unicode")

    assert classify_from_nfo(installed, sheet, media_type="tvshow")[0] == category
