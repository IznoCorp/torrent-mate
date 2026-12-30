"""The ranking reads a release's tokens whatever their spelling, and breaks its ties (rows 670, 834, 863).

Quality tokens such as ``H.265``, ``WEBDL``, a bare ``WEB``, ``DTS.HD.MA`` or ``DDP5.1`` matched no key
of the ranking map and scored 0; a French mark the map does not hold (``VF2``) scored under VOSTFR; and
two releases of one score ranked in the trackers' answering order.
"""

from __future__ import annotations

import pytest

from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingConfig, rank
from personalscraper.core.units import ByteSize

_RANKING = RankingConfig.model_validate(
    {
        "criteria": [
            {"field": "codec", "weight": 3, "values": {"x265": 10, "HEVC": 10, "x264": 5}},
            {"field": "audio", "weight": 2, "values": {"TrueHD": 12, "DTS-HD": 10, "DTS": 8, "AC3": 4}},
            {"field": "language", "weight": 2, "values": {"MULTI": 20, "FRENCH": 10, "VOSTFR": 6}},
            {"field": "source", "weight": 2, "values": {"BluRay": 15, "WEB-DL": 10}},
        ],
        "min_seeders": 1,
    }
)


def _result(title: str, *, seeders: int = 10, provider: str = "c411") -> TrackerResult:
    """Build a result whose quality fields are parsed from its name, as the tracker clients do.

    Args:
        title: The release's name.
        seeders: Its seeders.
        provider: Its tracker.

    Returns:
        The result.
    """
    quality = parse_title_quality(title)
    return TrackerResult(
        provider=provider,
        tracker_id=title,
        title=title,
        size=ByteSize(4_000_000_000),
        seeders=seeders,
        leechers=0,
        info_hash=None,
        download_url="https://tracker.test/t/1",
        codec=quality["codec"],
        source=quality["source"],
        audio=quality["audio"],
        language=quality["language"],
        resolution=quality["resolution"],
    )


def _score(title: str) -> int:
    """Score one release alone.

    Args:
        title: Its name.

    Returns:
        Its score.
    """
    ((_one, score),) = rank([_result(title)], _RANKING)
    return score


@pytest.mark.parametrize(
    ("spelled", "canonical"),
    [
        ("Invented.Film.2020.1080p.BluRay.H.265-GRP", "Invented.Film.2020.1080p.BluRay.x265-GRP"),
        ("Invented.Film.2020.1080p.BluRay.H265-GRP", "Invented.Film.2020.1080p.BluRay.HEVC-GRP"),
        ("Invented.Film.2020.1080p.BluRay.H.264-GRP", "Invented.Film.2020.1080p.BluRay.x264-GRP"),
        ("Invented Film 2020 1080p BluRay H 265-GRP", "Invented.Film.2020.1080p.BluRay.x265-GRP"),
        ("Invented Film 2020 1080p BluRay x 265-GRP", "Invented.Film.2020.1080p.BluRay.HEVC-GRP"),
        ("Invented.Film.2020.1080p.BluRay.H-265-GRP", "Invented.Film.2020.1080p.BluRay.x265-GRP"),
        ("Invented Film 2020 1080p BluRay H 264-GRP", "Invented.Film.2020.1080p.BluRay.x264-GRP"),
        ("Invented.Film.2020.1080p.BluRay.AVC-GRP", "Invented.Film.2020.1080p.BluRay.x264-GRP"),
        ("Invented.Film.2020.1080p.WEBDL.x264-GRP", "Invented.Film.2020.1080p.WEB-DL.x264-GRP"),
        ("Invented.Film.2020.1080p.WEB.x264-GRP", "Invented.Film.2020.1080p.WEB-DL.x264-GRP"),
        ("Invented.Film.2020.1080p.BluRay.DTS.HD.MA.x264-GRP", "Invented.Film.2020.1080p.BluRay.DTS-HD.x264-GRP"),
    ],
)
def test_a_token_scores_as_the_map_key_it_means(spelled: str, canonical: str) -> None:
    """Another spelling of a key the map holds scores as that key."""
    assert _score(spelled) == _score(canonical) > 0


def test_dts_hd_written_with_a_dot_is_not_a_plain_dts() -> None:
    """Row 834: ``DTS.HD.MA`` was read ``DTS`` and scored 8 for 10."""
    assert parse_title_quality("Invented.Film.2020.1080p.BluRay.DTS.HD.MA.5.1.x264-GRP")["audio"].casefold() == "dts.hd"
    assert parse_title_quality("Invented.Film.2020.1080p.BluRay.DTS.x264-GRP")["audio"].casefold() == "dts"


def test_an_e_ac3_track_scores_its_own_entry_and_the_ac3_s_only_without_one() -> None:
    """``DDP5.1`` is E-AC3: a map holding DDP gives it that; one holding AC3 alone, its nearest, never nothing."""
    with_ddp = RankingConfig.model_validate(
        {"criteria": [{"field": "audio", "weight": 1, "values": {"DDP": 7, "AC3": 4}}], "min_seeders": 1}
    )
    title = "Invented.Film.2020.1080p.WEB-DL.DDP5.1.x264-GRP"

    assert rank([_result(title)], with_ddp)[0][1] == 7
    assert _score(title) == _score("Invented.Film.2020.1080p.WEB-DL.AC3.x264-GRP")
    assert _score(title) > _score("Invented.Film.2020.1080p.WEB-DL.x264-GRP")


@pytest.mark.parametrize("mark", ["VF2", "VFI", "VOF", "VF"])
def test_a_french_mark_the_map_does_not_hold_scores_its_french_entry(mark: str) -> None:
    """Row 863: a VF2 release ranks above a VOSTFR one of the same quality, under the shipped map."""
    french = _score(f"Invented.Film.2020.{mark}.1080p.BluRay.x264-GRP")

    assert french == _score("Invented.Film.2020.FRENCH.1080p.BluRay.x264-GRP")
    assert french > _score("Invented.Film.2020.VOSTFR.1080p.BluRay.x264-GRP")


def test_a_map_putting_vostfr_above_french_is_obeyed() -> None:
    """The fallback is no override: the map is the operator's ranking."""
    subtitles_first = RankingConfig.model_validate(
        {"criteria": [{"field": "language", "weight": 1, "values": {"VOSTFR": 9, "FRENCH": 3}}], "min_seeders": 1}
    )
    ranked = rank(
        [_result("Invented.Film.2020.VF2.1080p.x264-GRP"), _result("Invented.Film.2020.VOSTFR.1080p.x264-GRP")],
        subtitles_first,
    )

    assert [(one.language, score) for one, score in ranked] == [("VOSTFR", 9), ("VF2", 3)]


def test_a_tie_ranks_the_same_way_whatever_order_the_trackers_answered_in() -> None:
    """Row 670: at an equal score the best-seeded release is first, then the name decides."""
    quiet = _result("Invented.Film.2020.MULTI.1080p.BluRay.x264-AAA", seeders=3)
    busy = _result("Invented.Film.2020.MULTI.1080p.BluRay.x264-BBB", seeders=40)
    twin = _result("Invented.Film.2020.MULTI.1080p.BluRay.x264-CCC", seeders=40)

    one_way = [one.title for one, _score in rank([quiet, busy, twin], _RANKING)]
    other_way = [one.title for one, _score in rank([twin, quiet, busy], _RANKING)]

    assert one_way == other_way == [busy.title, twin.title, quiet.title]


def test_a_title_word_is_not_the_source() -> None:
    """A bare WEB is a source only after the medium's title."""
    assert parse_title_quality("Charlottes.Web.2006.1080p.BluRay.x264-GRP")["source"] == "BluRay"
    assert parse_title_quality("Invented.Show.S01E02.1080p.WEB.H264-GRP")["source"] == "WEB"


@pytest.mark.parametrize("spelling", ["WEB.Rip", "WEB-Rip", "WEB Rip", "WEBRip"])
def test_a_webrip_spelled_with_a_separator_is_not_a_web_dl(spelling: str) -> None:
    """``WEB.Rip`` is a WEBRip: the bare WEB read it as a WEB-DL and gave it that entry's points."""
    title = f"Invented.Film.2020.1080p.{spelling}.x264-GRP"

    assert (
        str(parse_title_quality(title)["source"]).lower().replace("-", "").replace(".", "").replace(" ", "") == "webrip"
    )
    assert _score(title) == _score("Invented.Film.2020.1080p.WEBRip.x264-GRP")
    assert _score(title) < _score("Invented.Film.2020.1080p.WEB-DL.x264-GRP")
