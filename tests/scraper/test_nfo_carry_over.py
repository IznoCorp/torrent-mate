"""A regenerated NFO keeps what the previous one held and the provider does not answer."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from personalscraper.api.metadata._tmdb_parsers import parse_media_details
from personalscraper.nfo_utils import episode_nfo_usable_or_unreadable
from personalscraper.scraper._movie_convert import _coerce_to_movie_data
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


def test_a_runtime_the_provider_does_not_know_stays(tmp_path: Path) -> None:
    """The typed answer holds ``None``: it was written « None » and taken for an answer."""
    typed = _coerce_to_movie_data(
        parse_media_details(
            {"id": 9101, "title": "Harbor Lights", "release_date": "1995-01-01", "runtime": None}, "tmdb"
        )
    )
    fresh = NFOGenerator().generate_movie_nfo(typed, None)

    assert ET.fromstring(fresh).findtext("runtime") == "0"
    assert _kept(tmp_path, _HELD, fresh).findtext("runtime") == "92"


def test_a_figure_an_older_version_wrote_none_for_is_not_held(tmp_path: Path) -> None:
    """« None » in a figure's element says nothing: it is not carried over the blank one."""
    root = _kept(tmp_path, _HELD.replace(">92<", ">None<"), _answered())

    assert root.findtext("runtime") == "0"


_OLD_STYLE = """<movie><title>{title}</title>{year}<tagline>Held.</tagline>{ids}
<trailer>https://video.invalid/old</trailer><playcount>1</playcount></movie>"""


@pytest.mark.parametrize(
    ("title", "year", "ids", "kept"),
    [
        # The ids of an NFO older than <uniqueid>: another film's, then this one's.
        ("Harbor Lights", "", "<id>tt7</id><tmdbid>7</tmdbid>", False),
        ("Harbor Lights", "", "<id>tt7</id><tmdbid>9101</tmdbid>", True),
        # No id in common: the year, then the titles.
        ("Harbor Lights", "<year>1954</year>", "", False),
        ("Las luces del puerto", "<year>1995</year>", "", True),
        ("Another Film", "", "", False),
        ("harbor lights (1995)", "", "<imdbid>tt9000001</imdbid>", True),
        ("", "", "<imdbid>tt9000001</imdbid>", False),
        ("", "", "", True),
    ],
)
def test_an_old_style_nfo_is_judged_by_all_it_says(tmp_path: Path, title: str, year: str, ids: str, kept: bool) -> None:
    """With no ``<uniqueid>`` in common, any NFO was taken for the same film's."""
    root = _kept(tmp_path, _OLD_STYLE.format(title=title, year=year, ids=ids), _answered())

    assert (root.findtext("trailer") or "") == ("https://video.invalid/old" if kept else "")
    assert root.findtext("playcount") == ("1" if kept else "0")
    assert root.findtext("tmdbid") in (None, "9101")


def _episode(number: int = 1, **over: object) -> str:
    """The NFO the generator writes of an episode at a rescrape: no synopsis, a TVDB id alone.

    Args:
        number: The episode's number.
        over: The fields that differ.

    Returns:
        The NFO's text.
    """
    data = {"name": "One", "showtitle": "The Quay", "tvdb_id": 101, "season_number": 1, "episode_number": number}
    return NFOGenerator().generate_episode_nfo({**data, **over}, None)


_EPISODE = """<episodedetails><title>{title}</title><showtitle>{show}</showtitle><season>1</season>
<episode>{number}</episode><plot>{plot}</plot><playcount>1</playcount>{ids}</episodedetails>"""


@pytest.mark.parametrize(
    ("title", "show", "ids", "kept"),
    [
        ("Uno", "The Quay (2031)", '<uniqueid type="tmdb">999</uniqueid>', True),
        ("One", "El muelle", '<uniqueid type="tmdb">999</uniqueid>', True),
        ("One", "", "", True),
        ("Other", "", "", True),
        ("Other", "", '<uniqueid type="tmdb">999</uniqueid>', False),
        ("Other", "Another Show", "", False),
    ],
)
def test_an_episode_of_another_show_gives_nothing(tmp_path: Path, title: str, show: str, ids: str, kept: bool) -> None:
    """The show moved from a TMDB identity to a TVDB one: no id in common says nothing of whose synopsis it is."""
    held = _EPISODE.format(title=title, show=show, number=1, plot="Held.", ids=ids)
    root = _kept(tmp_path, held, _episode())

    assert (root.findtext("plot") or "") == ("Held." if kept else "")
    assert ("999" in [u.text for u in root.findall("uniqueid")]) is (kept and "999" in ids)


def test_a_first_episode_called_pilot_ties_no_two_shows(tmp_path: Path) -> None:
    """Any show may call it so."""
    held = _EPISODE.format(title="Pilot", show="Another Show", number=1, plot="Held.", ids="")

    assert not _kept(tmp_path, held, _episode(name="Pilot")).findtext("plot")


def test_every_episode_of_a_double_file_stays(tmp_path: Path) -> None:
    """A Kodi multi-episode NFO holds one root for each: read as « not XML », both were lost."""
    path = tmp_path / "S01E01-E02 - One.nfo"
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        + _EPISODE.format(title="Old", show="The Quay", number=1, plot="First.", ids="")
        + _EPISODE.format(title="Two", show="The Quay", number=2, plot="Second.", ids="")
    )

    written = keep_what_nfo_held(_episode(), path)
    path.write_text(written, encoding="utf-8")

    assert episode_nfo_usable_or_unreadable(path)
    body = written.split("?>", 1)[1]
    said = [(e.findtext("title"), e.findtext("plot"), e.findtext("playcount")) for e in ET.fromstring(f"<n>{body}</n>")]
    assert said == [("One", "First.", "1"), ("Two", "Second.", "1")]
    assert keep_what_nfo_held(_episode(), path) == written


@pytest.mark.parametrize(
    "raw",
    [
        _HELD.split("?>", 1)[1].replace("One light left.", "One £ left.").encode("latin-1"),
        _HELD.replace("One light left.", "One £ left.").encode("utf-8")
        + b"\nhttps://provider.invalid/?tab=film&id=9101\n",
        _HELD.replace("One light left.", "One £ left.").replace("UTF-8", "UTF-16").encode("utf-16"),
    ],
    ids=["latin-1", "provider-address", "utf-16"],
)
def test_an_nfo_kodi_reads_is_read(tmp_path: Path, raw: bytes) -> None:
    """Latin-1 with no declaration, or the provider's address after the document: all it held was lost."""
    path = tmp_path / "movie.nfo"
    path.write_bytes(raw)

    root = ET.fromstring(keep_what_nfo_held(_answered(), path))

    assert root.findtext("tagline") == "One £ left."
    assert root.findtext("trailer") == "https://video.invalid/watch?v=abc"


def test_a_default_rating_written_false_takes_the_default_from_none(tmp_path: Path) -> None:
    """Kodi writes ``default="false"`` on the others: the file was left with no default rating."""
    held = _HELD.replace('<rating name="imdb" max', '<rating name="imdb" default="false" max')
    root = _kept(tmp_path, held, _answered(vote_average=6.6, vote_count=20))

    assert [r.get("name") for r in root.iter("rating") if r.get("default") == "true"] == ["themoviedb"]


def test_two_actors_of_one_name_keep_each_their_own_picture(tmp_path: Path) -> None:
    """Matched by name alone, the last one took both pictures."""
    actor = "<actor><name>Ada Quill</name><role>{role}</role><thumb>https://image.invalid/{role}.jpg</thumb></actor>"
    held = f"<movie><title>Harbor Lights</title>{actor.format(role='A')}{actor.format(role='B')}</movie>"
    cast = [{"name": "Ada Quill", "character": "B"}, {"name": "Ada Quill", "character": "C"}]
    root = _kept(tmp_path, held, _answered(credits={"cast": cast, "crew": []}))

    pictures = [(a.findtext("role"), a.findtext("thumb") or "") for a in root.findall("actor")]
    assert pictures == [("B", "https://image.invalid/B.jpg"), ("C", ""), ("A", "https://image.invalid/A.jpg")]
