"""K5 P14 — ``TrackerRoster.read``: one tracker per configured tracker with a client (DESIGN §§ 2.2-2.5, O-17 A)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.acquire.domain import TrackerObservation
from personalscraper.app.trackers.model import (
    AccountFigures,
    AccountPoints,
    BrokenObligation,
    CrossSeedSummary,
    Disablement,
    PointsEarned,
    PointsUnit,
    RatioUnknownReason,
    Tracker,
    Trend,
)
from personalscraper.app.trackers.pairs import PairsRead
from personalscraper.app.trackers.roster import TrackerRoster
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.core.tags import SEED_PURE
from tests.fixtures.torrent_scope import SCOPE, SCOPED_TORRENT_CONFIG
from tests.unit.app.trackers.read_fixtures import (
    HASH_A,
    HASH_B,
    HASH_C,
    HASH_D,
    NOW,
    FakeClient,
    NoTunnels,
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


def _roster(config: Config, stores: Stores, client: FakeClient) -> TrackerRoster:
    """Build the roster, its switches the configuration's and no search asked.

    Args:
        config: The configuration.
        stores: The stores.
        client: The download client.

    Returns:
        The roster.
    """
    return TrackerRoster(
        config, stores.open, Session(client), pairs=PairsRead(NoTunnels(), lambda: ()), switches=lambda: config
    )


def _read(config: Config, stores: Stores, client: FakeClient | None = None) -> dict[str, Tracker]:
    """Read the roster, by tracker name.

    Args:
        config: The configuration.
        stores: The stores.
        client: The download client; an empty one by default.

    Returns:
        Name to tracker.
    """
    roster = _roster(config, stores, client or FakeClient([]))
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


def test_every_configured_tracker_is_listed_as_the_settings_list_it(test_config: Config, stores: Stores) -> None:
    """One roster rule: the settings catalogue lists every configured provider block, and so does the roster."""
    config = config_with(test_config)

    assert list(_read(config, stores)) == list(config.tracker.providers)


def test_a_tracker_with_no_client_reads_disabled_for_that_reason(test_config: Config, stores: Stores) -> None:
    """``lacale`` is configured ``enabled`` but the engine has no client for it: off, and it says why."""
    roster = _read(config_with(test_config), stores)

    no_client = Disablement(by="noClient", reason=None, since=None)
    assert roster["lacale"].disabled == no_client
    assert [name for name, tracker in roster.items() if tracker.disabled == no_client] == ["lacale"]


def test_a_tracker_with_no_client_never_says_it_publishes_no_ratio(test_config: Config, stores: Stores) -> None:
    """Journeys 2026-12-25: lacale read « Ce tracker ne publie pas le ratio du compte » for want of a client."""
    tracker = _read(config_with(test_config), stores)["lacale"]

    assert tracker.figures is None
    assert tracker.ratio_unknown_reason is RatioUnknownReason.SWITCHED_OFF


def test_an_unknown_account_carries_no_figure_and_no_trend(test_config: Config, stores: Stores) -> None:
    """No reading means UNKNOWN: ``figures`` and ``trend`` are absent, never zero."""
    tracker = _read(config_with(test_config), stores)["c411"]

    assert tracker.figures is None
    assert tracker.trend is None


def test_a_tracker_that_publishes_no_account_statistics_says_so(test_config: Config, stores: Stores) -> None:
    """Row 535: digitalcore has no statistics endpoint for a normal key; its « Ratio inconnu » says why."""
    tracker = _read(config_with(test_config), stores)["digitalcore"]

    assert tracker.figures is None
    assert tracker.ratio_unknown_reason is RatioUnknownReason.NOT_PUBLISHED


def test_a_tracker_not_yet_polled_says_it_was_not_read_yet(test_config: Config, stores: Stores) -> None:
    """A claiming tracker with no reading and no recorded refusal: nothing failed, nothing was read yet."""
    tracker = _read(config_with(test_config), stores)["c411"]

    assert tracker.ratio_unknown_reason is RatioUnknownReason.NOT_READ_YET


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("scope", RatioUnknownReason.KEY_LACKS_SCOPE),
        ("auth", RatioUnknownReason.KEY_REFUSED),
        ("circuit", RatioUnknownReason.UNREACHABLE),
        ("timeout", RatioUnknownReason.UNREACHABLE),
        ("api", RatioUnknownReason.ERROR),
    ],
)
def test_a_refused_account_read_gives_the_reason_the_card_says(
    test_config: Config, stores: Stores, kind: str, reason: RatioUnknownReason
) -> None:
    """Row 535: c411's key without ``profile:read`` is told, not left as a bare « Ratio inconnu »."""
    stores.seeding.tracker_health.record_stats_refusal("c411", NOW, kind)

    assert _read(config_with(test_config), stores)["c411"].ratio_unknown_reason is reason


def test_a_tracker_switched_off_says_it_is_off(test_config: Config, stores: Stores) -> None:
    """No account read is made of a tracker that is off: its recorded outcome is stale, the switch is the reason."""
    stores.seeding.tracker_health.record_stats_refusal("draupnirr", NOW, "scope")

    assert _read(config_with(test_config), stores)["draupnirr"].ratio_unknown_reason is RatioUnknownReason.SWITCHED_OFF


def test_a_known_ratio_has_no_reason(test_config: Config, stores: Stores) -> None:
    """Figures with a ratio, an infinite one included, leave nothing to explain."""
    stores.seeding.tracker_observations.append(_observation("v3x", NOW, 1.5))
    stores.seeding.tracker_observations.append(_observation("c411", NOW, None, infinite=True))

    trackers = _read(config_with(test_config), stores)

    assert trackers["v3x"].ratio_unknown_reason is None
    assert trackers["c411"].ratio_unknown_reason is None


def test_figures_win_over_a_stale_refusal(test_config: Config, stores: Stores) -> None:
    """A key refused after a ratio was read leaves old figures AND a refusal: the figures are what the card shows."""
    stores.seeding.tracker_observations.append(_observation("v3x", NOW, 1.5))
    stores.seeding.tracker_observations.append(_observation("c411", NOW, None, infinite=True))
    stores.seeding.tracker_health.record_stats_refusal("v3x", NOW, "scope")
    stores.seeding.tracker_health.record_stats_refusal("c411", NOW, "auth")

    trackers = _read(config_with(test_config), stores)

    assert trackers["v3x"].ratio_unknown_reason is None
    assert trackers["c411"].ratio_unknown_reason is None


def test_figures_win_over_a_switch_off(test_config: Config, stores: Stores) -> None:
    """A tracker switched off after its ratio was read keeps the figures the card shows: no reason to give."""
    stores.seeding.tracker_observations.append(_observation("c411", NOW, 1.5))
    stores.seeding.tracker_health.disable("c411", "identifierRefused", "refused", NOW)

    tracker = _read(config_with(test_config), stores)["c411"]

    assert tracker.disabled is not None
    assert tracker.ratio_unknown_reason is None


@pytest.mark.parametrize("refusal", [None, "scope"])
def test_a_tracker_that_publishes_no_account_statistics_says_so_even_switched_off(
    test_config: Config, stores: Stores, refusal: str | None
) -> None:
    """Digitalcore reads nothing whatever its state: « not published » is the stable reason, off or refused."""
    stores.seeding.tracker_health.disable("digitalcore", "identifierRefused", "refused", NOW)
    if refusal is not None:
        stores.seeding.tracker_health.record_stats_refusal("digitalcore", NOW, refusal)

    tracker = _read(config_with(test_config), stores)["digitalcore"]

    assert tracker.disabled is not None
    assert tracker.ratio_unknown_reason is RatioUnknownReason.NOT_PUBLISHED


def test_a_tracker_switched_off_without_a_refusal_says_it_is_off(test_config: Config, stores: Stores) -> None:
    """Off with no recorded outcome is « switched off », not « not read yet »: the switch comes first."""
    stores.seeding.tracker_health.disable("c411", "identifierRefused", "refused", NOW)

    tracker = _read(config_with(test_config), stores)["c411"]

    assert tracker.disabled is not None
    assert tracker.ratio_unknown_reason is RatioUnknownReason.SWITCHED_OFF


def test_the_operator_switching_a_tracker_off_without_a_refusal_says_it_is_off(
    test_config: Config, stores: Stores
) -> None:
    """The config flag alone (draupnirr is off in the fixture) is the same reason, no refusal needed."""
    tracker = _read(config_with(test_config), stores)["draupnirr"]

    assert tracker.disabled == Disablement(by="operator", reason=None, since=None)
    assert tracker.ratio_unknown_reason is RatioUnknownReason.SWITCHED_OFF


def test_volumes_without_a_ratio_say_the_tracker_publishes_none(test_config: Config, stores: Stores) -> None:
    """The tracker answered with volumes and no ratio: the card's ratio is unknown, and says why."""
    stores.seeding.tracker_observations.append(_observation("v3x", NOW, None))

    tracker = _read(config_with(test_config), stores)["v3x"]

    assert tracker.figures is not None
    assert tracker.ratio_unknown_reason is RatioUnknownReason.NOT_PUBLISHED


def test_the_figures_are_the_latest_reading_and_the_trend_follows(test_config: Config, stores: Stores) -> None:
    """The figures are the tracker's own latest reading; the trend compares it with one a day older."""
    stores.seeding.tracker_observations.append(_observation("v3x", NOW - 100_000, 1.0))
    stores.seeding.tracker_observations.append(_observation("v3x", NOW - 10, 1.5))

    tracker = _read(config_with(test_config), stores)["v3x"]

    assert tracker.figures == AccountFigures(
        ratio=1.5,
        ratio_infinite=False,
        downloaded_bytes=2_000,
        uploaded_bytes=3_000,
        observed_at=NOW - 10,
        points=AccountPoints(unit=PointsUnit.TOKENS, balance=None, per_hour=None, earned=None),
    )
    assert tracker.trend is Trend.UP


def test_the_points_are_counted_over_the_last_seven_days(test_config: Config, stores: Stores) -> None:
    """The gain starts at the oldest reading of the week, never at an older one."""
    day = 24 * 60 * 60
    for age, earned in ((8 * day, 100.0), (7 * day, 110.0), (day, 128.0), (0, 131.0)):
        reading = _observation("c411", NOW - age, 1.0)
        stores.seeding.tracker_observations.append(replace(reading, bonus=30.0, bonus_earned=earned))

    figures = _read(config_with(test_config), stores)["c411"].figures

    assert figures is not None
    assert figures.points == AccountPoints(
        unit=PointsUnit.ZEN, balance=30.0, per_hour=None, earned=PointsEarned(amount=21.0, since=NOW - 7 * day)
    )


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


def test_a_tracker_says_the_ratio_that_frees_a_torrent_on_it(test_config: Config, stores: Stores) -> None:
    """The floor plus the judge's margin, as an obligation says it; none where no ratio frees a torrent."""
    config = config_with(test_config)
    config = config.model_copy(
        update={
            "tracker": TrackerConfig(
                providers={
                    "digitalcore": TrackerProviderConfig(enabled=True),
                    "c411": TrackerProviderConfig(
                        enabled=True, economy=TrackerEconomyConfig(target_ratio=2.0, min_seed_time=1, min_ratio=0.7)
                    ),
                    "lacale": TrackerProviderConfig(
                        enabled=True,
                        economy=TrackerEconomyConfig(target_ratio=2.0, min_seed_time=1, seed_time_only=True),
                    ),
                }
            )
        }
    )

    trackers = _read(config, stores)

    assert trackers["c411"].release_ratio == 0.8
    assert (trackers["lacale"].release_ratio, trackers["digitalcore"].release_ratio) == (None, None)


def test_a_tracker_switched_off_by_failure_says_identifier_refused(test_config: Config, stores: Stores) -> None:
    """The engine's switch-off wins over the config flag; a config flag off alone is the operator's."""
    stores.seeding.tracker_health.record_failure("c411", NOW, "auth", answered=True)
    stores.seeding.tracker_health.disable("c411", "identifierRefused", "refused", NOW)

    trackers = _read(config_with(test_config), stores)

    assert trackers["c411"].enabled is True
    assert trackers["c411"].disabled == Disablement(by="failure", reason="identifierRefused", since=NOW)
    assert trackers["draupnirr"].enabled is False
    assert trackers["draupnirr"].disabled == Disablement(by="operator", reason=None, since=None)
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


def test_the_cross_seed_summary_counts_the_pairs_of_the_clients_origins(test_config: Config, stores: Stores) -> None:
    """``active`` and ``failed`` are the pairs of the origins the client holds: a mismatch is no failure."""
    config = config_with(test_config, cross_seed=CrossSeedConfig(enabled=True))
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW - 30, candidate="C", entry_hash="e" * 40)
    pairs.write_outcome(HASH_B, "v3x", state="error", at=NOW - 20, reason="inject_failed")
    pairs.write_outcome(HASH_C, "v3x", state="error", at=NOW - 10, reason="file_list_mismatch")
    pairs.write_outcome(HASH_A, "c411", state="noMatch", at=NOW)
    # An origin the client no longer holds: no row of the downloads read, so nothing counted here.
    pairs.write_outcome("f" * 40, "v3x", state="error", at=NOW, reason="fetch_failed")
    client = FakeClient([entry(HASH_A), entry(HASH_B), entry(HASH_C)])

    trackers = _read(config, stores, client)

    assert trackers["v3x"].cross_seed == CrossSeedSummary(
        enabled=True, accepts_uploads=False, engine_enabled=True, active=1, failed=1, last_injected_at=NOW - 30
    )
    assert (trackers["c411"].cross_seed.active, trackers["c411"].cross_seed.failed) == (0, 0)


def test_the_last_injection_counts_a_stopped_pair(test_config: Config, stores: Stores) -> None:
    """A stop keeps the injection's date; a failure or a mismatch is no injection."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW - 50, candidate="C", entry_hash="e" * 40)
    pairs.stop(HASH_A, "v3x", "removed", NOW - 5)
    pairs.write_outcome(HASH_B, "v3x", state="noMatch", at=NOW)

    trackers = _read(config_with(test_config), stores, FakeClient([]))

    assert trackers["v3x"].cross_seed.last_injected_at == NOW - 50
    assert trackers["c411"].cross_seed.last_injected_at is None


def test_a_pair_stopped_while_only_attempted_dates_no_injection(test_config: Config, stores: Stores) -> None:
    """A stop keeps the last attempt's date: after a failure or a mismatch, nothing was injected then."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW - 50, candidate="C", entry_hash="e" * 40)
    pairs.write_outcome(HASH_B, "v3x", state="error", at=NOW - 20, reason="inject_failed", candidate="C")
    pairs.write_outcome(HASH_C, "v3x", state="noMatch", at=NOW - 10)
    for origin, attempt in ((HASH_B, "f" * 40), (HASH_C, "9" * 40)):
        assert pairs.begin_attempt(origin, "v3x", attempt, NOW - 5)
        assert pairs.stop(origin, "v3x", "removed", NOW)

    trackers = _read(config_with(test_config), stores, FakeClient([]))

    assert trackers["v3x"].cross_seed.last_injected_at == NOW - 50


def test_the_counts_are_the_rows_of_the_downloads_read(test_config: Config, stores: Stores) -> None:
    """A tracker switched off keeps counting its running pair, as its row still shows it."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "c411", state="active", at=NOW, entry_hash=HASH_B)
    client = FakeClient([entry(HASH_A), entry(HASH_B, tags=[SEED_PURE])])

    assert _read(config_with(test_config), stores, client)["c411"].cross_seed.active == 1


def test_under_a_scope_only_this_instances_origins_count(test_config: Config, stores: Stores) -> None:
    """A pair whose origin sits in another instance's category is not counted."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, entry_hash="e" * 40)
    pairs.write_outcome(HASH_B, "v3x", state="active", at=NOW, entry_hash="f" * 40)
    own = entry(HASH_A, category=SCOPE.category, tags=[*SCOPE.instance_tags])
    client = FakeClient([own, entry(HASH_B, category="prod")])

    trackers = _read(config_with(test_config, SCOPED_TORRENT_CONFIG), stores, client)

    assert trackers["v3x"].cross_seed.active == 1


def test_both_upload_failures_are_counted_until_the_state_changes(test_config: Config, stores: Stores) -> None:
    """``creation_failed`` and ``publish_failed`` are failures; a draft is none."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="error", at=NOW, reason="creation_failed", via="upload")
    pairs.write_outcome(HASH_B, "v3x", state="error", at=NOW, reason="publish_failed", via="upload")
    pairs.write_outcome(HASH_C, "v3x", state="noMatch", at=NOW)
    stores.publication("draft", source=HASH_C)
    client = FakeClient([entry(HASH_A), entry(HASH_B), entry(HASH_C)])

    before = _read(config_with(test_config), stores, client)["v3x"].cross_seed
    pairs.write_outcome(HASH_A, "v3x", state="noMatch", at=NOW)
    pairs.write_outcome(HASH_B, "v3x", state="active", at=NOW, entry_hash="e" * 40)
    after = _read(config_with(test_config), stores, client)["v3x"].cross_seed

    assert (before.failed, after.failed) == (2, 0)


def test_the_uploads_switch_is_read_as_the_files_say_it_now(test_config: Config, stores: Stores) -> None:
    """``acceptsUploads`` follows the switches, not the configuration the process booted with."""
    boot = config_with(test_config)
    held = boot.tracker.providers["c411"].model_copy(update={"accepts_uploads": True})
    tracker = boot.tracker.model_copy(update={"providers": {**boot.tracker.providers, "c411": held}})
    switched = boot.model_copy(update={"tracker": tracker})
    roster = TrackerRoster(
        boot,
        stores.open,
        Session(FakeClient([])),
        pairs=PairsRead(NoTunnels(), lambda: ()),
        switches=lambda: switched,
    )

    trackers = {tracker.name: tracker for tracker in roster.read()}

    assert trackers["c411"].cross_seed.accepts_uploads is True


def test_a_cross_seed_row_is_never_a_broken_obligation(test_config: Config, stores: Stores) -> None:
    """A stamp a cross-seed's row carries counts nowhere (ruling 2027-01-01)."""
    copy = stores.obligation(HASH_A, cross_seed_of=HASH_D)
    stores.seeding.seed.mark_breached(copy, NOW - 5)

    assert _read(config_with(test_config), stores, FakeClient([]))["c411"].broken_obligations == ()
