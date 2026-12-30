"""A release that states its season's year, or its episode's, ends in its own show, and in no namesake's.

The sort, the match, the scrape and the join are the real ones: only TVDB's answers and the images are stood in for.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.domain import WantedItem
from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails, SearchResult, SeasonDetails, SeasonInfo
from personalscraper.api.metadata._contracts import EpisodeFetcher, TvDetailsProvider
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import NoFiledRecords
from personalscraper.core.identity import MediaRef
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.follow_provenance import resolve_followed_tvdb
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.sorter.run import sort_one
from tests._destruction_journal import RecordingJournal
from tests._images import jpeg

_FRANCE, _AMERICA, _BAD, _OLD, _NEW, _LONG = 255968, 79491, 81189, 78804, 436992, 72001
#: TVDB's own sheet of the 2005 show's specials.
_SPECIALS = 112671
#: What TVDB holds: the title, the year, and the date of the episodes it has.
_SHOWS: dict[int, tuple[str, int, dict[tuple[int, int], str]]] = {
    _FRANCE: ("Top Chef", 2010, {(1, 1): "2010-02-22", (15, 1): "2024-03-13", (16, 1): "2025-04-02"}),
    _AMERICA: ("Top Chef", 2006, {(1, 1): "2006-03-08", (16, 1): "2018-12-06"}),
    _BAD: ("Breaking Bad", 2008, {(1, 1): "2008-01-20", (5, 14): "2013-09-15"}),
    _OLD: ("Doctor Who", 2005, {(1, 1): "2005-03-26", (5, 1): "2010-04-03", (8, 1): "2014-08-23"}),
    _NEW: ("Doctor Who", 2023, {(1, 1): "2024-05-11", (1, 2): "2024-05-11"}),
    _SPECIALS: ("Doctor Who", 2009, {(1, 1): "2009-11-15"}),
    _LONG: ("Long Show", 1996, {(1, 1): "1996-09-02", (1, 110): "2024-03-04"}),
}
_GRP = "1080p.WEB.H264-GRP.mkv"

#: Sorts releases in that order then scrapes every staged show; answers where each video ended, by the release it is.
type _Arrives = Callable[..., dict[str, str]]


def _found(title: str, year: int | None = None) -> list[SearchResult]:
    """What TVDB answers to a title, as its year filter leaves it.

    Args:
        title: The title.
        year: The year asked.

    Returns:
        The shows.
    """
    return [
        SearchResult(provider="tvdb", provider_id=str(one), title=name, year=begun, media_type=MediaType.TV)
        for one, (name, begun, _) in _SHOWS.items()
        if name == title and year in (None, begun)
    ]


@pytest.fixture
def scraper(test_config: Config, mock_registry: MagicMock) -> Scraper:
    """A scraper that asks TVDB alone.

    Args:
        test_config: The synthetic configuration.
        mock_registry: The clients.

    Returns:
        The scraper.
    """
    tvdb = mock_registry.get("tvdb")
    tvdb.provider_name = "tvdb"
    tvdb.search_series.side_effect = _found
    tvdb.get_series.side_effect = lambda series, *_, **__: MediaDetails(
        provider="tvdb",
        provider_id=str(series),
        title=_SHOWS[int(series)][0],
        original_title=_SHOWS[int(series)][0],
        year=_SHOWS[int(series)][1],
        genres=["Drama"],
        genre_ids=[1],
        external_ids={},
        origin_countries=["FR"],
        seasons=[SeasonInfo(season_number=n) for n in sorted({s for s, _ in _SHOWS[int(series)][2]})],
    )
    tvdb.get_artwork_urls.return_value = []
    tvdb.get_series_episodes.side_effect = lambda series, season, *_, **__: SeasonDetails(
        "tvdb",
        str(series),
        season,
        [
            EpisodeInfo(e, f"Title {e}", season_number=s, air_date=aired, external_ids={"tvdb": f"{s}{e}"})
            for (s, e), aired in _SHOWS[int(series)][2].items()
            if s == season
        ],
    )
    named = mock_registry.chain.side_effect
    mock_registry.chain.side_effect = lambda wanted: (
        [tvdb] if wanted in (EpisodeFetcher, TvDetailsProvider) else named(wanted)
    )
    return Scraper(
        MagicMock(),
        NamingPatterns(),
        event_bus=EventBus(),
        registry=mock_registry,
        config=test_config,
        journal=RecordingJournal(),
        filings=NoFiledRecords(),
    )


@pytest.fixture
def arrives(scraper: Scraper, test_config: Config) -> _Arrives:
    """Give what sorts releases and scrapes the staging, no image downloaded.

    Args:
        scraper: The scraper.
        test_config: The configuration.

    Returns:
        It.
    """
    staging = test_config.paths.staging_dir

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

    def run(*names: str) -> dict[str, str]:
        """Sort them, and scrape.

        Args:
            *names: The releases, « pack/file » for the files of a folder.

        Returns:
            By release, where its bytes are.
        """
        for name in names:
            item = staging / "097-TEMP" / name
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_bytes(name.encode())
        for top in dict.fromkeys(Path(name).parts[0] for name in names):
            result = sort_one(staging / "097-TEMP" / top, test_config, event_bus=EventBus())
            assert result.status == "moved", result.message
        shows = staging / "002-TVSHOWS"
        with patch.object(scraper._artwork, "download_image", side_effect=download):
            scraper.process_tvshows(shows)
        return {one.read_bytes().decode(): str(one.relative_to(shows)) for one in shows.rglob("*.mkv")}

    return run


def test_the_season_s_year_leads_to_the_show_begun_long_before(arrives: _Arrives) -> None:
    """Two shows are « Top Chef »: the sixteenth season of one alone aired in 2025."""
    late = f"Top.Chef.2025.S16E01.{_GRP}"

    assert arrives(late) == {late: "Top Chef (2010)/Saison 16/S16E01 - Title 1.mkv"}


def test_a_namesake_begun_that_year_without_the_season_asks_nothing(arrives: _Arrives) -> None:
    """« Doctor Who (2009) » has no fifth season, and that of 2005 aired in 2010."""
    fifth = f"Doctor.Who.2010.S05E01.{_GRP}"

    assert arrives(fifth) == {fifth: "Doctor Who (2005)/Saison 05/S05E01 - Title 1.mkv"}


@pytest.mark.parametrize("two_runs", [True, False], ids=["two-runs", "one-run"])
@pytest.mark.parametrize("early_first", [True, False], ids=["early-first", "late-first"])
def test_the_season_s_year_does_not_split_a_show(arrives: _Arrives, two_runs: bool, early_first: bool) -> None:
    """Whichever arrives first, in one run or in two, both episodes end in the one folder of the show."""
    early, late = f"Top.Chef.2010.S01E01.{_GRP}", f"Top.Chef.2025.S16E01.{_GRP}"
    order = [early, late] if early_first else [late, early]
    if two_runs:
        arrives(order.pop(0))

    assert arrives(*order) == {
        early: "Top Chef (2010)/Saison 01/S01E01 - Title 1.mkv",
        late: "Top Chef (2010)/Saison 16/S16E01 - Title 1.mkv",
    }


def test_a_run_of_years_is_the_show_s(arrives: _Arrives) -> None:
    """A pack that states the years the show ran is named whole, beside the show's namesake."""
    held = f"Doctor.Who.2023.S01E01.{_GRP}"
    pack = "Doctor.Who.2005-2014.S01-S08.COMPLETE.1080p-GRP"
    first, last = f"{pack}/Doctor.Who.2005-2014.S01E01.mkv", f"{pack}/Doctor.Who.2005-2014.S08E01.mkv"
    early, bad = f"Breaking.Bad.2008.S01E01.{_GRP}", f"Breaking.Bad.2008-2013.S05E14.{_GRP}"
    arrives(held, early)

    assert arrives(first, last, bad) == {
        held: "Doctor Who (2023)/Saison 01/S01E01 - Title 1.mkv",
        first: "Doctor Who (2005)/Saison 01/S01E01 - Title 1.mkv",
        last: "Doctor Who (2005)/Saison 08/S08E01 - Title 1.mkv",
        early: "Breaking Bad (2008)/Saison 01/S01E01 - Title 1.mkv",
        bad: "Breaking Bad (2008)/Saison 05/S05E14 - Title 14.mkv",
    }


@pytest.mark.parametrize("two_runs", [True, False], ids=["two-runs", "one-run"])
def test_the_first_season_of_a_namesake_stays_apart(arrives: _Arrives, two_runs: bool) -> None:
    """« Doctor.Who.2023.S01 » beside the show of 2005: two shows, each its own files."""
    order = [old, new] = [f"Doctor.Who.2005.S01E01.{_GRP}", f"Doctor.Who.2023.S01E01.{_GRP}"]
    if two_runs:
        arrives(order.pop(0))

    assert arrives(*order) == {
        old: "Doctor Who (2005)/Saison 01/S01E01 - Title 1.mkv",
        new: "Doctor Who (2023)/Saison 01/S01E01 - Title 1.mkv",
    }


def _grab(show: int, season: int, episode: int) -> WantedItem:
    """A followed show's episode, grabbed.

    Args:
        show: The show.
        season: The season.
        episode: The episode.

    Returns:
        The wanted row.
    """
    return WantedItem(
        media_ref=MediaRef(tvdb_id=show),
        kind="episode",
        status="grabbed",
        enqueued_at=0,
        followed_id=1,
        season=season,
        episode=episode,
    )


@pytest.mark.parametrize(
    ("folder", "release", "kept"),
    [
        ("Long Show", "Long.Show.2024.S01E110", True),
        ("Long Show (2024)", "Long.Show.2024.S01E110", True),
        ("Long Show", "Long.Show.1996-2024.S01E110", True),
        ("Long Show", "Long.Show.1990.S01E110", False),
        # The folder's year is no release's here: the scrape named it after the show it is.
        ("Long Show (2024)", "S01E110 - Title", False),
    ],
)
def test_a_followed_id_is_not_given_up_on_the_episode_s_year(
    tmp_path: Path, folder: str, release: str, kept: bool
) -> None:
    """A show of one season states each episode's year; a year before the show began is another's."""
    show_dir = tmp_path / folder
    show_dir.mkdir()
    (show_dir / f"{release}.mkv").write_bytes(b"")

    found = resolve_followed_tvdb(show_dir, [_grab(_LONG, 1, 110)], {1: "Long Show"}, {1: 1996})

    assert found == (_LONG if kept else None)


@pytest.mark.parametrize(
    ("release", "grabbed", "ends"),
    [
        (f"Long.Show.2024.S01E110.{_GRP}", _LONG, "Long Show (1996)/Saison 01/S01E110 - Title 110.mkv"),
        (f"Doctor.Who.2023.S01E01.{_GRP}", _OLD, "Doctor Who (2023)/Saison 01/S01E01 - Title 1.mkv"),
    ],
)
def test_the_grab_s_id_stands_unless_the_provider_s_dates_deny_it(
    scraper: Scraper, arrives: _Arrives, release: str, grabbed: int, ends: str
) -> None:
    """The show of 1996 aired in 2024; that of 2005 has no first season of 2023, whatever was grabbed."""
    scraper._follow_tvdb_resolver = lambda _folder: grabbed

    assert arrives(release) == {release: ends}
