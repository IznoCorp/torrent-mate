"""Which release is taken among those offered, and why the others are not.

Each case is a film and what the trackers offer of it, with the release a person who wants French audio and a good
picture would take. The names are written as release groups write them; the sizes and the swarms are chosen so that
the wrong release is the tempting one. The ranking is one a person set: France's dubbing above Quebec's, four audio
codecs named. A change that takes another release turns its case red and names both.
"""

from __future__ import annotations

from typing import Any

import pytest

from personalscraper.acquire._filters import screen
from personalscraper.acquire.cost_limits import CostLimits
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.orchestrator import rank_candidates
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.api.metadata._tmdb_parsers import parse_media_details
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingConfig, categorical_points
from personalscraper.core.units import ByteSize

_RANKING = RankingConfig.model_validate(
    {
        "criteria": [
            {"field": "resolution", "weight": 4, "values": {"2160p": 8, "1080p": 20, "720p": 12}},
            {"field": "codec", "weight": 3, "values": {"x265": 10, "x264": 5}},
            {"field": "audio", "weight": 2, "values": {"TrueHD": 12, "DTS-HD": 10, "DTS": 8, "AC3": 4}},
            {
                "field": "language",
                "weight": 2,
                "values": {"MULTI": 20, "VFF": 18, "VFQ": 15, "TRUEFRENCH": 12, "FRENCH": 10, "VOSTFR": 6},
            },
            {"field": "source", "weight": 2, "values": {"BluRay": 15, "WEB-DL": 10}},
            {
                "field": "seeders",
                "weight": 2,
                "thresholds": [{"at": 1, "score": 3}, {"at": 5, "score": 8}, {"at": 20, "score": 14}],
            },
            {"field": "size", "weight": 1, "thresholds": [{"at": "1GB", "score": 5}, {"at": "5GB", "score": 10}]},
        ],
        "bonuses": {"freeleech": 100, "silverleech": 50},
        "min_seeders": 1,
    }
)


def _offer(name: str, gigabytes: float, seeders: int) -> TrackerResult:
    """Build what a tracker offers.

    Args:
        name: The release's name.
        gigabytes: Its size, in decimal gigabytes.
        seeders: Its swarm.

    Returns:
        The result, its quality read from the name.
    """
    return TrackerResult(
        provider="c411",
        tracker_id=name,
        title=name,
        size=ByteSize(bytes=int(gigabytes * 1_000_000_000)),
        seeders=seeders,
        leechers=0,
        **parse_title_quality(name),  # type: ignore[arg-type]
    )


def _taken(offers: list[TrackerResult], original_language: str | None = "en") -> str | None:
    """Name the release the grab takes under a 15 GB ceiling, ``None`` when it takes none."""
    _, ranked = rank_candidates(
        offers,
        QualityProfile(),
        None,
        _RANKING,
        media_kind="movie",
        original_language=original_language,
        cost_limits=CostLimits(max_size_gb=15),
    )
    return ranked[0][0].title if ranked else None


@pytest.mark.parametrize(
    ("offers", "winner"),
    [
        pytest.param(
            [
                ("1917.2019.MULTI.VFQ.1080p.BluRay.AC3.5.1.x265-AAA", 6, 90),
                ("1917.2019.MULTI.VFF.1080p.BluRay.AC3.5.1.x265-BBB", 6, 25),
            ],
            "1917.2019.MULTI.VFF.1080p.BluRay.AC3.5.1.x265-BBB",
            id="the dubbing of France before that of Quebec",
        ),
        pytest.param(
            [
                ("Mission.Impossible.The.Final.Reckoning.2025.MULTI.VF2.1080p.WEB.AC3.5.1.H265-AAA", 6, 30),
                ("Mission.Impossible.The.Final.Reckoning.2025.VFF.1080p.WEB.AC3.5.1.x265-BBB", 6, 45),
                ("Mission.Impossible.The.Final.Reckoning.2025.MULTI.1080p.WEB.AC3.5.1.H265-CCC", 6, 3),
            ],
            "Mission.Impossible.The.Final.Reckoning.2025.MULTI.VF2.1080p.WEB.AC3.5.1.H265-AAA",
            id="both versions before the French one alone",
        ),
        pytest.param(
            [
                ("Oceans.Eleven.2001.MULTi.1080p.DV.WEB.DDP5.1.H265-AAA", 6, 60),
                ("Ocean.s.11.2001.Multi.VFF.1080p.Bluray.AC3.5.1.x265-BBB", 6, 34),
            ],
            "Ocean.s.11.2001.Multi.VFF.1080p.Bluray.AC3.5.1.x265-BBB",
            id="a MULTI that says nothing never goes before one that states VFF",
        ),
        pytest.param(
            [
                ("Dune.2021.MULTI.VFF.VFQ.1080p.WEB.AC3.H265-AAA", 6, 30),
                ("Dune.2021.VFF.1080p.WEB.AC3.H265-BBB", 6, 90),
            ],
            "Dune.2021.MULTI.VFF.VFQ.1080p.WEB.AC3.H265-AAA",
            id="a MULTI with both dubbings holds that of France",
        ),
        pytest.param(
            [
                ("Nosferatu.2024.MULTI.VFQ.1080p.WEB.AC3.5.1.H265-AAA", 6, 30),
                ("Nosferatu.2024.MULTI.VF2.1080p.WEB.EAC3.5.1.H265-BBB", 6, 30),
            ],
            "Nosferatu.2024.MULTI.VF2.1080p.WEB.EAC3.5.1.H265-BBB",
            id="France's dubbing in a codec the ranking does not name",
        ),
        pytest.param(
            [
                ("Dune.2021.MULTI.VFF.1080p.WEB.H265-AAA", 6, 30),
                ("Dune.2021.MULTI.VFF.1080p.WEB.EAC3.5.1.H265-BBB", 6, 30),
            ],
            "Dune.2021.MULTI.VFF.1080p.WEB.EAC3.5.1.H265-BBB",
            id="a codec the ranking does not name before none said",
        ),
        pytest.param(
            [
                ("Dune.2021.FRENCH.HDCAM.1080p.x264-AAA", 6, 150),
                ("Dune.2021.FRENCH.720p.WEB.H264-BBB", 3, 8),
            ],
            "Dune.2021.FRENCH.720p.WEB.H264-BBB",
            id="a modest film before a camera recording",
        ),
        pytest.param([("Dune.2021.TRUEFRENCH.HDTS.1080p.x264-AAA", 3, 80)], None, id="nothing before a recording"),
        pytest.param(
            [
                ("Dune.2021.FRENCH.MD.1080p.WEB.x265-AAA", 6, 90),
                ("Dune.2021.VFF.1080p.WEB.H264-BBB", 6, 5),
            ],
            "Dune.2021.VFF.1080p.WEB.H264-BBB",
            id="a studio dubbing before one recorded in the cinema",
        ),
        pytest.param(
            [
                ("1917.2019.MULTI.VFF.1080p.BluRay.DTS.x265-FAKE", 0.3, 120),
                ("1917.2019.MULTI.VFF.1080p.WEB.AC3.H264-BBB", 6, 5),
            ],
            "1917.2019.MULTI.VFF.1080p.WEB.AC3.H264-BBB",
            id="a film of the size of a film",
        ),
        pytest.param(
            [
                ("1917.2019.MULTI.VFF.1080p.BluRay.REMUX.TrueHD.7.1.AVC-AAA", 34, 30),
                ("1917.2019.MULTI.VFF.1080p.BluRay.AC3.5.1.x265-BBB", 8, 30),
            ],
            "1917.2019.MULTI.VFF.1080p.BluRay.AC3.5.1.x265-BBB",
            id="a remux above the ceiling is left",
        ),
    ],
)
def test_the_release_a_person_would_take_is_taken(offers: list[tuple[str, float, int]], winner: str | None) -> None:
    """The release expected is taken, whatever order the trackers answer in."""
    built = [_offer(*one) for one in offers]

    assert _taken(built) == winner
    assert _taken(built[::-1]) == winner


@pytest.mark.parametrize(
    ("name", "recorded"),
    [
        ("Dune.2021.FRENCH.CAM.x264-GRP", True),
        ("Dune.2021.FRENCH.HD-TS.1080p.x264-GRP", True),
        ("Dune.2021.FRENCH.1080p.HD-TS", True),
        ("Dune 2021 TRUEFRENCH TELESYNC XviD-GRP", True),
        ("Dune.2021.FRENCH.1080i.HDTV.MPEG-TS.H264-GRP", False),
        ("Dune.TRUEFRENCH.HDCAM.x264-GRP", True),
        ("Cam.2018.MULTi.VFF.1080p.WEB.x264-GRP", False),
        ("CAM.MULTi.VFF.WEB.x264-GRP", False),
        ("Dune.2021.FRENCH.1080i.HDTV.H264-GRP.ts", False),
        ("Dune.2021.MULTi.VFF.1080p.WEB.x264-TS", False),
    ],
)
def test_a_cinema_recording_is_refused_with_its_cause(name: str, recorded: bool) -> None:
    """A recording is counted as one, and a film called « Cam » or a ``.ts`` file is not one."""
    screened = screen([_offer(name, 4, 10)], QualityProfile(), original_language="en")

    assert {str(cause): count for cause, count in screened.refusals.items()} == ({"recorded": 1} if recorded else {})


def test_a_film_too_small_is_judged_by_the_other_releases() -> None:
    """A fake is refused beside true releases; a short film is small everywhere, an episode is no film."""
    fake = _offer("1917.2019.MULTI.VFF.1080p.BluRay.DTS.x265-FAKE", 0.3, 120)
    films = [_offer(f"1917.2019.MULTI.VFF.1080p.WEB.x264-{at}", 6, 9) for at in ("A", "B")]
    shorts = [_offer(f"Paperman.2012.MULTi.VFF.1080p.WEB.x264-{at}", size, 9) for at, size in (("A", 0.1), ("B", 0.3))]
    episodes = [_offer(f"Bluey.S03E50.MULTi.VFF.1080p.WEB.x264-{at}", size, 9) for at, size in (("A", 0.1), ("B", 0.9))]

    screened = screen([fake, *films], QualityProfile(), original_language="en")

    assert screened.survivors == films
    assert screened.refusals == {RefusalCause.TOO_SMALL: 1}
    for left in ([fake], shorts, episodes):
        assert screen(left, QualityProfile(), original_language="en").survivors == left


@pytest.mark.parametrize(
    ("codec", "points"),
    [("DDP5.1", 4), ("Atmos", 4), ("AAC", 4), ("FLAC", 10), ("DTS-HD", 10), ("DTS.HD", 10), ("unheard", 0)],
)
def test_an_audio_codec_the_ranking_does_not_name_scores_as_its_nearest(codec: str, points: int) -> None:
    """E-AC3 counts as the AC3 the map holds; a codec nobody knows still scores nothing."""
    assert categorical_points("audio", codec.casefold(), {"truehd": 12, "dts-hd": 10, "dts": 8, "ac3": 4}) == points


def test_an_audio_codec_the_ranking_names_keeps_its_own_score() -> None:
    """A kin never overrides what the person set, a zero included."""
    assert categorical_points("audio", "ddp5.1", {"eac3": 0, "ac3": 4}) == 0


@pytest.mark.parametrize(
    ("spoken", "original", "read"),
    [(["xx"], "en", "xx"), (["en"], "en", "en"), ([], "en", "en"), (["xx", "fr"], "fr", "fr")],
)
def test_a_film_in_which_nobody_speaks_needs_no_french(spoken: list[str], original: str, read: str) -> None:
    """« City Lights » is filed as English by TMDB, which says « No Language » of what is spoken."""
    raw: dict[str, Any] = {
        "id": 901,
        "title": "City Lights",
        "release_date": "1931-02-01",
        "original_language": original,
        "spoken_languages": [{"iso_639_1": code} for code in spoken],
    }
    details = parse_media_details(raw, "tmdb")
    name = "City.Lights.1931.1080p.BluRay.x264-GRP"

    assert details.original_language == read
    assert _taken([_offer(name, 6, 9)], details.original_language) == (None if read == "en" else name)
