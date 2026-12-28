"""A search concludes once every tracker had its chance, not at the first one that answers.

The replay of 2026-12-28 on dev: « Short Cuts : Rebecca d'Alfred Hitchcock » was on v3x and on
c411, the first spelling was answered by c411 alone, the search stopped there and the ranking,
which prefers v3x, never saw its copy: the grab opened an obligation on the wrong tracker.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from personalscraper.acquire._query import build_search_query
from personalscraper.acquire.desired import HeldCopy, QualityProfile, SourceCriteria, source_criteria_to_json
from personalscraper.acquire.domain import WantedItem, unhashable_token
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig, RankingCriterion
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize


class _Tracker:
    """A tracker that answers some spellings and none of the others."""

    def __init__(
        self, name: str, answers: dict[str, str], *, fails: bool = False, dead: str = "", hashless: str = ""
    ) -> None:
        """Bind what it answers: the release's name by query."""
        self.provider_name = name
        self._answers = answers
        self._fails = fails
        self._dead = dead
        self._hashless = hashless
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
                seeders=0 if title == self._dead else 40,
                leechers=0,
                resolution="2160p" if "2160p" in title else "1080p",
                info_hash=None if title == self._hashless else f"{self.provider_name}-{title}".lower(),
                download_url=f"https://{self.provider_name}.test/{title}",
            )
        ]


def _search(
    title: str,
    *trackers: _Tracker,
    item: WantedItem,
    original: str | None = None,
    ranking: RankingConfig | None = None,
    tried: frozenset[str] = frozenset(),
):
    """Search *title* over the trackers, in order."""
    ranking = ranking or RankingConfig(min_seeders=0)
    registry = TrackerRegistry(
        trackers={one.provider_name: one for one in trackers},  # type: ignore[misc]
        priority=[one.provider_name for one in trackers],
        ranking=ranking,
    )
    return GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=ranking,
        title_resolver=lambda _i: title,
        year_resolver=lambda _i: 2026 if item.kind == "movie" else None,
        original_title_resolver=lambda _i: original,
        bandwidth=BandwidthConfig(),
    ).search(item, QualityProfile(), exclude_hashes=tried)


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


@pytest.mark.parametrize("why", ["in place", "no better", "tried", "tried, no hash", "dead"])
def test_a_tracker_holding_nothing_to_take_is_asked_the_original_title(why: str) -> None:
    """« Remplacer » said « it is the version in place » of a tracker whose better copy its original title finds."""
    first, better = "Havre.Calme.2026.MULTi.1080p.WEB.H264-ONE", "Quiet.Harbour.2026.MULTi.2160p.WEB.H264-TWO"
    c411 = _Tracker(
        "c411",
        {"Havre Calme 2026": first, "Quiet Harbour 2026": better},
        dead=first if why == "dead" else "",
        hashless=first if why == "tried, no hash" else "",
    )
    held = {
        "in place": HeldCopy(release=first, size_bytes=2_000_000_000),
        "no better": HeldCopy(resolution="1080p", size_bytes=2_000_000_000),
    }.get(why)
    item = (
        FILM if held is None else replace(FILM, criteria_json=source_criteria_to_json(SourceCriteria(held_copy=held)))
    )
    tried = {"tried": f"c411-{first}".lower(), "tried, no hash": unhashable_token("c411", first)}.get(why)

    verdict = _search(
        "Havre Calme",
        c411,
        item=item,
        original="Quiet Harbour",
        ranking=RankingConfig(
            min_seeders=1, criteria=[RankingCriterion(field="resolution", weight=1, values={"2160p": 20, "1080p": 10})]
        ),
        tried=frozenset() if tried is None else frozenset({tried}),
    )

    assert c411.asked == ["Havre Calme 2026", "Quiet Harbour 2026"]
    assert [one.title for one, _score in verdict.ranked] == [better]


def test_a_tracker_with_a_copy_to_take_is_not_asked_beside_one_that_holds_the_copy_in_place() -> None:
    """The next spelling goes to the tracker that has nothing to take, four at most, and to no other."""
    held = "Havre.Calme.2026.MULTi.1080p.WEB.H264-ONE"
    v3x = _Tracker("v3x", {"Havre Calme 2026": "Havre.Calme.2026.MULTi.1080p.BluRay.H264-TWO"})
    c411 = _Tracker("c411", {"Havre Calme 2026": held})
    criteria = source_criteria_to_json(SourceCriteria(held_copy=HeldCopy(release=held, size_bytes=2_000_000_000)))

    verdict = _search("Havre Calme", v3x, c411, item=replace(FILM, criteria_json=criteria), original="Quiet Harbour")

    assert _found_on(verdict) == {"v3x"}
    assert v3x.asked == ["Havre Calme 2026"]
    assert c411.asked == ["Havre Calme 2026", "Quiet Harbour 2026"]


def test_a_dollar_inside_a_word_reaches_the_tracker_as_an_s() -> None:
    """« pa$ » was sent as « pa », which no release is named; an amount keeps its number alone."""
    c411 = _Tracker("c411", {"L amour n a pas de prix 2026": "L.Amour.N.A.Pas.De.Prix.2026.FRENCH.1080p.WEB.H264-ONE"})

    # french-ok: the played film's title, the letters under test
    verdict = _search("L'amour n'a pa$ de prix", c411, item=FILM)

    assert _found_on(verdict) == {"c411"}
    assert [build_search_query(FILM, one) for one in ("Ke$ha", "$ave", "US$100", "5 $ a Day")] == [
        "Kesha",
        "save",
        "US 100",
        "5 a Day",
    ]


@pytest.mark.parametrize(
    ("title", "query", "release"),
    [
        ("$5 a Day", "5 a Day 2026", "5.A.Day.2026.MULTi.1080p.WEB.H264-ONE"),
        ("$9.99", "9 99 2026", "9.99.2026.MULTi.1080p.WEB.H264-ONE"),
        ("US$100", "US 100 2026", "US.100.2026.MULTi.1080p.WEB.H264-ONE"),
        ("Le Casse a 100$", "Le Casse a 100 2026", "Le.Casse.A.100.2026.MULTi.1080p.WEB.H264-ONE"),
    ],
)
def test_an_amount_in_a_title_is_found_and_taken(title: str, query: str, release: str) -> None:
    """The filter still read « $5 » as « s5 »: the release the query found was refused as another film."""
    verdict = _search(title, _Tracker("c411", {query: release}), item=FILM)

    assert [one.title for one, _score in verdict.ranked] == [release]


@pytest.mark.parametrize(
    ("title", "query", "release"),
    [
        ("$5 a Day", "5 a Day 2026", "6.A.Day.2026.MULTi.1080p.WEB.H264-ONE"),
        ("US$100", "US 100 2026", "US.200.2026.MULTi.1080p.WEB.H264-ONE"),
        ("$", "$ 2026", "Havre.Calme.2026.MULTi.1080p.WEB.H264-ONE"),
    ],
)
def test_the_sign_read_apart_takes_no_other_film(title: str, query: str, release: str) -> None:
    """Another amount is another film, and a title of the sign alone still names something."""
    assert _search(title, _Tracker("c411", {query: release}), item=FILM).ranked == ()
