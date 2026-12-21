"""The acquisition search says what it filtered, so a prod log can prove or refute a row.

Prod 2026-12-20/21 (report-proofs-1221-prod, candidate 4):

1. a movie search (« LOLA ») ended ``all_filtered`` with ``dedup_complete input_count 0``
   and no event naming the raw hit count or the filter that emptied it;
2. the season probe of « Les Groos » S01 left ONE survivor on every pass, and nothing
   named it — the 2022 pack or the 2026 one the year window exists to drop.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator, filter_to_season
from personalscraper.api._units import ByteSize
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef


def _result(title: str, info_hash: str = "aaaa1234", category: str | None = None) -> TrackerResult:
    """A TrackerResult that survives the hard filters (1080p, seeded)."""
    return TrackerResult(
        provider="c411",
        tracker_id=title[:8],
        title=title,
        size=ByteSize(10_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash=info_hash,
        download_url="https://c411.test/torrent/1",
        category=category,
    )


def _item(kind: str, season: int | None = None) -> WantedItem:
    """A claimed wanted item of a followed title."""
    return WantedItem(
        media_ref=MediaRef(tmdb_id=941019),
        kind=kind,  # type: ignore[arg-type]
        status="searching",
        enqueued_at=1_700_000_000,
        followed_id=76,
        season=season,
        episode=None,
    )


class _Registry:
    """Tracker registry stub: the same results for every query."""

    def __init__(self, results: list[TrackerResult]) -> None:
        self._results = results

    def search_candidates(self, query: str, media_type: object, year: int | None) -> SearchOutcome:
        """Return the canned results."""
        return SearchOutcome(results=list(self._results), trackers_queried=1, trackers_errored=0)

    def transports(self) -> dict[str, object]:
        """No transport: the search never grabs."""
        return {}


def _orchestrator(results: list[TrackerResult], title: str) -> GrabOrchestrator:
    """An orchestrator over a stub registry, for a title the follow knows."""
    return GrabOrchestrator(
        tracker_registry=_Registry(results),  # type: ignore[arg-type]
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        title_resolver=lambda _item: title,
        year_resolver=lambda _item: 2025,
        bandwidth=BandwidthConfig(),
    )


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    """The structlog event dicts of one event name, read from the stdlib records."""
    return [record.msg for record in caplog.records if isinstance(record.msg, dict) and record.msg.get("event") == name]


class TestAllFilteredNamesItsFilter:
    """An ``all_filtered`` search logs the raw hits and the stage that emptied them."""

    def test_movie_identity_filter_emptied_the_search(self, caplog: pytest.LogCaptureFixture) -> None:
        """Two raw hits, none of them the wanted film: the identity filter is named."""
        other_films = [
            _result("Lola.vers.la.mer.2019.FRENCH.1080p.WEB-DL.x264-GRP", "bbbb0001"),
            _result("Lola.2022.MULTi.1080p.WEB.x265-GRP", "bbbb0002"),
        ]
        orch = _orchestrator(other_films, "LOLA")

        with caplog.at_level(logging.INFO):
            verdict = orch.search(_item("movie"), QualityProfile())

        assert verdict.outcome == "all_filtered"
        [event] = _events(caplog, "acquire.search.all_filtered")
        assert event["raw_hits"] == 2
        assert event["emptied_by"] == "movie_identity"
        assert event["kind"] == "movie"

    def test_hard_filters_emptied_the_search(self, caplog: pytest.LogCaptureFixture) -> None:
        """A release naming the film but of a non-video category: the hard filters are named."""
        book = _result("LOLA.2025.EPUB-GRP", "bbbb0003", category="7010")
        orch = _orchestrator([book], "LOLA")

        with caplog.at_level(logging.INFO):
            verdict = orch.search(_item("movie"), QualityProfile())

        assert verdict.outcome == "all_filtered"
        [event] = _events(caplog, "acquire.search.all_filtered")
        assert event["raw_hits"] == 1
        assert event["emptied_by"] == "hard_filters"


class TestSeasonSurvivorsAreNamed:
    """``filter_to_season`` names each pack it keeps and the year window's verdict on it."""

    WINDOW = (2022, 2023)

    def test_a_pack_inside_the_window_is_named(self, caplog: pytest.LogCaptureFixture) -> None:
        """The 2022 pack of season 1 survives: its title, year and verdict are logged."""
        pack = _result("Les.Groos.2022.S01.VFF.1080p.WEB-GRP")

        with caplog.at_level(logging.INFO):
            kept = filter_to_season([pack], 1, expected_count=13, titles=["Les Groos"], year_window=self.WINDOW)

        assert kept == [pack]
        [event] = _events(caplog, "acquire.filter.season_survivor")
        assert event["title"] == pack.title
        assert event["parsed_year"] == 2022
        assert event["year_window"] == self.WINDOW
        assert event["year_verdict"] == "inside_window"

    def test_a_pack_without_a_year_says_the_window_could_not_judge(self, caplog: pytest.LogCaptureFixture) -> None:
        """A release naming no year passes unchecked, and the log says so."""
        pack = _result("Les.Groos.S01.VFF.1080p.WEB-GRP")

        with caplog.at_level(logging.INFO):
            filter_to_season([pack], 1, expected_count=13, titles=["Les Groos"], year_window=self.WINDOW)

        [event] = _events(caplog, "acquire.filter.season_survivor")
        assert event["year_verdict"] == "no_year"
