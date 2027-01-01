"""Resolution, language and sound say the quality: neither the video codec nor the source parts two releases.

The operator's ruling of 2027-01-01 (``docs/reference/rulings/same-quality-any-codec-2027-01-01.md``), on the shape of
the searches that showed it: the titles are invented, the marks and the weights are those the trackers
answered with, the ranking the one of the environment that took the heavy ones.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from personalscraper.acquire.desired import ProfileOverride, QualityProfile, Resolution
from personalscraper.acquire.orchestrator import rank_candidates
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingBonuses, RankingConfig, RankingCriterion
from personalscraper.core.units import ByteSize


def _categorical(field: str, weight: int, **values: int) -> RankingCriterion:
    """One criterion scoring named values."""
    return RankingCriterion(
        field=field, weight=weight, values={key.replace("_", "-"): val for key, val in values.items()}
    )


RANKING = RankingConfig(
    criteria=[
        RankingCriterion(field="resolution", weight=4, values={"2160p": 8, "1080p": 20, "720p": 12}),
        _categorical("codec", 3, x265=10, HEVC=10, x264=5),
        _categorical("format", 2, MKV=10, MP4=5),
        _categorical("audio", 2, TrueHD=12, DTS_HD=10, DTS=8, AC3=4),
        _categorical("language", 2, MULTI=20, VFF=18, VFQ=15, TRUEFRENCH=12, FRENCH=10, VOSTFR=6),
        _categorical("source", 2, BluRay=15, WEB_DL=10),
        RankingCriterion(
            field="seeders",
            weight=2,
            prefer="higher",
            thresholds=[{"at": at, "score": score} for at, score in ((0, 0), (1, 3), (5, 8), (20, 14), (100, 22))],
        ),
    ],
    bonuses=RankingBonuses(freeleech=100, silverleech=50),
    min_seeders=1,
)


def _release(marks: str, gigabytes: float, seeders: int = 20, **facts: Any) -> TrackerResult:
    """One free release of an invented film, its marks read from its name; its id is its weight."""
    title = f"Quiet.Harbour.2021.{marks}-GRP{int(gigabytes * 100)}"
    quality: dict[str, Any] = parse_title_quality(title)
    return TrackerResult(
        **{
            "provider": "c411",
            "tracker_id": f"{gigabytes}",
            "title": title,
            "size": ByteSize(int(gigabytes * 1_000_000_000)),
            "seeders": seeders,
            "leechers": 0,
            "is_freeleech": True,
            "download_url": "https://tracker.invalid/1",
            **quality,
            **facts,
        }
    )


def _order(*releases: TrackerResult, profile: QualityProfile | None = None, **settings: Any) -> list[str]:
    """Run the whole chain and name the releases by their weights, the one to take first."""
    _kept, ranked = rank_candidates(
        list(releases), profile or QualityProfile(min_resolution=Resolution.R1080P), None, RANKING, **settings
    )
    return [one.tracker_id for one, _score in ranked]


def test_neither_the_codec_nor_the_source_makes_the_heavy_one_win() -> None:
    """The first search: the 5.54 GB H264 took what a 1.68 GB x265 5.1 of no stated source holds."""
    order = _order(
        _release("MULTi.1080p.AC3.5.1.x265", 1.68, 1),
        _release("MULTI.1080p.WEB.H264", 5.54, 12),
        _release("MULTi.1080p.HDLight.x264.AC3", 2.3, 30),
        _release("FRENCH.1080p.WEB.H265", 1.1, 6),
        _release("FRENCH.1080p.WEB.H265", 1.26, 3),
        _release("MULTi.2160p.BluRay.TrueHD.7.1.x265", 7.67, 100),
    )

    assert order[0] == "1.68"
    assert order.index("5.54") < order.index("1.1"), "the language goes before the weight"


def test_two_marks_the_ranking_scores_alike_are_one_language() -> None:
    """The second: « MULTi VFF » lost to a « MULTi VFi » that scores the same."""
    order = _order(
        _release("MULTi.VFi.1080p.WEB.EAC3.5.1.x265", 1.99, 100), _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x265", 1.3, 2)
    )

    assert order == ["1.3", "1.99"]


@pytest.mark.parametrize("lighter", ["MULTi.VFQ.1080p", "VFF.1080p", "TRUEFRENCH.1080p", "MULTi.VFF.720p"])
def test_marks_the_ranking_scores_apart_stay_apart(lighter: str) -> None:
    """VFQ alone, VFF alone or a lower resolution never gains by its weight."""
    order = _order(
        _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x265", 9),
        _release(f"{lighter}.WEB.EAC3.5.1.x265", 1, 100),
        profile=QualityProfile(),
    )

    assert order == ["9", "1"]


@pytest.mark.parametrize("marks", ["WEB.x264", "BluRay.x265", "HDTV.AV1", "BluRay.REMUX.AVC", "WEBRip.XviD"])
def test_any_codec_and_any_source_is_the_same_quality(marks: str) -> None:
    """The lightest goes first, whatever it was encoded with and from."""
    assert _order(
        _release("MULTi.1080p.BluRay.EAC3.5.1.x265", 9, 100), _release(f"MULTi.1080p.{marks}.EAC3.5.1", 3, 1)
    ) == ["3", "9"]


@pytest.mark.parametrize("sound", ["", ".AAC.2.0"])
def test_a_5_1_still_goes_before_a_lighter_one_that_states_none(sound: str) -> None:
    """A release whose sound is not written is no 5.1, whatever its codec and source."""
    assert _order(_release(f"MULTi.1080p.WEB.x265{sound}", 1.5), _release("MULTi.1080p.BluRay.AC3.5.1.x264", 4)) == [
        "4",
        "1.5",
    ]


@pytest.mark.parametrize("sound", ["", ".AC3"])
def test_a_sound_not_written_never_goes_before_a_lighter_stereo(sound: str) -> None:
    """Nothing says it is better than a stereo: the 4.65 GB one was taken over the 1.30 GB one."""
    unsaid = _release(f"MULTi.1080p.WEB{sound}.H264", 4.65, 100)
    stereo = _release("MULTi.1080p.WEB.AAC.2.0.x265", 1.3, 2)

    assert _order(unsaid, stereo) == ["1.3", "4.65"]
    assert _order(unsaid, stereo, _release("MULTi.1080p.WEB.AC3.5.1.x264", 6, 1)) == ["6", "1.3", "4.65"]


def test_a_sound_not_written_goes_before_a_heavier_stereo() -> None:
    """The two are one quality, so the weight decides both ways."""
    assert _order(_release("MULTi.1080p.WEB.AAC.2.0.x264", 3, 100), _release("MULTi.1080p.WEB.x265", 2, 1)) == [
        "2",
        "3",
    ]


@pytest.mark.parametrize("dynamic", ["HDR", "HDR10Plus", "DV", "DoVi.HDR10"])
def test_high_dynamic_range_is_another_quality(dynamic: str) -> None:
    """A lighter SDR is no lighter copy of an HDR one: the ranking says which goes first."""
    high = _release(f"MULTi.2160p.UHD.BluRay.{dynamic}.TrueHD.5.1.x265", 20, 100)
    flat = _release("MULTi.2160p.SDR.TrueHD.5.1.x264", 8, 1)

    assert _order(high, flat, profile=QualityProfile(min_resolution=Resolution.R2160P)) == ["20", "8"]


def test_a_3d_release_kept_by_the_profile_is_another_quality() -> None:
    """A lighter 3D is no lighter copy of a 2D one."""
    flat = _release("MULTi.1080p.BluRay.EAC3.5.1.x265", 9, 100)
    deep = _release("MULTi.1080p.3D.Half.SBS.EAC3.5.1.x264", 3, 1)

    assert _order(flat, deep, profile=QualityProfile(exclude_3d=False)) == ["9", "3"]


@pytest.mark.parametrize(("field", "value"), [("source", "BluRay"), ("codec", "x264")])
def test_what_one_title_puts_first_still_goes_first(field: str, value: str) -> None:
    """His own « passe en premier » for one title parts what the ruling joins."""
    profile = QualityProfile(override=ProfileOverride(prefers={field: value}))
    order = _order(
        _release("MULTi.1080p.WEB.EAC3.5.1.x265", 2, 100),
        _release("MULTi.1080p.BluRay.EAC3.5.1.x264", 9, 1),
        _release("MULTi.1080p.BluRay.EAC3.5.1.x264", 7, 1),
        profile=profile,
    )

    assert order == ["7", "9", "2"]


@pytest.mark.parametrize(
    ("heavy", "heavy_gb", "light", "light_gb"),
    [
        ("FRENCH.1080p.BluRay.mHD.x264.AC3.5.1", 3.74, "FRENCH.1080p.WEB.H265.EAC3.5.1", 2.55),
        ("FRENCH.1080p.WEB-DL.H264.EAC3.5.1", 3.94, "FRENCH.1080p.WEBRip.x265.EAC3.5.1", 1.41),
    ],
    ids=["a BluRay x264 scored over a WEB x265", "a WEB-DL scored over a WEBRip"],
)
def test_the_points_of_a_source_never_make_a_heavier_one_win(
    heavy: str, heavy_gb: float, light: str, light_gb: float
) -> None:
    """Two picks of one afternoon: the richer name won over the lighter release of the same quality."""
    assert _order(_release(heavy, heavy_gb, 100), _release(light, light_gb, 2))[0] == f"{light_gb}"


def test_a_file_extension_in_a_name_earns_nothing() -> None:
    """« .mkv » at the end of one name was worth twenty points: no container is read in a release's name."""
    marks = "MULTi.1080p.WEB.EAC3.5.1.x265"
    one = _release(marks, 3, 5)
    title = f"{one.title}.mkv"
    named = replace(one, title=title, tracker_id="named", format=parse_title_quality(title)["format"])
    shared = replace(_release(marks, 3, 100), tracker_id="shared")

    # The two are one release: the copy the ranking puts first is the only one kept.
    assert _order(named, shared, profile=QualityProfile()) == ["shared"]
