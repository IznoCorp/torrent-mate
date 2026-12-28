"""A search concludes once every tracker had its chance, not at the first one that answers.

The replay of 2026-12-28 on dev: « Short Cuts : Rebecca d'Alfred Hitchcock » was on v3x and on
c411, the first spelling was answered by c411 alone, the search stopped there and the ranking,
which prefers v3x, never saw its copy: the grab opened an obligation on the wrong tracker.
"""

from __future__ import annotations

from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize


class _Tracker:
    """A tracker that answers some spellings and none of the others."""

    def __init__(self, name: str, answers: dict[str, str], *, fails: bool = False) -> None:
        """Bind what it answers: the release's name by query."""
        self.provider_name = name
        self._answers = answers
        self._fails = fails
        self.asked: list[str] = []

    def search(self, query: str, media_type: MediaType, year: int | None = None) -> list[TrackerResult]:
        """Record the query; answer its release, if any."""
        self.asked.append(query)
        if self._fails:
            raise ApiError(provider=self.provider_name, http_status=503, message="down")
        title = self._answers.get(query)
        if title is None:
            return []
        return [
            TrackerResult(
                provider=self.provider_name,
                tracker_id=title,
                title=title,
                size=ByteSize(2_000_000_000),
                seeders=40,
                leechers=0,
                resolution="1080p",
                info_hash=f"{self.provider_name}-{title}".lower(),
                download_url=f"https://{self.provider_name}.test/{title}",
            )
        ]


def _search(title: str, *trackers: _Tracker, item: WantedItem, original: str | None = None):
    """Search *title* over the trackers, in order."""
    registry = TrackerRegistry(
        trackers={one.provider_name: one for one in trackers},  # type: ignore[misc]
        priority=[one.provider_name for one in trackers],
        ranking=RankingConfig(min_seeders=0),
    )
    return GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        title_resolver=lambda _i: title,
        year_resolver=lambda _i: 2026 if item.kind == "movie" else None,
        original_title_resolver=lambda _i: original,
        bandwidth=BandwidthConfig(),
    ).search(item, QualityProfile())


FILM = WantedItem(media_ref=MediaRef(tmdb_id=9_100_001), kind="movie", status="searching", enqueued_at=0, followed_id=1)
EPISODE = WantedItem(
    media_ref=MediaRef(tvdb_id=9_100_002),
    kind="episode",
    season=1,
    episode=3,
    status="searching",
    enqueued_at=0,
    followed_id=2,
)


def _found_on(verdict) -> set[str]:
    """The trackers whose copy reached the ranking."""
    return {one.provider for one, _score in verdict.ranked}


def test_the_replayed_film_reaches_the_ranking_from_both_trackers() -> None:
    """v3x answers « d Alfred » alone, c411 both spellings: the first query reaches both."""
    name = "Short.Cuts.Rebecca.d'Alfred.Hitchcock.2026.FRENCH.1080p.WEB.H264"
    spaced, glued = (f"Short Cuts Rebecca {word} Hitchcock 2026" for word in ("d Alfred", "dAlfred"))
    v3x = _Tracker("v3x", {spaced: f"{name}-ONE"})
    # What the first query was on dev: the colon kept, the apostrophe dropped.
    replayed = "Short Cuts : Rebecca dAlfred Hitchcock 2026"
    c411 = _Tracker("c411", {query: f"{name}-TWO" for query in (spaced, glued, replayed)})

    verdict = _search("Short Cuts : Rebecca d'Alfred Hitchcock", v3x, c411, item=FILM)

    assert _found_on(verdict) == {"v3x", "c411"}
    assert (v3x.asked, c411.asked) == ([spaced], [spaced])


def test_a_tracker_that_answered_nothing_is_asked_its_next_spelling_and_the_served_one_is_not() -> None:
    """One tracker's release is spelled ``80s``: the other's answer does not end the search."""
    v3x = _Tracker("v3x", {"Soixante 80s 2026": "Soixante.80s.2026.FRENCH.1080p.WEB.H264-ONE"})
    c411 = _Tracker("c411", {"Soixante 80 s 2026": "Soixante.80.s.2026.FRENCH.1080p.WEB.H264-TWO"})

    verdict = _search("Soixante 80's", v3x, c411, item=FILM)

    assert _found_on(verdict) == {"v3x", "c411"}
    assert verdict.outcome == "available"
    assert v3x.asked == ["Soixante 80 s 2026", "Soixante 80s 2026"]
    assert c411.asked == ["Soixante 80 s 2026"]


def test_an_episode_is_asked_in_the_original_title_where_a_tracker_answered_nothing() -> None:
    """The same for a show's episode: the original title is sent to the tracker still empty-handed."""
    v3x = _Tracker("v3x", {"Dead to Me S01E03": "Dead.to.Me.S01E03.MULTi.1080p.WEB.H264-ONE"})
    c411 = _Tracker("c411", {"L Heritiere S01E03": "L.Heritiere.S01E03.MULTi.1080p.WEB.H264-TWO"})

    verdict = _search("L'H\u00e9riti\u00e8re", v3x, c411, item=EPISODE, original="Dead to Me")

    assert _found_on(verdict) == {"v3x", "c411"}
    assert v3x.asked == ["L Heritiere S01E03", "Dead to Me S01E03"]
    assert c411.asked == ["L Heritiere S01E03"]


def test_a_tracker_in_error_is_not_asked_again_beside_one_that_answered() -> None:
    """A tracker that errored did not miss the title: no spelling is spent on it."""
    v3x = _Tracker("v3x", {}, fails=True)
    c411 = _Tracker("c411", {"Soixante 80 s 2026": "Soixante.80.s.2026.FRENCH.1080p.WEB.H264-TWO"})

    verdict = _search("Soixante 80's", v3x, c411, item=FILM)

    assert _found_on(verdict) == {"c411"}
    assert len(v3x.asked) == 1


def test_a_fruitless_search_sends_four_queries_at_most() -> None:
    """The bound: two spellings of two titles, to each tracker."""
    v3x = _Tracker("v3x", {})

    verdict = _search("L'\u00c9t\u00e9 d'une vie", v3x, item=FILM, original="Summer's End")

    assert v3x.asked == [
        "L Ete d une vie 2026",
        "Summer s End 2026",
        "LEte dune vie 2026",
        "Summers End 2026",
    ]
    assert verdict.outcome == "no_candidates"
