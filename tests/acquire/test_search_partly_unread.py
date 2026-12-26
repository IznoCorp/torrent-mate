"""Row 709 — a search read in part never concludes « nothing ».

A tracker in error, or held off by the engine, beside a healthy one that holds nothing to take, and a
retry query that could not be read, each left the verdict a concluded miss (``found = 0``): two of
them arm the season-pack escalation.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import INCONCLUSIVE_OUTCOMES, GrabOrchestrator
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize


def _result(title: str) -> TrackerResult:
    """A release that survives the hard filters."""
    return TrackerResult(
        provider="c411",
        tracker_id=title[:8],
        title=title,
        size=ByteSize(10_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash="aaaa1234",
        download_url="https://c411.test/torrent/1",
    )


class _Registry:
    """A registry answering each query with a canned outcome, or raising."""

    def __init__(self, answer: Callable[[str], SearchOutcome]) -> None:
        self._answer = answer
        self.queries: list[str] = []

    def search_candidates(self, query: str, media_type: object, year: int | None) -> SearchOutcome:
        """Record the query and answer it."""
        self.queries.append(query)
        return self._answer(query)

    def transports(self) -> dict[str, object]:
        """No transport: nothing is grabbed."""
        return {}


def _orchestrator(registry: _Registry, *, original_title: str | None = None) -> GrabOrchestrator:
    """A search-only orchestrator for the show « Test Show »."""
    return GrabOrchestrator(
        tracker_registry=registry,  # type: ignore[arg-type]
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        title_resolver=lambda _item: "Test Show",
        original_title_resolver=lambda _item: original_title,
        bandwidth=BandwidthConfig(),
    )


def _episode() -> WantedItem:
    """Episode 3 of season 1 of the followed show."""
    return WantedItem(
        media_ref=MediaRef(tvdb_id=990709),
        kind="episode",
        status="searching",
        enqueued_at=1_700_000_000,
        followed_id=37,
        season=1,
        episode=3,
    )


_OTHER_EPISODE = _result("Test.Show.S01E01.FRENCH.1080p.WEB.H264-GRP")
_THE_EPISODE = _result("Test.Show.S01E03.FRENCH.1080p.WEB.H264-GRP")


def test_an_errored_tracker_beside_a_healthy_one_concludes_no_miss() -> None:
    """One tracker answers releases that are not the episode, the other raised: the search did not conclude."""
    registry = _Registry(
        lambda _q: SearchOutcome(
            results=[_OTHER_EPISODE], trackers_queried=2, trackers_errored=1, errored_names=["torr9"]
        )
    )

    verdict = _orchestrator(registry).search(_episode(), QualityProfile())

    assert verdict.outcome == "trackers_degraded"
    assert verdict.outcome in INCONCLUSIVE_OUTCOMES and verdict.found is None


def test_a_held_off_tracker_beside_a_healthy_one_concludes_no_miss() -> None:
    """A tracker the engine holds off was not asked: an empty answer of the other is not « nothing »."""
    registry = _Registry(lambda _q: SearchOutcome(results=[], trackers_queried=1, held_off_names=["torr9"]))

    verdict = _orchestrator(registry).search(_episode(), QualityProfile())

    assert verdict.outcome == "trackers_degraded"


def test_a_retry_that_could_not_be_read_concludes_no_miss() -> None:
    """The first query found nothing, the original-title one met an outage: what it holds is not known."""

    def answer(query: str) -> SearchOutcome:
        if "Original" in query:
            raise ApiError(provider="c411", http_status=503, message="unavailable")
        return SearchOutcome(results=[], trackers_queried=1)

    registry = _Registry(answer)

    verdict = _orchestrator(registry, original_title="Original Show").search(_episode(), QualityProfile())

    assert len(registry.queries) == 2
    assert verdict.outcome == "search_api_error"


def test_a_release_to_take_stands_beside_an_errored_tracker() -> None:
    """What a healthy tracker offers is taken whatever the other one did."""
    registry = _Registry(
        lambda _q: SearchOutcome(
            results=[_THE_EPISODE], trackers_queried=2, trackers_errored=1, errored_names=["torr9"]
        )
    )

    verdict = _orchestrator(registry).search(_episode(), QualityProfile())

    assert verdict.outcome == "available"


def test_a_whole_search_that_finds_nothing_still_concludes() -> None:
    """Every tracker answered: the miss is a concluded one, as before."""
    registry = _Registry(lambda _q: SearchOutcome(results=[_OTHER_EPISODE], trackers_queried=2))

    verdict = _orchestrator(registry).search(_episode(), QualityProfile())

    assert verdict.outcome == "no_matching_episode" and verdict.found == 0


class _Client:
    """A tracker client answering nothing."""

    def search(self, query: str, media_type: object, year: int | None) -> list[TrackerResult]:
        """Return no release."""
        return []


@pytest.mark.parametrize("held", [("torr9",), ()])
def test_the_registry_names_the_trackers_it_held_off(held: tuple[str, ...]) -> None:
    """A tracker held off for a failure is neither queried nor forgotten."""
    registry = TrackerRegistry(
        trackers={"c411": _Client(), "torr9": _Client()},  # type: ignore[dict-item]
        priority=["c411", "torr9"],
        ranking=RankingConfig(min_seeders=0),
        health=lambda name: name in held,
    )

    outcome = registry.search_candidates("Test Show S01E03", MediaType.TV, None)

    assert outcome.held_off_names == list(held)
    assert outcome.trackers_queried == 2 - len(held)
    assert outcome.partly_unread is bool(held)
