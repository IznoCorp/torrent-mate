"""The lightest release of one quality is the one taken, a 5.1 before a stereo.

The operator's rulings of 2026-12-30 (``docs/reference/rulings/lightest-same-quality-2026-12-30.md``). The releases are
invented, named as release groups write them, and read by the parser every tracker's answer goes through; the ranking is
the shipped template's.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import json5
import pytest
from hypothesis import given
from hypothesis import strategies as st

from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.orchestrator import rank_candidates
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import channels_stated, parse_title_quality
from personalscraper.api.tracker._ranking import RankingConfig, categorical_points, rank
from personalscraper.core.units import ByteSize

_TEMPLATE = Path(__file__).parents[2] / "config.example" / "ranking.json5"
RANKING = RankingConfig.model_validate(json5.loads(_TEMPLATE.read_text(encoding="utf-8"))["ranking"])
#: The template as every environment's overlay still holds it: the heaviest gets the most points.
OLDER = RankingConfig.model_validate(
    {
        **RANKING.model_dump(),
        "criteria": [
            *RANKING.model_dump()["criteria"],
            {
                "field": "size",
                "prefer": "higher",
                "thresholds": [{"at": "5GB", "score": 10}],
            },
        ],
    }
)


def _release(marks: str, gigabytes: float, seeders: int = 20, **facts: Any) -> TrackerResult:
    """Build one release of an invented film.

    Args:
        marks: What its name states after the title, the group left out.
        gigabytes: Its size, 0 when the tracker states none.
        seeders: Its seeders.
        **facts: Any other field of the release.

    Returns:
        The release, its marks read from its name; its id is its size and its seeders.
    """
    title = f"Quiet.Harbour.2021.{marks}-{facts.pop('group', 'NOGRP')}"
    quality: dict[str, Any] = parse_title_quality(title)
    return TrackerResult(
        **{
            "provider": "c411",
            "tracker_id": f"{gigabytes}GB/{seeders}",
            "title": title,
            "size": ByteSize(int(gigabytes * 1_000_000_000)),
            "seeders": seeders,
            "leechers": 0,
            "download_url": "https://tracker.invalid/1",
            **quality,
            **facts,
        }
    )


def _order(*releases: TrackerResult, ranking: RankingConfig = RANKING) -> list[str]:
    """Rank releases and name them by their ids, the one to take first."""
    return [one.tracker_id for one, _score in rank(list(releases), ranking)]


@pytest.mark.parametrize("ranking", [RANKING, OLDER], ids=["today's file", "a file that still scores the size"])
def test_the_lightest_of_one_quality_goes_before_the_most_seeded(ranking: RankingConfig) -> None:
    """Three WEB x265 E-AC3 5.1, written three ways: the weight alone decides."""
    order = _order(
        _release("MULTi.VFF.1080p.WEB-DL.DDP5.1.H.265", 6, 500),
        _release("MULTI.VFF.1080p.WEB.EAC3.5.1.x265", 3, 2),
        _release("MULTi.VFF.1080p.WEBDL.DDP.5.1.HEVC", 4, 90),
        ranking=ranking,
    )

    assert order == ["3GB/2", "4GB/90", "6GB/500"]


def test_at_one_weight_the_ranking_decides() -> None:
    """Same quality, same size: the points of the seeders and of the tracker, as before."""
    marks = "MULTi.VFF.1080p.WEB.EAC3.5.1.x265"
    few, many = _release(marks, 3, 5, group="AAA"), _release(marks, 3, 50, group="BBB")
    preferred = _release(marks, 3, 5, group="CCC", provider="draupnirr", tracker_id="preferred")

    assert _order(few, preferred, many) == ["3GB/50", "preferred", "3GB/5"]


@pytest.mark.parametrize(
    "lighter",
    [
        "MULTi.VFF.720p.WEB.EAC3.5.1.x265",
        "MULTi.VFF.1080p.WEB.EAC3.5.1.x264",
        "MULTi.VFF.1080p.HDTV.EAC3.5.1.x265",
        "MULTi.VFQ.1080p.WEB.EAC3.5.1.x265",
        "VOSTFR.1080p.WEB.EAC3.5.1.x265",
    ],
)
def test_another_quality_never_gains_by_its_weight(lighter: str) -> None:
    """A resolution, a codec, a source or a language apart: the ranking alone decides, as before."""
    better = _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x265", 9)

    assert _order(_release(lighter, 1), better) == ["9GB/20", "1GB/20"]


def test_a_free_release_is_never_passed_by_a_lighter_one_that_costs_ratio() -> None:
    """A freeleech one costs him no ratio: it keeps its bonus."""
    marks = "MULTi.VFF.1080p.WEB.EAC3.5.1.x265"

    assert _order(_release(marks, 2), _release(marks, 6, is_freeleech=True)) == ["6GB/20", "2GB/20"]


def test_an_unstated_size_is_never_a_light_one() -> None:
    """A tracker that states no size gives 0: it comes after the known ones."""
    marks = "MULTi.VFF.1080p.WEB.EAC3.5.1.x265"

    assert _order(_release(marks, 0, 900), _release(marks, 6, 3)) == ["6GB/3", "0GB/900"]


def test_a_surround_sound_goes_before_a_lighter_stereo_whatever_its_codec() -> None:
    """His ruling of 18:41: the lightest among the 5.1, whatever their codec; a 7.1 is no better."""
    order = _order(
        _release("MULTi.VFF.1080p.WEB.EAC3.2.0.x265", 1, 900),
        _release("MULTi.VFF.1080p.WEB.EAC3.7.1.x265", 5),
        _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x265", 4),
        _release("MULTi.VFF.1080p.WEB.EAC3.x265", 2),
        _release("MULTi.VFF.1080p.WEB.DTS.5.1.x265", 6),
    )

    assert order == ["4GB/20", "5GB/20", "6GB/20", "2GB/20", "1GB/900"]


def test_two_codecs_the_ranking_marks_alike_are_told_apart_by_the_weight() -> None:
    """An AAC and an E-AC3 score as the AC3 the map names: among the 5.1 of one mark, the lightest."""
    order = _order(_release("MULTi.1080p.WEB.EAC3.5.1.x265", 4, 90), _release("MULTi.1080p.WEB.AAC.5.1.x265", 3, 5))

    assert order == ["3GB/5", "4GB/90"]


def test_the_lightest_goes_before_a_better_codec() -> None:
    """His ruling of 18:41, the lightest is chosen among the 5.1: the codec tells no two of them apart."""
    order = _order(
        _release("MULTi.VFF.1080p.BluRay.TrueHD.5.1.x265", 9, 100),
        _release("MULTi.VFF.1080p.BluRay.DTS.5.1.x265", 4, 20),
        _release("MULTi.VFF.1080p.BluRay.AC3.5.1.x265", 3, 1),
    )

    assert order == ["3GB/1", "4GB/20", "9GB/100"]


def test_the_lightest_is_taken_in_the_picture_its_best_codec_puts_first() -> None:
    """Ranked by its own few seeders and its codec, the light one lost its picture to a heavier one."""
    best = _release("MULTi.VF2.1080p.BluRay.DTS-HD.5.1.x265", 13, 184)
    light = _release("MULTi.VF2.1080p.BluRay.EAC3.5.1.x265", 3, 1)
    other = _release("VFF.1080p.BluRay.DTS.5.1.x265", 15, 127)

    assert _order(best, light, other) == ["3GB/1", "13GB/184", "15GB/127"]


def test_a_release_not_taken_does_not_change_the_one_that_is() -> None:
    """In one picture, an AC3 of 8 GB that a hundred and twenty share changes nothing."""
    truehd = _release("MULTi.VFF.1080p.BluRay.TrueHD.5.1.x265", 6, 20)
    ac3 = _release("MULTi.VFF.1080p.BluRay.AC3.5.1.x265", 7, 20)
    shared = _release("MULTi.VFF.1080p.BluRay.AC3.5.1.x265", 8, 120)

    assert _order(truehd, ac3)[0] == "6GB/20"
    assert _order(truehd, ac3, shared) == ["6GB/20", "7GB/20", "8GB/120"]


def test_a_codec_the_ranking_does_not_know_and_one_not_stated_are_told_apart_by_the_weight() -> None:
    """Neither loses its place for it."""
    order = _order(
        _release("MULTi.VFF.1080p.WEB.5.1.x265", 3, 5, audio="NEWCODEC"),
        _release("MULTi.VFF.1080p.WEB.5.1.x265", 2, 90, audio=None),
        _release("MULTi.VFF.1080p.WEB.AC3.5.1.x265", 5, 1),
    )

    assert order == ["2GB/90", "3GB/5", "5GB/1"]


@pytest.mark.parametrize("dropped", ["criterion", "weight"])
def test_a_ranking_that_gives_the_audio_no_mark_leaves_the_weight_to_decide(dropped: str) -> None:
    """No criterion on the codec, or one he set to nothing: every codec is one quality."""
    facts = RANKING.model_dump()
    kept = [one for one in facts["criteria"] if one["field"] != "audio"]
    silent = [] if dropped == "criterion" else [{"field": "audio", "weight": 0, "values": {"TrueHD": 12, "AC3": 4}}]
    ranking = RankingConfig.model_validate({**facts, "criteria": [*kept, *silent]})
    heavy = _release("MULTi.VFF.1080p.BluRay.TrueHD.5.1.x265", 9, 100)

    assert _order(heavy, _release("MULTi.VFF.1080p.BluRay.AC3.5.1.x265", 4, 1), ranking=ranking) == [
        "4GB/1",
        "9GB/100",
    ]


_ONE_PICTURE = st.builds(
    lambda audio, gigabytes, seeders, provider, group: _release(
        "MULTi.VFF.1080p.BluRay.5.1.x265",
        gigabytes,
        seeders,
        audio=audio,
        provider=provider,
        group=f"GRP{group}",
        tracker_id=f"{audio}/{gigabytes}/{seeders}/{provider}/{group}",
    ),
    st.sampled_from(["TrueHD", "DTS-HD", "DTS", "AC3", "EAC3", "AAC", "FLAC", "NEWCODEC", None]),
    st.integers(0, 12),
    st.sampled_from([1, 5, 20, 50, 100, 500]),
    st.sampled_from(["c411", "draupnirr", "tr4ker"]),
    st.integers(0, 3),
)


@given(st.lists(_ONE_PICTURE, min_size=3, max_size=6, unique_by=lambda one: one.tracker_id))
def test_the_order_of_two_releases_owes_nothing_to_the_others(releases: list[TrackerResult]) -> None:
    """At one picture, language, channels and freeleech state, taking a release away leaves the others in order."""
    whole = _order(*releases)

    for gone in releases:
        rest = [one for one in releases if one is not gone]
        assert _order(*rest) == [name for name in whole if name != gone.tracker_id]


def test_a_release_not_put_forward_never_lifts_its_picture() -> None:
    """An x264 of 8 GB that a hundred and twenty share put a lighter one that one shares before a lighter x265."""
    shared = _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x264", 8, 120)
    alone = _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x264", 5, 1)
    better = _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x265", 3, 20)

    assert _order(shared, alone, better) == ["3GB/20", "5GB/1", "8GB/120"]


def test_the_seeders_still_choose_between_two_pictures() -> None:
    """A picture stands at the score of the release it puts forward, its seeders counted."""
    shared = _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x264", 4, 120)
    rare = _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x265", 5, 1)

    assert _order(rare, shared) == ["4GB/120", "5GB/1"]


_ANY_PICTURE = st.builds(
    lambda picture, audio, gigabytes, seeders, free: _release(
        f"MULTi.VFF.{picture}",
        gigabytes,
        seeders,
        audio=audio,
        is_freeleech=free,
        tracker_id=f"{picture}/{audio}/{gigabytes}/{seeders}/{free}",
    ),
    st.sampled_from(["1080p.WEB.5.1.x265", "1080p.WEB.5.1.x264", "1080p.BluRay.2.0.x264", "720p.WEB.5.1.x265"]),
    st.sampled_from(["TrueHD", "AC3", None]),
    st.integers(0, 9),
    st.sampled_from([1, 5, 20, 100]),
    st.booleans(),
)


@given(st.lists(_ANY_PICTURE, min_size=3, max_size=8, unique_by=lambda one: one.tracker_id))
def test_a_release_neither_taken_nor_of_the_best_codec_changes_nothing(releases: list[TrackerResult]) -> None:
    """Taking away one that is neither first of its picture nor of its best codec leaves the others in order."""
    whole = [one for one, _score in rank(releases, RANKING)]
    pictures = [(one.resolution, one.codec, one.source, one.is_freeleech) for one in whole]

    for at, gone in enumerate(whole):
        beside = [one.audio for one, picture in zip(whole, pictures, strict=True) if picture == pictures[at]]
        best = next((codec for codec in ("TrueHD", "AC3") if codec in beside), None)
        if pictures.index(pictures[at]) == at or gone.audio == best:
            continue
        assert [one for one, _score in rank([one for one in releases if one is not gone], RANKING)] == [
            one for one in whole if one is not gone
        ]


def test_a_stereo_is_taken_when_nothing_else_is_there() -> None:
    """Nothing is refused for its sound."""
    assert _order(_release("MULTi.VFF.1080p.WEB.AAC2.0.x265", 1)) == ["1GB/20"]


def test_the_lightest_wins_when_its_sound_is_an_opus() -> None:
    """The coherence reading of 2026-12-30: an Opus 5.1 of 2 GB lost to an AC3 5.1 of 4 GB, its sound unread."""
    heavy = _release("MULTi.VFF.1080p.BluRay.HDLight.AC3.5.1.x265", 4.0, 90)
    light = _release("MULTi.VFF.1080p.BluRay.HDLight.Opus.5.1.x265", 2.0, 5)

    assert _order(heavy, light) == ["2.0GB/5", "4.0GB/90"]


@pytest.mark.parametrize(
    ("name", "channels"),
    [
        ("Film.2021.MULTi.1080p.WEB.DDP5.1.x265-G", 6),
        ("Film 2021 MULTi 1080p WEB EAC3 5 1 x265-G", 6),
        ("Film.2021.MULTi.1080p.WEB.DDP51.x265-G", 6),
        ("Film.2021.MULTi.1080p.WEB.DDP.x265.51-G", None),
        ("Film.2021.1080p.BluRay.TrueHD.7.1.Atmos.x265-G", 8),
        ("Film.2021.1080p.WEB.AAC2.0.H.264-G", 2),
        ("Film.2021.1080p.WEB.AAC.2.1.x264-G", 3),
        ("Film.1950.1080p.BluRay.FLAC.1.0.x264-G", 1),
        ("Film.2021.1080p.BluRay.6CH.x265-G", 6),
        ("Film.2021.1080p.WEB.Stereo.x265-G", 2),
        ("Film.2021.1080p.BluRay.DTS.5.1.AC3.2.0.x264-G", 6),
        ("Show.S05.1080p.WEB.EAC3.x265-G", None),
        ("Robot.2.0.2018.1080p.BluRay.x265-G", None),
        ("Film.2021.2160p.WEB.DV.8.1.HDR10.x265-G", None),
        ("Film.2021.1080p.WEB.v2.0.x265-G", None),
    ],
)
def test_the_channels_a_name_states(name: str, channels: int | None) -> None:
    """The layout, glued or not, or a count; never a season, a title's number, a Dolby Vision profile, a version."""
    assert channels_stated(name) == channels


@pytest.mark.parametrize("token", ["DDP.7.1", "DD+ 5.1", "DD+7.1", "DDP7.1"])
def test_an_eac3_scores_as_one_whatever_channels_its_name_carries(token: str) -> None:
    """« DDP.7.1 » matched no spelling and scored 0, as if the release had no sound."""
    assert categorical_points("audio", token.casefold(), {"eac3": 6}) == 6


class TestTheWholeChain:
    """What a grab, a search and ``grab --dry-run`` read: the filters, the dedup, the ranking."""

    def _taken(self, *releases: TrackerResult) -> list[str]:
        """Run the chain and name what it ranks, the one to take first."""
        _kept, ranked = rank_candidates(list(releases), QualityProfile(), None, RANKING, media_kind="movie")
        return [one.tracker_id for one, _score in ranked]

    def test_of_two_copies_of_one_release_the_ranking_picks_the_tracker(self) -> None:
        """His ruling A of 2026-12-23 stays: a copy a hair lighter on another tracker does not win by its weight."""
        marks = "MULTi.VFF.1080p.WEB.EAC3.5.1.x265"
        lighter = _release(marks, 3.98, 20, info_hash="a" * 40)
        preferred = _release(marks, 4.0, 20, info_hash="b" * 40, provider="draupnirr", tracker_id="preferred")

        assert self._taken(lighter, preferred) == ["preferred"]

    def test_a_french_version_stays_before_a_lighter_subtitled_one(self) -> None:
        """The language never gives way to the weight."""
        french = _release("MULTi.VFF.1080p.WEB.EAC3.5.1.x265", 6)
        subtitled = _release("VOSTFR.1080p.WEB.EAC3.5.1.x265", 1, 900)
        profile = QualityProfile(required_audio=frozenset({"VF", "VOSTFR"}))

        _kept, ranked = rank_candidates([subtitled, french], profile, None, RANKING, media_kind="movie")

        assert ranked[0][0].tracker_id == "6GB/20"
