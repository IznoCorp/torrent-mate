"""Every hard filter that can refuse every release of a search names its cause (row 857).

The language and the film's title named theirs; a search refused whole by the resolution floor, the 3D
exclusion, the tracker's category, the tracker's own identifier or the seeders minimum said nothing, and
the follow read « Aucune release conforme au profil » or « La dernière recherche n'a rien conclu ».

Every title and group below is invented.
"""

from __future__ import annotations

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._filters import screen
from personalscraper.acquire.desired import QualityProfile, Resolution
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

_FRENCH = "Quiet.Harbour.2021.MULTi.{res}.WEB.x264-NOGRP"


def _result(
    title: str,
    *,
    resolution: str | None = "1080p",
    seeders: int = 20,
    category: str | None = None,
    tmdb_id: int | None = None,
) -> TrackerResult:
    """A release as a tracker client builds it.

    Args:
        title: The release name.
        resolution: Its parsed resolution token.
        seeders: Its seeders.
        category: The tracker's Newznab category.
        tmdb_id: The TMDB id the tracker attaches, if any.

    Returns:
        The release.
    """
    return TrackerResult(
        provider="c411",
        tracker_id=title[:24],
        title=title,
        size=ByteSize(8_000_000_000),
        seeders=seeders,
        leechers=0,
        resolution=resolution,
        language=parse_title_quality(title)["language"],
        category=category,
        tmdb_id=tmdb_id,
    )


@pytest.mark.parametrize(
    ("result", "profile", "cause"),
    [
        (
            _result(_FRENCH.format(res="720p"), resolution="720p"),
            QualityProfile(min_resolution=Resolution.R1080P),
            RefusalCause.RESOLUTION,
        ),
        (
            _result("Quiet.Harbour.2021.MULTi.WEB.x264-NOGRP", resolution=None),
            QualityProfile(min_resolution=Resolution.R1080P, require_known_resolution=True),
            RefusalCause.RESOLUTION,
        ),
        (
            _result("Quiet.Harbour.2021.3D.Half-SBS.MULTi.1080p.BluRay-NOGRP"),
            QualityProfile(),
            RefusalCause.STEREO_3D,
        ),
        (_result(_FRENCH.format(res="1080p"), category="3010"), QualityProfile(), RefusalCause.NOT_VIDEO),
        (_result("Quiet.Harbour.2021.MULTi.COMPLETE.UHD.BLURAY-NOGRP"), QualityProfile(), RefusalCause.DISC),
        (_result("Quiet.Harbour.2021.BONUS.VOSTFR.1080p.WEB-NOGRP"), QualityProfile(), RefusalCause.EXTRAS),
        (_result("Quiet.Harbour.2021.BONUS.VOSTFR.BluRay.ISO-NOGRP"), QualityProfile(), RefusalCause.EXTRAS),
        (_result(_FRENCH.format(res="1080p"), category="6010"), QualityProfile(), RefusalCause.ADULT),
        (_result(_FRENCH.format(res="1080p"), tmdb_id=42), QualityProfile(), RefusalCause.IDENTITY),
    ],
    ids=[
        "below_floor",
        "unreadable_resolution",
        "stereo_3d",
        "not_video",
        "disc",
        "extras",
        "disc_of_extras",
        "adult",
        "identity",
    ],
)
def test_each_hard_filter_names_its_cause(result: TrackerResult, profile: QualityProfile, cause: RefusalCause) -> None:
    """A release a hard filter refuses is counted under that filter's cause."""
    screened = screen([result], profile, MediaRef(tmdb_id=9_100_001), original_language="en")

    assert screened.survivors == []
    assert screened.refusals == {cause: 1}


class _Registry:
    """Tracker registry stub: the same results for every query."""

    def __init__(self, results: list[TrackerResult]) -> None:
        self._results = results

    def search_candidates(self, query: str, media_type: object, year: int | None) -> SearchOutcome:
        """Answer every query with the same results.

        Args:
            query: The query sent.
            media_type: The medium's kind.
            year: The year sent, if any.

        Returns:
            The results, one tracker queried, none errored.
        """
        return SearchOutcome(results=list(self._results), trackers_queried=1, trackers_errored=0)

    def transports(self) -> dict[str, object]:
        """No transport: the search never grabs.

        Returns:
            An empty map.
        """
        return {}


def _search(results: list[TrackerResult], *, min_seeders: int, profile: QualityProfile | None = None):
    """Search the film « Quiet Harbour » (2021) over *results*.

    Args:
        results: What the fake tracker answers.
        min_seeders: The ranking's seeders minimum.
        profile: The quality profile, the default one when left out.

    Returns:
        The search verdict.
    """
    orchestrator = GrabOrchestrator(
        tracker_registry=_Registry(results),  # type: ignore[arg-type]
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=min_seeders),
        title_resolver=lambda _item: "Quiet Harbour",
        year_resolver=lambda _item: 2021,
        original_language_resolver=lambda _item: "en",
        accepted_audio=frozenset({"VF"}),
        bandwidth=BandwidthConfig(),
    )
    item = WantedItem(
        media_ref=MediaRef(tmdb_id=9_100_001), kind="movie", status="searching", enqueued_at=0, followed_id=1
    )
    return orchestrator.search(item, profile or QualityProfile())


def test_a_search_whose_releases_all_lack_seeders_names_the_seeders_cause() -> None:
    """Two French releases, both under the seeders minimum: the dead swarm is said, with its count."""
    releases = [
        _result(_FRENCH.format(res="1080p"), seeders=1),
        _result(_FRENCH.format(res="2160p"), resolution="2160p", seeders=0),
    ]

    verdict = _search(releases, min_seeders=5)

    assert verdict.outcome == "no_seeders"
    assert verdict.found is None, "a dead swarm still concludes nothing about what can be taken"
    assert verdict.raw_count == 2
    assert dict(verdict.refusals) == {RefusalCause.SEEDERS: 2}


def test_a_dead_swarm_counts_the_hard_filters_refusals_beside_the_seeders() -> None:
    """One release under the floor, one French with no seeder: each is under its own cause."""
    releases = [
        _result(_FRENCH.format(res="720p"), resolution="720p", seeders=50),
        _result(_FRENCH.format(res="1080p"), seeders=0),
    ]

    verdict = _search(releases, min_seeders=5, profile=QualityProfile(min_resolution=Resolution.R1080P))

    assert verdict.outcome == "no_seeders"
    assert dict(verdict.refusals) == {RefusalCause.RESOLUTION: 1, RefusalCause.SEEDERS: 1}


def test_a_search_refused_by_the_floor_alone_names_the_resolution() -> None:
    """All releases under the floor: ``all_filtered`` with the resolution cause, not a bare refusal."""
    releases = [
        _result(_FRENCH.format(res="720p"), resolution="720p"),
        _result(_FRENCH.format(res="480p"), resolution="480p"),
    ]

    verdict = _search(releases, min_seeders=0, profile=QualityProfile(min_resolution=Resolution.R1080P))

    assert verdict.outcome == "all_filtered"
    assert verdict.raw_count == 2
    assert dict(verdict.refusals) == {RefusalCause.RESOLUTION: 2}
