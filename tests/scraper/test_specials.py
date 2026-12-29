"""A special is placed in the folder Plex reads for season 0, with its title and its image, and passes the checks."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata._base import ArtworkItem, EpisodeInfo, MediaDetails, SeasonDetails, SeasonInfo
from personalscraper.api.metadata._contracts import EpisodeFetcher
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import NoFiledRecords
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper._match_tv import _candidate_has_any_season
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.verify.verifier import Verifier
from tests._destruction_journal import RecordingJournal

_TITLES = {0: {1: "Unaired Pilot", 2: "The Bride"}, 1: {1: "A Study in Pink", 2: "The Blind Banker"}}


def _show(specials_poster: str = "https://images.example/s0.jpg") -> MediaDetails:
    """The show, as TVDB describes it.

    Args:
        specials_poster: The poster of its specials.

    Returns:
        The details.
    """
    return MediaDetails(
        provider="tvdb",
        provider_id="176941",
        title="Sherlock",
        original_title="Sherlock",
        year=2010,
        genres=["Crime", "Drama"],
        genre_ids=[1, 12],
        external_ids={"imdb": "tt1475582"},
        origin_countries=["GB"],
        seasons=[
            SeasonInfo(season_number=0, poster_url=specials_poster),
            SeasonInfo(season_number=1, poster_url="https://images.example/s1.jpg"),
        ],
    )


@pytest.fixture
def scraper(test_config: Config, mock_registry: MagicMock) -> Scraper:
    """A scraper whose TVDB knows the show, its specials and its first season.

    Args:
        test_config: The synthetic configuration.
        mock_registry: The clients.

    Returns:
        The scraper.
    """
    tvdb = mock_registry.get("tvdb")
    tvdb.get_series.return_value = _show()
    tvdb.get_artwork_urls.return_value = [
        ArtworkItem("poster", "https://images.example/show.jpg"),
        ArtworkItem("backdrop", "https://images.example/wide.jpg"),
    ]
    tvdb.get_series_episodes.side_effect = lambda series, season, *_, **__: SeasonDetails(
        "tvdb",
        str(series),
        season,
        [
            EpisodeInfo(number, title, season_number=season, external_ids={"tvdb": f"{season}{number}"})
            for number, title in _TITLES.get(season, {}).items()
        ],
    )
    named = mock_registry.chain.side_effect
    mock_registry.chain.side_effect = lambda wanted: [tvdb] if wanted is EpisodeFetcher else named(wanted)
    return Scraper(
        MagicMock(),
        NamingPatterns(),
        event_bus=EventBus(),
        registry=mock_registry,
        config=test_config,
        journal=RecordingJournal(),
        filings=NoFiledRecords(),
    )


def _scrape(scraper: Scraper, folder: Path, *, by_hand: bool) -> tuple[ScrapeResult, dict[str, str]]:
    """Scrape the folder, its images written instead of downloaded.

    Args:
        scraper: The scraper.
        folder: The show's folder.
        by_hand: A person chose the show.

    Returns:
        The result, and the address each image came from, by its name.
    """
    images: dict[str, str] = {}

    def download(url: str, dest: Path) -> bool:
        """Write an image, and keep where it came from.

        Args:
            url: The image's address.
            dest: Its file.

        Returns:
            Whether it was written.
        """
        images[dest.name] = url
        dest.write_bytes(b"\xff\xd8")
        return True

    match = MatchResult(api_id=176941, api_title="Sherlock", api_year=2010, confidence=1.0, source="tvdb")
    with (
        patch.object(scraper._artwork, "download_image", side_effect=download),
        patch("personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed", return_value=(match, [])),
    ):
        if by_hand:
            result = scraper.scrape_tvshow_forced(folder, "tvdb", 176941)
        else:
            result = scraper.scrape_tvshow(folder)
    assert result.action in ("scraped", "repaired", "artwork_recovered"), result.error
    return result, images


def _videos(folder: Path) -> set[str]:
    """List a folder's videos.

    Args:
        folder: The folder.

    Returns:
        Their paths below it.
    """
    return {str(one.relative_to(folder)) for one in folder.rglob("*.mkv")}


def _verified(config: Config, folder: Path) -> tuple[str, list[str]]:
    """Verify a show as the pipeline does.

    Args:
        config: The configuration.
        folder: Its folder.

    Returns:
        The verdict, and the checks it failed.
    """
    result = Verifier(MagicMock(), NamingPatterns(), config).verify_tvshow(folder)
    return result.status, [*result.errors, *result.warnings]


@pytest.mark.parametrize("by_hand", [False, True], ids=["found", "chosen"])
def test_a_special_alone_is_placed_named_and_verified(
    scraper: Scraper, test_config: Config, tmp_path: Path, by_hand: bool
) -> None:
    """``S00E01`` goes to ``Saison 00`` under its title, its season's poster beside, and may be filed."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    (folder / "Sherlock.S00E01.1080p.BluRay.x264-GRP.mkv").write_bytes(b"video")

    result, images = _scrape(scraper, folder, by_hand=by_hand)

    assert _videos(result.media_path) == {"Saison 00/S00E01 - Unaired Pilot.mkv"}
    assert (result.media_path / "Saison 00" / "S00E01 - Unaired Pilot.nfo").exists()
    assert images["season00-poster.jpg"] == "https://images.example/s0.jpg"
    status, failed = _verified(test_config, result.media_path)
    assert status in ("valid", "fixed"), failed
    assert not [one for one in failed if "season" in one.lower() or "saison" in one.lower()]


@pytest.mark.parametrize("by_hand", [False, True], ids=["found", "chosen"])
def test_a_special_left_by_an_earlier_scrape_is_placed_by_the_next(
    scraper: Scraper, test_config: Config, tmp_path: Path, by_hand: bool
) -> None:
    """A folder whose sheet is already written, its special left loose, is whole after a relaunch."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    (folder / "Sherlock.S01E01.mkv").write_bytes(b"video")
    first, _ = _scrape(scraper, folder, by_hand=True)
    (first.media_path / "Sherlock.S00E01.mkv").write_bytes(b"video")

    again, _ = _scrape(scraper, first.media_path, by_hand=by_hand)

    assert _videos(again.media_path) == {
        "Saison 00/S00E01 - Unaired Pilot.mkv",
        "Saison 01/S01E01 - A Study in Pink.mkv",
    }
    status, failed = _verified(test_config, again.media_path)
    assert status in ("valid", "fixed"), failed


@pytest.mark.parametrize(
    "special",
    ["Sherlock.S00E02.1080p.mkv", "Specials/Sherlock.S00E02.1080p.mkv", "Season 0/Sherlock.S00E02.1080p.mkv"],
)
def test_a_pack_places_its_specials_beside_its_season(
    scraper: Scraper, test_config: Config, tmp_path: Path, special: str
) -> None:
    """A pack that holds specials, loose or in a folder of their own, has each file placed in its season."""
    folder = tmp_path / "Sherlock (2010)"
    for name in ("Sherlock.S01E01.1080p.mkv", "Sherlock.S01E02.1080p.mkv", special):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"video")

    result, images = _scrape(scraper, folder, by_hand=True)

    assert _videos(result.media_path) == {
        "Saison 00/S00E02 - The Bride.mkv",
        "Saison 01/S01E01 - A Study in Pink.mkv",
        "Saison 01/S01E02 - The Blind Banker.mkv",
    }
    assert {"season00-poster.jpg", "season01-poster.jpg"} <= set(images)
    status, failed = _verified(test_config, result.media_path)
    assert status in ("valid", "fixed"), failed


def test_a_special_the_provider_does_not_list_is_never_another_seasons_episode(
    scraper: Scraper, tmp_path: Path
) -> None:
    """An unknown special keeps its name: it is not taken for the same number of a season the provider lists."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    for name in ("Sherlock.S01E01.mkv", "Sherlock.S00E09.mkv"):
        (folder / name).write_bytes(b"video")

    result, _ = _scrape(scraper, folder, by_hand=True)

    assert _videos(result.media_path) == {"Saison 01/S01E01 - A Study in Pink.mkv", "Sherlock.S00E09.mkv"}


def test_the_specials_poster_another_tool_wrote_is_the_seasons_own(
    scraper: Scraper, test_config: Config, tmp_path: Path
) -> None:
    """``season-specials-poster.jpg`` is read by Plex too: no second one is fetched nor asked for."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    (folder / "Sherlock.S00E01.mkv").write_bytes(b"video")
    (folder / "season-specials-poster.jpg").write_bytes(b"\xff\xd8")

    result, images = _scrape(scraper, folder, by_hand=True)

    assert "season00-poster.jpg" not in images
    assert scraper._check_missing_tvshow_artwork(result.media_path) == []


def test_a_specials_folder_stops_no_check(scraper: Scraper, test_config: Config, tmp_path: Path) -> None:
    """A folder named « Specials » holds season 0: its number is not read out of its name."""
    folder = tmp_path / "Sherlock (2010)"
    (folder / "Specials").mkdir(parents=True)

    assert "season00-poster.jpg" in scraper._check_missing_tvshow_artwork(folder)
    _verified(test_config, folder)


def test_specials_rule_no_candidate_out(mock_registry: MagicMock) -> None:
    """A folder of specials alone says nothing of which show it is."""
    tvdb = mock_registry.get("tvdb")
    tvdb.get_series.return_value = _show()

    assert _candidate_has_any_season(tvdb, 176941, {0})
    assert not _candidate_has_any_season(tvdb, 176941, {0, 9})
