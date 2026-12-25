"""The obligation-fact writes of the seed sub-store (K5 P1, migration 029, DESIGN § 2.3).

``mark_satisfied`` says why, ``release`` says why, ``mark_breach_seen`` marks a breach as seen, and
``record_observed`` keeps the torrent's own figures (O-12). The old ``mark_satisfied(id, at)`` call keeps working.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import SeedObligation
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


def _add(store: ConcreteAcquireStore, info_hash: str = "aaaa", tracker: str = "c411") -> int:
    """Insert one open obligation.

    Args:
        store: The store.
        info_hash: The torrent's hash.
        tracker: The source tracker.

    Returns:
        The row id.
    """
    return store.seed.add(
        SeedObligation(info_hash=info_hash, source_tracker=tracker, min_seed_time_s=100, min_ratio=1.0, added_at=1)
    )


def _row(store: ConcreteAcquireStore, oid: int) -> sqlite3.Row:
    """Read one obligation row, every column.

    Args:
        store: The store.
        oid: The row id.

    Returns:
        The row.
    """
    conn = store._ensure_open()
    conn.row_factory = sqlite3.Row
    return conn.execute("SELECT * FROM seed_obligation WHERE id = ?", (oid,)).fetchone()


class TestMarkSatisfied:
    """``mark_satisfied(id, at, by)``."""

    @pytest.mark.parametrize("by", ["seedTime", "ratio"])
    def test_it_records_why(self, store: ConcreteAcquireStore, by: str) -> None:
        """The reason lands beside the instant."""
        oid = _add(store)
        assert store.seed.mark_satisfied(oid, 50, by) == 1
        row = _row(store, oid)
        assert (row["satisfied_at"], row["satisfied_by"]) == (50, by)

    def test_the_old_two_argument_call_leaves_why_null(self, store: ConcreteAcquireStore) -> None:
        """Until P2 the sweep still calls it with no reason."""
        oid = _add(store)
        assert store.seed.mark_satisfied(oid, 50) == 1
        row = _row(store, oid)
        assert (row["satisfied_at"], row["satisfied_by"]) == (50, None)

    def test_a_satisfied_row_is_not_restamped_with_another_reason(self, store: ConcreteAcquireStore) -> None:
        """The first judgement stands."""
        oid = _add(store)
        store.seed.mark_satisfied(oid, 50, "seedTime")
        assert store.seed.mark_satisfied(oid, 60, "ratio") == 0
        row = _row(store, oid)
        assert (row["satisfied_at"], row["satisfied_by"]) == (50, "seedTime")

    def test_an_unknown_reason_is_refused_by_the_table(self, store: ConcreteAcquireStore) -> None:
        """The CHECK of migration 029 names the codes."""
        oid = _add(store)
        with pytest.raises(sqlite3.IntegrityError):
            store.seed.mark_satisfied(oid, 50, "time")


class TestRelease:
    """``release(id, at, by)``."""

    @pytest.mark.parametrize("by", ["removedHere", "goneFromClient"])
    def test_it_records_when_and_why(self, store: ConcreteAcquireStore, by: str) -> None:
        """``released_at`` and ``released_by`` are written together."""
        oid = _add(store)
        assert store.seed.release(oid, 70, by) == 1
        row = _row(store, oid)
        assert (row["released_at"], row["released_by"]) == (70, by)

    def test_a_released_row_is_not_released_again(self, store: ConcreteAcquireStore) -> None:
        """The first release stands, whatever its reason."""
        oid = _add(store)
        store.seed.release(oid, 70, "removedHere")
        assert store.seed.release(oid, 80, "goneFromClient") == 0
        row = _row(store, oid)
        assert (row["released_at"], row["released_by"]) == (70, "removedHere")

    def test_a_satisfied_row_can_still_be_released(self, store: ConcreteAcquireStore) -> None:
        """The purge keeps releasing after ``satisfied_at``; the reason of the satisfaction stays."""
        oid = _add(store)
        store.seed.mark_satisfied(oid, 50, "ratio")
        assert store.seed.release(oid, 70, "goneFromClient") == 1
        row = _row(store, oid)
        assert (row["satisfied_by"], row["released_by"]) == ("ratio", "goneFromClient")

    def test_an_unknown_reason_is_refused_by_the_table(self, store: ConcreteAcquireStore) -> None:
        """The CHECK of migration 029 names the codes."""
        oid = _add(store)
        with pytest.raises(sqlite3.IntegrityError):
            store.seed.release(oid, 70, "deleted")
        assert _row(store, oid)["released_at"] is None

    def test_the_old_mark_released_still_leaves_why_null(self, store: ConcreteAcquireStore) -> None:
        """The sweep's current call keeps working until P2."""
        oid = _add(store)
        assert store.seed.mark_released(oid, 70) == 1
        row = _row(store, oid)
        assert (row["released_at"], row["released_by"]) == (70, None)


class TestMarkBreachSeen:
    """``mark_breach_seen(info_hash, tracker, at)``."""

    def test_it_marks_the_breached_obligation_of_that_tracker(self, store: ConcreteAcquireStore) -> None:
        """Only the row of that hash on that tracker, only if breached."""
        breached = _add(store, "aaaa", "c411")
        other_tracker = _add(store, "aaaa", "draupnirr")
        clean = _add(store, "bbbb", "c411")
        store.seed.mark_breached(breached, 40)
        store.seed.mark_breached(other_tracker, 40)
        assert store.seed.mark_breach_seen("aaaa", "c411", 90) == 1
        assert _row(store, breached)["breach_seen_at"] == 90
        assert _row(store, other_tracker)["breach_seen_at"] is None
        assert _row(store, clean)["breach_seen_at"] is None

    def test_an_obligation_that_is_not_breached_is_left_alone(self, store: ConcreteAcquireStore) -> None:
        """Seen is a fact about a breach."""
        oid = _add(store)
        assert store.seed.mark_breach_seen("aaaa", "c411", 90) == 0
        assert _row(store, oid)["breach_seen_at"] is None

    def test_a_second_mark_keeps_the_first_instant(self, store: ConcreteAcquireStore) -> None:
        """Idempotent: the operator saw it once."""
        oid = _add(store)
        store.seed.mark_breached(oid, 40)
        store.seed.mark_breach_seen("aaaa", "c411", 90)
        assert store.seed.mark_breach_seen("aaaa", "c411", 95) == 0
        assert _row(store, oid)["breach_seen_at"] == 90

    def test_a_breach_stays_listed_after_it_is_seen(self, store: ConcreteAcquireStore) -> None:
        """Seen is not gone: the breach stamp is untouched."""
        oid = _add(store)
        store.seed.mark_breached(oid, 40)
        store.seed.mark_breach_seen("aaaa", "c411", 90)
        assert _row(store, oid)["breached_at"] == 40


class TestRecordObserved:
    """``record_observed(id, ratio, seed_time_s, at)``."""

    def test_it_writes_the_torrents_own_figures(self, store: ConcreteAcquireStore) -> None:
        """Ratio, seed time and instant land on the row."""
        oid = _add(store)
        assert store.seed.record_observed(oid, 0.75, 3600, 120) == 1
        row = _row(store, oid)
        assert (row["observed_ratio"], row["observed_seed_time_s"], row["observed_at"]) == (0.75, 3600, 120)

    def test_a_later_pass_overwrites_the_figures(self, store: ConcreteAcquireStore) -> None:
        """The row holds the last read."""
        oid = _add(store)
        store.seed.record_observed(oid, 0.75, 3600, 120)
        store.seed.record_observed(oid, 1.5, 7200, 180)
        row = _row(store, oid)
        assert (row["observed_ratio"], row["observed_seed_time_s"], row["observed_at"]) == (1.5, 7200, 180)

    def test_a_released_row_keeps_its_last_figures(self, store: ConcreteAcquireStore) -> None:
        """Nothing seeds any more: the figures are not rewritten."""
        oid = _add(store)
        store.seed.record_observed(oid, 0.75, 3600, 120)
        store.seed.release(oid, 150, "goneFromClient")
        assert store.seed.record_observed(oid, 9.0, 9, 200) == 0
        assert _row(store, oid)["observed_ratio"] == 0.75

    def test_a_satisfied_row_is_still_observed(self, store: ConcreteAcquireStore) -> None:
        """A satisfied torrent keeps seeding until it is released: its figures keep moving."""
        oid = _add(store)
        store.seed.mark_satisfied(oid, 50, "ratio")
        assert store.seed.record_observed(oid, 2.0, 5000, 120) == 1


class TestBreachRowsAndOrigin:
    """K5: the breach returns the rows it marked; an obligation can carry its cross-seed origin."""

    def test_the_rows_marked_come_back_and_only_those(self, store: ConcreteAcquireStore) -> None:
        """A breached, a released and a foreign row are not returned; the marked ones are, as stamped."""
        store.seed.add(
            SeedObligation(
                info_hash="in1",
                source_tracker="c411",
                min_seed_time_s=1,
                min_ratio=0,
                added_at=1,
                dispatched_path="/lib/A/1.mkv",
            )
        )
        store.seed.add(
            SeedObligation(
                info_hash="done",
                source_tracker="c411",
                min_seed_time_s=1,
                min_ratio=0,
                added_at=1,
                dispatched_path="/lib/A/2.mkv",
                breached_at=3,
            )
        )
        store.seed.add(
            SeedObligation(
                info_hash="out",
                source_tracker="c411",
                min_seed_time_s=1,
                min_ratio=0,
                added_at=1,
                dispatched_path="/lib/B/1.mkv",
            )
        )

        rows = store.seed.mark_breached_rows_under(Path("/lib/A"), 50)

        assert [(row.info_hash, row.source_tracker, row.dispatched_path, row.breached_at) for row in rows] == [
            ("in1", "c411", "/lib/A/1.mkv", 50)
        ]
        assert store.seed.mark_breached_rows_under(Path("/lib/A"), 60) == []

    def test_only_the_rows_owed_answers_true_for_are_marked(self, store: ConcreteAcquireStore) -> None:
        """Row 1013: *owed* is asked of each row under the path, with the row's facts; a row it frees stays unmarked."""
        for info_hash, satisfied_at in (("owed", None), ("met", 7)):
            store.seed.add(
                SeedObligation(
                    info_hash=info_hash,
                    source_tracker="c411",
                    min_seed_time_s=1,
                    min_ratio=0,
                    added_at=1,
                    dispatched_path=f"/lib/A/{info_hash}.mkv",
                    satisfied_at=satisfied_at,
                )
            )

        rows = store.seed.mark_breached_rows_under(Path("/lib/A"), 50, owed=lambda row: row.satisfied_at is None)

        assert [row.info_hash for row in rows] == ["owed"]
        stamped = {record.obligation.info_hash: record.obligation.breached_at for record in store.seed.list_records()}
        assert stamped == {"owed": 50, "met": None}

    def test_owed_raising_rolls_the_stamp_back(self, store: ConcreteAcquireStore) -> None:
        """*owed* raising on the second row: the error propagates and no row is left marked."""
        for info_hash in ("first", "second"):
            store.seed.add(
                SeedObligation(
                    info_hash=info_hash,
                    source_tracker="c411",
                    min_seed_time_s=1,
                    min_ratio=0,
                    added_at=1,
                    dispatched_path=f"/lib/A/{info_hash}.mkv",
                )
            )

        def _owed(row: SeedObligation) -> bool:
            if row.info_hash == "second":
                raise RuntimeError("judge boom")
            return True

        with pytest.raises(RuntimeError, match="judge boom"):
            store.seed.mark_breached_rows_under(Path("/lib/A"), 50, owed=_owed)

        assert [row.breached_at for row in store.seed.list_open()] == [None, None]

    def test_cross_seed_of_is_written_at_insert(self, store: ConcreteAcquireStore) -> None:
        """The origin's hash lands in ``cross_seed_of``; an ordinary obligation leaves it null."""
        copy = store.seed.add(
            SeedObligation(
                info_hash="copy",
                source_tracker="draupnirr",
                min_seed_time_s=1,
                min_ratio=0,
                added_at=1,
                cross_seed_of="origin",
            )
        )
        plain = _add(store, "plain")

        assert _row(store, copy)["cross_seed_of"] == "origin"
        assert _row(store, plain)["cross_seed_of"] is None
