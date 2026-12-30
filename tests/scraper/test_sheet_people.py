"""Who made a medium, its original title and its synopsis, from what the provider answered to the sheet beside it.

Since June, 190 of production's 202 new sheets named no actor and 96 of its 99 films no director, though the provider
had listed them (read on 2026-12-30).
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, create_autospec, patch

import pytest

from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata import _tmdb_parsers, _tvdb_parsers
from personalscraper.api.metadata._base import CastMember, MediaDetails
from personalscraper.api.metadata.registry._errors import UnknownProviderError
from personalscraper.api.metadata.tmdb import TMDBClient
from personalscraper.api.metadata.tvdb import TVDBClient
from personalscraper.maintenance.rescraper import _rescrape_item
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper._movie_convert import CAST_KEPT, _coerce_to_movie_data, _coerce_to_show_data
from personalscraper.scraper._tvdb_convert import fetch_show_data
from personalscraper.scraper.nfo_generator import NFOGenerator

_SAMPLES = Path(__file__).parents[2] / "docs" / "reference" / "_samples"


def _sample(name: str) -> dict[str, Any]:
    """Read an answer a provider really gave.

    Args:
        name: Its file.

    Returns:
        It.
    """
    answer: dict[str, Any] = json.loads((_SAMPLES / name).read_text(encoding="utf-8"))
    return answer


def _film(**facts: Any) -> ET.Element:
    """Write a film's sheet from its details.

    Args:
        **facts: The details, over « Fargo »'s.

    Returns:
        The sheet.
    """
    held: dict[str, Any] = {"provider": "tmdb", "provider_id": "275", "title": "Fargo", "year": 1996, **facts}
    return ET.fromstring(NFOGenerator().generate_movie_nfo(_coerce_to_movie_data(MediaDetails(**held))))


def _actors(sheet: ET.Element) -> list[tuple[str | None, str | None, str | None]]:
    """The actors of a sheet.

    Args:
        sheet: It.

    Returns:
        Each one's name, role and rank.
    """
    return [(one.findtext("name"), one.findtext("role"), one.findtext("order")) for one in sheet.findall("actor")]


def test_a_film_s_sheet_names_who_made_it() -> None:
    """« Fight Club » as TMDB really answered."""
    details = _tmdb_parsers.parse_media_details(_sample("tmdb/movie_details.json"), "tmdb")

    sheet = ET.fromstring(NFOGenerator().generate_movie_nfo(_coerce_to_movie_data(details)))

    assert _actors(sheet)[0] == ("Edward Norton", "Narrator", "0")
    assert ("Brad Pitt", "Tyler Durden", "1") in _actors(sheet)
    assert [one.text for one in sheet.findall("director")] == ["David Fincher"]
    assert sheet.findtext("originaltitle") == "Fight Club"
    assert (sheet.findtext("actor/thumb") or "").startswith("https://image.tmdb.org/t/p/original/")


def test_a_sheet_holds_the_first_actors_once_each_and_every_director() -> None:
    """TMDB lists the walk-ons too, TVDB a person once a role, and two brothers direct « Fargo »."""
    cast = [CastMember("Lead", "Hero"), CastMember("Lead", "Twin"), *(CastMember(f"Extra {n}") for n in range(90))]

    sheet = _film(cast=cast, directors=["Joel Coen", "Ethan Coen"])

    assert len(_actors(sheet)) == CAST_KEPT
    assert _actors(sheet)[:2] == [("Lead", "Hero", "0"), ("Extra 0", "", "1")]
    assert [one.text for one in sheet.findall("director")] == ["Joel Coen", "Ethan Coen"]


def test_a_film_no_provider_says_more_of_has_no_empty_line() -> None:
    """Nobody listed: no actor with no name, no director, no original title."""
    sheet = _film()

    assert not [one.tag for one in sheet if one.tag in ("actor", "director", "originaltitle")]


def test_tmdb_s_directors_are_all_read_once_in_an_order_of_ours() -> None:
    """The first alone was kept; TMDB returns them in another order from one read to the next."""
    raw = _sample("tmdb/movie_details.json")
    raw["credits"]["crew"] = [{"name": name, "job": "Director"} for name in ("Joel Coen", "Ethan Coen", "Joel Coen")]

    details = _tmdb_parsers.parse_media_details(raw, "tmdb")

    assert details.directors == ["Ethan Coen", "Joel Coen"]


def test_a_show_s_sheet_names_its_actors_whoever_lists_them() -> None:
    """« Breaking Bad » as TMDB really answered; its creator is not its director."""
    details = _tmdb_parsers.parse_media_details(_sample("tmdb/tv_details.json"), "tmdb")

    sheet = ET.fromstring(NFOGenerator().generate_tvshow_nfo(_coerce_to_show_data(details)))

    assert _actors(sheet)[0][:2] == ("Bryan Cranston", "Walter White")
    assert sheet.find("director") is None


def _tvdb(*, localized: bool) -> MagicMock:
    """TVDB, holding a show.

    Args:
        localized: Whether its synopsis is in the reader's language.

    Returns:
        It.
    """
    client = create_autospec(TVDBClient, instance=True)
    client.get_artwork_urls.return_value = []
    client.get_series.return_value = MediaDetails(
        provider="tvdb",
        provider_id="468023",
        title="Chats de gouttière",  # french-ok: the title TVDB gives in the reader's language
        default_title="Alley Cats",
        year=2026,
        overview="Outrageous misadventures.",
        overview_localized=localized,
        external_ids={"tmdb": "300480"},
        cast=[CastMember("Ricky Gervais", "Gus", "https://artworks.test/r.jpg")],
        directors=["Some One"],
    )
    return client


def test_a_show_read_at_tvdb_names_its_actors() -> None:
    """The conversion wrote an empty list over them."""
    data, _tmdb = fetch_show_data(
        "tvdb", 468023, _tvdb(localized=True), preferred_language="fr-FR", fallback_language="en-US"
    )

    sheet = ET.fromstring(NFOGenerator().generate_tvshow_nfo(data))

    assert _actors(sheet) == [("Ricky Gervais", "Gus", "0")]
    assert sheet.findtext("actor/thumb") == "https://artworks.test/r.jpg"
    assert [one.text for one in sheet.findall("director")] == ["Some One"]
    assert sheet.findtext("originaltitle") == "Alley Cats"


@pytest.mark.parametrize(
    ("localized", "answer", "synopsis", "asked"),
    [
        (False, "Des chats.", "Des chats.", 1),
        (False, None, "Outrageous misadventures.", 1),
        (False, ApiError("tmdb", 500, "down"), "Outrageous misadventures.", 1),
        (True, "Des chats.", "Outrageous misadventures.", 0),
    ],
    ids=["TMDB has it", "nobody has it", "TMDB is down", "TVDB has it"],
)
def test_a_synopsis_in_the_reader_s_language_is_taken_wherever_it_is(
    localized: bool, answer: str | ApiError | None, synopsis: str, asked: int
) -> None:
    """English only when nobody holds a French one, and one call more only then."""
    tmdb = create_autospec(TMDBClient, instance=True)
    tmdb.get_synopsis.side_effect = [answer]
    registry = MagicMock()
    registry.get.return_value = tmdb

    data, _tmdb = fetch_show_data(
        "tvdb",
        468023,
        _tvdb(localized=localized),
        preferred_language="fr-FR",
        fallback_language="en-US",
        registry=registry,
    )

    assert data["overview"] == synopsis
    assert [one.args for one in tmdb.get_synopsis.call_args_list] == [("300480", MediaType.TV)] * asked


def test_a_show_is_scraped_with_no_tmdb_configured() -> None:
    """The synopsis is a help, never a condition."""
    registry = MagicMock()
    registry.get.side_effect = UnknownProviderError("tmdb")

    data, _tmdb = fetch_show_data(
        "tvdb",
        468023,
        _tvdb(localized=False),
        preferred_language="fr-FR",
        fallback_language="en-US",
        registry=registry,
    )

    assert data["overview"] == "Outrageous misadventures."


def test_a_rescrape_fills_a_filed_sheet_that_names_nobody(tmp_path: Path) -> None:
    """The person's own act on one medium: its sheet, whole but for them, is written again."""
    folder = tmp_path / "Fight Club (1999)"
    folder.mkdir()
    (folder / "Fight Club.mkv").write_bytes(b"video")
    (folder / "Fight Club.nfo").write_text(
        "<movie><title>Fight Club</title><year>1999</year><plot>P</plot><genre>Drame</genre>"
        '<uniqueid type="imdb" default="true">tt0137523</uniqueid><uniqueid type="tmdb">550</uniqueid></movie>',
        encoding="utf-8",
    )
    tmdb = create_autospec(TMDBClient, instance=True)
    tmdb.get_movie.return_value = _tmdb_parsers.parse_media_details(_sample("tmdb/movie_details.json"), "tmdb")
    registry = MagicMock()
    registry.get.return_value = tmdb

    with patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None):
        done = _rescrape_item(
            media_dir=folder,
            media_type="movie",
            disk="Disk1",
            category="movies",
            title="Fight Club",
            year=1999,
            registry=registry,
            nfo_gen=NFOGenerator(),
            artwork_dl=MagicMock(),
            patterns=NamingPatterns(),
            only="nfo",
            interactive=False,
            dry_run=False,
            force=True,
        )

    assert done is not None
    assert done.errors == []
    sheet = ET.parse(folder / "Fight Club.nfo").getroot()
    assert _actors(sheet)[0][0] == "Edward Norton"
    assert (sheet.findtext("director"), sheet.findtext("originaltitle")) == ("David Fincher", "Fight Club")
    tmdb.get_movie.assert_called_once()


def test_tvdb_s_directors_are_all_read() -> None:
    """A show's record may name two."""
    raw = {
        "id": 1,
        "name": "S",
        "characters": [{"peopleType": "Director", "personName": name} for name in ("B", "A", "B")],
    }

    assert _tvdb_parsers.parse_media_details(raw, "tvdb").directors == ["A", "B"]


def test_a_film_s_sheet_says_the_day_it_came_out_and_where_it_was_made() -> None:
    """« Fight Club » said it came out on 1 January 1999, and held an empty line for each country."""
    details = _tmdb_parsers.parse_media_details(_sample("tmdb/movie_details.json"), "tmdb")

    sheet = ET.fromstring(NFOGenerator().generate_movie_nfo(_coerce_to_movie_data(details)))

    assert (sheet.findtext("premiered"), sheet.findtext("year")) == ("1999-10-15", "1999")
    assert [one.text for one in sheet.findall("country")] == ["Germany", "United States of America"]


def test_a_film_whose_day_or_country_nobody_names_says_the_year_alone() -> None:
    """No line is left empty."""
    sheet = _film(production_countries=["US"])

    assert (sheet.findtext("premiered"), sheet.find("country")) == ("1996-01-01", None)
