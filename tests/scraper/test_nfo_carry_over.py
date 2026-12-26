"""A regenerated NFO keeps what the previous one held and the provider does not answer."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from personalscraper.scraper.nfo_carry_over import keep_what_nfo_held
from personalscraper.scraper.nfo_generator import NFOGenerator

_HELD = """<?xml version="1.0" encoding="UTF-8"?>
<movie>
    <title>Harbor Lights</title>
    <ratings>
        <rating name="themoviedb" default="true" max="10"><value>6.5</value><votes>12</votes></rating>
        <rating name="imdb" max="10"><value>7.1</value><votes>900</votes></rating>
    </ratings>
    <userrating>8</userrating>
    <plot>The old synopsis.</plot>
    <tagline>One light left.</tagline>
    <runtime>92</runtime>
    <thumb aspect="poster">https://image.invalid/old.jpg</thumb>
    <fanart><thumb>https://image.invalid/fan.jpg</thumb></fanart>
    <mpaa>12</mpaa>
    <playcount>2</playcount>
    <lastplayed>2031-02-03 20:00:00</lastplayed>
    <uniqueid type="imdb" default="true">tt9000001</uniqueid>
    <uniqueid type="tmdb">9101</uniqueid>
    <genre>Drame</genre>
    <category source="personalscraper">movies</category>
    <set><name>Harbor collection</name></set>
    <premiered>1995-09-09</premiered>
    <trailer>https://video.invalid/watch?v=abc</trailer>
    <actor><name>Ada Quill</name><role>The keeper</role></actor>
    <actor><name>Bo Lark</name></actor>
    <custom>Written by another tool</custom>
    <generator><appname>other</appname></generator>
</movie>
"""


def _answered(**over: object) -> str:
    """The NFO the generator writes of a provider that answers little.

    Args:
        over: The fields of the answer that differ.

    Returns:
        The NFO's text.
    """
    data = {
        "id": 9101,
        "title": "Harbor Lights",
        "overview": "The new synopsis.",
        "release_date": "1995-01-01",
        "genres": [{"name": "Thriller"}],
        "credits": {"cast": [{"name": "Ada Quill"}], "crew": []},
        **over,
    }
    return NFOGenerator().generate_movie_nfo(data, None)


def _kept(tmp_path: Path, held: str, xml: str) -> ET.Element:
    """Regenerate *xml* over *held*.

    Args:
        tmp_path: Pytest's directory.
        held: The NFO on disk.
        xml: The regenerated one.

    Returns:
        The root of what would be written.
    """
    path = tmp_path / "movie.nfo"
    path.write_text(held, encoding="utf-8")
    return ET.fromstring(keep_what_nfo_held(xml, path))


def test_nothing_the_previous_nfo_held_is_lost(tmp_path: Path) -> None:
    """The provider refreshes what it answers; every other element stays, the app's own signature aside."""
    root = _kept(tmp_path, _HELD, _answered())

    assert root.findtext("plot") == "The new synopsis."
    for tag, value in {
        "trailer": "https://video.invalid/watch?v=abc",
        "category": "movies",
        "tagline": "One light left.",
        "runtime": "92",
        "mpaa": "12",
        "playcount": "2",
        "lastplayed": "2031-02-03 20:00:00",
        "userrating": "8",
        "premiered": "1995-09-09",
        "set/name": "Harbor collection",
        "custom": "Written by another tool",
        "fanart/thumb": "https://image.invalid/fan.jpg",
        "thumb": "https://image.invalid/old.jpg",
    }.items():
        assert root.findtext(tag) == value, tag
    assert [g.text for g in root.findall("genre")] == ["Thriller", "Drame"]
    assert {u.get("type"): u.text for u in root.findall("uniqueid")} == {"imdb": "tt9000001", "tmdb": "9101"}
    assert {r.get("name"): r.findtext("value") for r in root.iter("rating")}["imdb"] == "7.1"
    assert root.findtext("generator/appname") == "personalscraper"
    for single in ("trailer", "category", "runtime", "plot", "premiered", "playcount"):
        assert len(root.findall(single)) == 1, single


def test_an_actor_keeps_its_role_and_one_no_longer_listed_stays(tmp_path: Path) -> None:
    """A provider that answers a name alone says nothing against the role, nor against the other actor."""
    root = _kept(tmp_path, _HELD, _answered())

    actors = {a.findtext("name"): a.findtext("role") or "" for a in root.findall("actor")}
    assert actors == {"Ada Quill": "The keeper", "Bo Lark": ""}


def test_what_the_provider_answers_refreshes_the_previous_value(tmp_path: Path) -> None:
    """A figure answered replaces the one held, and is written once."""
    root = _kept(tmp_path, _HELD, _answered(runtime=101, release_date="1995-09-10"))

    assert [r.text for r in root.findall("runtime")] == ["101"]
    assert root.findtext("premiered") == "1995-09-10"


def test_an_nfo_of_another_medium_gives_its_category_alone(tmp_path: Path) -> None:
    """Rescraped to another film: the first one's trailer would be a lie; where the folder is filed stays."""
    root = _kept(
        tmp_path,
        _HELD.replace("9101", "7").replace("tt9000001", "tt7"),
        _answered(external_ids={"imdb_id": "tt9000001"}),
    )

    assert not root.findtext("trailer")
    assert not root.findtext("tagline")
    assert root.findtext("category") == "movies"


def test_one_id_corrected_is_still_the_same_medium(tmp_path: Path) -> None:
    """The provider answers another IMDb id beside the same TMDB one: nothing held is lost for it."""
    root = _kept(tmp_path, _HELD, _answered(external_ids={"imdb_id": "tt9000002"}))

    assert root.findtext("trailer") == "https://video.invalid/watch?v=abc"
    assert {u.get("type"): u.text for u in root.findall("uniqueid")}["imdb"] == "tt9000002"


@pytest.mark.parametrize("held", ["", "not xml", "<movie><title>cut"])
def test_an_nfo_that_is_not_xml_is_repaired(tmp_path: Path, held: str) -> None:
    """What a repair is for: nothing can be read of it, the regenerated one is written as it is."""
    path = tmp_path / "movie.nfo"
    path.write_text(held)

    assert keep_what_nfo_held(_answered(), path) == _answered()


def test_an_nfo_that_cannot_be_read_is_not_written_over(tmp_path: Path) -> None:
    """What it holds is unknown: the error rises before anything is written."""
    path = tmp_path / "movie.nfo"
    path.mkdir()

    with pytest.raises(OSError):
        keep_what_nfo_held(_answered(), path)


def test_a_second_rescrape_changes_nothing(tmp_path: Path) -> None:
    """Carrying over is stable: the lists do not grow at each rescrape."""
    path = tmp_path / "movie.nfo"
    path.write_text(_HELD, encoding="utf-8")
    first = keep_what_nfo_held(_answered(), path)
    path.write_text(first, encoding="utf-8")

    assert keep_what_nfo_held(_answered(), path) == first
