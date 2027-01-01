"""The binding rule of a seed obligation: the STRICTER of the rule written on it and its tracker's today (row 960).

A row keeps the floors it was written with (an audit); it is judged under the higher of each floor and the
stricter kind, beside today's. A row stamped met under a floor looser than today's is met again only when the
sweep's fresh reading of its torrent meets the binding rule; a stale reading (the torrent gone from the client,
or a row the reprise carried, never read) keeps it owed. A released or breached row is a done act, never judged
again. Invented trackers and figures throughout.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.acquire.delete_authority import build_delete_authority, obligation_state
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.entry_settlement import release_obligations
from personalscraper.acquire.obligations import (
    DEFAULT_SEED_RULE,
    Figures,
    binding_rule,
    judge,
    sweep_obligations,
)
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.delete_permit import ALLOW, ObligationState
from personalscraper.core.event_bus import EventBus

_NOW = 1_800_000_000
_HOUR = 3600
_FLOOR_S = 72 * _HOUR
#: An invented tracker.
_TRACKER = "tracker-one"


def _economy(**fields: Any) -> TrackerEconomyConfig:
    """An economy block in its file form: 72 h, ratio 1.0, unless *fields* say otherwise."""
    return TrackerEconomyConfig.model_validate(
        {"target_ratio": 2.0, "min_seed_time": "72h", "min_ratio": 1.0, **fields}
    )


def _today(**fields: Any) -> dict[str, TrackerEconomyConfig]:
    """The economy map holding the invented tracker's rule today."""
    return {_TRACKER: _economy(**fields)}


def _row(**fields: Any) -> SeedObligation:
    """A row written at ratio 0.0 and 72 h (the looser snapshot of row 960), unless *fields* say otherwise."""
    base: dict[str, Any] = {
        "info_hash": "feed0960",
        "source_tracker": _TRACKER,
        "min_seed_time_s": _FLOOR_S,
        "min_ratio": 0.0,
        "added_at": _NOW - 46 * _HOUR,
    }
    return SeedObligation(**{**base, **fields})


def _stamped(ratio: float | None = 0.36, hours: float | None = 46.0, **fields: Any) -> SeedObligation:
    """A row stamped met by ratio under its looser snapshot, the sweep's last reading fresh."""
    base: dict[str, Any] = {
        "satisfied_at": _NOW - 30 * _HOUR,
        "satisfied_by": "ratio",
        "observed_ratio": ratio,
        "observed_seed_time_s": None if hours is None else int(hours * _HOUR),
        "observed_at": _NOW - 60,
    }
    return _row(**{**base, **fields})


# -- the binding rule -------------------------------------------------------------------------------


def test_today_stricter_ratio_binds_and_is_shown_as_today() -> None:
    """Written 0.0, today 1.0: the binding floor is 1.0, and the rule shown is today's."""
    rule = binding_rule(_row(), _today())
    assert (rule.binding.min_ratio, rule.binding.min_seed_time_s, rule.shown) == (1.0, _FLOOR_S, "today")
    assert rule.written.min_ratio == 0.0


def test_written_stricter_ratio_binds_and_is_shown_as_written() -> None:
    """Written 1.0, today 0.5: the written floor stays the binding one, never lowered by today's."""
    rule = binding_rule(_row(min_ratio=1.0), _today(min_ratio=0.5))
    assert (rule.binding.min_ratio, rule.shown) == (1.0, "written")


def test_each_rule_stricter_on_one_floor_mixes_them() -> None:
    """Written 0.0 and 96 h, today 1.0 and 72 h: the binding rule takes 1.0 and 96 h, shown mixed."""
    rule = binding_rule(_row(min_seed_time_s=96 * _HOUR), _today())
    assert (rule.binding.min_ratio, rule.binding.min_seed_time_s, rule.shown) == (1.0, 96 * _HOUR, "mixed")


def test_the_same_rule_is_shown_as_same() -> None:
    """Written as today: nothing to say."""
    assert binding_rule(_row(min_ratio=1.0), _today()).shown == "same"


def test_a_time_only_rule_today_is_stricter_than_a_written_time_or_ratio() -> None:
    """Today's « seed time only » binds a row written « time or ratio »."""
    rule = binding_rule(_row(min_ratio=1.0, seed_rule="time_or_ratio"), _today(seed_time_only=True))
    assert (rule.binding.seed_rule, rule.shown) == ("time_only", "today")


def test_a_ratio_floor_no_ratio_meets_makes_no_difference() -> None:
    """Both time only, the ratio floors apart: they judge alike, nothing to say."""
    rule = binding_rule(_row(seed_rule="time_only"), _today(seed_time_only=True))
    assert rule.shown == "same"


def test_a_row_recording_no_rule_takes_todays_kind() -> None:
    """``seed_rule`` NULL (a row written before migration 041, or carried by the reprise) reads today's kind."""
    rule = binding_rule(_row(min_ratio=1.0), _today(seed_time_only=True))
    assert (rule.written.seed_rule, rule.binding.seed_rule, rule.shown) == ("time_only", "time_only", "same")


@pytest.mark.parametrize("done", [{"released_at": _NOW}, {"breached_at": _NOW}], ids=["released", "breached"])
def test_a_released_or_breached_row_keeps_its_written_rule(done: dict[str, int]) -> None:
    """A done act reads no rule of today."""
    rule = binding_rule(_row(**done), _today())
    assert (rule.binding.min_ratio, rule.today, rule.shown) == (0.0, None, "same")


# -- the verdict ------------------------------------------------------------------------------------


def test_a_row_stamped_by_ratio_under_a_looser_floor_is_owed_under_todays() -> None:
    """The red of row 960: stamped by ratio 0.36 under 0.0 + 0.1, today 1.0 + 0.1: OWED, met earlier."""
    verdict = judge(_stamped(), _today())
    assert (verdict.met, verdict.met_earlier, verdict.stamp_holds) == (False, True, False)


def test_a_row_stamped_under_a_looser_floor_reaching_todays_ratio_is_met_by_it_without_its_old_date() -> None:
    """Met later: the arm that holds today is said; the old stamp is not its date."""
    verdict = judge(_stamped(ratio=1.2), _today())
    assert (verdict.met, verdict.by, verdict.stamp_holds, verdict.met_earlier) == (True, "ratio", False, False)


def test_a_row_stamped_under_a_looser_floor_reaching_todays_seed_time_is_met_by_seed_time() -> None:
    """Seeded the whole 72 h since: met by seed time, whatever its ratio."""
    verdict = judge(_stamped(hours=72.0), _today())
    assert (verdict.met, verdict.by, verdict.stamp_holds) == (True, "seedTime", False)


@pytest.mark.parametrize(
    "stale",
    [
        {"observed_at": None, "observed_ratio": None, "observed_seed_time_s": None},
        {"absent_since": _NOW - 600, "observed_ratio": 5.0, "observed_seed_time_s": 99 * _HOUR},
    ],
    ids=["never-read", "gone-from-client"],
)
def test_a_row_stamped_under_a_looser_floor_with_a_stale_reading_is_owed(stale: dict[str, Any]) -> None:
    """No fresh reading proves it met under today's rule: it can only keep."""
    verdict = judge(_stamped(**stale), _today())
    assert (verdict.met, verdict.met_earlier) == (False, True)


def test_a_stamp_by_seed_time_holds_when_only_the_ratio_floor_rose() -> None:
    """The seed-time arm proved 72 h, the binding seed-time floor: the stamp stands, with its date."""
    verdict = judge(_stamped(satisfied_by="seedTime", ratio=0.0), _today())
    assert (verdict.met, verdict.by, verdict.stamp_holds) == (True, "seedTime", True)


def test_a_stamp_by_seed_time_under_a_shorter_written_floor_is_judged_again() -> None:
    """Written 48 h, today 72 h: the seed-time stamp proved 48 h only; read at 50 h, it is owed again."""
    verdict = judge(_stamped(satisfied_by="seedTime", ratio=0.0, hours=50, min_seed_time_s=48 * _HOUR), _today())
    assert (verdict.met, verdict.stamp_holds, verdict.met_earlier) == (False, False, True)


def test_a_stamp_by_ratio_holds_under_an_equal_floor() -> None:
    """Written as today: the stamp stands, nothing judged again."""
    verdict = judge(_stamped(min_ratio=1.0, ratio=None, observed_at=None), _today())
    assert (verdict.met, verdict.stamp_holds) == (True, True)


def test_a_stamp_by_ratio_never_holds_under_a_time_only_rule_today() -> None:
    """Today's rule counts no ratio: the stamp by ratio proves nothing, the seed time is owed."""
    verdict = judge(_stamped(min_ratio=1.0, ratio=1.5, hours=10.0), _today(seed_time_only=True))
    assert (verdict.met, verdict.met_earlier) == (False, True)


def test_a_stamp_with_no_cause_holds_only_under_the_written_rule() -> None:
    """Met before migration 029 (no ``satisfied_by``): judged again once today's rule is stricter."""
    assert judge(_stamped(satisfied_by=None, min_ratio=1.0), _today()).stamp_holds
    assert not judge(_stamped(satisfied_by=None), _today()).met


@pytest.mark.parametrize("done", [{"released_at": _NOW}, {"breached_at": _NOW}], ids=["released", "breached"])
def test_a_released_or_breached_row_is_never_judged_again(done: dict[str, int]) -> None:
    """A done act: its stamp stands whatever today's rule says."""
    verdict = judge(_stamped(**done), _today())
    assert (verdict.met, verdict.stamp_holds, verdict.met_earlier) == (True, True, False)


def test_a_carried_row_recording_no_rule_with_no_economy_today_is_unwritten() -> None:
    """A row the reprise carried (stamped, never read), its tracker declaring no economy now: frees nothing."""
    verdict = judge(_stamped(observed_at=None, ratio=None, hours=None), {})
    assert verdict.unwritten
    assert verdict.rule.binding.seed_rule == "unknown"


def test_a_carried_row_recording_no_rule_takes_todays_time_only_kind() -> None:
    """Stamped by ratio by v0 at 1.0, today seed time only: owed until its seed time is read."""
    verdict = judge(_stamped(min_ratio=1.0, observed_at=None, ratio=None, hours=None), _today(seed_time_only=True))
    assert (verdict.met, verdict.met_earlier, verdict.rule.binding.seed_rule) == (False, True, "time_only")


def test_live_figures_of_an_unstamped_row_are_judged_under_the_binding_floor() -> None:
    """The sweep's arm: ratio 0.36 meets 0.0 + 0.1, never 1.0 + 0.1."""
    verdict = judge(_row(), _today(), figures=Figures(0.36, 46 * _HOUR))
    assert (verdict.met, verdict.by) == (False, None)
    assert judge(_row(), _today(), figures=Figures(1.1, 46 * _HOUR)).by == "ratio"


def test_the_wall_clock_reads_the_binding_seed_time_floor() -> None:
    """Written 1 h, today 72 h, written 2 h ago: the wall clock has not elapsed under the binding floor."""
    row = _row(min_seed_time_s=_HOUR, added_at=_NOW - 2 * _HOUR)
    assert not judge(row, _today(), now=_NOW).met
    assert judge(row, None, now=_NOW).met


def test_a_reader_with_no_economy_reads_the_written_rule() -> None:
    """No economy map (the reswitch): the stamp is read as it is."""
    assert judge(_stamped(), None).stamp_holds


# -- the sweep --------------------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp ``acquire.db``, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _read(store: ConcreteAcquireStore, obligation_id: int) -> sqlite3.Row:
    """Read one seed_obligation row back."""
    conn = sqlite3.connect(store._db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM seed_obligation WHERE id = ?", (obligation_id,)).fetchone()  # type: ignore[no-any-return]
    finally:
        conn.close()


class _Client:
    """A torrent client holding one torrent."""

    def __init__(self, ratio: float, hours: float) -> None:
        """Hold the torrent's figures."""
        self.item = SimpleNamespace(
            hash="feed0960",
            ratio=ratio,
            seeding_time_s=int(hours * _HOUR),
            error_code=None,
            state="uploading",
            progress=1.0,
            completion_on=None,
            downloaded_bytes=None,
            content_path=None,
            save_path="",
        )

    def get_by_hashes(self, hashes: set[str]) -> list[SimpleNamespace]:
        """Return the torrent when asked."""
        return [self.item] if self.item.hash in hashes else []


def _sweep(store: ConcreteAcquireStore, client: _Client, now: int = _NOW) -> None:
    """One sweep pass under today's rule of 1.0 and 72 h."""
    sweep_obligations(
        store,
        client,  # type: ignore[arg-type]
        now=now,
        rule=DEFAULT_SEED_RULE,
        event_bus=EventBus(),
        scope=None,
        economies=_today(),
    )


def test_the_sweep_never_stamps_a_row_met_under_a_floor_looser_than_todays(store: ConcreteAcquireStore) -> None:
    """The red of row 960's rows 20, 21, 23, 24: ratio 0.2 over 0.0 + 0.1 is no longer met."""
    oid = store.seed.add(_row())
    _sweep(store, _Client(ratio=0.2, hours=46))
    assert _read(store, oid)["satisfied_at"] is None


def test_the_sweep_keeps_the_written_floors_and_reads_the_figures(store: ConcreteAcquireStore) -> None:
    """Nothing is written on the row's floors; its torrent's figures are read for the readers."""
    oid = store.seed.add(_row())
    _sweep(store, _Client(ratio=0.2, hours=46))
    row = _read(store, oid)
    assert (row["min_ratio"], row["observed_ratio"], row["observed_at"]) == (0.0, 0.2, _NOW)


def test_the_store_lists_every_active_row_of_a_hash_met_or_not(store: ConcreteAcquireStore) -> None:
    """``list_active_by_hash`` leaves « met » to the judge, and carries what it reads."""
    met = store.seed.add(_row())
    store.seed.mark_satisfied(met, _NOW, "ratio")
    store.seed.record_observed(met, 0.36, 46 * _HOUR, _NOW)
    released = store.seed.add(_row())
    store.seed.release(released, _NOW, "removedHere")
    rows = store.seed.list_active_by_hash("feed0960")
    assert [row.id for row in rows] == [met]
    assert (rows[0].satisfied_by, rows[0].observed_ratio, rows[0].observed_at) == ("ratio", 0.36, _NOW)


# -- the removal answer -----------------------------------------------------------------------------


def test_a_removal_names_the_tracker_a_stamp_under_a_looser_rule_still_owed(store: ConcreteAcquireStore) -> None:
    """``release_obligations`` judges each row before releasing it: a looser stamp still ran, so it is named.

    Read under the written rule alone (no economy), the same row reads met and is not named.
    """
    looser = store.seed.add(_row())
    store.seed.record_observed(looser, 0.36, 46 * _HOUR, _NOW)
    store.seed.mark_satisfied(looser, _NOW - _HOUR, "ratio")
    legacy = store.seed.add(_row(info_hash="feed0961"))
    store.seed.record_observed(legacy, 0.36, 46 * _HOUR, _NOW)
    store.seed.mark_satisfied(legacy, _NOW - _HOUR, "ratio")
    bus = EventBus()

    named = release_obligations("feed0960", store=store, event_bus=bus, clock=lambda: _NOW, economies=_today())
    unnamed = release_obligations("feed0961", store=store, event_bus=bus, clock=lambda: _NOW)

    assert (named, unnamed) == ([_TRACKER], [])
    # The judgment changes what the answer SAYS, never the act: both rows are released alike.
    assert (_read(store, looser)["released_by"], _read(store, legacy)["released_by"]) == ("removedHere",) * 2


def test_a_row_met_since_whose_torrent_leaves_reads_owed_until_the_absence_path_releases_it(
    store: ConcreteAcquireStore,
) -> None:
    """Met under today's rule by fresh figures, then gone: owed while absent, then released ``goneFromClient``.

    Its old stamp no longer dates a met (``stamp_holds`` false, so the projection serves no ``satisfiedAt``), and
    once released the row is a done act, never judged again.
    """
    oid = store.seed.add(_row())
    store.seed.mark_satisfied(oid, _NOW - 30 * _HOUR, "ratio")
    store.seed.record_observed(oid, 1.25, 50 * _HOUR, _NOW - 60)
    [held] = store.seed.list_active_by_hash("feed0960")
    assert (judge(held, _today()).met, judge(held, _today()).by) == (True, "ratio")

    gone = _Client(ratio=0.0, hours=0)
    gone.item.hash = "another"
    _sweep(store, gone)
    [absent] = store.seed.list_active_by_hash("feed0960")
    verdict = judge(absent, _today())
    assert (verdict.met, verdict.by, verdict.stamp_holds, verdict.met_earlier) == (False, None, False, True)

    _sweep(store, gone, now=_NOW + 1800)
    assert (store.seed.list_active_by_hash("feed0960"), _read(store, oid)["released_by"]) == ([], "goneFromClient")


# -- the destroying readers -------------------------------------------------------------------------


def _stamped_row(store: ConcreteAcquireStore, path: Path | None, ratio: float, observed_at: int | None) -> int:
    """A row written at 0.0 / 72 h, stamped met by ratio, its torrent last read at *ratio* (or never)."""
    oid = store.seed.add(
        _row(dispatched_path=None if path is None else str(path), added_at=int(time.time()) - 100 * _HOUR)
    )
    store.seed.mark_satisfied(oid, int(time.time()) - 30 * _HOUR, "ratio")
    if observed_at is not None:
        store.seed.record_observed(oid, ratio, 46 * _HOUR, observed_at)
    return oid


@pytest.mark.parametrize(
    ("ratio", "observed_at", "allowed"),
    [(0.36, int(time.time()), False), (1.25, int(time.time()), True), (1.25, None, False)],
    ids=["fresh-under-todays-floor", "fresh-over-todays-floor", "never-read"],
)
def test_the_permit_judges_a_looser_stamp_under_todays_rule(
    store: ConcreteAcquireStore, tmp_path: Path, ratio: float, observed_at: int | None, allowed: bool
) -> None:
    """``_decide``: a stamp under 0.0 frees the folder only when the sweep's reading meets today's 1.0 + 0.1.

    The red of row 960's rows 19 and 22: stamped met by ratio under 0.0, read at 0.36, their media were free.
    A row never read stays owed whatever the wall clock says: a stamp is not a seed time.
    """
    folder = tmp_path / "library" / "Film (2001)"
    folder.mkdir(parents=True)
    _stamped_row(store, folder, ratio, observed_at)

    decision = build_delete_authority(store=store, economy=_today(), event_bus=EventBus()).may_delete(folder)

    assert (decision is ALLOW) is allowed


def test_the_permit_owes_a_looser_stamp_until_todays_seed_floor(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """``_decide``'s ``owed_until`` is the binding seed floor's: today's 96 h, not the written 72 h."""
    folder = tmp_path / "library" / "Film (2001)"
    folder.mkdir(parents=True)
    added_at = int(time.time()) - _HOUR
    store.seed.add(_row(dispatched_path=str(folder), added_at=added_at))

    decision = build_delete_authority(
        store=store, economy=_today(min_seed_time="96h"), event_bus=EventBus()
    ).may_delete(folder)

    assert decision.owed_until == added_at + 96 * _HOUR  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("ratio", "state"), [(0.36, ObligationState.OWED), (1.25, ObligationState.FREE)], ids=["under", "over"]
)
def test_the_shared_predicate_judges_a_looser_stamp_under_todays_rule(
    store: ConcreteAcquireStore, ratio: float, state: ObligationState
) -> None:
    """``obligation_state`` (the seed-purge's ``preprod_purge.py`` and ingest's move, ``ingest.py``): the one judge.

    Read at 0.36 the looser stamp is OWED, so neither the purge deletes nor ingest moves; read at 1.25, FREE.
    """
    _stamped_row(store, None, ratio, int(time.time()))

    reading = obligation_state(store, "feed0960", added_on=None, rule_unknown=False, economies=_today())

    assert reading.state is state


def _stamped_row_of(store: ConcreteAcquireStore, tracker: str, ratio: float) -> int:
    """A row of *tracker* on the shared hash, stamped met by ratio, its torrent freshly read at *ratio*."""
    oid = store.seed.add(_row(source_tracker=tracker, added_at=int(time.time()) - 100 * _HOUR))
    store.seed.mark_satisfied(oid, int(time.time()) - 30 * _HOUR, "ratio")
    store.seed.record_observed(oid, ratio, 46 * _HOUR, int(time.time()))
    return oid


@pytest.mark.parametrize("unwritten_first", [False, True], ids=["met-row-first", "unwritten-row-first"])
def test_the_shared_predicate_reads_unknown_when_any_row_has_its_rules_unwritten(
    store: ConcreteAcquireStore, unwritten_first: bool
) -> None:
    """Two met rows of one hash, one of a tracker with no economy today: UNKNOWN in either order, as ``_decide``.

    FREE would let the seed-purge remove and ingest move files whose second tracker's rule is not written.
    """
    rows = [(_TRACKER, 1.25), ("tracker-unwritten", 1.25)]
    for tracker, ratio in reversed(rows) if unwritten_first else rows:
        _stamped_row_of(store, tracker, ratio)

    reading = obligation_state(store, "feed0960", added_on=None, rule_unknown=False, economies=_today())

    assert reading.state is ObligationState.UNKNOWN


def test_the_reswitch_keeps_the_written_reading(store: ConcreteAcquireStore) -> None:
    """The reswitch passes no economy (A2/A3 open): the stamp reads met under the written rule, as before."""
    _stamped_row(store, None, 0.36, int(time.time()))

    reading = obligation_state(store, "feed0960", added_on=None, rule_unknown=False, economies=None)

    assert reading.state is ObligationState.FREE
