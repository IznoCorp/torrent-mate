"""A release without French audio is never taken, unless the quality profile asks for it (row 857).

The operator, 2026-12-23: « on récupère pas de version sans français (MULTI, VFF, VFQ,
TRUEFRENCH, FRENCH, VOF) ni VOSTFR. Sauf si c'est demandé expréssément dans le profil
qualité ». The language is now a DEMAND of the profile, a hard filter on for every
follow: a release is French when its name carries a French audio mark; a name carrying
another mark (VOSTFR, VO…) is read so, whatever its tracker's label says; a name with no
mark is French when its tracker's label is a proven positive; an untagged release with
no such label is taken only when the medium's
original language is French (unknown is not French); VOSTFR and VO are refused unless
the profile lists them. A search that finds releases and keeps none says which demand
refused them, with the count.

Every title, group and label below is invented.
"""

from __future__ import annotations

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._filters import RefusalCause, apply_hard_filters, refusal_of
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize


def _result(title: str, *, provider: str = "c411", label: str | None = None, seeders: int = 20) -> TrackerResult:
    """A 1080p seeded release whose language comes from its name, as a client builds it."""
    return TrackerResult(
        provider=provider,
        tracker_id=title[:12],
        title=title,
        size=ByteSize(8_000_000_000),
        seeders=seeders,
        leechers=0,
        resolution="1080p",
        language=parse_title_quality(title)["language"],
        tracker_language=label,
    )


def _kept(result: TrackerResult, *, original_language: str | None, profile: QualityProfile | None = None) -> bool:
    """Tell whether *result* survives the hard filters."""
    survivors = apply_hard_filters([result], profile or QualityProfile(), None, original_language=original_language)
    return survivors == [result]


class TestUntaggedRelease:
    """An untagged release is French only when the medium's original language is French."""

    def test_french_original_film_untagged_is_accepted(self) -> None:
        """A French-original film's untagged release is taken."""
        assert _kept(_result("Le.Verger.Bleu.2020.1080p.BluRay.x264-NOGRP"), original_language="fr")

    def test_foreign_original_film_untagged_is_refused(self) -> None:
        """A foreign-original film's untagged release is refused, for its language."""
        result = _result("Quiet.Harbour.2021.1080p.BluRay.x264-NOGRP")
        assert not _kept(result, original_language="en")
        assert refusal_of(result, QualityProfile(), None, original_language="en") is RefusalCause.LANGUAGE

    def test_undetermined_original_language_untagged_is_refused(self) -> None:
        """« und » (the provider answered with no language) is unknown: refused, under the language cause."""
        result = _result("Le.Verger.Bleu.2020.1080p.BluRay.x264-NOGRP")
        assert refusal_of(result, QualityProfile(), None, original_language="und") is RefusalCause.LANGUAGE

    def test_unknown_original_language_untagged_is_refused(self) -> None:
        """Unknown is not French: an untagged release of a film whose original language is unknown is refused."""
        result = _result("Quiet.Harbour.2021.1080p.BluRay.x264-NOGRP")
        assert not _kept(result, original_language=None)
        assert refusal_of(result, QualityProfile(), None, original_language=None) is RefusalCause.LANGUAGE


class TestMarks:
    """The name's marks decide when the tracker states nothing."""

    def test_vostfr_is_refused(self) -> None:
        """VOSTFR is refused, even for a French-original medium."""
        assert not _kept(_result("Quiet.Harbour.2021.VOSTFR.1080p.WEB-NOGRP"), original_language="en")
        assert not _kept(_result("Le.Verger.Bleu.2020.VOSTFR.1080p.WEB-NOGRP"), original_language="fr")

    def test_vo_is_refused(self) -> None:
        """VO is refused."""
        assert not _kept(_result("Quiet.Harbour.2021.VO.1080p.WEB-NOGRP"), original_language="en")

    def test_multi_is_accepted(self) -> None:
        """MULTI is accepted whatever the original language."""
        assert _kept(_result("Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP"), original_language="en")
        assert _kept(_result("Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP"), original_language=None)

    @pytest.mark.parametrize("mark", ["VF2", "VF", "VFF", "VFQ", "TRUEFRENCH", "FRENCH", "VOF", "VFI"])
    def test_french_variants_are_accepted(self, mark: str) -> None:
        """VF2, a bare VF and every French variant are accepted."""
        assert _kept(_result(f"Quiet.Harbour.2021.{mark}.1080p.WEB-NOGRP"), original_language="en")

    def test_bare_fr_is_no_mark(self) -> None:
        """A bare FR is no mark: a foreign film's release tagged FR alone is refused."""
        assert not _kept(_result("Quiet.Harbour.2021.FR.1080p.WEB-NOGRP"), original_language="en")

    def test_a_title_ending_in_french_before_its_year_is_no_mark(self) -> None:
        """« Invented Kiss French », an English-only release of a foreign film: refused, not read as French."""
        assert not _kept(_result("Invented.Kiss.French.2019.1080p.BluRay.x264-NOGRP"), original_language="en")

    @pytest.mark.parametrize(
        "name",
        [
            "Quiet.Harbour.2021.Multi-Subs.1080p.WEB-NOGRP",
            "Quiet.Harbour.2021.MultiSubs.1080p.WEB-NOGRP",
            "Quiet.Harbour.2021.MULTI.SUBS.1080p.WEB-NOGRP",
        ],
    )
    def test_multi_subtitles_is_refused_under_the_default(self, name: str) -> None:
        """Several subtitle tracks are no French audio: refused for a foreign film."""
        assert not _kept(_result(name), original_language="en")

    @pytest.mark.parametrize(
        "name", ["Quiet.Harbour.2021.MULTI.VFF.1080p.WEB-NOGRP", "Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP"]
    )
    def test_multi_audio_is_still_taken(self, name: str) -> None:
        """« MULTI.VFF » and a bare « MULTi » keep their French audio."""
        assert _kept(_result(name), original_language="en")

    def test_title_word_french_is_no_mark(self) -> None:
        """A title holding the word « French », no mark after the title: refused."""
        assert not _kept(_result("The.French.Orchard.2019.1080p.WEB.x264-NOGRP"), original_language="en")


class TestTrackerLabel:
    """The tracker's label is positive evidence only."""

    def test_v3x_multi_french_included_label_without_mark_is_accepted(self) -> None:
        """v3x ``Multi (FR inclus)``, nothing in the name: accepted."""
        result = _result("Quiet.Harbour.2021.1080p.WEB-NOGRP", provider="v3x", label="Multi (FR inclus)")
        assert _kept(result, original_language="en")

    def test_digitalcore_french_without_mark_is_accepted(self) -> None:
        """The digitalcore label ``french``, nothing in the name: accepted."""
        result = _result("Quiet.Harbour.2021.1080p.WEB-NOGRP", provider="digitalcore", label="french")
        assert _kept(result, original_language="en")

    def test_digitalcore_english_with_multi_is_accepted(self) -> None:
        """The digitalcore label ``english`` never refuses a name carrying MULTI."""
        result = _result("Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP", provider="digitalcore", label="english")
        assert _kept(result, original_language="en")

    def test_v3x_vostfr_without_mark_is_refused(self) -> None:
        """v3x ``VOSTFR``, nothing in the name: refused, even for a French-original medium."""
        result = _result("Le.Verger.Bleu.2020.1080p.WEB-NOGRP", provider="v3x", label="VOSTFR")
        assert not _kept(result, original_language="fr")

    def test_positive_label_is_not_untagged_for_an_unknown_original(self) -> None:
        """No mark, a proven positive label, original language unknown: the label decides, accepted."""
        result = _result("Quiet.Harbour.2021.1080p.WEB-NOGRP", provider="v3x", label="Multi (FR inclus)")
        assert _kept(result, original_language=None)

    @pytest.mark.parametrize(
        ("name", "provider", "label"),
        [
            ("Quiet.Harbour.2021.VO.1080p.WEB-NOGRP", "v3x", "Multi (FR inclus)"),
            ("Quiet.Harbour.2021.VOSTFR.1080p.WEB-NOGRP", "digitalcore", "french"),
            ("Quiet.Harbour.2021.SUBFRENCH.1080p.WEB-NOGRP", "v3x", "Multi (FR inclus)"),
            ("Quiet.Harbour.2021.VOSTA.1080p.WEB-NOGRP", "v3x", "Multi (FR inclus)"),
        ],
    )
    def test_the_name_s_other_mark_wins_over_a_french_label(self, name: str, provider: str, label: str) -> None:
        """A name saying the audio is not French is read so, whatever the label says: refused (auditor, 2026-12-24)."""
        assert not _kept(_result(name, provider=provider, label=label), original_language="en")

    def test_unseen_label_states_nothing(self) -> None:
        """An unseen label leaves the untagged rule: refused for a foreign film, taken for a French one."""
        foreign = _result("Quiet.Harbour.2021.1080p.WEB-NOGRP", provider="digitalcore", label="invented dialect")
        french = _result("Le.Verger.Bleu.2020.1080p.WEB-NOGRP", provider="digitalcore", label="invented dialect")
        assert not _kept(foreign, original_language="en")
        assert _kept(french, original_language="fr")


class TestProfileException:
    """A language the profile expressly lists is accepted."""

    def test_profile_listing_vostfr_accepts_vostfr(self) -> None:
        """A profile whose accepted audio lists VOSTFR takes a VOSTFR release."""
        profile = QualityProfile(required_audio=frozenset({"VF", "VOSTFR"}))
        assert _kept(_result("Quiet.Harbour.2021.VOSTFR.1080p.WEB-NOGRP"), original_language="en", profile=profile)

    def test_profile_wins_over_the_overlay_both_ways(self) -> None:
        """The follow's profile lists VOSTFR, the overlay VF alone: VOSTFR taken; and the reverse refuses it."""
        vostfr = _result("Quiet.Harbour.2021.VOSTFR.1080p.WEB-NOGRP")
        listing = QualityProfile(required_audio=frozenset({"VF", "VOSTFR"}))
        assert _orchestrator([vostfr], accepted_audio=["VF"]).search(_movie(), listing).outcome == "available"
        french_only = QualityProfile(required_audio=frozenset({"VF"}))
        verdict = _orchestrator([vostfr], accepted_audio=["VF", "VOSTFR"]).search(_movie(), french_only)
        assert verdict.outcome == "all_filtered"

    def test_profile_listing_vostfr_still_refuses_vo(self) -> None:
        """Listing VOSTFR does not open the door to VO."""
        profile = QualityProfile(required_audio=frozenset({"VF", "VOSTFR"}))
        assert not _kept(_result("Quiet.Harbour.2021.VO.1080p.WEB-NOGRP"), original_language="en", profile=profile)

    def test_profile_listing_vostfr_refuses_a_bare_vost(self) -> None:
        """A bare VOST names no subtitles' language: unknown is not VOSTFR, refused (auditor, 2026-12-24)."""
        profile = QualityProfile(required_audio=frozenset({"VF", "VOSTFR"}))
        assert not _kept(_result("Quiet.Harbour.2021.VOST.1080p.WEB-NOGRP"), original_language="en", profile=profile)

    def test_profile_listing_vo_takes_an_untagged_release_of_a_known_foreign_original(self) -> None:
        """Untagged, a known foreign original: the original version, taken when the profile lists VO."""
        profile = QualityProfile(required_audio=frozenset({"VO"}))
        assert _kept(_result("Quiet.Harbour.2021.1080p.WEB-NOGRP"), original_language="en", profile=profile)

    def test_profile_listing_vo_refuses_an_untagged_release_of_an_undetermined_original(self) -> None:
        """« und » is unknown, not the original version: refused even when the profile lists VO."""
        profile = QualityProfile(required_audio=frozenset({"VO"}))
        assert not _kept(_result("Quiet.Harbour.2021.1080p.WEB-NOGRP"), original_language="und", profile=profile)

    def test_overlay_default_is_the_french_set(self) -> None:
        """The overlay key's default accepts French audio alone."""
        assert AcquireConfig().accepted_audio == ["VF"]

    def test_overlay_key_reaches_the_search(self) -> None:
        """The overlay's accepted audio is the profile of a follow that lists none."""
        orch = _orchestrator([_result("Quiet.Harbour.2021.VOSTFR.1080p.WEB-NOGRP")], accepted_audio=["VF", "VOSTFR"])
        verdict = orch.search(_movie(), QualityProfile())
        assert verdict.outcome == "available"


def _movie() -> WantedItem:
    """The wanted film « Quiet Harbour » (2021)."""
    return WantedItem(
        media_ref=MediaRef(tmdb_id=9_100_001),
        kind="movie",
        status="searching",
        enqueued_at=0,
        followed_id=1,
    )


class _Registry:
    """Tracker registry stub: the same results for every query, or none."""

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
        """No transport: the search pass never grabs.

        Returns:
            An empty map.
        """
        return {}


def _orchestrator(
    results: list[TrackerResult], *, original_language: str | None = "en", accepted_audio: list[str] | None = None
) -> GrabOrchestrator:
    """An orchestrator over *results* for the film « Quiet Harbour » (2021), of the given original language."""
    return GrabOrchestrator(
        tracker_registry=_Registry(results),  # type: ignore[arg-type]
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        title_resolver=lambda _item: "Quiet Harbour",
        year_resolver=lambda _item: 2021,
        original_language_resolver=lambda _item: original_language,
        accepted_audio=frozenset(accepted_audio or ["VF"]),
        bandwidth=BandwidthConfig(),
    )


class TestSearchSaysTheCause:
    """A search that finds releases and keeps none says the demand that refused them, with its count."""

    def test_english_only_remux_refused_though_nothing_else_exists(self) -> None:
        """The only release, an English remux, is refused: nothing to take, the language cause counts it."""
        remux = _result("Quiet.Harbour.2021.1080p.BluRay.REMUX.AVC.DTS-HD.MA.5.1-NOGRP", seeders=200)
        verdict = _orchestrator([remux]).search(_movie(), QualityProfile())
        assert verdict.outcome == "all_filtered"
        assert verdict.found == 0
        assert verdict.chosen is None
        assert verdict.raw_count == 1
        assert dict(verdict.refusals) == {RefusalCause.LANGUAGE: 1}

    def test_counts_every_refused_release(self) -> None:
        """Three foreign releases, none French: the cause counts three, of three found."""
        releases = [
            _result("Quiet.Harbour.2021.1080p.BluRay.x264-NOGRP"),
            _result("Quiet.Harbour.2021.VOSTFR.1080p.WEB-NOGRP"),
            _result("Quiet.Harbour.2021.2160p.WEB.H265-NOGRP"),
        ]
        verdict = _orchestrator(releases).search(_movie(), QualityProfile())
        assert verdict.outcome == "all_filtered"
        assert verdict.raw_count == 3
        assert dict(verdict.refusals) == {RefusalCause.LANGUAGE: 3}

    def test_trackers_returning_nothing_serve_no_profile_cause(self) -> None:
        """When the trackers return nothing, no profile demand is named."""
        verdict = _orchestrator([]).search(_movie(), QualityProfile())
        assert verdict.outcome == "no_candidates"
        assert verdict.raw_count == 0
        assert dict(verdict.refusals) == {}

    def test_an_available_search_carries_no_cause(self) -> None:
        """A search that keeps a release names no refusal."""
        verdict = _orchestrator([_result("Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP")]).search(
            _movie(), QualityProfile()
        )
        assert verdict.outcome == "available"
        assert dict(verdict.refusals) == {}


class TestSearchSaysTheTitleCause:
    """A release dropped for naming another film is counted under its own cause, ``title`` (row 970)."""

    def test_releases_of_other_films_are_counted_whatever_the_reason_for_the_difference(self) -> None:
        """One release has another title, one the wanted title in another year: both name another film."""
        releases = [
            _result("Distant.Lantern.2021.MULTi.1080p.WEB-NOGRP"),
            _result("Quiet.Harbour.2005.MULTi.1080p.WEB-NOGRP"),
        ]
        verdict = _orchestrator(releases).search(_movie(), QualityProfile())
        assert verdict.outcome == "all_filtered"
        assert verdict.raw_count == 2
        assert dict(verdict.refusals) == {RefusalCause.TITLE: 2}

    def test_the_title_cause_and_the_language_cause_count_their_own_releases(self) -> None:
        """Of two releases found, one names another film and one the wanted film without French audio."""
        releases = [
            _result("Distant.Lantern.2021.MULTi.1080p.WEB-NOGRP"),
            _result("Quiet.Harbour.2021.1080p.BluRay.x264-NOGRP"),
        ]
        verdict = _orchestrator(releases).search(_movie(), QualityProfile())
        assert verdict.outcome == "all_filtered"
        assert verdict.raw_count == 2
        assert dict(verdict.refusals) == {RefusalCause.TITLE: 1, RefusalCause.LANGUAGE: 1}

    def test_a_search_that_drops_nothing_by_identity_carries_no_title_key(self) -> None:
        """No zero-valued ``title`` entry: the key is there only when a release was dropped for it."""
        releases = [_result("Quiet.Harbour.2021.1080p.BluRay.x264-NOGRP")]
        verdict = _orchestrator(releases).search(_movie(), QualityProfile())
        assert verdict.outcome == "all_filtered"
        assert RefusalCause.TITLE not in verdict.refusals

    def test_a_search_that_keeps_a_release_counts_the_other_film_it_dropped(self) -> None:
        """The film's own French release is taken, and what was left beside it is counted (film journey)."""
        releases = [
            _result("Distant.Lantern.2021.MULTi.1080p.WEB-NOGRP"),
            _result("Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP"),
        ]
        verdict = _orchestrator(releases).search(_movie(), QualityProfile())
        assert verdict.outcome == "available"
        assert dict(verdict.refusals) == {RefusalCause.TITLE: 1}


class _ByQuery:
    """Tracker registry stub: the first query gets ``first``, every later one gets ``retry``."""

    def __init__(self, first: list[TrackerResult], retry: list[TrackerResult]) -> None:
        self._first = first
        self._retry = retry
        self.queries: list[str] = []

    def search_candidates(self, query: str, media_type: object, year: int | None) -> SearchOutcome:
        """Answer the first query with ``first`` and every later one with ``retry``.

        Args:
            query: The query sent.
            media_type: The medium's kind.
            year: The year sent, if any.

        Returns:
            The results, one tracker queried, none errored.
        """
        self.queries.append(query)
        results = self._first if len(self.queries) == 1 else self._retry
        return SearchOutcome(results=list(results), trackers_queried=1, trackers_errored=0)

    def transports(self) -> dict[str, object]:
        """No transport: the search pass never grabs.

        Returns:
            An empty map.
        """
        return {}


def _by_query(first: list[TrackerResult], retry: list[TrackerResult]) -> tuple[GrabOrchestrator, _ByQuery]:
    """An orchestrator for the film « Quiet Harbour » (2021), original title « Le Port Calme », and its registry."""
    registry = _ByQuery(first, retry)
    orchestrator = GrabOrchestrator(
        tracker_registry=registry,  # type: ignore[arg-type]
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        title_resolver=lambda _item: "Quiet Harbour",
        original_title_resolver=lambda _item: "Le Port Calme",
        year_resolver=lambda _item: 2021,
        original_language_resolver=lambda _item: "en",
        accepted_audio=frozenset(["VF"]),
        bandwidth=BandwidthConfig(),
    )
    return orchestrator, registry


_OTHER_FILMS = [
    "Distant.Lantern.2021.MULTi.1080p.WEB-NOGRP",
    "Far.Orchard.2021.MULTi.1080p.WEB-NOGRP",
    "Pale.River.2021.MULTi.1080p.WEB-NOGRP",
]
_WANTED_WITHOUT_FRENCH = "Quiet.Harbour.2021.1080p.BluRay.x264-NOGRP"


class TestTheCountComesFromTheAttemptThatStood:
    """The retry by the original title (#435) is a second query: the count served is the stander's (row 970)."""

    def test_the_retry_that_stands_is_counted_alone_against_its_own_raw_count(self) -> None:
        """First attempt: three other films, nothing takeable. The retry holds two of them and the wanted film."""
        first = [_result(title) for title in _OTHER_FILMS]
        retry = [_result(_OTHER_FILMS[0]), _result(_OTHER_FILMS[1]), _result(_WANTED_WITHOUT_FRENCH)]
        orchestrator, registry = _by_query(first, retry)
        verdict = orchestrator.search(_movie(), QualityProfile())
        assert len(registry.queries) >= 2
        assert (verdict.raw_count, dict(verdict.refusals)) == (3, {RefusalCause.TITLE: 2, RefusalCause.LANGUAGE: 1})

    def test_a_retry_that_keeps_nothing_leaves_the_first_attempts_count_standing(self) -> None:
        """The retry drops every release it found for another film: the first attempt's count is the one served."""
        first = [_result(title) for title in _OTHER_FILMS]
        retry = [_result(_OTHER_FILMS[0]), _result(_OTHER_FILMS[1])]
        orchestrator, registry = _by_query(first, retry)
        verdict = orchestrator.search(_movie(), QualityProfile())
        assert len(registry.queries) >= 2
        assert (verdict.raw_count, dict(verdict.refusals)) == (3, {RefusalCause.TITLE: 3})

    def test_a_first_attempt_that_names_the_wanted_film_is_not_replaced_by_a_retry_of_other_films(self) -> None:
        """The first attempt kept the wanted film (refused for its audio): a retry of other films leaves it standing."""
        first = [_result(_OTHER_FILMS[0]), _result(_WANTED_WITHOUT_FRENCH)]
        retry = [_result(title) for title in _OTHER_FILMS]
        orchestrator, registry = _by_query(first, retry)
        verdict = orchestrator.search(_movie(), QualityProfile())
        assert len(registry.queries) >= 2
        assert (verdict.raw_count, dict(verdict.refusals)) == (2, {RefusalCause.TITLE: 1, RefusalCause.LANGUAGE: 1})

    def test_a_release_taken_at_the_first_attempt_ends_the_search_without_a_retry(self) -> None:
        """A French release of the wanted film: available at the first query, no second query."""
        first = [_result(_OTHER_FILMS[0]), _result("Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP")]
        orchestrator, registry = _by_query(first, [_result(title) for title in _OTHER_FILMS])
        verdict = orchestrator.search(_movie(), QualityProfile())
        assert verdict.outcome == "available"
        assert len(registry.queries) == 1
        assert dict(verdict.refusals) == {RefusalCause.TITLE: 1}
