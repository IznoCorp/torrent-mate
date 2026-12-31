"""The tracker observation and tracker health sub-stores (K5 P1, migration 029).

Round trips of both sub-stores through a real ``acquire.db``; ``newest_before`` picks the newest row at or
before an instant (the trend's 24 h comparison, DESIGN § 2.2); a health write never loses what an earlier
one recorded (DESIGN § 2.4).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.acquire.domain import TrackerHealthRow, TrackerObservation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield an acquire store on a fresh ``acquire.db``.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        The store; closed after the test.
    """
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _observation(at: int, *, tracker: str = "c411", **extra: object) -> TrackerObservation:
    """Build an observation with a value for every mandatory field.

    Args:
        at: The instant of the observation.
        tracker: The tracker observed.
        **extra: Fields to override.

    Returns:
        The observation.
    """
    fields: dict[str, object] = {
        "tracker": tracker,
        "observed_at": at,
        "uploaded_bytes": 2_000,
        "downloaded_bytes": 1_000,
        "ratio": 2.0,
    }
    fields.update(extra)
    return TrackerObservation(**fields)  # type: ignore[arg-type]


class TestObservations:
    """``tracker_observation``: append, latest, newest_before, prune_before."""

    def test_an_unknown_tracker_has_no_observation(self, store: ConcreteAcquireStore) -> None:
        """Nothing was appended: ``latest`` and ``newest_before`` answer ``None``."""
        assert store.tracker_observations.latest("c411") is None
        assert store.tracker_observations.newest_before("c411", 100) is None

    def test_a_round_trip_keeps_every_field(self, store: ConcreteAcquireStore) -> None:
        """What is appended is what ``latest`` reads."""
        written = _observation(100, ratio=1.25, bonus=12.5, hnr_count=3, bonus_per_hour=0.5, bonus_earned=40.0)
        store.tracker_observations.append(written)
        assert store.tracker_observations.latest("c411") == written

    def test_an_infinite_ratio_is_distinct_from_an_unknown_one(self, store: ConcreteAcquireStore) -> None:
        """``ratio_infinite`` is stored beside a NULL ratio; a plain unknown ratio is NULL with the flag down."""
        store.tracker_observations.append(_observation(100, ratio=None, ratio_infinite=True))
        store.tracker_observations.append(_observation(200, ratio=None))
        infinite = store.tracker_observations.newest_before("c411", 100)
        unknown = store.tracker_observations.latest("c411")
        assert infinite is not None and infinite.ratio is None and infinite.ratio_infinite is True
        assert unknown is not None and unknown.ratio is None and unknown.ratio_infinite is False

    def test_latest_is_the_newest_instant_of_that_tracker(self, store: ConcreteAcquireStore) -> None:
        """Another tracker's newer row never answers."""
        store.tracker_observations.append(_observation(100))
        store.tracker_observations.append(_observation(300))
        store.tracker_observations.append(_observation(200))
        store.tracker_observations.append(_observation(900, tracker="draupnirr"))
        latest = store.tracker_observations.latest("c411")
        assert latest is not None and latest.observed_at == 300

    def test_newest_before_picks_the_newest_row_at_or_before_the_instant(self, store: ConcreteAcquireStore) -> None:
        """A row exactly at the instant counts; a later one does not."""
        for at in (100, 200, 300):
            store.tracker_observations.append(_observation(at, uploaded_bytes=at))
        picked = store.tracker_observations.newest_before("c411", 250)
        assert picked is not None and picked.observed_at == 200
        exact = store.tracker_observations.newest_before("c411", 300)
        assert exact is not None and exact.observed_at == 300

    def test_newest_before_is_none_when_every_row_is_later(self, store: ConcreteAcquireStore) -> None:
        """No row at or before the instant: ``None``."""
        store.tracker_observations.append(_observation(100))
        assert store.tracker_observations.newest_before("c411", 99) is None

    def test_newest_before_stays_on_its_tracker(self, store: ConcreteAcquireStore) -> None:
        """A row of another tracker never answers."""
        store.tracker_observations.append(_observation(100, tracker="draupnirr"))
        assert store.tracker_observations.newest_before("c411", 500) is None

    def test_appending_the_same_instant_twice_keeps_the_last(self, store: ConcreteAcquireStore) -> None:
        """A re-poll in the same second replaces the row instead of failing the pass."""
        store.tracker_observations.append(_observation(100, uploaded_bytes=1))
        store.tracker_observations.append(_observation(100, uploaded_bytes=2))
        latest = store.tracker_observations.latest("c411")
        assert latest is not None and latest.uploaded_bytes == 2

    def test_prune_before_drops_the_older_rows_of_every_tracker(self, store: ConcreteAcquireStore) -> None:
        """Strictly older rows go, whichever the tracker; the instant itself stays."""
        for tracker in ("c411", "draupnirr"):
            for at in (100, 200, 300):
                store.tracker_observations.append(_observation(at, tracker=tracker))
        assert store.tracker_observations.prune_before(200) == 2
        kept = store.tracker_observations.newest_before("c411", 150)
        assert kept is None
        exact = store.tracker_observations.newest_before("draupnirr", 200)
        assert exact is not None and exact.observed_at == 200


class TestHealth:
    """``tracker_health``: get, record_ok, record_failure, disable, lift, mark_alerted, clear_alerted."""

    def test_an_unseen_tracker_has_no_row(self, store: ConcreteAcquireStore) -> None:
        """Nothing recorded: ``get`` answers ``None``."""
        assert store.tracker_health.get("c411") is None

    def test_record_ok_creates_the_row_reachable(self, store: ConcreteAcquireStore) -> None:
        """The first answer makes a reachable row with ``last_ok_at`` set."""
        store.tracker_health.record_ok("c411", 100)
        row = store.tracker_health.get("c411")
        assert row == TrackerHealthRow(
            tracker="c411",
            reachable=True,
            unreachable_since=None,
            last_ok_at=100,
            last_failure_at=None,
            failure_kind=None,
            auth_failures=0,
            first_auth_failure_at=None,
            disabled_reason=None,
            disabled_message=None,
            disabled_since=None,
            ratio_alerted_at=None,
            updated_at=100,
        )

    def test_an_unanswered_failure_makes_the_tracker_unreachable_since_the_first(
        self, store: ConcreteAcquireStore
    ) -> None:
        """The second unanswered call keeps the first one's ``unreachable_since``."""
        store.tracker_health.record_failure("c411", 100, "circuit", answered=False)
        store.tracker_health.record_failure("c411", 160, "timeout", answered=False)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.reachable, row.unreachable_since) == (False, 100)
        assert (row.last_failure_at, row.failure_kind, row.updated_at) == (160, "timeout", 160)

    def test_an_answer_ends_the_unreachability_and_keeps_the_last_failure(self, store: ConcreteAcquireStore) -> None:
        """``record_ok`` after a failure: reachable again, the failure's date and kind stay as history."""
        store.tracker_health.record_failure("c411", 100, "circuit", answered=False)
        store.tracker_health.record_ok("c411", 200)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.reachable, row.unreachable_since, row.last_ok_at) == (True, None, 200)
        assert (row.last_failure_at, row.failure_kind) == (100, "circuit")

    def test_an_auth_failure_counts_and_dates_the_first(self, store: ConcreteAcquireStore) -> None:
        """Two auth failures: the count is 2, ``first_auth_failure_at`` is the first one's, the tracker answered."""
        store.tracker_health.record_failure("c411", 100, "auth", answered=True)
        store.tracker_health.record_failure("c411", 800, "auth", answered=True)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.auth_failures, row.first_auth_failure_at) == (2, 100)
        assert (row.reachable, row.unreachable_since) == (True, None)

    def test_an_answer_resets_the_consecutive_auth_failures(self, store: ConcreteAcquireStore) -> None:
        """A successful call ends the run of refusals."""
        store.tracker_health.record_failure("c411", 100, "auth", answered=True)
        store.tracker_health.record_ok("c411", 200)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.auth_failures, row.first_auth_failure_at) == (0, None)

    def test_the_caller_must_say_whether_the_tracker_answered(self, store: ConcreteAcquireStore) -> None:
        """No default: a failure recorded without ``answered`` is refused, so a refusal never lands as unreachable."""
        with pytest.raises(TypeError):
            store.tracker_health.record_failure("c411", 100, "auth")  # type: ignore[call-arg]
        assert store.tracker_health.get("c411") is None

    def test_an_answered_failure_after_an_unanswered_one_ends_the_unreachability(
        self, store: ConcreteAcquireStore
    ) -> None:
        """The tracker answered with an error: reachable again, ``unreachable_since`` cleared."""
        store.tracker_health.record_failure("c411", 100, "circuit", answered=False)
        store.tracker_health.record_failure("c411", 160, "api", answered=True)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.reachable, row.unreachable_since, row.last_failure_at, row.failure_kind) == (True, None, 160, "api")

    def test_a_new_unreachable_run_after_an_answer_is_dated_from_its_own_first_failure(
        self, store: ConcreteAcquireStore
    ) -> None:
        """failure, ok, failure: the second run starts at the second failure, not at the first."""
        store.tracker_health.record_failure("c411", 100, "circuit", answered=False)
        store.tracker_health.record_ok("c411", 200)
        store.tracker_health.record_failure("c411", 300, "timeout", answered=False)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.reachable, row.unreachable_since) == (False, 300)

    def test_a_non_auth_failure_keeps_the_run_of_refusals(self, store: ConcreteAcquireStore) -> None:
        """An auth refusal then an api error: the count stays 1 and its first date is unchanged."""
        store.tracker_health.record_failure("c411", 100, "auth", answered=True)
        store.tracker_health.record_failure("c411", 160, "api", answered=True)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.auth_failures, row.first_auth_failure_at, row.failure_kind) == (1, 100, "api")

    def test_a_refusal_after_an_unanswered_failure_counts_and_makes_the_tracker_reachable(
        self, store: ConcreteAcquireStore
    ) -> None:
        """unreachable, then an auth refusal: it answered, so reachable, and the refusal is counted."""
        store.tracker_health.record_failure("c411", 100, "circuit", answered=False)
        store.tracker_health.record_failure("c411", 160, "auth", answered=True)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.reachable, row.unreachable_since, row.auth_failures, row.first_auth_failure_at) == (
            True,
            None,
            1,
            160,
        )

    def test_an_answered_non_auth_failure_is_not_an_unreachable_one(self, store: ConcreteAcquireStore) -> None:
        """An error the tracker answered (kind ``api``) leaves it reachable and counts no refusal."""
        store.tracker_health.record_failure("c411", 100, "api", answered=True)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.reachable, row.auth_failures, row.failure_kind) == (True, 0, "api")

    def test_the_account_reads_refusal_is_kept_and_cleared_without_touching_the_rest(
        self, store: ConcreteAcquireStore
    ) -> None:
        """Row 535: ``record_stats_refusal`` writes the account read's own outcome, ``None`` clears it."""
        store.tracker_health.record_ok("c411", 100)
        store.tracker_health.record_stats_refusal("c411", 200, "scope")
        kept = store.tracker_health.get("c411")
        assert kept is not None
        assert (kept.stats_refusal, kept.reachable, kept.last_ok_at, kept.updated_at) == ("scope", True, 100, 200)

        store.tracker_health.record_stats_refusal("c411", 300, None)
        cleared = store.tracker_health.get("c411")
        assert cleared is not None
        assert (cleared.stats_refusal, cleared.updated_at) == (None, 300)

    def test_a_refusal_of_a_tracker_with_no_row_makes_the_row_reachable(self, store: ConcreteAcquireStore) -> None:
        """No call was recorded yet: the row is made, the tracker is not called unreachable by it."""
        store.tracker_health.record_stats_refusal("digitalcore", 100, "auth")
        row = store.tracker_health.get("digitalcore")
        assert row is not None
        assert (row.stats_refusal, row.reachable, row.last_ok_at, row.last_failure_at) == ("auth", True, None, None)

    def test_a_later_call_outcome_leaves_the_refusal_alone(self, store: ConcreteAcquireStore) -> None:
        """``record_ok`` / ``record_failure`` are other calls' outcomes: the account read's refusal stays."""
        store.tracker_health.record_stats_refusal("c411", 100, "scope")
        store.tracker_health.record_ok("c411", 200)
        store.tracker_health.record_failure("c411", 300, "timeout", answered=False)
        row = store.tracker_health.get("c411")
        assert row is not None and row.stats_refusal == "scope"

    def test_disable_records_the_reason_and_says_it_is_new(self, store: ConcreteAcquireStore) -> None:
        """The first disable returns ``True``; the row carries reason, message, since."""
        assert store.tracker_health.disable("c411", "identifierRefused", "key refused", 500) is True
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.disabled_reason, row.disabled_message, row.disabled_since) == (
            "identifierRefused",
            "key refused",
            500,
        )

    def test_disabling_again_keeps_the_first_date_and_says_it_is_not_new(self, store: ConcreteAcquireStore) -> None:
        """Idempotent: ``TrackerDisabled`` is emitted once, so the second call answers ``False``."""
        store.tracker_health.disable("c411", "unreachable", "down", 500)
        assert store.tracker_health.disable("c411", "unreachable", "still down", 900) is False
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.disabled_since, row.disabled_message) == (500, "down")

    def test_disable_keeps_what_the_row_already_held(self, store: ConcreteAcquireStore) -> None:
        """A disable over a row with an auth history leaves the history."""
        store.tracker_health.record_failure("c411", 100, "auth", answered=True)
        store.tracker_health.disable("c411", "identifierRefused", "refused", 700)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.auth_failures, row.first_auth_failure_at, row.last_failure_at) == (1, 100, 100)

    def test_lift_clears_the_disabled_state_and_the_auth_run(self, store: ConcreteAcquireStore) -> None:
        """Lifting returns ``True`` and wipes reason, message, since and the refusals' count."""
        store.tracker_health.record_failure("c411", 100, "auth", answered=True)
        store.tracker_health.disable("c411", "identifierRefused", "refused", 700)
        assert store.tracker_health.lift("c411", 900) is True
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.disabled_reason, row.disabled_message, row.disabled_since) == (None, None, None)
        assert (row.auth_failures, row.first_auth_failure_at, row.updated_at) == (0, None, 900)

    def test_lifting_what_is_not_disabled_says_so(self, store: ConcreteAcquireStore) -> None:
        """No row, or a row not disabled: ``False``, nothing written."""
        assert store.tracker_health.lift("c411", 900) is False
        store.tracker_health.record_ok("c411", 100)
        assert store.tracker_health.lift("c411", 900) is False
        row = store.tracker_health.get("c411")
        assert row is not None and row.updated_at == 100

    def test_the_alert_mark_round_trips_and_clears(self, store: ConcreteAcquireStore) -> None:
        """``mark_alerted`` dates the ratio alert (creating the row if needed); ``clear_alerted`` removes the date."""
        store.tracker_health.mark_alerted("c411", 300)
        row = store.tracker_health.get("c411")
        assert row is not None and row.ratio_alerted_at == 300
        store.tracker_health.clear_alerted("c411", 400)
        cleared = store.tracker_health.get("c411")
        assert cleared is not None and cleared.ratio_alerted_at is None

    def test_marking_the_alert_keeps_what_the_row_already_held(self, store: ConcreteAcquireStore) -> None:
        """``mark_alerted`` over a populated row (answer, refusal, switch-off) changes only the alert date."""
        store.tracker_health.record_ok("c411", 100)
        store.tracker_health.record_failure("c411", 150, "auth", answered=True)
        store.tracker_health.disable("c411", "identifierRefused", "refused", 160)
        before = store.tracker_health.get("c411")
        store.tracker_health.mark_alerted("c411", 300)
        after = store.tracker_health.get("c411")
        assert before is not None and after is not None
        assert after.ratio_alerted_at == 300
        assert after == replace(before, ratio_alerted_at=300, updated_at=300)
        assert (after.last_ok_at, after.auth_failures, after.disabled_reason) == (100, 1, "identifierRefused")

    def test_clearing_the_alert_keeps_what_the_row_already_held(self, store: ConcreteAcquireStore) -> None:
        """``clear_alerted`` over a populated row empties only the alert date."""
        store.tracker_health.record_ok("c411", 100)
        store.tracker_health.record_failure("c411", 150, "auth", answered=True)
        store.tracker_health.disable("c411", "identifierRefused", "refused", 160)
        store.tracker_health.mark_alerted("c411", 300)
        before = store.tracker_health.get("c411")
        store.tracker_health.clear_alerted("c411", 400)
        after = store.tracker_health.get("c411")
        assert before is not None and after is not None
        assert after == replace(before, ratio_alerted_at=None, updated_at=400)

    def test_an_answer_keeps_the_alert_date(self, store: ConcreteAcquireStore) -> None:
        """``record_ok`` over a row holding the alert leaves the alert date."""
        store.tracker_health.mark_alerted("c411", 300)
        store.tracker_health.record_ok("c411", 400)
        row = store.tracker_health.get("c411")
        assert row is not None and (row.ratio_alerted_at, row.last_ok_at) == (300, 400)

    def test_an_answer_does_not_lift_a_switch_off(self, store: ConcreteAcquireStore) -> None:
        """``record_ok`` leaves ``disabled_*`` alone: only :meth:`lift` lifts."""
        store.tracker_health.disable("c411", "unreachable", "down", 100)
        store.tracker_health.record_ok("c411", 200)
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.disabled_reason, row.disabled_message, row.disabled_since, row.last_ok_at) == (
            "unreachable",
            "down",
            100,
            200,
        )

    def test_disabling_for_another_reason_keeps_the_first_reason(self, store: ConcreteAcquireStore) -> None:
        """A tracker already disabled keeps its first reason, message and date, and says it is not new."""
        assert store.tracker_health.disable("c411", "identifierRefused", "refused", 100) is True
        assert store.tracker_health.disable("c411", "unreachable", "down", 200) is False
        row = store.tracker_health.get("c411")
        assert row is not None
        assert (row.disabled_reason, row.disabled_message, row.disabled_since) == ("identifierRefused", "refused", 100)

    def test_clearing_the_alert_of_an_unseen_tracker_writes_nothing(self, store: ConcreteAcquireStore) -> None:
        """No row is created by a clear."""
        store.tracker_health.clear_alerted("c411", 400)
        assert store.tracker_health.get("c411") is None

    def test_trackers_are_independent(self, store: ConcreteAcquireStore) -> None:
        """A failure of one tracker leaves another's row alone."""
        store.tracker_health.record_ok("draupnirr", 100)
        store.tracker_health.record_failure("c411", 200, "circuit", answered=False)
        other = store.tracker_health.get("draupnirr")
        assert other is not None and (other.reachable, other.last_failure_at) == (True, None)
