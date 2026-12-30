"""A file is never renamed into a work its own name contradicts, so no filing puts it over the real one."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.domain import WantedItem
from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails, SeasonDetails, SeasonInfo
from personalscraper.api.metadata._contracts import EpisodeFetcher
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import NoFiledRecords
from personalscraper.core.identity import MediaRef
from personalscraper.dispatch.run import run_dispatch
from personalscraper.namesakes import stated_show_year
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper._shared import _find_video_file
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.follow_provenance import resolve_followed_tvdb
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.sorter.run import sort_one
from personalscraper.verify.verifier import VerifyResult
from tests._destruction_journal import RecordingJournal
from tests._images import jpeg

_OLD, _NEW = 78804, 436992
_YEARS = {_OLD: 2005, _NEW: 2023}
#: What each show aired, by (season, episode): the title and the date.
_EPISODES = {
    _OLD: {(1, 1): ("Rose", "2005-03-26"), (1, 2): ("The End of the World", "2005-04-02"), (8, 1): ("", "2014-08-23")},
    _NEW: {(1, 1): ("Space Babies", "2024-05-11"), (1, 2): ("The Devil's Chord", "2024-05-11")},
}
_ROSE = "Doctor.Who.2005.S01E01.1080p.WEB.H264-GRP.mkv"
_BABIES = "Doctor.Who.2023.S01E01.1080p.WEB.H264-GRP.mkv"


@pytest.fixture
def scraper(test_config: Config, mock_registry: MagicMock) -> Scraper:
    """A scraper whose TVDB knows both shows.

    Args:
        test_config: The synthetic configuration.
        mock_registry: The clients.

    Returns:
        The scraper.
    """
    tvdb = mock_registry.get("tvdb")
    tvdb.get_series.side_effect = lambda series, *_, **__: MediaDetails(
        provider="tvdb",
        provider_id=str(series),
        title="Doctor Who",
        original_title="Doctor Who",
        year=_YEARS[int(series)],
        genres=["Drama"],
        genre_ids=[1],
        external_ids={},
        origin_countries=["GB"],
        seasons=[SeasonInfo(season_number=n) for n in sorted({s for s, _ in _EPISODES[int(series)]})],
    )
    tvdb.get_artwork_urls.return_value = []
    tvdb.get_series_episodes.side_effect = lambda series, season, *_, **__: SeasonDetails(
        "tvdb",
        str(series),
        season,
        [
            EpisodeInfo(e, title, season_number=s, air_date=aired, external_ids={"tvdb": f"{s}{e}"})
            for (s, e), (title, aired) in _EPISODES[int(series)].items()
            if s == season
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


def _scrape(scraper: Scraper, folder: Path, show: int, *, by_hand: bool = False) -> ScrapeResult:
    """Scrape a folder the match takes for one of the shows, no image downloaded.

    Args:
        scraper: The scraper.
        folder: The show's folder.
        show: The show matched.
        by_hand: A person chose it.

    Returns:
        The result.
    """

    def download(url: str, dest: Path, **_: object) -> bool:
        """Write an image.

        Args:
            url: Its address.
            dest: Its file.
            **_: Its shape.

        Returns:
            That it was written.
        """
        dest.write_bytes(jpeg(size=(60, 90)))
        return True

    match = MatchResult(api_id=show, api_title="Doctor Who", api_year=_YEARS[show], confidence=1.0, source="tvdb")
    with (
        patch.object(scraper._artwork, "download_image", side_effect=download),
        patch("personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed", return_value=(match, [])),
    ):
        return scraper.scrape_tvshow_forced(folder, "tvdb", show) if by_hand else scraper.scrape_tvshow(folder)


def _staged(config: Config, *names: str) -> Path:
    """A staged « Doctor Who » holding releases, each with its own bytes, the last the newest.

    Args:
        config: The configuration.
        *names: The releases' files.

    Returns:
        The folder.
    """
    folder = config.paths.staging_dir / "002-TVSHOWS" / "Doctor Who"
    folder.mkdir(parents=True)
    for index, name in enumerate(names):
        (folder / name).write_bytes(name.encode() * 50)
        os.utime(folder / name, (1_000_000 + index, 1_000_000 + index))
    return folder


def _hashes(folder: Path) -> dict[str, str]:
    """The videos under a folder's parent, by name.

    Args:
        folder: The show's folder, which the scrape may have renamed.

    Returns:
        The hash of each.
    """
    return {one.name: hashlib.sha256(one.read_bytes()).hexdigest() for one in folder.parent.rglob("*.mkv")}


def _hash_of(name: str) -> str:
    """The hash of the bytes :func:`_staged` writes for a release.

    Args:
        name: The release's file.

    Returns:
        The hash.
    """
    return hashlib.sha256(name.encode() * 50).hexdigest()


@pytest.mark.parametrize("order", [(_ROSE, _BABIES), (_BABIES, _ROSE)])
def test_the_namesake_is_never_named_as_the_real_episode(
    scraper: Scraper, test_config: Config, order: tuple[str, str]
) -> None:
    """Both in one folder, scraped twice: « Rose » stays the 2005 file, the 2023 one keeps its name and its bytes."""
    folder = _staged(test_config, *order)

    first = _scrape(scraper, folder, _OLD)
    second = _scrape(scraper, first.media_path, _OLD)

    assert _hashes(folder) == {"S01E01 - Rose.mkv": _hash_of(_ROSE), _BABIES: _hash_of(_BABIES)}
    for result in (first, second):
        said = [one for one in result.reasons if one.code is StepReasonCode.SCRAPE_NAMES_ANOTHER]
        assert [one.params["files"] for one in said] == [[_BABIES]]


@pytest.mark.parametrize("where", ["", "Doctor.Who.2023.S01E02.1080p.WEB.H264-GRP"])
def test_the_repair_files_no_namesake(scraper: Scraper, test_config: Config, where: str) -> None:
    """An episode the folder has not yet, at its root or in its release's folder, is left all the same."""
    folder = _scrape(scraper, _staged(test_config, _ROSE), _OLD).media_path
    late = folder / where / "Doctor.Who.2023.S01E02.1080p.WEB.H264-GRP.mkv"
    late.parent.mkdir(exist_ok=True)
    late.write_bytes(b"The Devil's Chord")
    result = ScrapeResult(media_path=folder, media_type="tvshow")

    scraper._repair_tvshow_dir(folder, result)

    assert late.read_bytes() == b"The Devil's Chord"
    assert [one.code for one in result.reasons] == [StepReasonCode.SCRAPE_NAMES_ANOTHER]


@pytest.mark.parametrize(("arrival", "replaces"), [(_BABIES, False), (_ROSE, True)])
def test_the_repair_replaces_an_episode_by_the_last_arrival_of_its_own_show_alone(
    scraper: Scraper, test_config: Config, arrival: str, replaces: bool
) -> None:
    """A newer copy of « Rose » takes its place; the first episode of the 2023 show does not."""
    folder = _scrape(scraper, _staged(test_config, _ROSE), _OLD).media_path
    (folder / arrival).write_bytes(b"arrived last")

    scraper._repair_tvshow_dir(folder)

    last = hashlib.sha256(b"arrived last").hexdigest()
    assert _hashes(folder) == (
        {"S01E01 - Rose.mkv": last} if replaces else {"S01E01 - Rose.mkv": _hash_of(_ROSE), _BABIES: last}
    )


def test_the_year_a_season_aired_is_the_shows_own(scraper: Scraper, test_config: Config) -> None:
    """« Doctor.Who.2014.S08E01 » is the 2005 show's: its eighth season aired that year."""
    folder = _staged(test_config, "Doctor.Who.2014.S08E01.1080p.WEB.H264-GRP.mkv")

    result = _scrape(scraper, folder, _OLD)

    assert result.episodes_renamed == 1
    assert not [one for one in result.reasons if one.code is StepReasonCode.SCRAPE_NAMES_ANOTHER]


def test_a_person_who_chose_the_show_is_obeyed(scraper: Scraper, test_config: Config) -> None:
    """Every file states another year and a person said which show it is: they know better than the name."""
    result = _scrape(scraper, _staged(test_config, _BABIES), _OLD, by_hand=True)

    assert result.episodes_renamed == 1


def test_a_person_s_choice_names_only_the_files_it_fits(scraper: Scraper, test_config: Config) -> None:
    """In a folder of both, choosing the 2005 show does not make the 2023 file one of its episodes."""
    folder = _staged(test_config, _ROSE, _BABIES)

    _scrape(scraper, folder, _OLD, by_hand=True)

    assert _hashes(folder) == {"S01E01 - Rose.mkv": _hash_of(_ROSE), _BABIES: _hash_of(_BABIES)}


@pytest.mark.parametrize(("year", "expected"), [(2005, _OLD), (2023, None)])
def test_a_follow_gives_its_id_to_no_namesake(tmp_path: Path, year: int, expected: int | None) -> None:
    """The follow of 2023 does not identify a folder of the 2005 show, though both have a first episode."""
    folder = tmp_path / "Doctor Who"
    folder.mkdir()
    (folder / _ROSE).write_bytes(b"")
    grabbed = WantedItem(
        media_ref=MediaRef(tvdb_id=_OLD if year == 2005 else _NEW),
        kind="episode",
        status="grabbed",
        enqueued_at=0,
        followed_id=1,
        season=1,
        episode=1,
    )

    assert resolve_followed_tvdb(folder, [grabbed], {1: "Doctor Who"}, {1: year}) == expected


def test_an_interview_newer_than_the_film_is_not_the_film(tmp_path: Path) -> None:
    """What lies in ``Extras/`` is a bonus, whenever it was written."""
    film = tmp_path / "Heat.1995.1080p.BluRay.x264-GRP.mkv"
    interview = tmp_path / "Extras" / "Interview.mkv"
    interview.parent.mkdir()
    film.write_bytes(b"film" * 100)
    interview.write_bytes(b"interview")
    os.utime(film, (1000, 1000))

    assert _find_video_file(tmp_path) == film
    film.unlink()
    assert _find_video_file(tmp_path) is None


def _film(title: str, year: int) -> dict[str, Any]:
    """What TMDB says of a film.

    Args:
        title: Its title.
        year: Its year.

    Returns:
        The details.
    """
    return {
        "id": 24,
        "title": title,
        "original_title": title,
        "overview": "-",
        "genres": [{"id": 28, "name": "Action"}],
        "release_date": f"{year}-10-10",
        "credits": {"cast": [], "crew": []},
        "images": {"posters": [], "backdrops": []},
        "external_ids": {"imdb_id": "tt0266697"},
        "release_dates": {"results": []},
        "production_countries": [],
        "production_companies": [],
    }


@pytest.mark.parametrize(
    ("video", "named"),
    [("Kill.Bill.Vol.2.2004.1080p.BluRay.x264-GRP.mkv", False), ("Kill.Bill.Vol.1.2003.1080p.BluRay-GRP.mkv", True)],
)
def test_a_film_is_not_named_as_the_other_volume(
    scraper: Scraper, test_config: Config, video: str, named: bool
) -> None:
    """The folder is matched as the first volume: the second one's file is not renamed as it."""
    folder = test_config.paths.staging_dir / "001-MOVIES" / "Kill Bill Volume 1 (2003)"
    folder.mkdir(parents=True)
    (folder / video).write_bytes(b"film")
    match = MatchResult(api_id=24, api_title="Kill Bill: Vol. 1", api_year=2003, confidence=1.0, source="tmdb")
    tmdb = scraper._registry.get("tmdb")
    with (
        patch.object(tmdb, "get_movie", return_value=_film("Kill Bill: Vol. 1", 2003)),
        patch.object(scraper, "_match_movie_candidates", return_value=(match, [])),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
        patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
    ):
        result = scraper.scrape_movie(folder)

    videos = [one.name for one in result.media_path.glob("*.mkv")]
    assert (videos != [video]) is named
    assert (result.code is StepReasonCode.SCRAPE_NAMES_ANOTHER) is not named


def _file(config: Config, folder: Path) -> None:
    """File one staged show into the library, as the pipeline does once it is verified.

    Args:
        config: The configuration.
        folder: The staged show.
    """
    verified = VerifyResult(media_path=folder, media_type="tvshow", category="tv_shows", status="valid")
    run_dispatch(MagicMock(), config, verified=[verified], event_bus=EventBus(), destruction=RecordingJournal())


@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize("order", [(_ROSE, _BABIES), (_BABIES, _ROSE)])
def test_from_the_sort_to_the_library_neither_is_lost(
    scraper: Scraper, test_config: Config, order: tuple[str, str], held: bool
) -> None:
    """THE LOSING RUN: both arrive at once, are sorted, scraped twice and filed; each is found by its hash.

    The match takes the undated folder for the 2005 show, as TVDB's does, and a dated one for the show of its year.
    """
    staging = test_config.paths.staging_dir
    # The machine's own free space decides nothing here.
    test_config.thresholds.min_free_space_disk_gb = 0
    for disk in test_config.disks:
        Path(disk.path).mkdir(parents=True, exist_ok=True)
    if held:
        _file(test_config, _scrape(scraper, _staged(test_config, _ROSE), _OLD).media_path)
    for name in order:
        item = staging / "097-TEMP" / name
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_bytes(name.encode() * 50)
        assert sort_one(item, test_config, event_bus=EventBus()).status == "moved"

    for _ in range(2):
        for folder in sorted((staging / "002-TVSHOWS").iterdir()):
            stated = {year for one in folder.rglob("*.mkv") if (year := stated_show_year(one.name))}
            show = _NEW if stated == {2023} or folder.name.endswith("(2023)") else _OLD
            _scrape(scraper, folder, show)
    for folder in sorted((staging / "002-TVSHOWS").iterdir()):
        _file(test_config, folder)

    filed = {
        f"{one.parent.parent.name}/{one.name}": hashlib.sha256(one.read_bytes()).hexdigest()
        for disk in test_config.disks
        for one in Path(disk.path).rglob("*.mkv")
    }
    assert filed == {
        "Doctor Who (2005)/S01E01 - Rose.mkv": _hash_of(_ROSE),
        "Doctor Who (2023)/S01E01 - Space Babies.mkv": _hash_of(_BABIES),
    }
