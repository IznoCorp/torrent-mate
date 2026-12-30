"""Every reader that only asks « is this an episode's name? » answers the same past 999 as up to it.

One table over the readers that hold a marker of their own, asked the same names. Before, each stopped at three
digits: « S22E1089 » was no episode's, so the show was parked by the sort, a film's search kept its releases, and the
words before its number were taken for the release's language. Titles are invented.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire._filters import without_shows
from personalscraper.acquire.publication_sheet import SheetMedium, _names_another
from personalscraper.api.tracker._language import language_marks
from personalscraper.api.tracker._quality import after_title
from personalscraper.app.tunnels.model import TunnelKind
from personalscraper.app.tunnels.read_model import kind_named_by
from personalscraper.core.identity import MediaRef
from personalscraper.core.media_types import FileType
from personalscraper.core.track_titles import NOT_SAID, said_by_title
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper._subtitle_episodes import episodes_of_name
from personalscraper.scraper.existing_validator_drift import verify_tvshow_scrape_drift
from personalscraper.sorter.file_type import detect_dir_type

_FILM = SheetMedium(media_ref=MediaRef(tmdb_id=900001), title="Invented Orbit", category=None, film=True)


def _sorted_as_a_show(mark: str, folder: Path) -> bool:
    """Whether the sort files a folder holding one season's folder, and the episode in it, as a show."""
    season = folder / "Invented Orbit" / "Saison 22"
    season.mkdir(parents=True)
    (season / f"Invented.Orbit.{mark}.mkv").write_bytes(b"video")
    return detect_dir_type(season.parent) is FileType.TVSHOW


#: Each reader, and whether it reads the mark as an episode's.
_READERS: dict[str, Callable[[str, Path], bool]] = {
    "the sort": _sorted_as_a_show,
    "a film's search": lambda mark, _: (
        without_shows([SimpleNamespace(title=f"Invented.Orbit.{mark}.1080p")], ["Invented Orbit"]) == []
    ),
    "the publication": lambda mark, _: _names_another(f"Invented.Orbit.{mark}", _FILM),
    # Before the number, the title's last word; after it, the release's language.
    "the language, where the title ends": lambda mark, _: (
        language_marks(f"Invented.Kiss.French.{mark}.1080p") == frozenset()
    ),
    "the language, where the tags start": lambda mark, _: (
        language_marks(f"Invented.Orbit.{mark}.VFF.TEAM.1080p") == frozenset({"VFF"})
    ),
    "the quality": lambda mark, _: after_title(f"Invented.5.1.{mark}.AAC") == f"{mark}.AAC",
    "the journey": lambda mark, _: kind_named_by(f"Invented.Orbit.{mark}.1080p") is TunnelKind.EPISODE,
    "a track's title": lambda mark, _: said_by_title(f"Invented French Orbit {mark}") == NOT_SAID,
}


@pytest.mark.parametrize("mark", ["S22E09", "S22E108", "S22E1089"])
@pytest.mark.parametrize("reader", _READERS)
def test_an_episode_s_mark_is_read_whatever_its_number(reader: str, mark: str, tmp_path: Path) -> None:
    """The same answer for 9, 108 and 1089."""
    assert _READERS[reader](mark, tmp_path)


@pytest.mark.parametrize(
    ("name", "kept"),
    [
        ("S01E14 - An Invented Title.mkv", True),
        ("S01E148 - An Invented Title.mkv", True),
        ("S01E1015 - An Invented Title.mkv", True),
        ("S1946E14 - An Invented Title.mkv", True),
        ("S01E1015-E1016 - An Invented Title.mkv", True),
        ("S01E10158 - An Invented Title.mkv", False),
        ("S01E1015.mkv", False),
    ],
)
def test_a_name_the_scrape_writes_asks_for_no_new_scrape(name: str, kept: bool, tmp_path: Path) -> None:
    """A show whose episode is numbered past 99, or its season by a year, was scraped again at every pass."""
    show = tmp_path / "Invented Orbit (2001)"
    season = show / f"Saison {name[1 : name.index('E')]}"
    season.mkdir(parents=True)
    ids = '<uniqueid type="tvdb" default="true">900001</uniqueid>'
    (show / "tvshow.nfo").write_text(f"<tvshow><title>Invented Orbit</title><year>2001</year>{ids}</tvshow>")
    for image in ("poster.jpg", "landscape.jpg"):
        (show / image).write_bytes(b"image")
    (season / name).write_bytes(b"video")
    (season / name).with_suffix(".nfo").write_text(f"<episodedetails>{ids}</episodedetails>")

    valid, reason = verify_tvshow_scrape_drift(show, show / "tvshow.nfo", NamingPatterns())

    assert (valid, reason) == ((True, "ok") if kept else (False, f"episode_naming_drift:{name}"))


@pytest.mark.parametrize("number", [1015, 2001])
def test_a_synthetic_title_past_999_owes_no_nfo(number: int, tmp_path: Path) -> None:
    """« S01E1015 - Episode 1015 » is the name of an episode the provider does not know yet: it has no sheet."""
    show = tmp_path / "Invented Orbit (2001)"
    (show / "Saison 1946").mkdir(parents=True)
    ids = '<uniqueid type="tvdb" default="true">900001</uniqueid>'
    (show / "tvshow.nfo").write_text(f"<tvshow><title>Invented Orbit</title><year>2001</year>{ids}</tvshow>")
    for image in ("poster.jpg", "landscape.jpg"):
        (show / image).write_bytes(b"image")
    (show / "Saison 1946" / f"S1946E{number} - Episode {number}.mkv").write_bytes(b"video")

    assert verify_tvshow_scrape_drift(show, show / "tvshow.nfo", NamingPatterns()) == (True, "ok")


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("Episode 1015", frozenset({(None, 1015)})),
        ("E1015.fr", frozenset({(None, 1015)})),
        # More than one episode, the second by its number alone: it cannot be told which.
        ("Show.S01E1015 & 1016", None),
        ("E1015 - 1016", None),
        # A year, or a resolution, is no further episode.
        ("E04 - 2023", frozenset({(None, 4)})),
        ("E04 - 1080p", frozenset({(None, 4)})),
    ],
)
def test_a_subtitle_s_number_past_999(name: str, said: frozenset[tuple[int | None, int]] | None) -> None:
    """« S01E1015 & 1016 » was read as 1015 alone, a certainty on which the subtitle was moved."""
    assert episodes_of_name(name) == said
