"""A replacement never takes a release the ranking does not score strictly above the copy in place (row 1012).

The replacement's want carries the held copy's facts (its resolution, its source, its size, as the library
knows them) in its criteria. The engine scores the held copy and every candidate with the operator's ranking,
over the facts the held copy has, and refuses a candidate that does not score strictly above it: a worse
release, or an identical one, never replaces a film. The refusal is typed (``not_better``) and counted, so
the card says why nothing was taken. A copy whose resolution the library never read gives the engine nothing
to compare with: the person confirmed knowing it, and the profile alone chooses.

Every title and group below is invented.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.desired import (
    QualityProfile,
    Resolution,
    SourceCriteria,
    source_criteria_from_json,
    source_criteria_to_json,
)
from personalscraper.acquire.domain import WantedItem, held_pick_of, unhashable_token
from personalscraper.acquire.held_copy import HeldCopy, above_held
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingConfig, RankingCriterion, ThresholdEntry
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

_NAME = "Quiet.Harbour.2021.MULTi.{res}.{source}.x264-NOGRP"
_GB = 1_000_000_000

#: The operator's ranking: the resolution first, then the source; seeders and a freeleech bonus
#: beside, which say nothing of the film's quality, and the points of the size an older file still holds.
RANKING = RankingConfig(
    min_seeders=0,
    criteria=[
        RankingCriterion(field="resolution", weight=4, values={"2160p": 20, "1080p": 15, "720p": 10}),
        RankingCriterion(field="source", weight=2, values={"BluRay": 15, "WEB-DL": 10}),
        RankingCriterion(
            field="size", thresholds=[ThresholdEntry(at=0, score=0), ThresholdEntry(at=5 * _GB, score=10)]
        ),
        RankingCriterion(
            field="seeders",
            weight=2,
            prefer="higher",
            thresholds=[ThresholdEntry(at=0, score=0), ThresholdEntry(at=100, score=22)],
        ),
    ],
)


def _release(
    resolution: str, source: str = "WEB-DL", *, size_gb: int = 8, seeders: int = 20, freeleech: bool = False
) -> TrackerResult:
    """A release of the film as a tracker client builds it.

    Args:
        resolution: Its resolution token.
        source: Its source token.
        size_gb: Its size, in gigabytes.
        seeders: Its seeders.
        freeleech: Whether its tracker serves it freeleech.

    Returns:
        The release.
    """
    title = _NAME.format(res=resolution, source=source)
    return TrackerResult(
        provider="c411",
        tracker_id=f"{resolution}-{source}-{size_gb}-{seeders}",
        title=title,
        size=ByteSize(size_gb * _GB),
        seeders=seeders,
        leechers=0,
        resolution=resolution,
        source=source,
        language=parse_title_quality(title)["language"],
        info_hash=hashlib.sha1(f"{resolution}-{source}-{size_gb}-{seeders}".encode()).hexdigest(),  # noqa: S324
        is_freeleech=freeleech,
    )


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
        """No transport: nothing is fetched.

        Returns:
            An empty map.
        """
        return {}


#: A ranking that puts 1080p before 2160p, for its weight: the preference of whoever keeps a light library.
LIGHT_RANKING = RankingConfig(
    min_seeders=0,
    criteria=[
        RankingCriterion(field="resolution", weight=4, values={"2160p": 8, "1080p": 20, "720p": 12}),
        RankingCriterion(field="source", weight=2, values={"BluRay": 15, "WEB-DL": 10}),
    ],
)


def _orchestrator(
    results: list[TrackerResult], min_seeders: int = 0, ranking: RankingConfig = RANKING
) -> GrabOrchestrator:
    """An orchestrator over a tracker that answers *results*.

    Args:
        results: What the fake tracker answers.
        min_seeders: The ranking's seeders minimum.
        ranking: The operator's ranking.

    Returns:
        The orchestrator, with no torrent client.
    """
    return GrabOrchestrator(
        tracker_registry=_Registry(results),  # type: ignore[arg-type]
        torrent_client=None,
        event_bus=EventBus(),
        ranking=ranking.model_copy(update={"min_seeders": min_seeders}),
        title_resolver=lambda _item: "Quiet Harbour",
        year_resolver=lambda _item: 2021,
        original_language_resolver=lambda _item: "en",
        accepted_audio=frozenset({"VF"}),
        bandwidth=BandwidthConfig(),
    )


def _want(held: HeldCopy | None, asked: Resolution | None = None) -> WantedItem:
    """The film's want, carrying the held copy's facts when it is a replacement's.

    Args:
        held: The held copy, ``None`` for an ordinary want.
        asked: The quality the replacement asks for, ``None`` for whatever the ranking puts above the copy.

    Returns:
        The want.
    """
    return WantedItem(
        media_ref=MediaRef(tmdb_id=9_100_001),
        kind="movie",
        status="searching",
        enqueued_at=0,
        followed_id=1,
        id=7,
        criteria_json=None
        if held is None
        else source_criteria_to_json(SourceCriteria(held_copy=held, preferred_resolution=asked)),
    )


HELD_1080_WEB = HeldCopy(resolution="1080p", source="WEB-DL", size_bytes=8 * _GB)


class TestTheCriteria:
    """The request carries the held copy's facts."""

    def test_the_facts_round_trip_through_the_wants_criteria(self) -> None:
        """Resolution, source and size are read back as they were written."""
        blob = source_criteria_to_json(SourceCriteria(held_copy=HELD_1080_WEB))

        assert source_criteria_from_json(blob).held_copy == HELD_1080_WEB

    def test_criteria_with_no_held_copy_keep_their_old_shape(self) -> None:
        """An ordinary want's criteria name no held copy, and decode to none."""
        blob = source_criteria_to_json(SourceCriteria())

        assert "held_copy" not in json.loads(blob)
        assert source_criteria_from_json(blob).held_copy is None

    def test_a_copy_with_no_resolution_is_unknown(self) -> None:
        """The size alone says nothing of the quality: the facts are known with the resolution."""
        assert HeldCopy(resolution=None, source=None, size_bytes=8 * _GB).known is False
        assert HELD_1080_WEB.known is True


class TestAboveHeld:
    """The comparison: the operator's ranking, over the facts the held copy has."""

    def _kept(self, held: HeldCopy, *releases: TrackerResult) -> tuple[list[str], int]:
        """The releases kept and how many were refused.

        Args:
            held: The held copy.
            *releases: The ranked candidates.

        Returns:
            ``(tracker ids kept, refused count)``.
        """
        kept, refused = above_held([(one, 0) for one in releases], held, RANKING, asked=None)
        return [one.tracker_id for one, _score in kept], refused

    def test_a_higher_resolution_is_kept(self) -> None:
        """2160p over a 1080p copy scores above it."""
        assert self._kept(HELD_1080_WEB, _release("2160p")) == (["2160p-WEB-DL-8-20"], 0)

    def test_a_lower_resolution_is_refused(self) -> None:
        """720p never replaces a 1080p copy."""
        assert self._kept(HELD_1080_WEB, _release("720p", "BluRay")) == ([], 1)

    def test_an_identical_release_is_refused(self) -> None:
        """The same resolution and source: not strictly above."""
        assert self._kept(HELD_1080_WEB, _release("1080p")) == ([], 1)

    @pytest.mark.parametrize("size_gb", [2, 14])
    def test_the_same_quality_at_another_weight_is_refused(self, size_gb: int) -> None:
        """A held copy is replaced neither by a lighter release of its quality nor by a heavier one."""
        held = HeldCopy(resolution="1080p", source="WEB-DL", size_bytes=4 * _GB)

        assert self._kept(held, _release("1080p", size_gb=size_gb)) == ([], 1)

    def test_a_better_source_at_the_same_resolution_is_kept(self) -> None:
        """BluRay over a WEB-DL copy of the same resolution scores above it."""
        assert self._kept(HELD_1080_WEB, _release("1080p", "BluRay")) == (["1080p-BluRay-8-20"], 0)

    def test_seeders_and_freeleech_lift_no_release_above_the_copy(self) -> None:
        """A well-seeded freeleech release of the same quality is still the same quality."""
        assert self._kept(HELD_1080_WEB, _release("1080p", seeders=500, freeleech=True)) == ([], 1)

    def test_a_fact_the_copy_lacks_is_not_compared(self) -> None:
        """A copy whose source no name tells is compared on its resolution alone."""
        held = HeldCopy(resolution="1080p", source=None, size_bytes=8 * _GB)

        assert self._kept(held, _release("1080p", "BluRay"), _release("2160p")) == (["2160p-WEB-DL-8-20"], 1)

    @pytest.mark.parametrize("quality", ["1080p", None])
    def test_the_release_the_copy_was_filed_from_is_refused_on_any_tracker(self, quality: str | None) -> None:
        """The play of 2026-12-27: v3x's copy of the c411 release just filed replaced it with the same files."""
        name = "Quiet Harbour 2021 MULTi 1080p WEB-DL x264-NOGRP"
        held = HeldCopy(resolution=quality, source=None, size_bytes=8 * _GB, release=name)

        assert self._kept(held, _release("1080p"), _release("2160p")) == (["2160p-WEB-DL-8-20"], 1)

    def test_another_cut_under_the_same_words_is_another_release(self) -> None:
        """A size apart is another encode: only its quality is compared."""
        held = HeldCopy(size_bytes=3 * _GB, release="Quiet Harbour 2021 MULTi 1080p WEB-DL x264-NOGRP")

        assert self._kept(held, _release("1080p")) == (["1080p-WEB-DL-8-20"], 0)


class TestTheSearch:
    """The engine's verdict on a replacement's want."""

    def test_a_search_that_finds_nothing_better_refuses_with_its_typed_cause(self) -> None:
        """A lower and an identical release: nothing is takeable, and the cause is counted."""
        verdict = _orchestrator([_release("720p"), _release("1080p")]).search(_want(HELD_1080_WEB), QualityProfile())

        assert verdict.outcome == "all_filtered"
        assert verdict.found == 0 and verdict.ranked == ()
        assert dict(verdict.refusals) == {RefusalCause.NOT_BETTER: 2}

    def test_the_copy_in_place_found_alone_is_said_for_what_it_is(self) -> None:
        """Its hash is excluded: the search concluded « no seeders » of a release well shared, cause unsaid.

        The replay of 2026-12-28: « sans conclusion », « Non vérifié », on every search of a replacement.
        """
        held = _release("1080p", seeders=89)
        assert held.info_hash is not None
        want = _want(HeldCopy(resolution="1080p", source="WEB-DL", size_bytes=8 * _GB, release=held.title))

        verdict = _orchestrator([held]).search(want, QualityProfile(), exclude_hashes=frozenset({held.info_hash}))

        assert (verdict.outcome, verdict.found) == ("all_filtered", 0)
        assert dict(verdict.refusals) == {RefusalCause.HELD_COPY: 1}

    def test_the_copy_in_place_is_counted_apart_from_what_is_worse(self) -> None:
        """The same release on another tracker, and a worse one: each under its own cause."""
        same, worse = _release("1080p"), _release("720p")
        want = _want(HeldCopy(resolution="1080p", source="WEB-DL", size_bytes=8 * _GB, release=same.title))

        verdict = _orchestrator([same, worse]).search(want, QualityProfile())

        assert verdict.outcome == "all_filtered"
        assert dict(verdict.refusals) == {RefusalCause.NOT_BETTER: 1, RefusalCause.HELD_COPY: 1}

    @pytest.mark.parametrize("hashed", [True, False], ids=["hash", "no-hash"])
    def test_a_release_already_tried_is_not_said_shared_by_nobody(self, hashed: bool) -> None:
        """Removed by hand and shared by fifty people, it was « no seeders »; a dead one beside it keeps that word."""
        tried, dead = _release("1080p", seeders=50), _release("2160p", seeders=0)
        if not hashed:
            tried = replace(tried, info_hash=None)
        known = frozenset({(tried.info_hash or unhashable_token(tried.provider, tried.tracker_id)).lower()})

        alone = _orchestrator([tried], min_seeders=1).search(_want(None), QualityProfile(), exclude_hashes=known)
        beside = _orchestrator([tried, dead], min_seeders=1).search(_want(None), QualityProfile(), exclude_hashes=known)

        assert (alone.outcome, dict(alone.refusals)) == ("all_filtered", {RefusalCause.TRIED: 1})
        assert beside.outcome == "no_seeders"
        assert dict(beside.refusals) == {RefusalCause.SEEDERS: 1, RefusalCause.TRIED: 1}

    def test_a_release_somebody_removed_is_told_from_one_that_failed(self) -> None:
        """The item knows which of the two its download was; both are left alone, and counted apart."""
        removed, failed = _release("1080p", seeders=50), _release("2160p", seeders=50)
        known = frozenset(one.info_hash.lower() for one in (removed, failed) if one.info_hash)
        assert removed.info_hash is not None
        want = replace(_want(None), removed_hashes=(removed.info_hash.lower(),))

        alone = _orchestrator([removed], min_seeders=1).search(want, QualityProfile(), exclude_hashes=known)
        both = _orchestrator([removed, failed], min_seeders=1).search(want, QualityProfile(), exclude_hashes=known)

        assert (alone.outcome, dict(alone.refusals)) == ("all_filtered", {RefusalCause.REMOVED: 1})
        assert dict(both.refusals) == {RefusalCause.TRIED: 1, RefusalCause.REMOVED: 1}

    def test_a_dead_swarm_beside_the_copy_in_place_is_still_one(self) -> None:
        """What nobody shares is what a later search may take: it keeps its cause and its outcome."""
        held, dead = _release("1080p", seeders=89), _release("2160p", seeders=0)
        assert held.info_hash is not None
        want = _want(HeldCopy(resolution="1080p", source="WEB-DL", size_bytes=8 * _GB, release=held.title))

        verdict = _orchestrator([held, dead], min_seeders=1).search(
            want, QualityProfile(), exclude_hashes=frozenset({held.info_hash})
        )

        assert verdict.outcome == "no_seeders"
        assert dict(verdict.refusals) == {RefusalCause.SEEDERS: 1, RefusalCause.HELD_COPY: 1}

    def test_only_the_releases_above_the_copy_are_ranked(self) -> None:
        """The candidates a person may pick are the better ones alone."""
        verdict = _orchestrator([_release("720p"), _release("1080p"), _release("2160p")]).search(
            _want(HELD_1080_WEB), QualityProfile()
        )

        assert verdict.outcome == "available"
        assert [one.resolution for one, _score in verdict.ranked] == ["2160p"]

    def test_an_ordinary_want_is_not_compared_with_anything(self) -> None:
        """No held copy in the criteria: the ranking's first is taken, as ever."""
        verdict = _orchestrator([_release("720p")]).search(_want(None), QualityProfile())

        assert verdict.outcome == "available"

    def test_a_copy_of_unknown_facts_sets_no_floor(self) -> None:
        """The person confirmed knowing the copy's quality is not known: the profile alone chooses."""
        unknown = HeldCopy(resolution=None, source=None, size_bytes=8 * _GB)

        verdict = _orchestrator([_release("720p")]).search(_want(unknown), QualityProfile())

        assert verdict.outcome == "available"


class TestTheGrab:
    """The grab re-searches: it meets the same floor."""

    def test_a_higher_quality_asked_for_is_better_whatever_the_ranking_prefers(self) -> None:
        """A 2160p asked over a 1080p, 1080p ranked first: found and kept, where it was refused as no better."""
        wanted, found = _want(HELD_1080_WEB, Resolution.R2160P), [_release("1080p", "BluRay"), _release("2160p")]
        profile = QualityProfile(min_resolution=Resolution.R2160P)  # the floor its want sets (`effective_quality`)

        verdict = _orchestrator(found, ranking=LIGHT_RANKING).search(wanted, profile)

        assert (verdict.outcome, [one.resolution for one, _score in verdict.ranked]) == ("available", ["2160p"])

    def test_the_ranking_alone_decides_where_no_quality_was_asked(self) -> None:
        """The same ranking, nothing asked by name: a 2160p is no better than the 1080p it puts first."""
        kept, refused = above_held([(_release("2160p"), 0)], HELD_1080_WEB, LIGHT_RANKING, asked=None)

        assert (kept, refused) == ([], 1)

    def test_a_quality_asked_that_the_copy_already_has_lifts_nothing(self) -> None:
        """A 1080p asked over a 1080p: another one of the same quality replaces nothing."""
        kept, refused = above_held([(_release("1080p"), 0)], HELD_1080_WEB, LIGHT_RANKING, asked=Resolution.R1080P)

        assert (kept, refused) == ([], 1)

    def test_the_grab_takes_nothing_when_nothing_is_better(self) -> None:
        """A release that became the best since the search is refused at the grab too."""
        outcome = _orchestrator([_release("1080p")]).grab(_want(HELD_1080_WEB), QualityProfile())

        assert (outcome.disposition, outcome.reason) == ("not_found", "all_filtered")

    def test_a_picked_release_that_is_not_better_is_not_taken(self) -> None:
        """A person's pick of the very release, by its handle, meets the floor as the engine's choice does."""
        from personalscraper.acquire.domain import release_handle  # noqa: PLC0415 — one test reads it

        worse, better = _release("720p"), _release("2160p")
        handle = release_handle(
            7, provider=worse.provider, title=worse.title, info_hash=worse.info_hash, size_bytes=worse.size.bytes
        )

        outcome = _orchestrator([worse, better]).grab(
            _want(HELD_1080_WEB), QualityProfile(), release=worse.title, release_id=handle
        )

        assert (outcome.disposition, outcome.reason) == ("retryable", "chosen_release_not_better")
        assert held_pick_of(outcome.reason) == "not_better"

    def test_a_pick_of_the_same_release_says_it_when_nothing_else_is_offered(self) -> None:
        """The search then keeps nothing at all: the pick is still said no better, never gone nor silent."""
        same = _release("1080p")

        outcome = _orchestrator([same]).grab(_want(HeldCopy(release=same.title)), QualityProfile(), release=same.title)

        assert (outcome.disposition, outcome.reason) == ("retryable", "chosen_release_not_better")


@pytest.mark.parametrize("count", [1, 3])
def test_the_cause_is_stored_and_read_back(count: int) -> None:
    """The refusal a card reads keeps the cause through the wanted row's column."""
    stored = SearchRefusals(raw=count, causes={RefusalCause.NOT_BETTER: count}).to_json()

    read = SearchRefusals.from_json(stored)

    assert read is not None and dict(read.causes) == {RefusalCause.NOT_BETTER: count}
