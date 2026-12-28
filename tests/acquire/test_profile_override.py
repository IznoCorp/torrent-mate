"""What one acquisition's own override does to the engine: what it refuses, what it puts first.

The operator's words of 2026-08-30: « une surcharge propre à l'acquisition, jamais l'édition du profil lui-même ».
The override is part of the effective profile, so the search, the grab, a pick and a replacement read it alike.

Every title and group below is invented.
"""

from __future__ import annotations

import hashlib
import json
from unittest.mock import patch

import pytest

from personalscraper.acquire._filters import refusal_of, screen
from personalscraper.acquire.desired import (
    OVERRIDE_CODECS,
    OVERRIDE_PREFERENCES,
    OVERRIDE_SOURCES,
    OVERRIDE_TRACKS,
    SUBTITLES_ACCEPTED,
    HeldCopy,
    ProfileOverride,
    QualityProfile,
    Resolution,
    SourceCriteria,
    effective_quality,
    override_of,
    quality_profile_from_json,
    quality_profile_to_json,
    source_criteria_from_json,
)
from personalscraper.acquire.domain import held_pick_of
from personalscraper.acquire.held_copy import serving_trackers
from personalscraper.acquire.orchestrator import rank_candidates
from personalscraper.acquire.profile_override import ranking_for
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingConfig, RankingCriterion, rank
from personalscraper.core.units import ByteSize
from tests.acquire.test_held_copy_floor import RANKING as HELD_RANKING
from tests.acquire.test_held_copy_floor import _orchestrator, _want

#: The operator's ranking: 4K, then a BluRay, then x265, then several tracks.
RANKING = RankingConfig(
    min_seeders=0,
    criteria=[
        RankingCriterion(field="resolution", weight=4, values={"2160p": 20, "1080p": 15, "720p": 10}),
        RankingCriterion(field="codec", weight=3, values={"x265": 10, "HEVC": 10, "x264": 5}),
        RankingCriterion(field="source", weight=2, values={"BluRay": 15, "WEB-DL": 10}),
        RankingCriterion(field="language", weight=2, values={"MULTI": 20, "VFF": 18, "VFQ": 15, "FRENCH": 10}),
    ],
)


def _named(tags: str, seeders: int = 20) -> TrackerResult:
    """A release whose quality is read from its name, as every tracker client reads it.

    Args:
        tags: What follows the film's title and year.
        seeders: Its seeders.

    Returns:
        The release.
    """
    title = f"Quiet.Harbour.2021.{tags}-NOGRP"
    said = parse_title_quality(title)
    return TrackerResult(
        provider="c411",
        tracker_id=tags,
        title=title,
        size=ByteSize(8_000_000_000),
        seeders=seeders,
        leechers=0,
        resolution=said["resolution"],
        codec=said["codec"],
        source=said["source"],
        language=said["language"],
        info_hash=hashlib.sha1(tags.encode()).hexdigest(),  # noqa: S324 — a stand-in hash
    )


def _overridden(**changed: object) -> QualityProfile:
    """A profile this acquisition overrides.

    Args:
        **changed: The override's fields.

    Returns:
        The profile.
    """
    return QualityProfile(override=ProfileOverride(**changed))  # type: ignore[arg-type]


def _best(profile: QualityProfile, *releases: TrackerResult, ranking: RankingConfig = RANKING) -> list[str]:
    """The releases a profile keeps, best first.

    Args:
        profile: The effective profile.
        *releases: What the trackers offer.
        ranking: The operator's ranking.

    Returns:
        Their tags.
    """
    _, ranked = rank_candidates(list(releases), profile, None, ranking, original_language="en")
    return [release.tracker_id for release, _score in ranked]


class TestTheStoredProfile:
    """The override lives in the follow's own profile, beside its floor: old rows read as they did."""

    def test_a_profile_written_before_the_override_changes_nothing(self) -> None:
        """An absent key is an override of nothing, and a profile nobody overrode keeps its shape."""
        blob = json.dumps({"min_resolution": 1080, "required_audio": ["VF"]})

        assert quality_profile_from_json(blob).override.empty
        assert "override" not in json.loads(quality_profile_to_json(quality_profile_from_json(blob)))

    def test_only_what_was_changed_is_stored(self) -> None:
        """What follows the profile is not written: a later edit of the profile reaches it."""
        profile = _overridden(sources=frozenset({"WEB-DL", "BluRay"}), prefers={"resolution": "1080p"})

        stored = json.loads(quality_profile_to_json(profile))["override"]

        assert stored == {"sources": ["BluRay", "WEB-DL"], "prefers": {"resolution": "1080p"}}
        assert quality_profile_from_json(quality_profile_to_json(profile)) == profile

    def test_a_value_this_version_does_not_offer_is_dropped(self) -> None:
        """An unknown word restricts nothing: it could be met by no release."""
        blob = json.dumps({"override": {"sources": ["VHS"], "prefers": {"seeders": "x", "codec": "x264"}}})

        assert override_of(blob) == ProfileOverride(prefers={"codec": "x264"})

    def test_a_profile_that_cannot_be_read_says_no_override(self) -> None:
        """A card says no change it cannot prove."""
        assert override_of("not json").empty and override_of(None).empty

    def test_a_want_with_its_own_criteria_keeps_the_override(self) -> None:
        """The per-item criteria overlay the floor and the audio, and leave the rest of the profile."""
        profile = _overridden(codecs=frozenset({"x264"}))

        kept = effective_quality(profile, SourceCriteria(preferred_resolution=Resolution.R720P))

        assert (kept.min_resolution, kept.override) == (Resolution.R720P, profile.override)


class TestWhatItRefuses:
    """A restriction keeps the values it names, and says which demand refused the rest."""

    @pytest.mark.parametrize("source", ["BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"])
    def test_every_source_offered_is_read_from_a_name(self, source: str) -> None:
        """Each word keeps a release that carries it, and no other of the list."""
        profile = _overridden(sources=frozenset({source}))
        kept = [one for one in OVERRIDE_SOURCES if refusal_of(_named(f"MULTi.1080p.{one}.x264"), profile) is None]

        assert kept == [source]

    @pytest.mark.parametrize(
        ("spelled", "codec"), [("HEVC", "x265"), ("H.265", "x265"), ("H264", "x264"), ("AV1", "AV1")]
    )
    def test_a_codec_is_kept_under_any_of_its_spellings(self, spelled: str, codec: str) -> None:
        """HEVC is x265: the ranking's own spellings, no second list."""
        release = _named(f"MULTi.1080p.WEB-DL.{spelled}")

        kept = [one for one in OVERRIDE_CODECS if refusal_of(release, _overridden(codecs=frozenset({one}))) is None]

        assert kept == [codec]

    @pytest.mark.parametrize(
        ("mark", "tracks"),
        [
            ("MULTi", ["MULTI"]),
            ("TRUEFRENCH", ["VFF"]),
            ("VFF", ["VFF"]),
            ("VFQ", ["VFQ"]),
            ("VF2", ["VFF", "VFQ"]),
            ("FRENCH", ["VF"]),
        ],
    )
    def test_a_french_track_is_read_from_its_mark(self, mark: str, tracks: list[str]) -> None:
        """TRUEFRENCH is the dubbing of France, VF2 both, a bare FRENCH says no more."""
        release = _named(f"{mark}.1080p.WEB-DL.x264")

        kept = [one for one in OVERRIDE_TRACKS if refusal_of(release, _overridden(tracks=frozenset({one}))) is None]

        assert kept == tracks

    @pytest.mark.parametrize(
        ("tags", "changed", "cause"),
        [
            ("MULTi.1080p.HDTV.x264", {"sources": frozenset({"BluRay"})}, RefusalCause.SOURCE),
            ("MULTi.1080p.x264", {"sources": frozenset({"BluRay"})}, RefusalCause.SOURCE),
            ("MULTi.1080p.WEB-DL.x264", {"codecs": frozenset({"x265"})}, RefusalCause.CODEC),
            ("MULTi.1080p.WEB-DL", {"codecs": frozenset({"x265"})}, RefusalCause.CODEC),
            ("VFQ.1080p.WEB-DL.x264", {"tracks": frozenset({"VFF"})}, RefusalCause.TRACK),
        ],
    )
    def test_what_is_not_kept_or_not_said_names_its_demand(
        self, tags: str, changed: dict[str, frozenset[str]], cause: RefusalCause
    ) -> None:
        """A release that states another value, or none, is refused under the demand's own cause."""
        assert dict(screen([_named(tags)], _overridden(**changed)).refusals) == {cause: 1}

    def test_a_french_track_never_lets_another_audio_in(self) -> None:
        """The accepted audio stays the hard rule: the override narrows what it keeps, never widens it."""
        original = _named("VOSTFR.1080p.WEB-DL.x264")

        assert refusal_of(original, _overridden(tracks=frozenset(OVERRIDE_TRACKS))) is RefusalCause.LANGUAGE

    def test_the_subtitles_exception_is_not_measured_by_the_french_tracks(self) -> None:
        """What the VOSTFR exception lets in has no French track to be refused for."""
        profile = QualityProfile(required_audio=SUBTITLES_ACCEPTED, override=ProfileOverride(tracks=frozenset({"VFF"})))

        assert refusal_of(_named("VOSTFR.1080p.WEB-DL.x264"), profile) is None


class TestANameWithSeveralMarks:
    """`MULTi.VFF` is several tracks AND the dubbing of France: every mark of the name is read."""

    @pytest.mark.parametrize(
        ("mark", "tracks"),
        [
            ("MULTi.VFF", ["VFF", "MULTI"]),
            ("MULTi.TRUEFRENCH", ["VFF", "MULTI"]),
            ("MULTi.VFQ", ["VFQ", "MULTI"]),
            ("MULTi.VF2", ["VFF", "VFQ", "MULTI"]),
            ("MULTi", ["MULTI"]),
        ],
    )
    def test_each_track_the_name_states_is_kept(self, mark: str, tracks: list[str]) -> None:
        """A bare MULTi proves none of the named dubbings."""
        release = _named(f"{mark}.1080p.WEB-DL.x264")
        kept = [one for one in OVERRIDE_TRACKS if refusal_of(release, _overridden(tracks=frozenset({one}))) is None]

        assert sorted(kept) == sorted(tracks)

    def test_the_dubbing_preferred_goes_first_under_multi_too(self) -> None:
        """« VFF d'abord »: MULTi.VFQ came before MULTi.VFF."""
        quebec, france = _named("MULTi.VFQ.1080p.WEB-DL.x264", 90), _named("MULTi.VFF.1080p.WEB-DL.x264", 1)

        assert _best(_overridden(prefers={"language": "VFF"}), quebec, france)[0] == france.tracker_id

    @pytest.mark.parametrize("prefers", [{}, {"language": "VFF"}, {"resolution": "2160p"}])
    def test_a_french_version_goes_before_a_subtitled_one(self, prefers: dict[str, str]) -> None:
        """Whatever the two score: the exception takes a VOSTFR when no French one is offered."""
        profile = QualityProfile(required_audio=SUBTITLES_ACCEPTED, override=ProfileOverride(prefers=prefers))
        subtitled, french = _named("VOSTFR.2160p.BluRay.x265", 90), _named("MULTi.VFQ.720p.WEB-DL.x264", 1)

        assert _best(profile, subtitled, french)[0] == french.tracker_id

    def test_it_does_too_where_the_configuration_accepts_subtitles(self) -> None:
        """Not only under one title's exception: the page promises it of every title."""
        subtitled, french = _named("VOSTFR.2160p.BluRay.x265", 90), _named("MULTi.VFQ.720p.WEB-DL.x264", 1)

        _, ranked = rank_candidates(
            [subtitled, french],
            QualityProfile(),
            None,
            RANKING,
            original_language="en",
            accepted_audio=frozenset({"VF", "VOSTFR"}),
        )

        assert [one.tracker_id for one, _score in ranked] == [french.tracker_id, subtitled.tracker_id]


class TestTheSourcesSpellings:
    """« BluRay » is written several ways, and a BDRip is one: neither is a remux."""

    @pytest.mark.parametrize("spelled", ["BluRay", "Blu-Ray", "Blu.Ray", "BDRip"])
    def test_every_spelling_of_a_disc_is_kept(self, spelled: str) -> None:
        """Read from the name as a tracker client reads it."""
        release = _named(f"MULTi.1080p.{spelled}.x264")

        assert refusal_of(release, _overridden(sources=frozenset({"BluRay"}))) is None
        assert refusal_of(release, _overridden(sources=frozenset({"WEB-DL"}))) is RefusalCause.SOURCE
        assert _best(_overridden(prefers={"source": "BluRay"}), _named("MULTi.1080p.WEB-DL.x264", 90), release)[0] == (
            release.tracker_id
        )


class TestWhatItPutsFirst:
    """A preference edits the operator's ranking for this title: ``rank()`` is the only formula."""

    FOUR_K = _named("MULTi.2160p.BluRay.x265")
    FULL_HD = _named("MULTi.1080p.BluRay.x265")

    def test_nothing_preferred_is_the_ranking_itself(self) -> None:
        """No copy, no rounding: an acquisition nobody overrode ranks as before."""
        assert ranking_for(RANKING, ProfileOverride(sources=frozenset({"BluRay"}))) is RANKING

    def test_the_value_preferred_passes_first_and_the_others_keep_their_order(self) -> None:
        """1080p for this title; 4K stays above 720p."""
        lower = _named("MULTi.720p.BluRay.x265")

        assert _best(QualityProfile(), lower, self.FULL_HD, self.FOUR_K)[0] == self.FOUR_K.tracker_id
        assert _best(_overridden(prefers={"resolution": "1080p"}), lower, self.FULL_HD, self.FOUR_K) == [
            self.FULL_HD.tracker_id,
            self.FOUR_K.tracker_id,
            lower.tracker_id,
        ]

    def test_a_preference_refuses_nothing(self) -> None:
        """Alone on the trackers, what is not preferred is taken."""
        assert _best(_overridden(prefers={"resolution": "1080p"}), self.FOUR_K) == [self.FOUR_K.tracker_id]

    @pytest.mark.parametrize(
        ("field", "value", "tags"),
        [
            ("codec", "x264", "MULTi.1080p.WEB-DL.H264"),
            ("source", "WEB-DL", "MULTi.1080p.WEB.x265"),
            ("language", "VFF", "TRUEFRENCH.1080p.BluRay.x265"),
            ("language", "VFQ", "VFQ.1080p.BluRay.x265"),
            ("codec", "AV1", "MULTi.1080p.BluRay.AV1"),
            ("source", "HDTV", "MULTi.1080p.HDTV.x265"),
        ],
    )
    def test_every_spelling_of_the_value_is_preferred(self, field: str, value: str, tags: str) -> None:
        """A value the operator's map does not score is preferred as well as one it does."""
        chosen = _named(tags)

        assert _best(_overridden(prefers={field: value}), self.FULL_HD, chosen)[0] == chosen.tracker_id

    def test_a_criterion_the_ranking_does_not_score_is_scored_for_this_title(self) -> None:
        """A preference the operator's ranking knows nothing of is not silently lost."""
        silent = RankingConfig(min_seeders=0, criteria=[RankingCriterion(field="source", weight=0, values={"HDTV": 9})])
        web, disc = _named("MULTi.1080p.WEB-DL.x264", 1), _named("MULTi.1080p.BluRay.x264", 90)

        assert _best(_overridden(prefers={"source": "WEB-DL"}), disc, web, ranking=silent)[0] == web.tracker_id

    def test_a_later_edit_of_the_ranking_still_applies(self) -> None:
        """What the override does not change is the operator's, as he edits it."""
        edited = RANKING.model_copy(
            update={"criteria": [*RANKING.criteria[:1], RankingCriterion(field="codec", weight=9, values={"x264": 50})]}
        )
        override = ProfileOverride(prefers={"resolution": "1080p"})
        old, new = _named("MULTi.1080p.BluRay.x264"), self.FULL_HD

        assert rank([old, new], ranking_for(edited, override))[0][0] is old

    def test_every_value_offered_can_be_preferred(self) -> None:
        """No value of the lists is one the engine cannot read."""
        for field, values in OVERRIDE_PREFERENCES.items():
            for value in values:
                (first, *_) = ranking_for(RankingConfig(), ProfileOverride(prefers={field: value})).criteria
                assert first.field == field and set(first.values or {}) and max((first.values or {}).values()) > 0


class TestTheEnginesOtherReaders:
    """A replacement's floor and a person's pick read the same profile."""

    def test_a_replacement_compares_with_what_this_title_prefers(self) -> None:
        """He prefers a BluRay to the WEB-DL in place, and x265 beside: the copy is scored by the same preference."""
        web, disc = _named("MULTi.1080p.WEB-DL.x264"), _named("MULTi.720p.BluRay.x264")
        want = _want(HeldCopy(resolution="1080p", source="WEB-DL", size_bytes=8_000_000_000))

        plain = _orchestrator([web, disc]).search(want, QualityProfile())
        overridden = _orchestrator([web, disc]).search(want, _overridden(prefers={"resolution": "720p"}))

        assert dict(plain.refusals) == {RefusalCause.NOT_BETTER: 2}
        assert [one.tracker_id for one, _score in overridden.ranked] == [disc.tracker_id]

    @pytest.mark.parametrize("resolution", ["2160p", None], ids=["known", "never-read"])
    def test_a_preference_nobody_confirmed_lets_no_lower_version_replace(self, resolution: str | None) -> None:
        """« 720p first », set after the confirmation: compared and chosen by the general ranking alone."""
        low, high = _named("MULTi.720p.BluRay.x264"), _named("MULTi.2160p.BluRay.x265")
        want = _want(HeldCopy(resolution=resolution, source="WEB-DL", size_bytes=8_000_000_000))
        profile = effective_quality(
            _overridden(prefers={"resolution": "720p"}), source_criteria_from_json(want.criteria_json)
        )

        verdict = _orchestrator([low, high]).search(want, profile)

        assert verdict.ranked[0][0].tracker_id == high.tracker_id
        assert resolution is None or [one.tracker_id for one, _score in verdict.ranked] == [high.tracker_id]

    def test_a_tracker_serves_a_replacement_under_what_this_title_prefers(self) -> None:
        """Compared under the general ranking, a tracker holding what he prefers was asked again for nothing."""
        want = _want(HeldCopy(resolution="1080p", source="WEB-DL", size_bytes=8_000_000_000))
        profile = _overridden(prefers={"resolution": "720p"})

        with patch("personalscraper.acquire.orchestrator.serving_trackers", wraps=serving_trackers) as asked:
            _orchestrator([_named("MULTi.720p.BluRay.x264")]).search(want, profile)

        assert asked.call_args.args[2] != HELD_RANKING
        assert asked.call_args.args[2] == ranking_for(
            HELD_RANKING.model_copy(update={"min_seeders": 0}), profile.override
        )

    def test_the_search_says_what_the_override_refused(self) -> None:
        """Its verdict names the demand, so the card says why nothing was taken."""
        verdict = _orchestrator([_named("MULTi.1080p.HDTV.x264")]).search(
            _want(None), _overridden(sources=frozenset({"BluRay"}))
        )

        assert (verdict.outcome, dict(verdict.refusals)) == ("all_filtered", {RefusalCause.SOURCE: 1})

    @pytest.mark.parametrize("others", [[], ["MULTi.1080p.BluRay.x264"]])
    def test_a_pick_the_profile_no_longer_accepts_is_said_so(self, others: list[str]) -> None:
        """Listed before the override: still offered, so « gone » would be untrue."""
        picked = _named("MULTi.1080p.HDTV.x264")

        outcome = _orchestrator([picked, *map(_named, others)]).grab(
            _want(None), _overridden(sources=frozenset({"BluRay"})), release=picked.title
        )

        assert (outcome.disposition, held_pick_of(outcome.reason)) == ("retryable", "off_profile")


@pytest.mark.parametrize("mark", ["VOF", "VF2"])
def test_a_plain_french_track_first_puts_no_named_dubbing_first(mark: str) -> None:
    """« VF first »: a VOF and a VF2 kept the points of « FRENCH », which the preference had just raised."""
    named, plain = _named(f"{mark}.1080p.BluRay.x264"), _named("FRENCH.1080p.BluRay.x264")
    alone = {one.tracker_id: score for one, score in rank([named], RANKING)}
    first = ranking_for(RANKING, ProfileOverride(prefers={"language": "VF"}))

    scores = {one.tracker_id: score for one, score in rank([named, plain], first)}

    assert scores[named.tracker_id] == alone[named.tracker_id]
    assert scores[plain.tracker_id] > scores[named.tracker_id]


def test_a_stored_override_this_code_does_not_read_leaves_one_line() -> None:
    """Dropped, it applies to nothing: said once in the log, and never of one read whole."""
    stored = {"sources": ["LaserDisc", "BluRay"], "prefers": {"grain": "fine", "codec": "x264"}}

    with patch("personalscraper.acquire.desired.log") as log:
        read = [ProfileOverride.from_dict(stored) for _ in range(2)]
        ProfileOverride.from_dict(read[0].to_dict())
        ProfileOverride.from_dict(None)

    assert read[0] == ProfileOverride(sources=frozenset({"BluRay"}), prefers={"codec": "x264"})
    assert [call.args[0] for call in log.warning.call_args_list] == ["acquire.profile_override_unknown"]
