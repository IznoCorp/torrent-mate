"""Cost in ratio decides between releases of one quality, never between qualities (ratio module, form B).

With ``acquire.prefer_low_ratio_cost`` on: freeleech first, then the most comfortable tracker, then the smallest
release. Off, unknown or unread, the order of the ranking stands.

Every title and figure below is invented.
"""

from __future__ import annotations

import pytest

from personalscraper.acquire.cost_limits import AskLimits, cost_limits_of
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.orchestrator import rank_candidates
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingBonuses, RankingConfig, RankingCriterion
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.units import ByteSize

_GB = 1_000_000_000
_NAME = "Quiet.Harbour.2021.MULTi.1080p.WEB.x264.DDP5.1-{}"
_STANDINGS = {"alpha": "comfortable", "beta": "under_target", "gamma": "under_floor"}
_RANKING = RankingConfig(
    criteria=[
        RankingCriterion(field="resolution", values={"2160p": 40, "1080p": 30}),
        RankingCriterion(field="provider", values={"alpha": 1, "beta": 2, "gamma": 3}),
    ]
)


def _release(
    group: str,
    *,
    size_gb: float,
    provider: str = "alpha",
    factor: float | None = 1.0,
    name: str = _NAME,
) -> TrackerResult:
    """A French release as a tracker client builds it.

    Args:
        group: The release group, which tells the releases apart.
        size_gb: Its size, in decimal gigabytes.
        provider: The tracker that offers it.
        factor: The share of its size the tracker counts, ``None`` when it says none.
        name: The name's template.

    Returns:
        The release.
    """
    title = name.format(group)
    quality = parse_title_quality(title)
    return TrackerResult(
        provider=provider,
        tracker_id=f"{provider}-{group}",
        title=title,
        size=ByteSize(int(size_gb * _GB)),
        seeders=10,
        leechers=0,
        download_factor=factor,
        is_freeleech=factor == 0,
        freeleech_stated=factor is not None,
        is_silverleech=factor == 0.5,
        **quality,
    )


def _ranked(
    results: list[TrackerResult],
    *,
    on: bool = True,
    standings: dict[str, str] | None = None,
) -> list[TrackerResult]:
    """Run the pick's tail over *results*, with the setting on or off."""
    read = _STANDINGS if standings is None else standings
    _, ranked = rank_candidates(
        results,
        QualityProfile(),
        None,
        _RANKING,
        tracker_ratio_state_of=read.get,
        cost_limits=AskLimits(prefer_low_ratio_cost=on),
    )
    return [one for one, _score in ranked]


def _groups(results: list[TrackerResult]) -> list[str]:
    return [one.title.rsplit("-", 1)[1] for one in results]


def test_the_setting_is_off_by_default() -> None:
    """Nothing changes until the operator turns it on."""
    assert AcquireConfig().prefer_low_ratio_cost is False
    assert cost_limits_of(AcquireConfig()).asked("movie").prefer_low_ratio_cost is False
    assert cost_limits_of(AcquireConfig(prefer_low_ratio_cost=True)).asked("movie").prefer_low_ratio_cost is True


def test_off_the_ranking_order_stands() -> None:
    """The control: the lighter counted release goes before the heavier one of a comfortable tracker."""
    results = [_release("LIGHT", size_gb=4, provider="gamma"), _release("HEAVY", size_gb=6)]
    assert _groups(_ranked(results, on=False)) == ["LIGHT", "HEAVY"]


def test_freeleech_goes_first_among_one_quality() -> None:
    """A free release goes before a lighter counted one of the same quality, and says why."""
    results = [_release("COUNTED", size_gb=4), _release("FREE", size_gb=6, provider="gamma", factor=0)]
    ranked = _ranked(results)
    assert _groups(ranked) == ["FREE", "COUNTED"]
    assert ranked[0].first_for_cost == "freeleech"
    assert ranked[1].first_for_cost is None


def test_between_two_free_releases_the_lighter_goes_first_whatever_the_tracker() -> None:
    """A free release costs nothing: the tracker's comfort says nothing of it."""
    results = [_release("HEAVY", size_gb=6, factor=0), _release("LIGHT", size_gb=4, provider="gamma", factor=0)]
    assert _groups(_ranked(results)) == ["LIGHT", "HEAVY"]


def test_then_the_most_comfortable_tracker() -> None:
    """Among counted releases of one quality, the comfortable tracker's goes first, then the next one's."""
    results = [
        _release("FLOOR", size_gb=3, provider="gamma"),
        _release("TARGET", size_gb=4, provider="beta"),
        _release("EASY", size_gb=5),
    ]
    ranked = _ranked(results)
    assert _groups(ranked) == ["EASY", "TARGET", "FLOOR"]
    assert ranked[0].first_for_cost == "tracker"


def test_then_the_smallest_release() -> None:
    """Silverleech is no quality of its own here: at one comfort the smallest goes first."""
    results = [_release("HALF", size_gb=6, factor=0.5), _release("WHOLE", size_gb=5)]
    ranked = _ranked(results)
    assert _groups(ranked) == ["WHOLE", "HALF"]
    assert ranked[0].first_for_cost is None


def test_cost_never_beats_quality() -> None:
    """A free 1080p never goes before a counted 2160p, nor a free stereo before a counted 5.1."""
    better = _release("UHD", size_gb=12, provider="gamma", name=_NAME.replace("1080p", "2160p"))
    free = _release("FREE", size_gb=2, factor=0)
    stereo = _release("STEREO", size_gb=1, factor=0, name=_NAME.replace("DDP5.1", "DDP2.0"))
    surround = _release("SURROUND", size_gb=4, provider="gamma")
    assert _groups(_ranked([free, better]))[0] == "UHD"
    assert _groups(_ranked([stereo, surround]))[0] == "SURROUND"


def test_the_ranking_s_freeleech_points_never_lift_a_quality() -> None:
    """A free release of a lesser quality keeps behind, whatever bonus the ranking gives freeleech."""
    ranking = RankingConfig(
        criteria=[RankingCriterion(field="resolution", values={"2160p": 20, "1080p": 15})],
        bonuses=RankingBonuses(freeleech=100),
    )
    better = _release("UHD", size_gb=12, name=_NAME.replace("1080p", "2160p"))
    free = _release("FREE", size_gb=2, factor=0)
    _, ranked = rank_candidates(
        [free, better], QualityProfile(), None, ranking, cost_limits=AskLimits(prefer_low_ratio_cost=True)
    )
    assert _groups([one for one, _ in ranked]) == ["UHD", "FREE"]


def test_cost_never_takes_a_subtitled_release_over_a_french_one() -> None:
    """A free subtitled release stays behind the counted French one."""
    french = _release("FRENCH", size_gb=6, provider="gamma")
    subbed = _release("SUBBED", size_gb=2, factor=0, name=_NAME.replace("MULTi", "VOSTFR"))
    _, ranked = rank_candidates(
        [subbed, french],
        QualityProfile(),
        None,
        _RANKING,
        tracker_ratio_state_of=_STANDINGS.get,
        accepted_audio=frozenset({"VF", "VOSTFR"}),
        cost_limits=AskLimits(prefer_low_ratio_cost=True),
    )
    assert _groups([one for one, _ in ranked]) == ["FRENCH", "SUBBED"]


@pytest.mark.parametrize(
    ("factor", "standings"),
    [(None, _STANDINGS), (1.0, {"alpha": "comfortable"})],
    ids=["unknown-cost", "unread-ledger"],
)
def test_what_is_not_read_moves_no_counted_release(factor: float | None, standings: dict[str, str]) -> None:
    """An unknown cost or an unread ledger leaves the counted releases in the ranking's order, and refuses none."""
    results = [_release("LIGHT", size_gb=4, provider="gamma", factor=factor), _release("HEAVY", size_gb=6)]
    assert _groups(_ranked(results, standings=standings)) == ["LIGHT", "HEAVY"]


def test_an_unknown_cost_is_never_free() -> None:
    """A release known free goes before one whose cost is not said."""
    results = [_release("UNSAID", size_gb=4, factor=None), _release("FREE", size_gb=6, factor=0)]
    assert _groups(_ranked(results)) == ["FREE", "UNSAID"]


def test_of_two_copies_of_one_release_the_cheaper_is_taken_and_the_qualities_stay() -> None:
    """The copy on the comfortable tracker is taken, though its tracker ranks lower: its quality keeps its place."""
    ranking = RankingConfig(criteria=[RankingCriterion(field="provider", values={"gamma": 10, "beta": 5, "alpha": 0})])
    mine = _release("SAME", size_gb=4, provider="gamma")
    cheap = _release("SAME", size_gb=4, provider="alpha")
    other = _release("OTHER", size_gb=9, provider="beta", name=_NAME.replace("1080p", "720p"))
    _, ranked = rank_candidates(
        [mine, cheap, other],
        QualityProfile(),
        None,
        ranking,
        tracker_ratio_state_of=_STANDINGS.get,
        cost_limits=AskLimits(prefer_low_ratio_cost=True),
    )
    assert [one.provider for one, _ in ranked] == ["alpha", "beta"]
    assert ranked[0][0].first_for_cost == "tracker"
