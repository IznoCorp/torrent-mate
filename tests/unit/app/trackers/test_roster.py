"""K5 P14 — ``TrackerRoster.read``: one tracker per configured tracker with a client (DESIGN §§ 2.2-2.5, O-17 A)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import TrackerObservation
from personalscraper.app.trackers.model import (
    AccountFigures,
    BrokenObligation,
    CrossSeedSummary,
    Disablement,
    Tracker,
    Trend,
)
from personalscraper.app.trackers.roster import TrackerRoster
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from tests.fixtures.torrent_scope import SCOPE, SCOPED_TORRENT_CONFIG
from tests.unit.app.trackers.read_fixtures import (
    HASH_A,
    HASH_B,
    HASH_C,
    NOW,
    FakeClient,
    Session,
    Stores,
    UnreachableClient,
    config_with,
    entry,
)


@pytest.fixture
def stores(tmp_path: Path) -> Iterator[Stores]:
    """``acquire.db`` on the test's directory.

    Args:
        tmp_path: The test's directory.

    Yields:
        The stores.
    """
    built = Stores(tmp_path)
    try:
        yield built
    finally:
        built.close()


def _read(config: Config, stores: Stores, client: FakeClient | None = None) -> dict[str, Tracker]:
    """Read the roster, by tracker name.

    Args:
        config: The configuration.
        stores: The stores.
        client: The download client; an empty one by default.

    Returns:
        Name to tracker.
    """
    roster = TrackerRoster(config, stores.open, Session(client or FakeClient([])))
    return {tracker.name: tracker for tracker in roster.read()}


def _observation(tracker: str, observed_at: int, ratio: float | None, *, infinite: bool = False) -> TrackerObservation:
    """One reading of an account.

    Args:
        tracker: The tracker.
        observed_at: When.
        ratio: The published ratio.
        infinite: Whether the ratio is infinite.

    Returns:
        The observation.
    """
    return TrackerObservation(
        tracker=tracker,
        observed_at=observed_at,
        uploaded_bytes=3_000,
        downloaded_bytes=2_000,
        ratio=ratio,
        ratio_infinite=infinite,
    )


def test_every_configured_tracker_with_a_client_and_no_other(test_config: Config, stores: Stores) -> None:
    """``lacale`` has no client, so it cannot be switched on and is not listed."""
    assert list(_read(config_with(test_config), stores)) == ["c411", "digitalcore", "v3x", "draupnirr"]


def test_an_unknown_account_carries_no_figure_and_no_trend(test_config: Config, stores: Stores) -> None:
    """No reading means UNKNOWN: ``figures`` and ``trend`` are absent, never zero."""
    tracker = _read(config_with(test_config), stores)["c411"]

    assert tracker.figures is None
    assert tracker.trend is None


def test_the_figures_are_the_latest_reading_and_the_trend_follows(test_config: Config, stores: Stores) -> None:
    """The figures are the tracker's own latest reading; the trend compares it with one a day older."""
    stores.seeding.tracker_observations.append(_observation("v3x", NOW - 100_000, 1.0))
    stores.seeding.tracker_observations.append(_observation("v3x", NOW - 10, 1.5))

    tracker = _read(config_with(test_config), stores)["v3x"]

    assert tracker.figures == AccountFigures(
        ratio=1.5, ratio_infinite=False, downloaded_bytes=2_000, uploaded_bytes=3_000, observed_at=NOW - 10
    )
    assert tracker.trend is Trend.UP


def test_an_infinite_ratio_is_said_as_such(test_config: Config, stores: Stores) -> None:
    """The ``null`` ratio draupnirr publishes is infinite, not unknown."""
    stores.seeding.tracker_observations.append(_observation("draupnirr", NOW, None, infinite=True))

    figures = _read(config_with(test_config), stores)["draupnirr"].figures

    assert figures is not None
    assert (figures.ratio, figures.ratio_infinite) == (None, True)


def test_the_alert_threshold_is_the_trackers_rule(test_config: Config, stores: Stores) -> None:
    """No economy reads the default 1.2; an explicit null switches the alert off."""
    config = config_with(test_config)
    config = config.model_copy(
        update={
            "tracker": TrackerConfig(
                providers={
                    "digitalcore": TrackerProviderConfig(enabled=True),
                    "c411": TrackerProviderConfig(
                        enabled=True,
                        economy=TrackerEconomyConfig(target_ratio=2.0, min_seed_time=1, alert_threshold=None),
                    ),
                }
            )
        }
    )

    trackers = _read(config, stores)

    assert trackers["digitalcore"].alert_threshold == 1.2
    assert trackers["c411"].alert_threshold is None


def test_a_tracker_switched_off_by_failure_says_identifier_refused(test_config: Config, stores: Stores) -> None:
    """The engine's switch-off wins over the config flag; a config flag off alone is the operator's."""
    stores.seeding.tracker_health.record_failure("c411", NOW, "auth", answered=True)
    stores.seeding.tracker_health.disable("c411", "identifierRefused", "refused", NOW)

    trackers = _read(config_with(test_config), stores)

    assert trackers["c411"].enabled is True
    assert trackers["c411"].disabled == Disablement(
        by="failure", reason="identifierRefused", message="refused", since=NOW
    )
    assert trackers["draupnirr"].enabled is False
    assert trackers["draupnirr"].disabled == Disablement(by="operator", reason=None, message=None, since=None)
    assert trackers["v3x"].disabled is None


def test_an_unanswered_tracker_is_unreachable_since_its_first_silence(test_config: Config, stores: Stores) -> None:
    """``reachable`` and ``unreachableSince`` are the health row's; a tracker never called is reachable."""
    stores.seeding.tracker_health.record_failure("c411", NOW - 60, "timeout", answered=False)

    trackers = _read(config_with(test_config), stores)

    assert (trackers["c411"].reachable, trackers["c411"].unreachable_since) == (False, NOW - 60)
    assert (trackers["v3x"].reachable, trackers["v3x"].unreachable_since) == (True, None)


def test_a_broken_obligation_is_breached_and_absent_and_stays_once_seen(test_config: Config, stores: Stores) -> None:
    """Seen is not gone; a breached obligation whose torrent is still in the client is not broken yet."""
    followed = stores.follow("President Curtis")
    stores.grabbed(HASH_A, followed)
    gone = stores.obligation(HASH_A)
    seen = stores.obligation(HASH_B, dispatched_path="/library/Movie (2020)/Movie.mkv")
    held = stores.obligation(HASH_C)
    for obligation_id in (gone, seen, held):
        stores.seeding.seed.mark_breached(obligation_id, NOW - 5)
    stores.seeding.seed.mark_breach_seen(HASH_B, "c411", NOW)

    broken = _read(config_with(test_config), stores, FakeClient([entry(HASH_C)]))["c411"].broken_obligations

    assert sorted(broken, key=lambda row: row.info_hash) == [
        BrokenObligation(info_hash=HASH_A, title="President Curtis S01E10", broken_at=NOW - 5, seen=False),
        BrokenObligation(info_hash=HASH_B, title="Movie", broken_at=NOW - 5, seen=True),
    ]


def test_several_breaches_of_one_torrent_are_one_dated_by_the_latest_and_seen_only_whole(
    test_config: Config, stores: Stores
) -> None:
    """A breach after « Vu » reads unseen again, and dates the one broken obligation of the torrent."""
    first = stores.obligation(HASH_A)
    stores.seeding.seed.mark_breached(first, NOW - 10)
    stores.seeding.seed.mark_breach_seen(HASH_A, "c411", NOW - 8)
    second = stores.obligation(HASH_A)
    stores.seeding.seed.mark_breached(second, NOW - 5)

    broken = _read(config_with(test_config), stores)["c411"].broken_obligations

    assert broken == (BrokenObligation(info_hash=HASH_A, title=HASH_A, broken_at=NOW - 5, seen=False),)


def test_with_the_client_down_a_broken_obligation_is_the_sweeps_own_absence(
    test_config: Config, stores: Stores
) -> None:
    """No client answer: only what the sweep saw gone is listed, nothing is guessed."""
    gone = stores.obligation(HASH_A)
    unknown = stores.obligation(HASH_B)
    for obligation_id in (gone, unknown):
        stores.seeding.seed.mark_breached(obligation_id, NOW - 5)
    stores.seeding.seed.mark_absent(gone, NOW - 4)

    broken = _read(config_with(test_config), stores, UnreachableClient([]))["c411"].broken_obligations

    assert [row.info_hash for row in broken] == [HASH_A]


def test_the_cross_seed_summary_counts_the_tagged_entries_of_the_tracker(test_config: Config, stores: Stores) -> None:
    """O-15 A: ``active`` is the client's cross-seed entries by tracker; the per-pair state is K6's."""
    config = config_with(test_config, cross_seed=CrossSeedConfig(enabled=True))
    client = FakeClient(
        [
            entry(HASH_A, tags=[SEED_PURE], tracker_url="https://api.v3x.club/announce/x"),
            entry(HASH_B, tracker_url="https://api.v3x.club/announce/x"),
            entry(HASH_C, tags=[SEED_PURE], tracker_url="https://c411.org/announce/x"),
        ]
    )

    trackers = _read(config, stores, client)

    assert trackers["v3x"].cross_seed == CrossSeedSummary(
        enabled=True, accepts_uploads=False, engine_enabled=True, active=1, failed=0, last_injected_at=None
    )
    assert trackers["c411"].cross_seed.active == 1
    assert trackers["c411"].cross_seed.enabled is False


def test_under_a_scope_only_this_instances_cross_seeds_count(test_config: Config, stores: Stores) -> None:
    """A scoped instance counts its own ``seed-only`` entries, never ``seed-pure`` alone nor another category's."""
    tags = [*SCOPE.instance_tags, SEED_ONLY, SEED_PURE]
    url = "https://api.v3x.club/announce/x"
    client = FakeClient(
        [
            entry(HASH_A, category=SCOPE.category, tags=tags, tracker_url=url),
            entry(HASH_B, category=SCOPE.category, tags=[SEED_PURE], tracker_url=url),
            entry(HASH_C, category="prod", tags=tags, tracker_url=url),
        ]
    )

    trackers = _read(config_with(test_config, SCOPED_TORRENT_CONFIG), stores, client)

    assert trackers["v3x"].cross_seed.active == 1
