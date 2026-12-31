"""Cost in ratio decides between releases of one quality, never between qualities (ratio module, form B).

With ``acquire.prefer_low_ratio_cost`` on: freeleech first, then the lightest (the operator, 2026-12-30), and the
tracker's comfort only between releases of one weight or copies of one release. Off, unknown or unread, the order of
the ranking stands.

Every title and figure below is invented.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.cost_limits import AskLimits, CostLimits, cost_limits_of
from personalscraper.acquire.cost_order import order_by_cost
from personalscraper.acquire.desired import QualityProfile, Resolution
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator, rank_candidates
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingBonuses, RankingConfig, RankingCriterion
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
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


def _picked(
    results: list[TrackerResult],
    *,
    on: bool = True,
    standings: dict[str, str] | None = None,
    ranking: RankingConfig = _RANKING,
    accepted_audio: frozenset[str] = frozenset({"VF"}),
) -> list[TrackerResult]:
    """Run the pick's tail over *results*, with the setting on or off, as a search with nothing else to reorder."""
    read = _STANDINGS if standings is None else standings
    _, ranked = rank_candidates(
        results,
        QualityProfile(),
        None,
        ranking,
        tracker_ratio_state_of=read.get,
        accepted_audio=accepted_audio,
        cost_limits=AskLimits(prefer_low_ratio_cost=on),
    )
    return [one for one, _score in order_by_cost(ranked, len(ranked), standing_of=read.get)]


def _groups(results: list[TrackerResult]) -> list[str]:
    return [one.title.rsplit("-", 1)[1] for one in results]


def test_the_setting_is_off_by_default() -> None:
    """Nothing changes until the operator turns it on."""
    assert AcquireConfig().prefer_low_ratio_cost is False
    assert cost_limits_of(AcquireConfig()).asked("movie").prefer_low_ratio_cost is False
    assert cost_limits_of(AcquireConfig(prefer_low_ratio_cost=True)).asked("movie").prefer_low_ratio_cost is True


def test_off_the_ranking_order_stands() -> None:
    """The control: the lighter counted release goes before the heavier free one when the ranking gives it no bonus."""
    ranking = RankingConfig(bonuses=RankingBonuses(freeleech=0))
    results = [_release("AAA", size_gb=4), _release("FREE", size_gb=6, factor=0)]
    assert _groups(_picked(results, on=False, ranking=ranking)) == ["AAA", "FREE"]


def test_freeleech_goes_first_among_one_quality() -> None:
    """A free release goes before a lighter counted one of the same quality, and says why."""
    results = [_release("COUNTED", size_gb=4), _release("FREE", size_gb=6, provider="gamma", factor=0)]
    ranked = _picked(results)
    assert _groups(ranked) == ["FREE", "COUNTED"]
    assert ranked[0].first_for_cost == "freeleech"
    assert ranked[1].first_for_cost is None


def test_between_two_free_releases_the_lighter_goes_first_whatever_the_tracker() -> None:
    """A free release costs nothing: the tracker's comfort says nothing of it."""
    results = [_release("HEAVY", size_gb=6, factor=0), _release("LIGHT", size_gb=4, provider="gamma", factor=0)]
    assert _groups(_picked(results)) == ["LIGHT", "HEAVY"]


def test_between_counted_releases_the_lighter_goes_first_whatever_the_tracker() -> None:
    """The operator, 2026-12-30: the lightest of one quality; a comfortable tracker lifts no heavier release."""
    results = [_release("EASY", size_gb=5), _release("FLOOR", size_gb=3, provider="gamma")]
    ranked = _picked(results)
    assert _groups(ranked) == ["FLOOR", "EASY"]
    assert ranked[0].first_for_cost is None


def test_at_one_weight_the_most_comfortable_tracker_goes_first() -> None:
    """Two releases of one quality and one weight: the comfortable tracker's, then the next one's."""
    results = [
        _release("FLOOR", size_gb=4, provider="gamma"),
        _release("TARGET", size_gb=4, provider="beta"),
        _release("EASY", size_gb=4),
    ]
    ranked = _picked(results)
    assert _groups(ranked) == ["EASY", "TARGET", "FLOOR"]
    assert ranked[0].first_for_cost == "tracker"


def test_silverleech_is_no_tier_of_its_own() -> None:
    """A half-counted release is a counted one: the lighter goes first."""
    results = [_release("HALF", size_gb=6, factor=0.5), _release("WHOLE", size_gb=5)]
    ranked = _picked(results)
    assert _groups(ranked) == ["WHOLE", "HALF"]
    assert ranked[0].first_for_cost is None


def test_cost_never_beats_quality() -> None:
    """A free 1080p never goes before a counted 2160p, nor a free stereo before a counted 5.1."""
    better = _release("UHD", size_gb=12, provider="gamma", name=_NAME.replace("1080p", "2160p"))
    free = _release("FREE", size_gb=2, factor=0)
    stereo = _release("STEREO", size_gb=1, factor=0, name=_NAME.replace("DDP5.1", "DDP2.0"))
    surround = _release("SURROUND", size_gb=4, provider="gamma")
    assert _groups(_picked([free, better]))[0] == "UHD"
    assert _groups(_picked([stereo, surround]))[0] == "SURROUND"


@pytest.mark.parametrize("factor", [0.0, 0.5], ids=["freeleech", "silverleech"])
def test_off_a_bonus_never_lifts_a_stereo_over_a_5_1(factor: float) -> None:
    """The operator, 2026-12-30: a 5.1 goes before a stereo of the same picture and language, bonus or not."""
    ranking = RankingConfig(bonuses=RankingBonuses(freeleech=300, silverleech=150))
    stereo = _release("STEREO", size_gb=1, factor=factor, name=_NAME.replace("DDP5.1", "DDP2.0"))
    surround = _release("SURROUND", size_gb=4)
    assert _groups(_picked([stereo, surround], on=False, ranking=ranking)) == ["SURROUND", "STEREO"]


def test_off_a_bonus_still_crosses_pictures_as_before() -> None:
    """What the bonus does between resolutions is the ranking's, left as it was."""
    ranking = RankingConfig(
        criteria=[RankingCriterion(field="resolution", values={"2160p": 40, "1080p": 30})],
        bonuses=RankingBonuses(freeleech=100),
    )
    better = _release("UHD", size_gb=12, name=_NAME.replace("1080p", "2160p"))
    free = _release("FREE", size_gb=2, factor=0)
    assert _groups(_picked([better, free], on=False, ranking=ranking)) == ["FREE", "UHD"]


def test_off_a_free_release_goes_first_only_within_the_quality_profile() -> None:
    """The operator, 2026-12-31: a free release a little less good goes first, only if the profile accepts it."""
    ranking = RankingConfig(
        criteria=[RankingCriterion(field="resolution", values={"1080p": 20, "720p": 12})],
        bonuses=RankingBonuses(freeleech=100),
    )
    better = _release("COUNTED", size_gb=4)
    free = _release("FREE", size_gb=1, factor=0, name=_NAME.replace("1080p", "720p"))

    def picked(profile: QualityProfile) -> list[str]:
        _, ranked = rank_candidates([better, free], profile, None, ranking, accepted_audio=frozenset({"VF"}))
        return _groups([one for one, _score in ranked])

    assert picked(QualityProfile()) == ["FREE", "COUNTED"]
    assert picked(QualityProfile(min_resolution=Resolution.R1080P)) == ["COUNTED"]


def test_the_ranking_s_freeleech_points_never_lift_a_quality() -> None:
    """A free release of a lesser quality keeps behind, whatever bonus the ranking gives freeleech."""
    ranking = RankingConfig(
        criteria=[RankingCriterion(field="resolution", values={"2160p": 20, "1080p": 15})],
        bonuses=RankingBonuses(freeleech=100),
    )
    better = _release("UHD", size_gb=12, name=_NAME.replace("1080p", "2160p"))
    free = _release("FREE", size_gb=2, factor=0)
    assert _groups(_picked([free, better], ranking=ranking)) == ["UHD", "FREE"]


def test_cost_never_takes_a_subtitled_release_over_a_french_one() -> None:
    """A free subtitled release stays behind the counted French one."""
    french = _release("FRENCH", size_gb=6, provider="gamma")
    subbed = _release("SUBBED", size_gb=2, factor=0, name=_NAME.replace("MULTi", "VOSTFR"))
    picked = _picked([subbed, french], accepted_audio=frozenset({"VF", "VOSTFR"}))
    assert _groups(picked) == ["FRENCH", "SUBBED"]


@pytest.mark.parametrize(
    ("factor", "standings"),
    [(None, _STANDINGS), (1.0, {"alpha": "comfortable"})],
    ids=["unknown-cost", "unread-ledger"],
)
def test_what_is_not_read_moves_no_counted_release(factor: float | None, standings: dict[str, str]) -> None:
    """An unknown cost or an unread ledger leaves the releases of one weight in the ranking's order."""
    results = [_release("FIRST", size_gb=4, provider="gamma", factor=factor), _release("OTHER", size_gb=4)]
    ranking_order = _groups(_picked(results, on=False))
    assert _groups(_picked(results, standings=standings)) == ranking_order


def test_an_unknown_cost_is_never_free() -> None:
    """A release known free goes before one whose cost is not said."""
    results = [_release("UNSAID", size_gb=4, factor=None), _release("FREE", size_gb=6, factor=0)]
    assert _groups(_picked(results)) == ["FREE", "UNSAID"]


@pytest.mark.parametrize("weights", [(4.0, 4.0), (4.0, 4.04)], ids=["equal", "within-the-copy-tolerance"])
def test_of_two_copies_of_one_release_the_cheaper_is_taken_and_the_qualities_stay(
    weights: tuple[float, float],
) -> None:
    """The copy on the comfortable tracker is taken, though its tracker ranks lower: its quality keeps its place."""
    ranking = RankingConfig(criteria=[RankingCriterion(field="provider", values={"gamma": 10, "beta": 5, "alpha": 0})])
    mine = _release("SAME", size_gb=weights[0], provider="gamma")
    cheap = _release("SAME", size_gb=weights[1], provider="alpha")
    other = _release("OTHER", size_gb=9, provider="beta", name=_NAME.replace("1080p", "720p"))
    ranked = _picked([mine, cheap, other], ranking=ranking)
    assert [one.provider for one in ranked] == ["alpha", "beta"]
    assert ranked[0].first_for_cost == "tracker"


def test_the_reason_is_that_of_the_release_the_search_puts_first() -> None:
    """A free release naming no year is moved behind after the cost order: the reason stays with the first one."""
    name = "Quiet.Harbour.{}MULTi.1080p.WEB.x264.DDP5.1-{}"
    offered = [
        _release("COUNTED", size_gb=4, name=name.format("2021.", "{}")),
        _release("FREE", size_gb=6, factor=0, name=name.format("2021.", "{}")),
        _release("NOYEAR", size_gb=5, factor=0, name=name.format("", "{}")),
    ]
    registry = MagicMock()
    registry.search_candidates.return_value = SearchOutcome(results=offered, trackers_queried=1, trackers_errored=0)
    orchestrator = GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        title_resolver=lambda _item: "Quiet Harbour",
        year_resolver=lambda _item: 2021,
        original_language_resolver=lambda _item: "en",
        bandwidth=BandwidthConfig(),
        cost_limits=CostLimits(prefer_low_ratio_cost=True),
    )
    item = WantedItem(
        id=7, media_ref=MediaRef(tmdb_id=9), kind="movie", status="searching", enqueued_at=0, followed_id=1
    )

    ranked = [one for one, _score in orchestrator.search(item, QualityProfile()).ranked]

    assert _groups(ranked) == ["FREE", "COUNTED", "NOYEAR"]
    assert [one.first_for_cost for one in ranked] == ["freeleech", None, None]
