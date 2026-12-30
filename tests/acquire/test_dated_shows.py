"""A show whose title carries its year is found with and without it, and never another show's of the title.

What each must get was written from outside the code. C411's naming rules say a series carries its year only when it
has a namesake or a reboot, and many releases leave it out all the same. The names are those of real releases kept in
the application's databases (« Catastrophe.2015.S01 », of the British show, « Catastrophe.2016.S09E01 », of the French
one, « Scrubs.2026.S02E01 »), or of their form. The trackers match every word of a query, as the real ones do.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire._query import search_spellings
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator, SearchVerdict
from personalscraper.acquire.other_series import CACHE_SECONDS, FAILURE_SECONDS, ProviderOtherSeries
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.api._contracts import MediaType
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.core._contracts import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

WHO = MediaRef(tvdb_id=78804)


class _Tracker:
    """A tracker that answers the releases holding every word of a query."""

    provider_name = "c411"

    def __init__(self, *names: str) -> None:
        """Hold *names*, the first the most shared."""
        self._names = names
        self.asked: list[str] = []

    def search(self, query: str, media_type: MediaType, year: int | None = None) -> list[TrackerResult]:
        """Record the query and answer it."""
        self.asked.append(query)
        words = set(query.casefold().split())
        return [
            TrackerResult(
                provider="c411",
                tracker_id=name,
                title=name,
                size=ByteSize(2_000_000_000),
                seeders=90 - at,
                leechers=0,
                resolution="1080p",
                info_hash=f"{at + 1:040x}",
                download_url="https://c411.test/1",
            )
            for at, name in enumerate(self._names)
            if words <= set(name.casefold().replace("-", ".").split("."))
        ]


def _wanted(season: int, episode: int | None = None) -> WantedItem:
    """The season, or one of its episodes, wanted."""
    kind = "season" if episode is None else "episode"
    return WantedItem(
        media_ref=WHO, kind=kind, season=season, episode=episode, status="searching", enqueued_at=0, followed_id=1
    )


def _search(
    tracker: _Tracker,
    item: WantedItem,
    namesakes: tuple[int | None, ...] | None,
    *,
    title: str = "Doctor Who (2005)",
    window: tuple[int, int] | None = None,
) -> tuple[SearchVerdict, MagicMock]:
    """Search the show over the tracker, *namesakes* being what the catalogue answers."""
    catalogue = MagicMock(return_value=namesakes)
    ranking = RankingConfig(min_seeders=0)
    orchestrator = GrabOrchestrator(
        tracker_registry=TrackerRegistry(trackers={"c411": tracker}, priority=["c411"], ranking=ranking),  # type: ignore[dict-item]
        torrent_client=None,
        event_bus=EventBus(),
        ranking=ranking,
        title_resolver=lambda _i: title,
        original_title_resolver=lambda _i: title,
        season_years_resolver=lambda _i: window,
        namesake_shows_resolver=catalogue,
        bandwidth=BandwidthConfig(),
    )
    return orchestrator.search(item, QualityProfile()), catalogue


def _names(verdict: SearchVerdict) -> list[str]:
    """The releases kept, the first the one the engine would take."""
    return [one.title for one, _score in verdict.ranked]


@pytest.mark.parametrize(("item", "marker"), [(_wanted(3, 4), "S03E04"), (_wanted(3), "S03")], ids=["episode", "pack"])
def test_a_release_is_found_whether_it_states_the_year_or_not(item: WantedItem, marker: str) -> None:
    """The year asked for hid the releases that leave it out; one query answers both."""
    undated, dated = (
        f"Doctor.Who.{marker}.MULTi.1080p.WEB.H264-ONE",
        f"Doctor.Who.2005.{marker}.MULTi.1080p.WEB.H264-TWO",
    )
    tracker = _Tracker(undated, dated)

    verdict, _ = _search(tracker, item, (), window=(2005, 2007))

    assert _names(verdict) == [undated, dated]
    assert tracker.asked == [f"Doctor Who {marker}"]


def test_another_show_of_the_title_is_never_taken() -> None:
    """That of 1963 or of 2023, by the year its name states; the season's own year is the show's."""
    own = "Doctor.Who.2005.S01E01.MULTi.1080p.BluRay.x264-GRP"
    others = [f"Doctor.Who.{year}.S01E01.MULTi.1080p.WEB.H264-GRP" for year in (1963, 2023)]
    unsaid = "Doctor.Who.S01E01.MULTi.1080p.WEB.H264-GRP"

    verdict, _ = _search(_Tracker(*others, unsaid, own), _wanted(1, 1), (1963, 2023), window=(2005, 2005))

    assert verdict.chosen is not None
    assert (verdict.chosen.title, _names(verdict)) == (own, [own, unsaid]), "the unsaid one is a person's to pick"
    # Where the season's years are not known, the year of the title judges.
    assert _names(_search(_Tracker(*others, own), _wanted(1, 1), ())[0]) == [own]


@pytest.mark.parametrize(("item", "marker"), [(_wanted(1, 1), "S01E01"), (_wanted(1), "S01")], ids=["episode", "pack"])
def test_the_namesake_a_year_apart_is_told_by_the_year_it_began(item: WantedItem, marker: str) -> None:
    """« Catastrophe » is British in 2015 and French in 2016: one year is what a release's year may be off by."""
    french = f"Catastrophe.2016.{marker}.FRENCH.1080p.WEB.x264-RPL"
    british = f"Catastrophe.2015.{marker}.MULTI.1080p.WEBRip.x265-LOLOPC"
    seconds = "Catastrophe.2016.S02.MULTI.1080p.WEBRip.x265-LOLOPC"
    verdict, _ = _search(_Tracker(french, british), item, (2016,), title="Catastrophe (2015)", window=(2015, 2015))
    assert _names(verdict) == [british]

    # The French one had no second season: that year is the British season's own.
    verdict, _ = _search(_Tracker(seconds), _wanted(2), (), title="Catastrophe (2015)", window=(2015, 2016))
    assert verdict.chosen is not None


@pytest.mark.parametrize(
    ("namesakes", "outcome", "kept"),
    [((1963, 2023), "all_filtered", True), (None, "search_api_error", False)],
    ids=["namesakes", "catalogue-unread"],
)
def test_a_release_that_may_be_a_namesakes_is_left_to_a_person(
    namesakes: tuple[int, ...] | None, outcome: str, kept: bool
) -> None:
    """No name states the year and another show holds the season: none is taken; an outage concludes nothing."""
    unsaid = "Doctor.Who.S01E01.MULTi.1080p.WEB.H264-GRP"
    tracker = _Tracker(unsaid)

    verdict, _ = _search(tracker, _wanted(1, 1), namesakes, window=(2005, 2005))

    assert (verdict.chosen, verdict.outcome) == (None, outcome)
    assert _names(verdict) == ([unsaid] if kept else [])
    assert verdict.refusals == ({RefusalCause.YEAR: 1} if kept else {})
    # What the tracker holds under the year is still asked for: the namesakes' releases may have cut its answer short.
    assert tracker.asked == ["Doctor Who S01E01", "Doctor Who 2005 S01E01"]


@pytest.mark.parametrize("title", ["Doctor Who", "1923", "Blade Runner 2099", "Ted Lasso"])
def test_a_title_that_carries_no_year_costs_nothing_more(title: str) -> None:
    """One query, as before, and the catalogue is not asked."""
    tracker = _Tracker()

    _, catalogue = _search(tracker, _wanted(1, 1), (1963,), title=title)

    assert tracker.asked == [f"{title} S01E01"]
    catalogue.assert_not_called()
    film = WantedItem(media_ref=WHO, kind="movie", status="searching", enqueued_at=0, followed_id=1)
    assert search_spellings(film, "Wicker (2006)", None, 2006) == [("first", "Wicker 2006 2006")]


# --- What the catalogue answers ---------------------------------------------------------------------------------


def _show(provider_id: str, title: str, year: int | None) -> object:
    """A provider's search result."""
    return SimpleNamespace(
        provider_id=provider_id, title=title, original_title="", display_title="", aliases=(), year=year
    )


def _tvdb(seasons: dict[int, list[int]], *found: object) -> tuple[ProviderOtherSeries, MagicMock, list[float]]:
    """The catalogue over a TVDB that holds *found*, their *seasons* by id, and its clock."""
    client = MagicMock()
    client.search_series.return_value = list(found)
    client.get_series.side_effect = lambda one: SimpleNamespace(
        seasons=[SimpleNamespace(season_number=number) for number in seasons[one]]
    )
    registry = MagicMock()
    registry.get.return_value = client
    now = [0.0]
    return ProviderOtherSeries(registry, clock=lambda: now[0]), client, now


def test_the_namesakes_are_the_shows_of_the_title_that_hold_the_season() -> None:
    """Never the show itself, a spin-off, nor one that never had the season."""
    catalogue, client, _ = _tvdb(
        {76107: [0, 1, 2], 436992: [1]},
        _show("78804", "Doctor Who (2005)", 2005),
        _show("76107", "Doctor Who", 1963),
        _show("436992", "Doctor Who (2023)", 2024),
        _show("1", "Doctor Who Confidential", 2005),
    )
    titles = ("Doctor Who (2005)", "Doctor Who (2005)")

    assert catalogue.namesakes(WHO, titles, 1) == (1963, 2024, 2023), "the year of its title is one of its own"
    assert catalogue.namesakes(WHO, titles, 2) == (1963,)
    assert catalogue.namesakes(WHO, titles, 9) == ()
    client.search_series.assert_called_once_with("Doctor Who")
    assert client.get_series.call_count == 2, "each show is read once a day"


def test_a_show_whose_seasons_cannot_be_read_is_an_outage_read_again() -> None:
    """« Not read » is never « it has no such season »."""
    catalogue, client, now = _tvdb({76107: [1]}, _show("76107", "Doctor Who", 1963))
    answer = client.get_series.side_effect
    client.get_series.side_effect = ApiError(provider="tvdb", http_status=503, message="down")

    assert catalogue.namesakes(WHO, ("Doctor Who (2005)",), 2) is None
    client.get_series.side_effect = answer
    now[0] = FAILURE_SECONDS + 1
    assert catalogue.namesakes(WHO, ("Doctor Who (2005)",), 2) == ()
    assert CACHE_SECONDS > FAILURE_SECONDS
