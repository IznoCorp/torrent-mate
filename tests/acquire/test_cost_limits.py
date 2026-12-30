"""The hard cost limits of the acquisition: a size ceiling for each thing asked, and freeleech-only trackers.

The ranking only prefers; nothing could forbid a costly release. Settings of ``acquire.json5`` now do:
``max_episode_size_gb``, ``max_film_size_gb`` and ``max_season_size_gb`` (no release above the one of what is asked is
taken) and ``freeleech_only_trackers`` (on a tracker listed there, only a release the tracker itself states freeleech is
taken; a tracker that does not say is refused, unknown is never free). They are hard filters, in the chain every pick
goes through: the search, the grab's own choice and the release a person names. A search they refuse whole names its
cause and stays pending.

Every title, group and hash below is invented.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._filters import refusal_of, screen
from personalscraper.acquire.cost_limits import (
    BYTES_PER_GIGABYTE,
    NO_ASK_LIMITS,
    NO_COST_LIMITS,
    AskLimits,
    CostLimits,
    binary_gigabytes,
    cost_limits_of,
)
from personalscraper.acquire.desired import QualityProfile, Resolution, SourceCriteria, source_criteria_to_json
from personalscraper.acquire.domain import (
    CHOSEN_RELEASE_NOT_FREELEECH,
    CHOSEN_RELEASE_OVER_SIZE,
    WantedItem,
    release_handle,
)
from personalscraper.acquire.held_copy import HeldCopy
from personalscraper.acquire.orchestrator import GrabOrchestrator, rank_candidates
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals, WantedKind
from personalscraper.api.torrent._base import TorrentLimits, TorrentSource
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig, RankingCriterion
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

_RESOLVE = "personalscraper.acquire._resolve_walk.resolve_source"
_REF = MediaRef(tmdb_id=9_100_002)
_GB = 1_000_000_000
_SMALL = "Quiet.Harbour.2021.MULTi.1080p.WEB.x264-SMALL"
_LARGE = "Quiet.Harbour.2021.MULTi.2160p.WEB.x265-LARGE"


def _release(
    title: str = _SMALL,
    *,
    size_gb: float = 1.2,
    provider: str = "c411",
    freeleech: bool | None = None,
    seeders: int = 20,
) -> TrackerResult:
    """A French release as a tracker client builds it.

    Args:
        title: The release name.
        size_gb: Its size, in decimal gigabytes.
        provider: The tracker that offers it.
        freeleech: What the tracker states: free, counted, or ``None`` when it does not say.
        seeders: Its seeders.

    Returns:
        The release.
    """
    return TrackerResult(
        provider=provider,
        tracker_id=f"{provider}-{title[-5:]}",
        title=title,
        size=ByteSize(int(size_gb * _GB)),
        seeders=seeders,
        leechers=0,
        resolution="2160p" if "2160p" in title else "1080p",
        language="MULTI",
        info_hash=f"hash-{provider}-{title[-5:].lower()}",
        download_url=f"https://{provider}.test/torrent/{title[-5:]}",
        is_freeleech=freeleech is True,
        freeleech_stated=freeleech is not None,
    )


def _cause(release: TrackerResult, limits: AskLimits) -> RefusalCause | None:
    """Name what refuses one release under *limits*.

    Args:
        release: The release.
        limits: The cost limits in force.

    Returns:
        The cause, ``None`` when the release is kept.
    """
    return refusal_of(release, QualityProfile(), _REF, original_language="en", cost_limits=limits)


# ---------------------------------------------------------------------------
# The two filters
# ---------------------------------------------------------------------------


def test_a_release_above_the_ceiling_is_refused_for_its_size() -> None:
    """1.6 GB under a 1.5 GB ceiling is refused; 1.5 GB exactly is kept."""
    limits = AskLimits(max_size_gb=1.5)

    assert _cause(_release(size_gb=1.6), limits) is RefusalCause.OVER_SIZE
    assert _cause(_release(size_gb=1.5), limits) is None


def test_a_ceiling_typed_in_the_overlay_keeps_the_bytes_it_always_meant() -> None:
    """A stored ceiling of 15 is 15 000 000 000 bytes: a change of the unit shown never raises it.

    The reading of torrent-mate#1552: the ceiling was moved to binary gigabytes with the overlays' values
    left as typed, so a ceiling of 15 became 16.1 GB and a 15.5 GB release it refused was taken.
    """
    limits = AskLimits(max_size_gb=15)

    assert BYTES_PER_GIGABYTE == 1_000_000_000
    assert _cause(_release(size_gb=15.5), limits) is RefusalCause.OVER_SIZE
    assert _cause(_release(size_gb=15.0), limits) is None


def test_the_ceiling_is_told_in_the_unit_of_the_sizes_shown() -> None:
    """The interface tells sizes in binary gigabytes: 15 GB is said 13.97, 1.5 GB is said 1.4."""
    assert binary_gigabytes(15) == 13.97
    assert binary_gigabytes(1.5) == 1.4


def test_a_release_whose_size_the_tracker_does_not_state_is_refused_under_a_ceiling() -> None:
    """A size of zero is an unread size: under a ceiling it is refused, never taken for small."""
    assert _cause(_release(size_gb=0), AskLimits(max_size_gb=1.5)) is RefusalCause.OVER_SIZE
    assert _cause(_release(size_gb=0), NO_ASK_LIMITS) is None


_ASKED = CostLimits(max_episode_gb=3, max_film_gb=15, max_season_gb=50)


@pytest.mark.parametrize(("kind", "ceiling"), [("episode", 3), ("movie", 15), ("season", 50)])
def test_what_is_asked_picks_the_ceiling(kind: WantedKind, ceiling: float) -> None:
    """The operator, 2026-12-30: 3 for an episode, 15 for a film, 50 for a season."""
    limits = _ASKED.asked(kind)

    assert _cause(_release(size_gb=ceiling), limits) is None
    assert _cause(_release(size_gb=ceiling + 0.1), limits) is RefusalCause.OVER_SIZE
    assert _cause(_release(size_gb=0), limits) is RefusalCause.OVER_SIZE


@pytest.mark.parametrize(
    ("numbers", "allowed"),
    [
        ("S01E05", 3),
        ("S01E05E06", 6),
        ("S01E05-E06", 6),
        ("S01E05-E08", 12),
        ("S01E05.E06.E07", 9),
        ("S01E01-E30", 50),
        ("S01E05-06", 3),
        ("S01E05E09", 3),
        ("S01E05-1080p", 3),
    ],
)
def test_a_release_of_several_episodes_may_weigh_a_ceiling_for_each_it_names(numbers: str, allowed: float) -> None:
    """Never more than a season, and a name that does not spell them is one episode: refused rather than guessed."""
    name, limits = f"Quiet.Harbour.{numbers}.MULTi.1080p.WEB.x264-SMALL", _ASKED.asked("episode")

    assert _cause(_release(name, size_gb=allowed), limits) is None
    assert _cause(_release(name, size_gb=allowed + 0.1), limits) is RefusalCause.OVER_SIZE


def test_a_light_release_the_profile_refuses_stays_refused() -> None:
    """A ceiling only refuses: it opens nothing of the quality profile."""
    profile = QualityProfile(min_resolution=Resolution.R1080P)
    light = replace(_release("Quiet.Harbour.S01E05.MULTi.720p.WEB.x264-SMALL", size_gb=0.5), resolution="720p")

    refused = refusal_of(light, profile, _REF, original_language="en", cost_limits=_ASKED.asked("episode"))
    assert refused is RefusalCause.RESOLUTION


def test_a_search_is_due_again_when_the_ceiling_of_what_it_asks_is_higher() -> None:
    """The former single ceiling of 15 refused a season: under 50 it is tried again; a film and an episode are not."""
    refused = SearchRefusals(raw=1, causes={RefusalCause.OVER_SIZE: 1}, max_release_size_gb=15)

    assert [_ASKED.raised_since(refused, kind) for kind in ("season", "movie", "episode")] == [True, False, False]


@pytest.mark.parametrize("stated", [False, None], ids=["counted", "unknown"])
def test_a_release_not_freeleech_on_a_freeleech_only_tracker_is_refused(stated: bool | None) -> None:
    """Counted, or not said by the tracker: both are refused (unknown is never free, ruling O-3 B)."""
    limits = AskLimits(freeleech_only=frozenset({"c411"}))

    assert _cause(_release(freeleech=stated), limits) is RefusalCause.NOT_FREELEECH


def test_a_freeleech_release_and_another_tracker_are_kept() -> None:
    """Freeleech on the listed tracker is taken; a tracker that is not listed is not judged on it."""
    limits = AskLimits(freeleech_only=frozenset({"c411"}))

    assert _cause(_release(freeleech=True), limits) is None
    assert _cause(_release(provider="v3x", freeleech=False), limits) is None


def test_screen_counts_each_cost_refusal_and_names_the_trackers() -> None:
    """The counts add up, and the freeleech refusal names the trackers it came from."""
    limits = AskLimits(max_size_gb=1.5, freeleech_only=frozenset({"c411", "v3x"}))
    releases = [
        _release(_LARGE, size_gb=8.0, provider="draupnirr"),
        _release(_SMALL, provider="c411", freeleech=False),
        _release(_SMALL, provider="draupnirr"),
    ]

    screened = screen(releases, QualityProfile(), _REF, original_language="en", cost_limits=limits)

    assert [kept.provider for kept in screened.survivors] == ["draupnirr"]
    assert screened.refusals == {RefusalCause.OVER_SIZE: 1, RefusalCause.NOT_FREELEECH: 1}
    assert screened.not_freeleech_on == frozenset({"c411"})


def test_with_no_limit_nothing_is_refused_for_its_cost() -> None:
    """A caller that states none refuses none: a 60 GB counted release of any tracker is ranked as before."""
    costly = [_release(_LARGE, size_gb=60.0, freeleech=False), _release(_SMALL, provider="v3x", freeleech=None)]

    unset = NO_COST_LIMITS.asked("movie")
    _, ranked = rank_candidates(
        costly, QualityProfile(), _REF, RankingConfig(min_seeders=0), original_language="en", cost_limits=unset
    )
    _, before = rank_candidates(costly, QualityProfile(), _REF, RankingConfig(min_seeders=0), original_language="en")

    assert [one.title for one, _ in ranked] == [one.title for one, _ in before]
    assert len(ranked) == 2


# ---------------------------------------------------------------------------
# The settings
# ---------------------------------------------------------------------------


def test_the_settings_default_to_the_operator_s_ceilings() -> None:
    """3 for an episode, 15 for a film, 50 for a season (2026-12-30), and no freeleech-only tracker.

    An overlay that still holds the former single ceiling loads, and it bounds nothing.
    """
    for held in ({}, {"max_release_size_gb": 1.5}):
        limits = cost_limits_of(AcquireConfig.model_validate(held))
        assert limits == CostLimits(max_episode_gb=3, max_film_gb=15, max_season_gb=50)


def test_the_settings_are_read_into_the_limits() -> None:
    """The ceilings and the trackers are those the file holds, the names lowercased."""
    config = AcquireConfig(
        max_episode_size_gb=1.5, max_film_size_gb=2, max_season_size_gb=9, freeleech_only_trackers=["C411 "]
    )

    assert cost_limits_of(config) == CostLimits(1.5, 2, 9, freeleech_only=frozenset({"c411"}))


@pytest.mark.parametrize("ceiling", [0, -2, float("nan"), float("inf")])
@pytest.mark.parametrize("key", ["max_episode_size_gb", "max_film_size_gb", "max_season_size_gb"])
def test_a_ceiling_that_bounds_nothing_or_everything_is_refused(key: str, ceiling: float) -> None:
    """JSON5 writes ``NaN`` and ``Infinity``: an infinite ceiling forbids nothing, and NaN compares to nothing."""
    with pytest.raises(ValueError, match=key):
        AcquireConfig.model_validate({key: ceiling})


# ---------------------------------------------------------------------------
# At search, at grab
# ---------------------------------------------------------------------------


class _Client:
    """A torrent client that records what it is asked to add."""

    def __init__(self) -> None:
        self.added: list[str] = []

    def add(
        self,
        source: TorrentSource,
        *,
        category: str | None = None,
        tags: Sequence[str] = (),
        paused: bool = False,
        limits: TorrentLimits | None = None,
    ) -> str:
        """Record the add and answer the source's hash.

        Args:
            source: The fetched torrent.
            category: Unused.
            tags: Unused.
            paused: Unused.
            limits: Unused.

        Returns:
            The torrent's info-hash.
        """
        self.added.append(source.info_hash)
        return source.info_hash


def _fetch(candidate: TrackerResult, _transports: object) -> MagicMock:
    """Stand in for ``resolve_source``: the torrent a tracker would serve for *candidate*.

    Args:
        candidate: The release asked for.
        _transports: Unused.

    Returns:
        A source whose info-hash is the candidate's.
    """
    source = MagicMock(spec=TorrentSource)
    type(source).info_hash = candidate.info_hash
    return source


def _orchestrator(
    offered: list[TrackerResult],
    limits: CostLimits,
    client: _Client | None = None,
    ranking: RankingConfig | None = None,
) -> GrabOrchestrator:
    """Build an orchestrator whose trackers answer *offered*, under *limits*.

    Args:
        offered: What the trackers return for every query.
        limits: The cost limits in force.
        client: The torrent client a grab adds to; ``None`` for a search.
        ranking: The operator's ranking; ``None`` for one that scores nothing.

    Returns:
        The orchestrator, for the film « Quiet Harbour » (2021).
    """
    registry = MagicMock()
    registry.search_candidates.return_value = SearchOutcome(
        results=list(offered), trackers_queried=1, trackers_errored=0
    )
    registry.transports.return_value = {"c411": MagicMock(), "draupnirr": MagicMock()}
    return GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=client,  # type: ignore[arg-type]
        event_bus=EventBus(),
        ranking=ranking or RankingConfig(min_seeders=0),
        title_resolver=lambda _item: "Quiet Harbour",
        year_resolver=lambda _item: 2021,
        original_language_resolver=lambda _item: "en",
        bandwidth=BandwidthConfig(),
        cost_limits=limits,
    )


def _item() -> WantedItem:
    """The claimed wanted row of the film.

    Returns:
        The row, with an id (a hand pick names its release by it).
    """
    return WantedItem(id=7, media_ref=_REF, kind="movie", status="searching", enqueued_at=0, followed_id=1)


def test_a_search_whose_releases_are_all_above_the_ceiling_names_the_size() -> None:
    """Two releases, both above 1.5 GB: the search keeps none, says why, and the row is searched again."""
    offered = [_release(_LARGE, size_gb=8.0), _release(_SMALL, size_gb=2.4)]

    verdict = _orchestrator(offered, CostLimits(max_film_gb=1.5)).search(_item(), QualityProfile())

    assert (verdict.disposition, verdict.outcome) == ("not_found", "all_filtered")
    assert verdict.raw_count == 2
    assert dict(verdict.refusals) == {RefusalCause.OVER_SIZE: 2}
    assert verdict.max_release_size_gb == 1.5


def test_another_episode_in_the_results_is_not_counted_against_this_one() -> None:
    """Both releases of the episode are above the ceiling: the size alone refused them (the play of 2026-12-27).

    The query brought another episode back too, which answers another request: counted here, the size no longer
    accounted for every release, and the card read « hors profil » and opened the profile.
    """
    offered = [
        _release("Quiet.Harbour.S01E02.MULTi.1080p.WEB.x264-AAA", size_gb=8.0),
        _release("Quiet.Harbour.S01E02.MULTi.720p.WEB.x264-BBB", size_gb=2.4),
        _release("Quiet.Harbour.S01E05.MULTi.1080p.WEB.x264-AAA", size_gb=1.0),
    ]
    episode = replace(_item(), media_ref=MediaRef(tvdb_id=9), kind="episode", season=1, episode=2)

    verdict = _orchestrator(offered, CostLimits(max_episode_gb=1.5, max_season_gb=50)).search(episode, QualityProfile())

    assert (verdict.outcome, verdict.raw_count) == ("all_filtered", 2)
    assert dict(verdict.refusals) == {RefusalCause.OVER_SIZE: 2}


def test_a_search_refused_by_a_freeleech_only_tracker_names_the_tracker() -> None:
    """One counted, one unknown, both on c411: refused, with the tracker that refused them."""
    offered = [_release(_LARGE, freeleech=False), _release(_SMALL, freeleech=None)]

    verdict = _orchestrator(offered, CostLimits(freeleech_only=frozenset({"c411"}))).search(_item(), QualityProfile())

    assert verdict.outcome == "all_filtered"
    assert dict(verdict.refusals) == {RefusalCause.NOT_FREELEECH: 2}
    assert verdict.not_freeleech_on == ("c411",)
    assert verdict.max_release_size_gb is None, "no release was refused for its size"


def test_the_search_ranks_only_what_the_limits_allow() -> None:
    """The costly release never reaches the ranked set a candidate is stored from."""
    offered = [_release(_LARGE, size_gb=8.0, seeders=900), _release(_SMALL, size_gb=1.2, seeders=3)]

    verdict = _orchestrator(offered, CostLimits(max_film_gb=1.5)).search(_item(), QualityProfile())

    assert verdict.outcome == "available"
    assert [one.title for one, _ in verdict.ranked] == [_SMALL]


def test_the_grabs_own_choice_takes_the_release_under_the_ceiling() -> None:
    """The best-seeded release is above the ceiling: the grab adds the one under it."""
    offered = [_release(_LARGE, size_gb=8.0, seeders=900), _release(_SMALL, size_gb=1.2, seeders=3)]
    client = _Client()

    with patch(_RESOLVE, side_effect=_fetch):
        outcome = _orchestrator(offered, CostLimits(max_film_gb=1.5), client).grab(_item(), QualityProfile())

    assert outcome.disposition == "success"
    assert client.added == [offered[1].info_hash]


@pytest.mark.parametrize("by_handle", [True, False], ids=["by_handle", "by_name"])
def test_a_release_a_person_picks_above_the_ceiling_is_not_added(by_handle: bool) -> None:
    """A hand pick keeps the limits: the costly release named is refused, and nothing takes its place.

    The release is still offered: the outcome names the ceiling, never « no longer offered ».
    """
    large = _release(_LARGE, size_gb=8.0, seeders=900)
    offered = [large, _release(_SMALL, size_gb=1.2, seeders=3)]
    client = _Client()
    handle = release_handle(
        7, provider=large.provider, title=large.title, info_hash=large.info_hash, size_bytes=large.size.bytes
    )

    with patch(_RESOLVE, side_effect=_fetch):
        outcome = _orchestrator(offered, CostLimits(max_film_gb=1.5), client).grab(
            _item(), QualityProfile(), release=_LARGE, release_id=handle if by_handle else None
        )

    assert client.added == []
    assert (outcome.disposition, outcome.reason) == ("retryable", CHOSEN_RELEASE_OVER_SIZE)


def test_a_release_a_person_picks_on_a_freeleech_only_tracker_is_not_added_when_counted() -> None:
    """The same for the freeleech limit: a counted release of a listed tracker is never added by hand.

    The outcome names the freeleech limit: the release is offered, its tracker counts it.
    """
    counted = _release(_LARGE, freeleech=False, seeders=900)
    offered = [counted, _release(_SMALL, provider="draupnirr", seeders=3)]
    client = _Client()
    handle = release_handle(
        7, provider=counted.provider, title=counted.title, info_hash=counted.info_hash, size_bytes=counted.size.bytes
    )

    with patch(_RESOLVE, side_effect=_fetch):
        outcome = _orchestrator(offered, CostLimits(freeleech_only=frozenset({"c411"})), client).grab(
            _item(), QualityProfile(), release=_LARGE, release_id=handle
        )

    assert client.added == []
    assert (outcome.disposition, outcome.reason) == ("retryable", CHOSEN_RELEASE_NOT_FREELEECH)


# ---------------------------------------------------------------------------
# A replacement (row 1012): the cost limits and the held copy's floor both filter
# ---------------------------------------------------------------------------

#: A ranking that scores the resolution, so a 2160p release is above a held 1080p copy and a 1080p one is not.
_BY_RESOLUTION = RankingConfig(
    min_seeders=0,
    criteria=[RankingCriterion(field="resolution", weight=4, values={"2160p": 20, "1080p": 15})],
)


def _replacement() -> WantedItem:
    """The claimed want of a replacement: the library holds the film in 1080p.

    Returns:
        The row, its criteria carrying the held copy's facts.
    """
    held = HeldCopy(resolution="1080p", source=None, size_bytes=_GB)
    return WantedItem(
        id=7,
        media_ref=_REF,
        kind="movie",
        status="searching",
        enqueued_at=0,
        followed_id=1,
        criteria_json=source_criteria_to_json(SourceCriteria(held_copy=held)),
    )


def test_a_replacement_search_refuses_the_better_release_above_the_ceiling() -> None:
    """The only release better than the copy in place is above the ceiling: nothing is kept, both causes named."""
    offered = [_release(_LARGE, size_gb=8.0), _release(_SMALL, size_gb=1.2)]

    verdict = _orchestrator(offered, CostLimits(max_film_gb=1.5), ranking=_BY_RESOLUTION).search(
        _replacement(), QualityProfile()
    )

    assert (verdict.disposition, verdict.outcome) == ("not_found", "all_filtered")
    assert dict(verdict.refusals) == {RefusalCause.OVER_SIZE: 1, RefusalCause.NOT_BETTER: 1}
    assert verdict.max_release_size_gb == 1.5


def test_a_replacement_search_names_the_freeleech_only_tracker_beside_the_floor() -> None:
    """The better release is counted on a freeleech-only tracker: refused, and the tracker is named."""
    offered = [_release(_LARGE, freeleech=False), _release(_SMALL, provider="draupnirr")]

    verdict = _orchestrator(offered, CostLimits(freeleech_only=frozenset({"c411"})), ranking=_BY_RESOLUTION).search(
        _replacement(), QualityProfile()
    )

    assert verdict.outcome == "all_filtered"
    assert dict(verdict.refusals) == {RefusalCause.NOT_FREELEECH: 1, RefusalCause.NOT_BETTER: 1}
    assert verdict.not_freeleech_on == ("c411",)


def test_a_replacement_grab_never_adds_the_better_release_above_the_ceiling() -> None:
    """The grab of a replacement meets both filters: the costly better release is not added, nor the equal one."""
    offered = [_release(_LARGE, size_gb=8.0, seeders=900), _release(_SMALL, size_gb=1.2)]
    client = _Client()

    with patch(_RESOLVE, side_effect=_fetch):
        outcome = _orchestrator(offered, CostLimits(max_film_gb=1.5), client, _BY_RESOLUTION).grab(
            _replacement(), QualityProfile()
        )

    assert client.added == []
    assert (outcome.disposition, outcome.reason) == ("not_found", "all_filtered")


def test_a_replacement_grab_takes_the_better_release_the_limits_allow() -> None:
    """Under the ceiling and better than the copy in place: the replacement takes it."""
    offered = [_release(_LARGE, size_gb=1.4), _release(_SMALL, size_gb=1.2, seeders=900)]
    client = _Client()

    with patch(_RESOLVE, side_effect=_fetch):
        outcome = _orchestrator(offered, CostLimits(max_film_gb=1.5), client, _BY_RESOLUTION).grab(
            _replacement(), QualityProfile()
        )

    assert outcome.disposition == "success"
    assert client.added == [offered[0].info_hash]


# ---------------------------------------------------------------------------
# What the wanted row keeps
# ---------------------------------------------------------------------------


def test_the_stored_refusals_keep_the_ceiling_and_the_trackers() -> None:
    """The ceiling and the trackers round-trip through the row's JSON, so the card can word them."""
    refused = SearchRefusals(
        raw=3,
        causes={RefusalCause.OVER_SIZE: 2, RefusalCause.NOT_FREELEECH: 1},
        accepted_audio=("VF",),
        max_release_size_gb=1.5,
        max_release_size_for="episode",
        freeleech_only_trackers=("c411",),
    )

    assert SearchRefusals.from_json(refused.to_json()) == refused


def test_refusals_stored_before_the_limits_still_decode() -> None:
    """A row written by the code before this one holds neither key: it reads with no ceiling, no tracker."""
    decoded = SearchRefusals.from_json('{"raw": 1, "causes": {"language": 1}, "accepted_audio": ["VF"]}')

    assert decoded == SearchRefusals(raw=1, causes={RefusalCause.LANGUAGE: 1}, accepted_audio=("VF",))
