"""A piece of a work is never named as the work: a bonus, a trailer, one disc of two stay under their own name, said.

The scrape is the last to read a release's name: once « 1917.2019.BONUS » is « 1917.mkv », the filing replaces the
library's film with it. Each folder here is the one the sort made on 2026-12-30, its videos of their real lengths.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.core.completeness import media_completeness
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.orchestrator import Scraper
from tests._destruction_journal import RecordingJournal
from tests._fake_lengths import say_lengths, video
from tests.scraper.test_scraper_never_lose import _movie_data, _patch_transport, _scraper
from tests.scraper.test_tv_service_write_collisions import _SHOW_DATA, _SHOW_TVDB_ID, scraper

__all__ = ["_patch_transport", "scraper"]


@pytest.fixture(autouse=True)
def _lengths(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fake videos say their length.

    Args:
        monkeypatch: The patcher.
    """
    say_lengths(monkeypatch)


def _put(folder: Path, files: dict[str, bytes]) -> Path:
    """Write a staged folder.

    Args:
        folder: It.
        files: What it holds, by path below it.

    Returns:
        It.
    """
    for name, data in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    return folder


def _media(folder: Path) -> dict[str, bytes]:
    """Read the videos and the subtitles of a folder.

    Args:
        folder: It.

    Returns:
        Their bytes, by path below it.
    """
    kinds = {".mkv", ".avi", ".srt"}
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.suffix in kinds}


def _film(
    registry: MagicMock, config: Config, title: str, year: int, runtime: int, files: dict[str, bytes]
) -> tuple[ScrapeResult, Path]:
    """Scrape a staged film.

    Args:
        registry: The mocked providers.
        config: The test's config.
        title: The film's title.
        year: Its year.
        runtime: Its length by its provider.
        files: What the folder holds.

    Returns:
        The scrape's result, and the folder.
    """
    folder = _put(config.paths.staging_dir / "001-MOVIES" / f"{title} ({year})", files)
    one = _scraper(registry, config, RecordingJournal())
    with (
        patch.object(registry.get("tmdb"), "get_movie", return_value={**_movie_data(title, year), "runtime": runtime}),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
        patch.object(one._artwork, "download_movie_artwork", return_value=[]),
    ):
        return one.scrape_movie_forced(folder, 438631), folder


@pytest.mark.parametrize(
    ("title", "year", "runtime", "files", "cause"),
    [
        ("1917", 2019, 119, {"1917.2019.BONUS.MULTi.1080p.BluRay.x264-LOST.mkv": video(24, "bonus")}, "bonus"),
        (
            "Parasite",
            2019,
            133,
            {"Parasite.2019.Making.Of.VOSTFR.1080p.mkv": video(31, "making of"), "Parasite.2019.srt": b"fr"},
            "bonus",
        ),
        ("Toy Story", 1995, 81, {"Toy.Story.1995.TRAILER.1080p.WEB.mkv": video(2, "trailer")}, "bonus"),
        ("Amadeus", 1984, 160, {"Amadeus.1984.FRENCH.DVDRip.XviD-UTT.CD1.avi": video(82, "disc 1")}, "part"),
        ("Dune", 2021, 155, {"Dune.2021.mkv": video(12, "cut off")}, "short"),
    ],
    ids=["bonus", "making-of", "trailer", "one-disc", "cut-off"],
)
def test_a_piece_of_a_film_keeps_its_name_and_says_so(
    mock_registry: MagicMock,
    test_config: Config,
    title: str,
    year: int,
    runtime: int,
    files: dict[str, bytes],
    cause: str,
) -> None:
    """Nothing is renamed, nothing completes, and the card gives the file, what it is and both lengths."""
    result, folder = _film(mock_registry, test_config, title, year, runtime, files)

    assert _media(folder) == files
    assert media_completeness(folder, "movie").has_renamed_video is False
    assert result.action == "error"
    assert result.refusal is not None and result.refusal.code is StepReasonCode.SCRAPE_PIECE_HELD
    params = result.refusal.params
    assert (params["name"], params["file"], params["cause"]) == (folder.name, next(iter(files)), cause)
    assert params["expected"] == runtime


@pytest.mark.parametrize(
    ("title", "year", "runtime", "name", "minutes"),
    [
        ("1917", 2019, 119, "1917.2019.MULTi.1080p.mkv", 114),
        ("Your Name", 2016, 106, "Your.Name.2016.BONUS.MULTI.mkv", 106),
        ("Dune", 2021, 155, "Dune.2021.Extended.Cut.mkv", 240),
        ("Dune", 2021, 0, "Dune.2021.mkv", 155),
        ("Kill Bill Vol. 1", 2003, 111, "Kill.Bill.Vol.1.2003.mkv", 111),
        ("The Making Of Se7en", 1995, 25, "The.Making.Of.Se7en.1995.mkv", 25),
    ],
    ids=["pal", "with-its-bonus", "extended", "no-runtime", "volume", "a-documentary"],
)
def test_a_whole_film_is_named(
    mock_registry: MagicMock, test_config: Config, title: str, year: int, runtime: int, name: str, minutes: int
) -> None:
    """None of these is stopped."""
    result, folder = _film(mock_registry, test_config, title, year, runtime, {name: video(minutes, "film")})

    assert result.refusal is None
    assert _media(folder) == {f"{title}.mkv": video(minutes, "film")}


def test_the_two_discs_of_a_film_are_named_as_plex_joins_them(mock_registry: MagicMock, test_config: Config) -> None:
    """Both are there: one film in two files, each with its subtitles, and its scrape is complete."""
    raw = "Amadeus.1984.FRENCH.DVDRip.XviD-UTT.CD"
    files = {f"{raw}{n}.avi": video(80, str(n)) for n in (1, 2)}

    result, folder = _film(mock_registry, test_config, "Amadeus", 1984, 160, {**files, f"{raw}2.fr.srt": b"of disc 2"})

    assert result.refusal is None
    assert _media(folder) == {
        "Amadeus - cd1.avi": video(80, "1"),
        "Amadeus - cd2.avi": video(80, "2"),
        "Amadeus - cd2.fr.srt": b"of disc 2",
    }
    assert media_completeness(folder, "movie").has_renamed_video


@pytest.fixture
def show(scraper: Scraper, tmp_path: Path) -> Iterator[Any]:
    """Scrape a staged show of two 50-minute episodes, « The Beginning » and « The Interview ».

    Args:
        scraper: The scraper.
        tmp_path: The test's directory.

    Yields:
        What scrapes a folder of given files, and gives the result and the folder.
    """
    episodes = {
        (1, 1): {"title": "The Beginning", "still_path": "", "runtime_minutes": 50},
        (1, 2): {"title": "The Interview", "still_path": "", "runtime_minutes": 50},
    }

    def scrape(files: dict[str, bytes]) -> tuple[ScrapeResult, Path]:
        """Run it.

        Args:
            files: What the folder holds.

        Returns:
            The result, and the folder after it.
        """
        folder = _put(tmp_path / "Fallout (2024)", files)
        with (
            patch("personalscraper.scraper.tv_service_write.fetch_show_data", return_value=(_SHOW_DATA, 66732)),
            patch.object(scraper, "_build_episode_map", return_value=episodes),
            patch.object(scraper, "_xref_enrichment", return_value=None),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_tvshow_artwork", return_value=[]),
        ):
            result = scraper.scrape_tvshow_forced(folder, "tvdb", _SHOW_TVDB_ID)
        assert result.media_path is not None
        return result, result.media_path

    yield scrape


@pytest.mark.parametrize(
    ("name", "minutes", "cause"),
    [
        ("Fallout.S01E01.Making.Of.1080p.mkv", 20, "bonus"),
        ("Fallout.S01E01.BONUS.MULTi.mkv", 8, "bonus"),
        ("Fallout.S01E01.Part.1.1080p.mkv", 26, "part"),
        ("Fallout.S01E01.Part.2.1080p.mkv", 26, "part"),
    ],
)
def test_a_piece_of_an_episode_keeps_its_name_and_says_so(show: Any, name: str, minutes: int, cause: str) -> None:
    """Nothing of the show is placed, and the card says what the file is."""
    files = {name: video(minutes, "piece"), f"{Path(name).stem}.fr.srt": b"subtitles"}
    result, folder = show(files)

    assert _media(folder) == files
    assert result.action == "error"
    assert result.refusal is not None and result.refusal.code is StepReasonCode.SCRAPE_PIECE_HELD
    assert (result.refusal.params["file"], result.refusal.params["cause"]) == (name, cause)


def test_a_bonus_beside_its_episode_is_left_alone(show: Any) -> None:
    """The episode is placed, the bonus stays under its own name with its reason."""
    result, folder = show({"Fallout.S01E01.mkv": video(50, "episode"), "Fallout.S01E01.BONUS.mkv": video(8, "bonus")})

    assert _media(folder) == {
        "Saison 01/S01E01 - The Beginning.mkv": video(50, "episode"),
        "Fallout.S01E01.BONUS.mkv": video(8, "bonus"),
    }
    assert result.action == "scraped"
    assert StepReasonCode.SCRAPE_PIECE_HELD in {one.code for one in result.reasons}


def test_the_two_parts_of_an_episode_are_named_as_plex_joins_them(show: Any) -> None:
    """Both are there: one episode in two files."""
    _, folder = show({f"Fallout.S01E01.Part.{n}.mkv": video(25, str(n)) for n in (1, 2)})

    assert _media(folder) == {f"Saison 01/S01E01 - The Beginning - pt{n}.mkv": video(25, str(n)) for n in (1, 2)}


def test_an_episode_titled_as_a_bonus_is_placed(show: Any) -> None:
    """« The Interview » is its title; one with no word of its own is never measured."""
    _, folder = show({"Fallout.S01E02.The.Interview.mkv": video(50, "two"), "Fallout.S01E01.mkv": video(9, "one")})

    assert set(_media(folder)) == {
        "Saison 01/S01E02 - The Interview.mkv",
        "Saison 01/S01E01 - The Beginning.mkv",
    }


def test_the_bonus_folder_of_a_release_goes_to_the_shows_root(show: Any) -> None:
    """« Fallout.S01/Featurettes » entered the library inside its raw release folder, which Plex does not read."""
    clip = "Fallout.S01E01.Behind.the.Scenes.mkv"
    raw = "Fallout.S01.1080p.WEB-GRP"
    files = {
        f"{raw}/Fallout.S01E01.mkv": video(50, "episode"),
        f"{raw}/Featurettes/{clip}": video(7, "clip"),
        f"Featurettes/{clip}": video(6, "one already there"),
        f"{raw}/Featurettes/Other.mkv": video(5, "other"),
    }
    _, folder = show(files)

    assert _media(folder) == {
        "Saison 01/S01E01 - The Beginning.mkv": video(50, "episode"),
        f"{raw}/Featurettes/{clip}": video(7, "clip"),
        f"Featurettes/{clip}": video(6, "one already there"),
        "Featurettes/Other.mkv": video(5, "other"),
    }
