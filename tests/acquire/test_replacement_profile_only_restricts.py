"""A replacement takes what the general ranking scores above the copy in place; the title's profile only restricts it.

An account that may not delete from the library may still change the profile of a film it asked for. Whatever it writes
there, a replacement takes nothing it would not have taken with no profile at all. The rule is walked over EVERY field,
so that one added tomorrow is held to it or fails.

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
    effective_quality,
    quality_profile_to_json,
    source_criteria_from_json,
)
from personalscraper.acquire.orchestrator import SearchVerdict
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.core.units import ByteSize
from tests.acquire.test_held_copy_floor import _orchestrator, _want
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

PROFILES = [QualityProfile(**{name: value}) for name, values in PROFILE_SAMPLES.items() for value in values] + [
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

KNOWN = HeldCopy(resolution="1080p", source="WEB-DL", size_bytes=8_000_000_000)

#: The copies a replacement may be asked of: read whole, its source unread, nothing read.
COPIES = [KNOWN, HeldCopy(resolution="1080p"), HeldCopy()]


def _search(held: HeldCopy, profile: QualityProfile, offered: list[TrackerResult]) -> SearchVerdict:
    """Search a replacement under its follow's profile, as every pass resolves it.

    Args:
        held: The copy in place.
        profile: The follow's profile.
        offered: What the trackers offer.

    Returns:
        The verdict.
    """
    want = _want(held)
    effective = effective_quality(profile, source_criteria_from_json(want.criteria_json))
    return _orchestrator(offered).search(want, effective)


def _accepted(held: HeldCopy, profile: QualityProfile) -> set[str]:
    """What a replacement accepts of the grid.

    Args:
        held: The copy in place.
        profile: The follow's profile.

    Returns:
        The names accepted. ONE BY ONE: offered together, the copies of one release leave a single one.
    """
    return {one.title for one in OFFERED if _search(held, profile, [one]).ranked}


def test_every_field_of_the_profile_is_walked() -> None:
    """A field added to the override or to the profile gets a sample here, and the walk below holds it.

    ``inherited`` and ``or_general`` are no choice: they say what comes from the general profile.
    """
    assert {one.name for one in fields(ProfileOverride)} == {*OVERRIDE_SAMPLES, "inherited"}
    assert {one.name for one in fields(QualityProfile)} == {*PROFILE_SAMPLES, "override", "or_general"}


@pytest.mark.parametrize("held", COPIES, ids=["known", "source-unread", "unread"])
def test_no_field_accepts_what_the_plain_profile_does_not(held: HeldCopy) -> None:
    """For each value of each field, what is accepted with it is accepted without."""
    plain = _accepted(held, QualityProfile())
    assert plain

    widened = {quality_profile_to_json(one): _accepted(held, one) - plain for one in PROFILES}

    assert {name: titles for name, titles in widened.items() if titles} == {}


def test_a_preference_orders_nothing_on_a_replacement() -> None:
    """« 720p first » lets no 720p through, and leaves the general ranking's own order."""
    # ANOTHER GROUP'S: two of one release would leave a single one.
    web = replace(_named("MULTi.2160p.WEB-DL.x264"), title="Quiet.Harbour.2021.MULTi.2160p.WEB-DL.x264-OTHER")
    offered = [web, _named("MULTi.2160p.BluRay.x264"), _named("MULTi.720p.BluRay.x264")]
    first = QualityProfile(override=ProfileOverride(prefers={"resolution": "720p", "source": "WEB-DL"}))

    names = [one.tracker_id for one, _score in _search(KNOWN, first, offered).ranked]

    assert names == ["MULTi.2160p.BluRay.x264", "MULTi.2160p.WEB-DL.x264"]


def test_a_copy_both_accept_is_really_taken() -> None:
    """The control: better by the general ranking and kept by the title, it is the one a grab goes for."""
    kept, refused = _named("MULTi.1080p.BluRay.x264"), _named("MULTi.2160p.WEB-DL.x264")
    want = _want(KNOWN)
    profile = QualityProfile(override=ProfileOverride(sources=frozenset({"BluRay"})))
    effective = effective_quality(profile, source_criteria_from_json(want.criteria_json))

    outcome = _orchestrator([refused, kept]).grab(want, effective)

    assert outcome.chosen is not None and outcome.chosen.title == kept.title


@pytest.mark.parametrize(
    "profile",
    [
        QualityProfile(override=ProfileOverride(sources=frozenset({"BluRay"}))),
        QualityProfile(min_resolution=Resolution.R2160P, override=ProfileOverride(codecs=frozenset({"x265"}))),
    ],
    ids=["kept-list", "floor-and-list"],
)
def test_a_better_copy_the_profile_alone_sets_aside_is_said_so(profile: QualityProfile) -> None:
    """REGRESSION: « none better » was said of a film whose own profile had refused the better one."""
    better, lower = _named("MULTi.2160p.WEB-DL.x264"), _named("MULTi.1080p.WEB-DL.x264")
    conforming = _named("MULTi.480p.BluRay.x265")

    verdict = _search(KNOWN, profile, [better, lower, conforming])

    assert verdict.outcome == "all_filtered"
    assert verdict.refusals[RefusalCause.BETTER_OFF_PROFILE] == 1
    assert sum(verdict.refusals.values()) == 3
    # NOTHING BETTER ANYWHERE: the reason is that one, whatever the profile refused beside it.
    assert RefusalCause.BETTER_OFF_PROFILE not in _search(KNOWN, profile, [lower, conforming]).refusals


def test_a_fake_the_profile_refuses_too_is_no_better_copy() -> None:
    """REGRESSION: a « 2160p » of 400 MB the profile refused was told as the better copy the profile set aside."""
    fake = replace(_named("MULTi.2160p.WEB-DL.x264"), size=ByteSize(400_000_000))
    true = [replace(_named(f"MULTi.1080p.WEB-DL.{codec}"), size=ByteSize(8_000_000_000)) for codec in ("x264", "x265")]
    profile = QualityProfile(override=ProfileOverride(sources=frozenset({"BluRay"})))

    verdict = _search(KNOWN, profile, [fake, *true])

    assert verdict.outcome == "all_filtered"
    assert verdict.refusals == {RefusalCause.SOURCE: 3}
