"""K5 P14 — ``ObligationsRead.read``: every seed obligation with its facts, newest first (DESIGN § 2.3, O-12 A)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import TrackerObservation
from personalscraper.acquire.obligation_backfill import UNRESOLVED_TRACKER
from personalscraper.app.trackers.obligations import CrossSeedOrigin, Obligation, ObligationsRead
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.identity import MediaRef
from tests.fixtures.torrent_scope import UNSCOPED_TORRENT_CONFIG
from tests.unit.app.trackers.read_fixtures import (
    FLOOR_S,
    HASH_A,
    HASH_B,
    HASH_C,
    HASH_D,
    HASH_E,
    NOW,
    FakeClient,
    Session,
    Stores,
    entry,
)

#: c411 meets by seed time or ratio; ``tracker-time`` (invented) by seed time only.
_ECONOMIES = {
    "c411": TrackerEconomyConfig(target_ratio=2.0, min_seed_time=FLOOR_S),
    "tracker-time": TrackerEconomyConfig(target_ratio=2.0, min_seed_time=FLOOR_S, seed_time_only=True),
}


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


def _read(stores: Stores) -> dict[str, Obligation]:
    """Read the obligations by hash.

    Args:
        stores: The stores.

    Returns:
        Hash to obligation.
    """
    return {row.info_hash: row for row in ObligationsRead(stores.open, economies=_ECONOMIES).read()}


def test_every_obligation_newest_first(stores: Stores) -> None:
    """Released and met obligations are listed too, the newest first."""
    stores.obligation(HASH_A, added_at=NOW - 300)
    newest = stores.obligation(HASH_B, added_at=NOW - 100)
    stores.obligation(HASH_C, added_at=NOW - 200)
    stores.seeding.seed.release(newest, NOW, "removedHere")

    rows = ObligationsRead(stores.open, economies=_ECONOMIES).read()

    assert [row.info_hash for row in rows] == [HASH_B, HASH_C, HASH_A]


def test_the_required_ratio_is_the_floor_plus_the_margin(stores: Stores) -> None:
    """C411's 1.0 is met at 1.1; a 2.2 floor at 2.3, with no float noise.

    The row's floor is written stricter than its tracker's 1.0 today, so it binds (row 960): a looser written
    floor would be raised to today's.
    """
    stores.obligation(HASH_A, min_ratio=1.0)
    stores.obligation(HASH_B, min_ratio=2.2)

    rows = _read(stores)

    assert (rows[HASH_A].minimum_ratio, rows[HASH_A].required_ratio) == (1.0, 1.1)
    assert rows[HASH_B].required_ratio == 2.3


def test_why_it_was_met_and_ended_and_what_the_sweep_saw(stores: Stores) -> None:
    """``satisfiedBy``, ``releasedBy`` and the torrent's own observed figures are served."""
    met = stores.obligation(HASH_A)
    stores.seeding.seed.record_observed(met, 1.3, 4_000, NOW - 20)
    stores.seeding.seed.mark_satisfied(met, NOW - 20, "ratio")
    stores.seeding.seed.release(met, NOW - 10, "goneFromClient")
    broken = stores.obligation(HASH_B)
    stores.seeding.seed.mark_breached(broken, NOW - 5)

    rows = _read(stores)

    first = rows[HASH_A]
    assert (first.satisfied_at, first.satisfied_by) == (NOW - 20, "ratio")
    assert (first.released_at, first.released_by) == (NOW - 10, "goneFromClient")
    assert (first.observed_ratio, first.accumulated_seed_time_s) == (1.3, 4_000)
    second = rows[HASH_B]
    assert (second.breached_at, second.satisfied_by, second.released_by) == (NOW - 5, None, None)
    assert (second.observed_ratio, second.accumulated_seed_time_s) == (None, None)


def test_the_hit_and_run_count_is_the_accounts_latest_or_unknown(stores: Stores) -> None:
    """The account's count from the latest reading; a tracker never read says unknown, never 0."""
    for observed_at, count in ((NOW - 100, 3), (NOW - 10, 1)):
        stores.seeding.tracker_observations.append(
            TrackerObservation(
                tracker="v3x", observed_at=observed_at, uploaded_bytes=1, downloaded_bytes=1, hnr_count=count
            )
        )
    stores.obligation(HASH_A, "v3x")
    stores.obligation(HASH_B, "c411")

    rows = _read(stores)

    assert (rows[HASH_A].hit_and_run_count, rows[HASH_B].hit_and_run_count) == (1, None)


def test_the_title_is_composed_from_the_wanted_row_else_the_filed_path(stores: Stores) -> None:
    """``President Curtis S01E10``; else the dispatched file's name without its extension; else none."""
    followed = stores.follow("President Curtis")
    stores.grabbed(HASH_A, followed)
    stores.grabbed(HASH_D, followed, kind="season", season=22, episode=None)
    stores.obligation(HASH_A)
    stores.obligation(HASH_B, dispatched_path="/library/Movie (2020)/Movie (2020).mkv")
    stores.obligation(HASH_C)
    stores.obligation(HASH_D)

    rows = _read(stores)

    assert rows[HASH_A].title == "President Curtis S01E10"
    assert rows[HASH_B].title == "Movie (2020)"
    assert rows[HASH_C].title is None
    assert rows[HASH_D].title == "President Curtis S22"


def test_a_cross_seed_obligation_names_its_origin(stores: Stores) -> None:
    """``crossSeedOf`` carries the origin's hash, title and ids from its wanted row; others carry none."""
    followed = stores.follow("The Show", ref=MediaRef(tvdb_id=5))
    stores.grabbed(HASH_A, followed, ref=MediaRef(tvdb_id=5))
    stores.obligation(HASH_A)
    stores.obligation(HASH_B, "v3x", cross_seed_of=HASH_A.upper())
    stores.obligation(HASH_C, "v3x", cross_seed_of=HASH_D)

    rows = _read(stores)

    assert rows[HASH_A].cross_seed_of is None
    assert rows[HASH_B].cross_seed_of == CrossSeedOrigin(
        info_hash=HASH_A, title="The Show", media=MediaRef(tvdb_id=5), tracker="c411"
    )
    assert rows[HASH_C].cross_seed_of == CrossSeedOrigin(info_hash=HASH_D, title=HASH_D, media=None, tracker=None)


def test_a_cross_seed_origin_without_acquisition_is_named_by_its_own_obligation(stores: Stores) -> None:
    """An origin nothing grabbed reads as its own obligation's name, not as its hash (K6 P18 D2)."""
    stores.obligation(HASH_B, "v3x", cross_seed_of=HASH_D)
    stores.obligation(HASH_D, dispatched_path="/library/Origin Show/Origin Show S01E02.mkv")

    rows = _read(stores)

    assert rows[HASH_B].cross_seed_of == CrossSeedOrigin(
        info_hash=HASH_D, title="Origin Show S01E02", media=None, tracker="c411"
    )


def test_a_cross_seed_origin_nothing_holds_is_named_by_the_client(stores: Stores) -> None:
    """An origin no grab, follow or obligation names reads as the client's torrent name, not its hash (K6 P18 D2)."""
    stores.obligation(HASH_B, "v3x", cross_seed_of=HASH_D)
    client = FakeClient([entry(HASH_D, name="Origin.Show.S01E02.1080p-GRP")])

    rows = {
        row.info_hash: row
        for row in ObligationsRead(
            stores.open, economies=_ECONOMIES, torrent=UNSCOPED_TORRENT_CONFIG, session=Session(client)
        ).read()
    }

    assert rows[HASH_B].cross_seed_of == CrossSeedOrigin(
        info_hash=HASH_D, title="Origin.Show.S01E02.1080p-GRP", media=None, tracker=None
    )


def test_a_row_no_ratio_meets_says_so_through_the_sweeps_own_resolver(stores: Stores) -> None:
    """``seedRule`` is read through the sweep's own resolver, ``rule_of``, and tells time-only from unknown.

    The recorded rule for a written row; for a NULL row, its tracker's economy now (time-only here)
    or ``unknown`` when its tracker declares none.
    """
    stores.obligation(HASH_A, seed_rule="time_or_ratio")
    stores.obligation(HASH_B, "tracker-time")
    stores.obligation(HASH_C, "tracker-bare", seed_rule="unknown")
    stores.obligation(HASH_D, "tracker-time", seed_rule="time_only")
    stores.obligation(HASH_E, "tracker-bare")

    rows = _read(stores)

    assert {h: rows[h].seed_rule for h in (HASH_A, HASH_B, HASH_C, HASH_D, HASH_E)} == {
        HASH_A: "time_or_ratio",
        HASH_B: "time_only",
        HASH_C: "unknown",
        HASH_D: "time_only",
        HASH_E: "unknown",
    }


def test_a_row_a_ratio_meets_serves_the_ratio_that_frees_it(stores: Stores) -> None:
    """Row 907: under ``time_or_ratio`` the ratio that frees it is served, the floor plus the margin."""
    stores.obligation(HASH_A, seed_rule="time_or_ratio", min_ratio=1.0)

    assert _read(stores)[HASH_A].required_ratio == 1.1


def test_a_time_only_row_serves_no_ratio_that_frees_it(stores: Stores) -> None:
    """Row 907: a time-only row is met by no ratio, recorded or read from its tracker's economy now."""
    stores.obligation(HASH_A, "tracker-time", seed_rule="time_only")
    stores.obligation(HASH_B, "tracker-time")

    rows = _read(stores)

    assert (rows[HASH_A].required_ratio, rows[HASH_B].required_ratio) == (None, None)


def test_a_row_whose_rules_are_unknown_serves_no_ratio_that_frees_it(stores: Stores) -> None:
    """Row 907: a row whose rules are not written is met by nothing, so no ratio is served as freeing it."""
    stores.obligation(HASH_A, "tracker-bare", seed_rule="unknown")
    stores.obligation(HASH_B, "tracker-bare")

    rows = _read(stores)

    assert (rows[HASH_A].required_ratio, rows[HASH_B].required_ratio) == (None, None)


def test_a_stamped_row_whose_rules_are_unknown_is_served_with_no_meeting(stores: Stores) -> None:
    """A stamp on a row whose rules are not written meets nothing: the screen reads ``unknown``, not « met ».

    The screen's one derivation (``obligation-state.ts``) says met on ``satisfiedAt`` or ``satisfiedBy``; an
    open row whose binding rule is ``unknown`` serves neither. A released one keeps its stamp: a done act.
    """
    stamped = stores.obligation(HASH_A, "tracker-bare", seed_rule="unknown")
    stores.seeding.seed.mark_satisfied(stamped, NOW - 30, "seedTime")
    released = stores.obligation(HASH_B, "tracker-bare", seed_rule="unknown")
    stores.seeding.seed.mark_satisfied(released, NOW - 30, "seedTime")
    stores.seeding.seed.release(released, NOW - 10, "removedHere")

    rows = _read(stores)

    assert (rows[HASH_A].seed_rule, rows[HASH_A].satisfied_at, rows[HASH_A].satisfied_by) == ("unknown", None, None)
    assert (rows[HASH_B].satisfied_at, rows[HASH_B].satisfied_by) == (NOW - 30, "seedTime")


def test_a_row_written_under_its_trackers_rule_shows_one_rule(stores: Stores) -> None:
    """Row 960: the written rule and today's alike — ``same``, the two served equal, no earlier meeting."""
    stores.obligation(HASH_A, seed_rule="time_or_ratio", min_ratio=1.0)

    row = _read(stores)[HASH_A]

    assert row.rule_shown == "same"
    assert row.written_rule == row.today_rule
    assert (row.met_earlier_at, row.minimum_ratio, row.minimum_seed_time_seconds) == (None, 1.0, FLOOR_S)


def test_a_row_met_under_a_looser_written_rule_is_served_running_with_its_old_date(stores: Stores) -> None:
    """Row 960: stamped met by ratio under 0.0, today's 1.0 binds — running, the old stamp served apart.

    The binding floor is today's (1.0, freed at 1.1); ``satisfiedAt`` and ``satisfiedBy`` are null, so no
    panel says « terminée le <old date> »; ``metEarlierAt`` carries the old stamp's date.
    """
    looser = stores.obligation(HASH_A, seed_rule="time_or_ratio", min_ratio=0.0)
    stores.seeding.seed.record_observed(looser, 0.36, 46 * 3600, NOW - 30)
    stores.seeding.seed.mark_satisfied(looser, NOW - 30, "ratio")

    row = _read(stores)[HASH_A]

    assert (row.satisfied_at, row.satisfied_by, row.met_earlier_at) == (None, None, NOW - 30)
    assert (row.rule_shown, row.minimum_ratio, row.required_ratio) == ("today", 1.0, 1.1)
    assert (row.written_rule.minimum_ratio, row.today_rule and row.today_rule.minimum_ratio) == (0.0, 1.0)


def test_a_row_met_since_the_stricter_rule_bound_it_names_the_arm_with_no_date(stores: Stores) -> None:
    """Row 960, condition 5: met under today's rule by the sweep's last figures — the arm, never the old date."""
    looser = stores.obligation(HASH_A, seed_rule="time_or_ratio", min_ratio=0.0)
    stores.seeding.seed.record_observed(looser, 1.25, 50 * 3600, NOW - 30)
    stores.seeding.seed.mark_satisfied(looser, NOW - 3_000, "ratio")

    row = _read(stores)[HASH_A]

    assert (row.satisfied_at, row.satisfied_by, row.met_earlier_at) == (None, "ratio", None)


def test_a_written_rule_stricter_than_todays_binds_and_says_so(stores: Stores) -> None:
    """Row 960: a row written at 1.0 / 4 days under a 1.0 / 3 days tracker keeps its 4 days — ``written``."""
    stores.obligation(HASH_A, seed_rule="time_or_ratio", min_seed_time_s=FLOOR_S + 86_400)

    row = _read(stores)[HASH_A]

    assert (row.rule_shown, row.minimum_seed_time_seconds) == ("written", FLOOR_S + 86_400)


def test_a_row_met_since_whose_torrent_left_is_served_running_never_terminated_at_the_old_date(
    stores: Stores,
) -> None:
    """Row 960, C5: met under today's rule, then gone from the client — running until the absence path releases it.

    No ``satisfiedAt`` nor ``satisfiedBy``: no panel says « terminée le <old date> ». The stamp is served apart, as
    the date it was met under the written rule.
    """
    looser = stores.obligation(HASH_A, seed_rule="time_or_ratio", min_ratio=0.0)
    stores.seeding.seed.record_observed(looser, 1.25, 50 * 3600, NOW - 300)
    stores.seeding.seed.mark_satisfied(looser, NOW - 3_000, "ratio")
    stores.seeding.seed.mark_absent(looser, NOW - 30)

    row = _read(stores)[HASH_A]

    assert (row.satisfied_at, row.satisfied_by, row.met_earlier_at) == (None, None, NOW - 3_000)


def test_a_row_no_sweep_ever_read_is_said_met_by_the_time_elapsed_once_the_permit_frees_it(stores: Stores) -> None:
    """Row 976: the delete permit frees such a row on the wall clock; the panel says so, never « owed ».

    Its torrent sits in another category of the client since its writing: no sweep reads it. Before the
    floor has elapsed since the writing it is owed; after, it is met, with no stamp and by no observed arm.
    """
    stores.obligation(HASH_A, added_at=NOW - FLOOR_S - 60)
    stores.obligation(HASH_B, added_at=NOW - FLOOR_S + 60)

    rows = {row.info_hash: row for row in ObligationsRead(stores.open, economies=_ECONOMIES, clock=lambda: NOW).read()}

    assert (rows[HASH_A].satisfied_by, rows[HASH_A].satisfied_at) == ("elapsed", None)
    assert (rows[HASH_B].satisfied_by, rows[HASH_B].satisfied_at) == (None, None)


def test_a_row_a_sweep_read_is_never_met_by_the_time_elapsed(stores: Stores) -> None:
    """A torrent the sweep reads may have seeded less than the time since its writing: its figures decide."""
    read = stores.obligation(HASH_A, added_at=NOW - FLOOR_S - 60)
    stores.seeding.seed.record_observed(read, 0.2, 4_000, NOW - 20)

    rows = {row.info_hash: row for row in ObligationsRead(stores.open, economies=_ECONOMIES, clock=lambda: NOW).read()}

    assert rows[HASH_A].satisfied_by is None


def test_a_cross_seed_row_serves_nothing_owed_and_its_origins_tracker(stores: Stores) -> None:
    """No meeting, no breach, no ratio that frees (ruling 2027-01-01); the origin's tracker is named."""
    stores.obligation(HASH_A, "c411")
    copy = stores.obligation(HASH_B, "v3x", cross_seed_of=HASH_A)
    stores.obligation(HASH_C, "v3x", cross_seed_of=HASH_D)
    stores.seeding.seed.mark_satisfied(copy, NOW, "ratio")
    stores.seeding.seed.mark_breached(copy, NOW)

    rows = _read(stores)

    said = rows[HASH_B]
    assert (said.satisfied_at, said.satisfied_by, said.breached_at, said.required_ratio, said.met_earlier_at) == (
        None,
        None,
        None,
        None,
        None,
    )
    assert said.cross_seed_of is not None and said.cross_seed_of.tracker == "c411"
    unknown = rows[HASH_C].cross_seed_of
    assert unknown is not None and unknown.tracker is None


def test_an_origin_of_no_known_tracker_names_none(stores: Stores) -> None:
    """An origin with an obligation of no tracker read names none."""
    stores.obligation(HASH_D, UNRESOLVED_TRACKER)
    stores.obligation(HASH_B, "v3x", cross_seed_of=HASH_D)

    origin = _read(stores)[HASH_B].cross_seed_of

    assert origin is not None and origin.tracker is None
