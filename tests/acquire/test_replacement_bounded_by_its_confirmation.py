"""What a replacement may take is fixed when it is confirmed: a profile changed since never lets another copy through.

An account that may not delete from the library may still change the profile of a film it asked for. Each field of that
profile was one more way to have the copy in place replaced by one nobody confirmed: « 720p first », then « DVDRip
only ». The rule is walked here over EVERY field, so that one added tomorrow is held to it or fails.

Every title and group below is invented.
"""

from __future__ import annotations

from dataclasses import fields, replace
from itertools import product
from typing import Any

import pytest

from personalscraper.acquire.desired import (
    OVERRIDE_PREFERENCES,
    SUBTITLES_ACCEPTED,
    HeldCopy,
    ProfileOverride,
    QualityProfile,
    Resolution,
    SourceCriteria,
    effective_quality,
    quality_profile_from_json,
    quality_profile_to_json,
    source_criteria_from_json,
    source_criteria_to_json,
)
from personalscraper.acquire.held_copy import above_held
from personalscraper.api.tracker._base import TrackerResult
from tests.acquire.test_held_copy_floor import RANKING, _orchestrator, _want
from tests.acquire.test_profile_override import _named

#: A value for every field of the override. A FIELD WITH NONE FAILS THE WALK: give it one, and the rule is asked of it.
OVERRIDE_SAMPLES: dict[str, list[Any]] = {
    "sources": [frozenset({"DVDRip"}), frozenset({"HDTV"}), frozenset({"BluRay", "HDTV"})],
    "codecs": [frozenset({"x264"})],
    "tracks": [frozenset({"VFQ"})],
    "prefers": [{name: value} for name, values in OVERRIDE_PREFERENCES.items() for value in values],
}

#: The same for the rest of the profile.
PROFILE_SAMPLES: dict[str, list[Any]] = {
    "min_resolution": [Resolution.R720P, Resolution.R2160P],
    "required_audio": [SUBTITLES_ACCEPTED],
    "require_known_resolution": [True],
    "exclude_3d": [False],
}

PROFILES = [QualityProfile()] + [
    QualityProfile(**{name: value}) for name, values in PROFILE_SAMPLES.items() for value in values
]
PROFILES += [
    QualityProfile(override=ProfileOverride(**{name: value}))
    for name, values in OVERRIDE_SAMPLES.items()
    for value in values
]

OFFERED: list[TrackerResult] = [
    _named(f"{track}.{resolution}.{source}")
    for track, resolution, source in product(
        ("MULTi", "VFQ", "VOSTFR"),
        ("480p", "720p", "1080p", "2160p"),
        ("BluRay.x265", "WEB-DL.x264", "HDTV.x264", "DVDRip.x264"),
    )
] + [_named("MULTi.2160p.3D.Half-SBS.BluRay.x264"), _named("MULTi.BluRay.x264")]

KNOWN = HeldCopy(resolution="1080p", source="WEB-DL", size_bytes=7_000_000_000)


def _taken(held: HeldCopy, now: QualityProfile, offered: list[TrackerResult] = OFFERED) -> set[str]:
    """What a replacement may take, its follow's profile being *now*.

    Args:
        held: The copy in place, with the profile its replacement was confirmed under.
        now: The follow's profile.
        offered: What the trackers offer.

    Returns:
        The names of the releases kept.
    """
    want = _want(held)
    profile = effective_quality(now, source_criteria_from_json(want.criteria_json))
    return {one.title for one, _score in _orchestrator(offered).search(want, profile).ranked}


def test_every_field_of_the_profile_is_walked() -> None:
    """A field added to the override or to the profile gets a sample here, and the two walks below hold it."""
    assert {one.name for one in fields(ProfileOverride)} == set(OVERRIDE_SAMPLES)
    assert {one.name for one in fields(QualityProfile)} == {*PROFILE_SAMPLES, "override", "confirmed"}


@pytest.mark.parametrize("confirmed", PROFILES, ids=quality_profile_to_json)
def test_a_change_never_lets_through_what_the_confirmed_profile_would_not(confirmed: QualityProfile) -> None:
    """From every profile to every other: nothing the confirmed one refuses, nor below the copy in place."""
    held = replace(KNOWN, confirmed=confirmed)
    # ONE BY ONE: offered together, the copies of one release leave a single one, whichever the ranking prefers.
    agreed = {one.title for one in OFFERED if _taken(held, confirmed, [one])}
    better = {
        one.title for one, _score in above_held([(one, 0) for one in OFFERED], KNOWN, RANKING, media_kind="movie")[0]
    }

    for now in PROFILES:
        if now != confirmed:
            assert _taken(held, now) <= agreed & better, now


@pytest.mark.parametrize("unread", ["resolution", "source"])
@pytest.mark.parametrize("confirmed", PROFILES, ids=quality_profile_to_json)
def test_a_copy_not_wholly_known_is_replaced_under_the_confirmed_profile_alone(
    confirmed: QualityProfile, unread: str
) -> None:
    """Nothing says what would be lost: the replacement waits until the change is confirmed."""
    held = replace(KNOWN, confirmed=confirmed, **{unread: None})

    assert [now for now in PROFILES if now != confirmed and _taken(held, now)] == []


def test_the_profile_confirmed_is_applied_whole() -> None:
    """The control: unchanged, a lower copy it prefers and a source it keeps to are taken, known copy or not."""
    lower = QualityProfile(override=ProfileOverride(prefers={"resolution": "720p"}, sources=frozenset({"BluRay"})))
    taken = _taken(replace(KNOWN, confirmed=lower), lower)
    assert "Quiet.Harbour.2021.MULTi.720p.BluRay.x265-NOGRP" in taken

    rip = QualityProfile(override=ProfileOverride(sources=frozenset({"DVDRip"})))
    assert _taken(HeldCopy(confirmed=rip), rip)


def test_the_two_replacements_the_review_replayed() -> None:
    """REGRESSION: « DVDRip only » over a copy never read, « HDTV only » over a 1080p confirmed under « 720p first »."""
    offered = [_named("MULTi.480p.DVDRip.x264"), _named("MULTi.720p.HDTV.x264")]
    first = QualityProfile(override=ProfileOverride(prefers={"resolution": "720p"}))
    for held, source in (
        (HeldCopy(), "DVDRip"),
        (HeldCopy(resolution="1080p", source="BluRay", size_bytes=8_000_000_000, confirmed=first), "HDTV"),
    ):
        want = _want(held)
        now = replace(held.confirmed, override=replace(held.confirmed.override, sources=frozenset({source})))
        profile = effective_quality(now, source_criteria_from_json(want.criteria_json))
        assert _orchestrator(offered).search(want, profile).ranked == (), source


@pytest.mark.parametrize("confirmed", PROFILES, ids=quality_profile_to_json)
def test_the_confirmed_profile_is_kept_whole_on_the_request(confirmed: QualityProfile) -> None:
    """Every field survives the store, or a profile nobody changed would read as changed."""
    kept = source_criteria_from_json(source_criteria_to_json(SourceCriteria(held_copy=HeldCopy(confirmed=confirmed))))

    assert kept.held_copy is not None and kept.held_copy.confirmed == confirmed
    assert quality_profile_from_json(quality_profile_to_json(confirmed)) == confirmed


def test_a_confirmed_profile_that_cannot_be_read_confirms_the_plain_one() -> None:
    """A damaged value never widens what the replacement takes, nor stops the pass."""
    for damaged in ("720p", {"min_resolution": 17}, {"required_audio": 3}):
        held = HeldCopy.from_dict({"resolution": "1080p", "confirmed": damaged})
        assert held is not None and held.confirmed == QualityProfile()
