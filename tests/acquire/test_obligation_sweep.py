"""Tests for the seed-obligation sweep (``acquire.obligations``).

The sweep is the single writer of ``satisfied_at`` / ``released_at``: it asks
the torrent client once about every open obligation, marks the ones whose floor
is reached as satisfied, and releases the ones whose torrent stayed gone for
the confirmation delay. Fake client, real store over a tmp ``acquire.db``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import SeedObligationBreached, SeedObligationReleased, SeedObligationSatisfied
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, Figures, SeedRule, judge, sweep_obligations
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import ProductionScope, TorrentScope, TrackerEconomyConfig
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.event_bus import Event, EventBus

_FLOOR_S = 259_200  # 72 h, C411's seed-time floor
_NOW = 1_800_000_000
_CONFIRM_S = 1800
#: A torrent wholly downloaded that names no path: the sweep of its files says nothing of it.
_WHOLE = {
    "state": "uploading",
    "progress": 1.0,
    "completion_on": _NOW,
    "content_path": None,
    "save_path": "",
    "downloaded_bytes": None,
}
_RULE = DEFAULT_SEED_RULE
#: The economy of the tracker every row here is owed to: met by seed time OR ratio, as before migration 041.
_ECONOMIES = {"c411": TrackerEconomyConfig(target_ratio=1.0, min_seed_time=_FLOOR_S)}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real lazy acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


class FakeClient:
    """A torrent client answering ``get_by_hashes`` from a fixed list (or raising)."""

    def __init__(self, items: list[SimpleNamespace] | None = None, error: Exception | None = None) -> None:
        """Store the canned torrents and the optional error to raise.

        Args:
            items: Torrents the client holds.
            error: When set, ``get_by_hashes`` raises it.
        """
        self.items = items or []
        self.error = error
        self.calls: list[set[str]] = []

    def get_by_hashes(self, hashes: set[str]) -> list[SimpleNamespace]:
        """Record the call; raise the configured error or return the matching items."""
        self.calls.append(set(hashes))
        if self.error is not None:
            raise self.error
        return [i for i in self.items if i.hash in hashes]


def _item(info_hash: str, *, seeding_time_s: int | None, ratio: float = 0.0) -> SimpleNamespace:
    """Build a TorrentItem-shaped object with the fields the sweep reads."""
    return SimpleNamespace(hash=info_hash, seeding_time_s=seeding_time_s, ratio=ratio, error_code=None, **_WHOLE)


def _add(store: ConcreteAcquireStore, info_hash: str = "aaaa", *, path: str | None = None, added_at: int = _NOW) -> int:
    """Insert an open C411 obligation and return its id."""
    return store.seed.add(
        SeedObligation(
            info_hash=info_hash,
            source_tracker="c411",
            min_seed_time_s=_FLOOR_S,
            min_ratio=1.0,
            added_at=added_at,
            dispatched_path=path,
        )
    )


def _row(store: ConcreteAcquireStore, obligation_id: int) -> sqlite3.Row:
    """Read one seed_obligation row back."""
    conn = sqlite3.connect(store._db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM seed_obligation WHERE id = ?", (obligation_id,)).fetchone()  # type: ignore[no-any-return]
    finally:
        conn.close()


def _sweep(
    store: ConcreteAcquireStore,
    client: FakeClient,
    now: int = _NOW,
    rule: SeedRule = _RULE,
    bus: EventBus | None = None,
):
    """Run one sweep with the default confirmation delay."""
    return sweep_obligations(
        store,  # type: ignore[arg-type]
        client,  # type: ignore[arg-type]
        now=now,
        rule=rule,
        event_bus=bus or EventBus(),
        confirm_absent_after_s=_CONFIRM_S,
        scope=None,
        economies=_ECONOMIES,
    )


def _recording_bus() -> tuple[EventBus, list[Event]]:
    """Return a bus and the list every event emitted on it lands in."""
    bus = EventBus()
    seen: list[Event] = []
    bus.subscribe(SeedObligationSatisfied, seen.append)
    bus.subscribe(SeedObligationReleased, seen.append)
    return bus, seen


# -- 1, 2, 3: when an obligation is met --------------------------------------------------------


def test_present_torrent_seeded_past_the_floor_is_satisfied(store: ConcreteAcquireStore) -> None:
    """A torrent seeded for at least the floor gets ``satisfied_at == now``."""
    oid = _add(store)
    report = _sweep(store, FakeClient([_item("aaaa", seeding_time_s=_FLOOR_S)]))
    assert _row(store, oid)["satisfied_at"] == _NOW
    assert (report.open, report.satisfied, report.client_error) == (1, 1, False)


def test_under_the_floor_or_unknown_seeding_time_is_untouched(store: ConcreteAcquireStore) -> None:
    """Under the floor, or a ``None`` seeding time, writes nothing."""
    first, second = _add(store, "aaaa"), _add(store, "bbbb")
    client = FakeClient([_item("aaaa", seeding_time_s=_FLOOR_S - 1), _item("bbbb", seeding_time_s=None)])
    report = _sweep(store, client)
    assert _row(store, first)["satisfied_at"] is None
    assert _row(store, second)["satisfied_at"] is None
    assert report.satisfied == 0


@pytest.mark.parametrize(
    ("ratio", "count_ratio", "expected"),
    [(1.1, True, True), (1.05, True, False), (5.0, False, False)],
)
def test_ratio_arm_needs_the_margin_and_the_rule(
    store: ConcreteAcquireStore, ratio: float, count_ratio: bool, expected: bool
) -> None:
    """Ratio over ``min_ratio + margin`` with time under the floor satisfies iff ``count_ratio``."""
    oid = _add(store)
    rule = SeedRule(count_ratio=count_ratio, grace_s=0, ratio_margin=0.1)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=10, ratio=ratio)]), rule=rule)
    assert (_row(store, oid)["satisfied_at"] == _NOW) is expected


def test_judge_is_pure_and_reads_the_snapshot_floors() -> None:
    """``judge`` compares seeded seconds to the floor, ``None`` is never met."""
    ob = SeedObligation("aaaa", "c411", _FLOOR_S, 1.0, _NOW)
    assert judge(ob, None, figures=Figures(0.0, _FLOOR_S), margins=_RULE).met
    assert not judge(ob, None, figures=Figures(0.0, None), margins=_RULE).met
    assert not judge(ob, None, figures=Figures(0.0, _FLOOR_S - 1), margins=SeedRule(False, 0, 0.1)).met


def test_default_rule_ratio_margin_is_pinned(store: ConcreteAcquireStore) -> None:
    """With ``DEFAULT_SEED_RULE`` itself, ratio 1.05 is not met and 1.1 is (floor 1.0 + 0.1 margin)."""
    under, over = _add(store, "aaaa"), _add(store, "bbbb")
    client = FakeClient([_item("aaaa", seeding_time_s=10, ratio=1.05), _item("bbbb", seeding_time_s=10, ratio=1.1)])
    _sweep(store, client, rule=DEFAULT_SEED_RULE)
    assert _row(store, under)["satisfied_at"] is None
    assert _row(store, over)["satisfied_at"] == _NOW


# -- 4: absence is confirmed before a release ------------------------------------------------


def test_absent_torrent_is_released_only_after_the_confirmation_delay(store: ConcreteAcquireStore) -> None:
    """First absence marks ``absent_since``; the release needs 1 800 s more."""
    oid = _add(store)
    empty = FakeClient([])
    first = _sweep(store, empty, now=_NOW)
    assert (_row(store, oid)["absent_since"], _row(store, oid)["released_at"]) == (_NOW, None)
    assert first.marked_absent == 1

    _sweep(store, empty, now=_NOW + 60)
    assert _row(store, oid)["released_at"] is None

    last = _sweep(store, empty, now=_NOW + _CONFIRM_S)
    assert _row(store, oid)["released_at"] == _NOW + _CONFIRM_S
    assert last.released == 1


def test_a_torrent_seen_again_clears_the_absence(store: ConcreteAcquireStore) -> None:
    """A torrent that comes back before the delay resets ``absent_since``."""
    oid = _add(store)
    _sweep(store, FakeClient([]), now=_NOW)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=5)]), now=_NOW + 60)
    assert _row(store, oid)["absent_since"] is None
    _sweep(store, FakeClient([]), now=_NOW + _CONFIRM_S + 60)
    assert _row(store, oid)["released_at"] is None  # absence restarts at this pass


def test_hash_case_does_not_make_a_torrent_absent(store: ConcreteAcquireStore) -> None:
    """The client's lowercase hash matches an upper-case stored hash."""
    oid = _add(store, "AAAA")
    client = FakeClient([_item("aaaa", seeding_time_s=_FLOOR_S)])
    _sweep(store, client)
    assert client.calls == [{"aaaa"}]
    assert _row(store, oid)["satisfied_at"] == _NOW


def test_a_satisfied_obligation_whose_torrent_leaves_is_released(store: ConcreteAcquireStore) -> None:
    """Released means gone, met or not: a satisfied row is released after the confirmed absence, once."""
    oid = _add(store)
    assert store.seed.mark_satisfied(oid, 10) == 1
    bus, seen = _recording_bus()
    empty = FakeClient([])
    _sweep(store, empty, now=_NOW, bus=bus)
    assert (_row(store, oid)["absent_since"], _row(store, oid)["released_at"]) == (_NOW, None)
    _sweep(store, empty, now=_NOW + _CONFIRM_S, bus=bus)
    row = _row(store, oid)
    assert (row["satisfied_at"], row["released_at"]) == (10, _NOW + _CONFIRM_S)
    assert [(type(e), e.info_hash) for e in seen] == [(SeedObligationReleased, "aaaa")]  # type: ignore[attr-defined]


def test_a_satisfied_obligation_seen_again_is_neither_restamped_nor_announced(store: ConcreteAcquireStore) -> None:
    """A present satisfied row keeps its stamp, clears a pending absence and emits no second Satisfied."""
    oid = _add(store)
    assert store.seed.mark_satisfied(oid, 10) == 1
    bus, seen = _recording_bus()
    _sweep(store, FakeClient([]), now=_NOW, bus=bus)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=_FLOOR_S)]), now=_NOW + 60, bus=bus)
    row = _row(store, oid)
    assert (row["satisfied_at"], row["absent_since"], row["released_at"]) == (10, None, None)
    assert seen == []


class _ZeroWriteSeed:
    """The real seed store for reads, every write reporting that no row changed."""

    def __init__(self, real: object) -> None:
        """Wrap *real*.

        Args:
            real: The real seed sub-store the reads go to.
        """
        self._real = real

    def __getattr__(self, name: str) -> object:
        """Delegate reads to the real store."""
        return getattr(self._real, name)

    def mark_satisfied(self, obligation_id: int, satisfied_at: int, by: str | None = None) -> int:
        """Pretend the row was already closed."""
        return 0

    def release(self, obligation_id: int, released_at: int, by: str) -> int:
        """Pretend the row was already closed."""
        return 0


def test_a_write_that_changed_nothing_emits_and_counts_nothing(store: ConcreteAcquireStore) -> None:
    """When ``mark_satisfied`` / ``release`` report 0 rows, no event and no count."""
    _add(store, "aaaa")
    _add(store, "bbbb")
    fake_store = SimpleNamespace(seed=_ZeroWriteSeed(store.seed), watch=store.watch)
    bus, seen = _recording_bus()
    client = FakeClient([_item("aaaa", seeding_time_s=_FLOOR_S)])
    first = sweep_obligations(
        fake_store,
        client,
        now=_NOW,
        rule=_RULE,
        event_bus=bus,
        confirm_absent_after_s=_CONFIRM_S,  # type: ignore[arg-type]
        scope=None,
        economies=_ECONOMIES,
    )
    last = sweep_obligations(
        fake_store,
        client,
        now=_NOW + _CONFIRM_S,
        rule=_RULE,
        event_bus=bus,
        confirm_absent_after_s=_CONFIRM_S,  # type: ignore[arg-type]
        scope=None,
        economies=_ECONOMIES,
    )
    assert (first.satisfied, last.released) == (0, 0)
    assert seen == []


# -- events: one per write, none without a write ---------------------------------------------


def test_each_satisfied_write_emits_one_event(store: ConcreteAcquireStore) -> None:
    """A satisfied write emits ``SeedObligationSatisfied``; a second sweep (no write) emits nothing."""
    _add(store)
    bus, seen = _recording_bus()
    client = FakeClient([_item("aaaa", seeding_time_s=_FLOOR_S)])
    _sweep(store, client, bus=bus)
    _sweep(store, client, now=_NOW + 60, bus=bus)
    assert [(type(e), e.info_hash, e.source_tracker) for e in seen] == [  # type: ignore[attr-defined]
        (SeedObligationSatisfied, "aaaa", "c411")
    ]


def test_each_released_write_emits_one_event_and_only_then(store: ConcreteAcquireStore) -> None:
    """A release emits ``SeedObligationReleased``; the first absence and the delay emit nothing."""
    _add(store)
    bus, seen = _recording_bus()
    _sweep(store, FakeClient([]), now=_NOW, bus=bus)
    _sweep(store, FakeClient([]), now=_NOW + 60, bus=bus)
    assert seen == []
    _sweep(store, FakeClient([]), now=_NOW + _CONFIRM_S, bus=bus)
    assert [(type(e), e.info_hash) for e in seen] == [(SeedObligationReleased, "aaaa")]  # type: ignore[attr-defined]


def test_client_error_emits_nothing(store: ConcreteAcquireStore) -> None:
    """A failed pass writes nothing and announces nothing."""
    _add(store)
    bus, seen = _recording_bus()
    _sweep(store, FakeClient(error=RuntimeError("down")), bus=bus)
    assert seen == []


# -- 5, 6: fail-soft and guards --------------------------------------------------------------


def test_client_error_writes_nothing(store: ConcreteAcquireStore) -> None:
    """A client failure ends the pass with no row changed."""
    oid = _add(store)
    report = _sweep(store, FakeClient(error=RuntimeError("down")))
    row = _row(store, oid)
    assert (row["satisfied_at"], row["absent_since"], row["released_at"]) == (None, None, None)
    assert report.client_error is True


def test_nothing_open_makes_no_client_call(store: ConcreteAcquireStore) -> None:
    """With no open obligation the client is not asked."""
    client = FakeClient([])
    report = _sweep(store, client)
    assert client.calls == []
    assert (report.open, report.satisfied, report.marked_absent, report.released) == (0, 0, 0, 0)


def test_satisfied_and_released_rows_are_never_rewritten(store: ConcreteAcquireStore) -> None:
    """The guards make a second write on a closed row a no-op."""
    oid = _add(store)
    assert store.seed.mark_satisfied(oid, 10) == 1
    assert store.seed.mark_satisfied(oid, 20) == 0
    assert store.seed.release(oid, 30, "goneFromClient") == 1
    assert store.seed.release(oid, 40, "goneFromClient") == 0
    assert store.seed.mark_satisfied(oid, 50) == 0
    assert store.seed.mark_absent(oid, 60) == 0
    row = _row(store, oid)
    assert (row["satisfied_at"], row["released_at"], row["absent_since"]) == (10, 30, None)
    assert store.seed.list_unreleased() == []


# -- 7: the production consequence -----------------------------------------------------------


def test_a_confirmed_release_lets_the_delete_authority_allow_the_path(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The authority VETOes a seeding path, still VETOes after one absence, ALLOWs after the release."""
    media = tmp_path / "library" / "Movie (2020)"
    media.mkdir(parents=True)
    (media / "movie.mkv").write_bytes(b"x")
    # An obligation recorded just now: the live clock of may_delete says « unmet ».
    import time

    _add(store, path=str(media / "movie.mkv"), added_at=int(time.time()))
    authority = DeleteAuthority(store=store, event_bus=EventBus())

    assert authority.may_delete(media) is not ALLOW

    _sweep(store, FakeClient([]), now=_NOW)  # first absence: not released yet
    assert authority.may_delete(media) is not ALLOW

    _sweep(store, FakeClient([]), now=_NOW + _CONFIRM_S)  # confirmed
    assert authority.may_delete(media) is ALLOW


# -- 8: the migration ------------------------------------------------------------------------


# -- scoped client: an obligation whose torrent sits in another category is not ours to judge ------

_SCOPE = TorrentScope(category="tm-dev", download_root=Path("/srv/tm-dev"))


def _filed_item(info_hash: str, category: str, *, seeding_time_s: int | None) -> SimpleNamespace:
    """Build a TorrentItem-shaped object filed under *category*."""
    item = _item(info_hash, seeding_time_s=seeding_time_s)
    item.category = category
    return item


def _scoped_sweep(store: ConcreteAcquireStore, client: FakeClient, now: int = _NOW):
    """Run one sweep under :data:`_SCOPE`."""
    return sweep_obligations(
        store,  # type: ignore[arg-type]
        client,  # type: ignore[arg-type]
        now=now,
        rule=_RULE,
        event_bus=EventBus(),
        confirm_absent_after_s=_CONFIRM_S,
        scope=_SCOPE,
        economies=_ECONOMIES,
    )


def test_scoped_sweep_leaves_an_obligation_held_in_another_category_alone(store: ConcreteAcquireStore) -> None:
    """A foreign torrent past the floor is not satisfied, marked absent nor, later, released."""
    oid = _add(store)
    client = FakeClient([_filed_item("aaaa", "prod", seeding_time_s=_FLOOR_S)])

    _scoped_sweep(store, client, now=_NOW)
    _scoped_sweep(store, client, now=_NOW + _CONFIRM_S + 1)

    row = _row(store, oid)
    assert (row["satisfied_at"], row["absent_since"], row["released_at"]) == (None, None, None)


def test_scoped_sweep_still_settles_an_obligation_in_its_own_category(store: ConcreteAcquireStore) -> None:
    """A torrent of the scope's category past the floor is satisfied as without a scope."""
    oid = _add(store)

    report = _scoped_sweep(store, FakeClient([_filed_item("aaaa", "tm-dev", seeding_time_s=_FLOOR_S)]))

    assert _row(store, oid)["satisfied_at"] == _NOW
    assert report.satisfied == 1


def test_unscoped_sweep_ignores_the_category(store: ConcreteAcquireStore) -> None:
    """Without a scope a torrent of any category settles its obligation."""
    oid = _add(store)

    _sweep(store, FakeClient([_filed_item("aaaa", "prod", seeding_time_s=_FLOOR_S)]))

    assert _row(store, oid)["satisfied_at"] == _NOW


# -- K5 P2: the sweep says why (satisfied_by / released_by / observed_*) -----------------------


def test_the_seed_time_arm_says_seed_time(store: ConcreteAcquireStore) -> None:
    """A torrent past the seed-time floor, ratio under its floor, is satisfied ``by seedTime``."""
    oid = _add(store)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=_FLOOR_S, ratio=0.2)]))
    assert _row(store, oid)["satisfied_by"] == "seedTime"


def test_the_ratio_arm_alone_says_ratio(store: ConcreteAcquireStore) -> None:
    """A torrent under the seed-time floor whose ratio clears floor plus margin is satisfied ``by ratio``."""
    oid = _add(store)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=10, ratio=1.1)]))
    row = _row(store, oid)
    assert (row["satisfied_at"], row["satisfied_by"]) == (_NOW, "ratio")


def test_both_arms_met_says_seed_time(store: ConcreteAcquireStore) -> None:
    """When both arms hold, seed time is judged first and is the reason given."""
    oid = _add(store)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=_FLOOR_S, ratio=5.0)]))
    assert _row(store, oid)["satisfied_by"] == "seedTime"


def test_judge_names_the_arm_and_met_follows_it() -> None:
    """``judge`` names the arm, ``None`` when unmet; ``met`` is ``by is not None`` on live figures."""
    ob = SeedObligation(info_hash="aaaa", source_tracker="c411", min_seed_time_s=_FLOOR_S, min_ratio=1.0, added_at=_NOW)
    cases = [
        (Figures(9.0, _FLOOR_S), _RULE, "seedTime"),
        (Figures(1.1, 1), _RULE, "ratio"),
        (Figures(1.1, None), _RULE, "ratio"),
        (Figures(1.05, 1), _RULE, None),
        (Figures(9.0, 1), SeedRule(False, 0, 0.1), None),
    ]
    for figures, rule, expected in cases:
        verdict = judge(ob, None, figures=figures, margins=rule)
        assert verdict.by == expected
        assert verdict.met is (expected is not None)


def test_a_confirmed_absence_says_gone_from_client(store: ConcreteAcquireStore) -> None:
    """The release after the confirmation delay writes ``released_by = goneFromClient``."""
    oid = _add(store)
    _sweep(store, FakeClient([]), now=_NOW)
    assert _row(store, oid)["released_by"] is None
    _sweep(store, FakeClient([]), now=_NOW + _CONFIRM_S)
    row = _row(store, oid)
    assert (row["released_at"], row["released_by"]) == (_NOW + _CONFIRM_S, "goneFromClient")


def test_a_present_torrents_figures_are_written_each_pass(store: ConcreteAcquireStore) -> None:
    """Every pass over a present torrent overwrites ``observed_*``, met or not."""
    oid = _add(store)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=100, ratio=0.4)]))
    row = _row(store, oid)
    assert (row["observed_ratio"], row["observed_seed_time_s"], row["observed_at"]) == (0.4, 100, _NOW)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=700, ratio=0.6)]), now=_NOW + 60)
    row = _row(store, oid)
    assert (row["observed_ratio"], row["observed_seed_time_s"], row["observed_at"]) == (0.6, 700, _NOW + 60)
    assert row["satisfied_at"] is None


def test_an_absent_torrent_keeps_its_last_figures(store: ConcreteAcquireStore) -> None:
    """A torrent that left the client is not read: its last figures stay, and the release keeps them."""
    oid = _add(store)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=100, ratio=0.4)]))
    _sweep(store, FakeClient([]), now=_NOW + 60)
    _sweep(store, FakeClient([]), now=_NOW + 60 + _CONFIRM_S)
    row = _row(store, oid)
    assert (row["observed_ratio"], row["observed_seed_time_s"], row["observed_at"]) == (0.4, 100, _NOW)
    assert row["released_by"] == "goneFromClient"


def test_the_events_carry_the_reason(store: ConcreteAcquireStore) -> None:
    """``SeedObligationSatisfied.satisfied_by`` and ``SeedObligationReleased.released_by`` say why."""
    _add(store, "aaaa")
    _add(store, "bbbb")
    bus, seen = _recording_bus()
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=1, ratio=1.1)]), bus=bus)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=1, ratio=1.1)]), now=_NOW + 60, bus=bus)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=1, ratio=1.1)]), now=_NOW + 60 + _CONFIRM_S, bus=bus)
    reasons = [
        (type(e).__name__, e.info_hash, getattr(e, "satisfied_by", None) or getattr(e, "released_by", None))
        for e in seen
    ]
    assert reasons == [
        ("SeedObligationSatisfied", "aaaa", "ratio"),
        ("SeedObligationReleased", "bbbb", "goneFromClient"),
    ]


def test_the_event_reason_defaults_to_none() -> None:
    """The new fields are additive: an event built without them still works."""
    assert SeedObligationSatisfied(info_hash="a", source_tracker="c411").satisfied_by is None
    assert SeedObligationReleased(info_hash="a", source_tracker="c411").released_by is None


# -- K6 P5: an entry removed outside the application stops its cross-seed pair (O-1 A) -----------

_ORIGIN = "ssss"


def _active_pair(store: ConcreteAcquireStore, entry_hash: str = "aaaa", tracker: str = "v3x") -> None:
    """Write an active pair whose cross-seed is *entry_hash*."""
    store.cross_seed_pairs.write_outcome(_ORIGIN, tracker, state="active", at=_NOW, via="search", entry_hash=entry_hash)


def _pair(store: ConcreteAcquireStore, tracker: str = "v3x") -> tuple[str | None, str | None, float | None, bool]:
    """Read one pair's state, stop cause, stop date and exclusion."""
    pair = store.cross_seed_pairs.get(_ORIGIN, tracker)
    assert pair is not None
    return pair.state, pair.stop_cause, pair.stopped_at, store.cross_seed_pairs.is_excluded(_ORIGIN, tracker, ())


def test_an_entry_confirmed_gone_stops_its_pair_and_excludes_it(store: ConcreteAcquireStore) -> None:
    """Absent for 29 minutes the pair still runs; at 31 minutes it is stopped ``gone`` and excluded."""
    _add(store)
    _active_pair(store)
    _sweep(store, FakeClient([]), now=_NOW)
    _sweep(store, FakeClient([]), now=_NOW + 29 * 60)
    assert _pair(store) == ("active", None, None, False)

    _sweep(store, FakeClient([]), now=_NOW + 31 * 60)

    assert _pair(store) == ("stopped", "gone", _NOW + 31 * 60, True)


def test_a_release_leaves_the_pair_of_another_entry_running(store: ConcreteAcquireStore) -> None:
    """Only the pair naming the gone entry stops."""
    _add(store, "aaaa")
    _active_pair(store, "aaaa", "v3x")
    _active_pair(store, "bbbb", "draupnirr")
    client = FakeClient([_item("bbbb", seeding_time_s=5)])

    _sweep(store, client, now=_NOW)
    _sweep(store, client, now=_NOW + _CONFIRM_S)

    assert _pair(store, "v3x")[:2] == ("stopped", "gone")
    assert _pair(store, "draupnirr") == ("active", None, None, False)


def test_a_client_error_stops_no_pair(store: ConcreteAcquireStore) -> None:
    """A pass the client failed writes nothing, however long the entry was already absent."""
    _add(store)
    _active_pair(store)
    _sweep(store, FakeClient([]), now=_NOW)

    _sweep(store, FakeClient(error=RuntimeError("down")), now=_NOW + 31 * 60)

    assert _pair(store) == ("active", None, None, False)


def test_a_scoped_sweep_stops_no_pair_of_another_category(store: ConcreteAcquireStore) -> None:
    """Under a scope, an entry filed in another category is not ours to call gone."""
    _add(store)
    _active_pair(store)
    client = FakeClient([_filed_item("aaaa", "prod", seeding_time_s=5)])

    _scoped_sweep(store, client, now=_NOW)
    _scoped_sweep(store, client, now=_NOW + _CONFIRM_S + 1)

    assert _pair(store) == ("active", None, None, False)


def test_a_pair_store_fault_does_not_keep_the_obligation_open(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pair table failing is logged: the release is written and announced all the same."""

    def _locked(entry_hash: str) -> list[object]:
        raise sqlite3.OperationalError("database is locked")

    oid = _add(store)
    monkeypatch.setattr(store.cross_seed_pairs, "by_entry", _locked)
    bus, seen = _recording_bus()

    _sweep(store, FakeClient([]), now=_NOW, bus=bus)
    report = _sweep(store, FakeClient([]), now=_NOW + _CONFIRM_S, bus=bus)

    assert _row(store, oid)["released_at"] == _NOW + _CONFIRM_S
    assert report.released == 1
    assert [type(e) for e in seen] == [SeedObligationReleased]


# -- K6 P5: a running pair whose entry has no open obligation keeps its own absence clock ---------


def _absent_since(store: ConcreteAcquireStore, tracker: str = "v3x") -> float | None:
    """Read one pair's own absence mark."""
    pair = store.cross_seed_pairs.get(_ORIGIN, tracker)
    assert pair is not None
    return pair.absent_since


def test_a_pair_without_an_obligation_waits_the_same_30_minutes(store: ConcreteAcquireStore) -> None:
    """No open obligation: the pair is still looked up, running at 29 minutes, ``gone`` and excluded at 31."""
    _active_pair(store)
    empty = FakeClient([])
    _sweep(store, empty, now=_NOW)
    _sweep(store, empty, now=_NOW + 29 * 60)
    assert (_pair(store), _absent_since(store)) == (("active", None, None, False), _NOW)

    _sweep(store, empty, now=_NOW + 31 * 60)

    assert (_pair(store), _absent_since(store)) == (("stopped", "gone", _NOW + 31 * 60, True), None)
    assert empty.calls == [{"aaaa"}] * 3


def test_a_pair_entry_seen_again_restarts_the_clock(store: ConcreteAcquireStore) -> None:
    """A return clears the mark; a later absence waits 30 minutes from its own first pass."""
    _active_pair(store)
    _sweep(store, FakeClient([]), now=_NOW)
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=5)]), now=_NOW + 10 * 60)
    assert _absent_since(store) is None

    _sweep(store, FakeClient([]), now=_NOW + 31 * 60)

    assert (_pair(store), _absent_since(store)) == (("active", None, None, False), _NOW + 31 * 60)


def test_an_entry_with_an_open_obligation_has_one_clock(store: ConcreteAcquireStore) -> None:
    """The obligation's clock confirms the absence: the pair marks none, and drops one it had."""
    _active_pair(store)
    _sweep(store, FakeClient([]), now=_NOW)
    oid = _add(store)

    _sweep(store, FakeClient([]), now=_NOW + 31 * 60)

    assert _row(store, oid)["absent_since"] == _NOW + 31 * 60
    assert (_pair(store), _absent_since(store)) == (("active", None, None, False), None)


def test_a_client_error_leaves_a_pair_without_an_obligation_alone(store: ConcreteAcquireStore) -> None:
    """A failed pass neither marks nor stops."""
    _active_pair(store)
    report = _sweep(store, FakeClient(error=RuntimeError("down")))
    assert report.client_error is True
    assert _absent_since(store) is None

    _sweep(store, FakeClient([]), now=_NOW)
    _sweep(store, FakeClient(error=RuntimeError("down")), now=_NOW + 31 * 60)

    assert (_pair(store), _absent_since(store)) == (("active", None, None, False), _NOW)


def test_a_scoped_sweep_neither_marks_nor_stops_a_foreign_pair_entry(store: ConcreteAcquireStore) -> None:
    """An entry held in another category is not absent."""
    _active_pair(store)
    client = FakeClient([_filed_item("aaaa", "prod", seeding_time_s=5)])

    _scoped_sweep(store, client, now=_NOW)
    _scoped_sweep(store, client, now=_NOW + _CONFIRM_S + 1)

    assert (_pair(store), _absent_since(store)) == (("active", None, None, False), None)


def test_unreadable_pairs_do_not_stop_the_obligations_pass(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pair table failing is logged: the obligations are settled all the same."""

    def _locked() -> list[object]:
        raise sqlite3.OperationalError("database is locked")

    oid = _add(store)
    monkeypatch.setattr(store.cross_seed_pairs, "all", _locked)

    report = _sweep(store, FakeClient([_item("aaaa", seeding_time_s=_FLOOR_S)]))

    assert (report.satisfied, _row(store, oid)["satisfied_at"]) == (1, _NOW)


@pytest.mark.parametrize("category", ["tm-preprod", "tm-dev", "tm-dev/shows"])
def test_production_sweep_never_judges_a_sandbox_torrent(store: ConcreteAcquireStore, category: str) -> None:
    """A sandbox's torrent past the floor is not satisfied, marked absent nor, later, released."""
    oid = _add(store)
    client = FakeClient([_filed_item("aaaa", category, seeding_time_s=_FLOOR_S)])
    production = ProductionScope(sandbox_categories=("tm-preprod", "tm-dev"))

    for now in (_NOW, _NOW + _CONFIRM_S + 1):
        sweep_obligations(
            store,  # type: ignore[arg-type]
            client,  # type: ignore[arg-type]
            now=now,
            rule=_RULE,
            event_bus=EventBus(),
            confirm_absent_after_s=_CONFIRM_S,
            scope=production,
            economies=_ECONOMIES,
        )

    row = _row(store, oid)
    assert (row["satisfied_at"], row["absent_since"], row["released_at"]) == (None, None, None)


def test_production_sweep_settles_a_torrent_outside_the_sandboxes(store: ConcreteAcquireStore) -> None:
    """An uncategorised torrent is production's: its obligation is settled."""
    oid = _add(store)

    sweep_obligations(
        store,  # type: ignore[arg-type]
        FakeClient([_filed_item("aaaa", "", seeding_time_s=_FLOOR_S)]),  # type: ignore[arg-type]
        now=_NOW,
        rule=_RULE,
        event_bus=EventBus(),
        scope=ProductionScope(sandbox_categories=("tm-preprod", "tm-dev")),
        economies=_ECONOMIES,
    )

    assert _row(store, oid)["satisfied_at"] == _NOW


# -- A torrent confirmed gone while its obligation was owed: the obligation was broken -------------------------


def _breach_bus() -> tuple[EventBus, list[Event]]:
    """Return a bus and the list its breaches and releases land in, in their order."""
    bus = EventBus()
    seen: list[Event] = []
    bus.subscribe(SeedObligationBreached, seen.append)
    bus.subscribe(SeedObligationReleased, seen.append)
    return bus, seen


def _confirm_gone(store: ConcreteAcquireStore, bus: EventBus, *, seen_seeding_s: int | None = 3600) -> None:
    """Run the passes that see a torrent seed, then gone, then confirm it gone.

    Args:
        store: The acquire store.
        bus: The bus the passes emit on.
        seen_seeding_s: The seed time a first pass reads of the torrent (under the floor); ``None`` runs no
            such pass: the torrent leaves before any pass held it.
    """
    if seen_seeding_s is not None:
        _sweep(store, FakeClient([_item("aaaa", seeding_time_s=seen_seeding_s)]), now=_NOW - 60, bus=bus)
    empty = FakeClient([])
    _sweep(store, empty, now=_NOW, bus=bus)
    _sweep(store, empty, now=_NOW + _CONFIRM_S, bus=bus)


def test_a_torrent_confirmed_gone_while_owed_is_stamped_broken_and_announced(store: ConcreteAcquireStore) -> None:
    """The torrent left the client before its seeding was done: the row says broken, before it says released."""
    oid = _add(store)
    bus, seen = _breach_bus()

    _confirm_gone(store, bus)

    row = _row(store, oid)
    assert (row["breached_at"], row["released_at"]) == (_NOW + _CONFIRM_S, _NOW + _CONFIRM_S)
    assert [type(event) for event in seen] == [SeedObligationBreached, SeedObligationReleased]
    assert isinstance(seen[0], SeedObligationBreached) and seen[0].cause == "goneFromClient"


def test_a_torrent_confirmed_gone_with_unwritten_rules_is_never_stamped_broken(store: ConcreteAcquireStore) -> None:
    """Unknown stays unknown: a tracker that declares no rule is owed nothing anyone knows of."""
    oid = store.seed.add(
        SeedObligation(info_hash="aaaa", source_tracker="draupnirr", min_seed_time_s=0, min_ratio=0.0, added_at=_NOW)
    )
    bus, seen = _breach_bus()

    _confirm_gone(store, bus)

    row = _row(store, oid)
    assert (row["breached_at"], row["released_at"]) == (None, _NOW + _CONFIRM_S)
    assert [type(event) for event in seen] == [SeedObligationReleased]


@pytest.mark.parametrize("how", ["stamped", "wall_clock"])
def test_a_torrent_confirmed_gone_once_met_is_not_stamped_broken(store: ConcreteAcquireStore, how: str) -> None:
    """A met obligation owed nothing when the torrent left: by the sweep's stamp, or by the time elapsed."""
    oid = _add(store, added_at=_NOW - _FLOOR_S if how == "wall_clock" else _NOW)
    if how == "stamped":
        store.seed.mark_satisfied(oid, _NOW - 10, "seedTime")
    bus, _seen = _breach_bus()

    _confirm_gone(store, bus)

    row = _row(store, oid)
    assert (row["breached_at"], row["released_at"]) == (None, _NOW + _CONFIRM_S)


@pytest.mark.parametrize("seen_seeding_s", [None, 0])
def test_a_torrent_gone_before_it_was_ever_seen_seeding_is_not_stamped_broken(
    store: ConcreteAcquireStore, seen_seeding_s: int | None
) -> None:
    """No pass saw it seed (never held, or held while it downloaded): nothing says a tracker counts it broken."""
    oid = _add(store)
    bus, seen = _breach_bus()

    _confirm_gone(store, bus, seen_seeding_s=seen_seeding_s)

    row = _row(store, oid)
    assert (row["breached_at"], row["released_at"]) == (None, _NOW + _CONFIRM_S)
    assert [type(event) for event in seen] == [SeedObligationReleased]


def test_a_torrent_gone_after_its_met_stamp_stays_met_under_a_rule_tightened_since(
    store: ConcreteAcquireStore,
) -> None:
    """Met under the rule it was grabbed under: a floor raised afterwards never turns it into a broken one."""
    oid = store.seed.add(
        SeedObligation(info_hash="aaaa", source_tracker="c411", min_seed_time_s=3600, min_ratio=1.0, added_at=_NOW)
    )
    bus, seen = _breach_bus()
    # Seeded an hour: met under the row's written floor, stamped by this pass; today's floor is 72 h.
    _sweep(store, FakeClient([_item("aaaa", seeding_time_s=3600)]), now=_NOW - 60, bus=bus)
    store.seed.mark_satisfied(oid, _NOW - 60, "seedTime")

    _confirm_gone(store, bus, seen_seeding_s=None)

    row = _row(store, oid)
    assert row["satisfied_at"] == _NOW - 60
    assert (row["breached_at"], row["released_at"]) == (None, _NOW + _CONFIRM_S)
    assert [type(event) for event in seen] == [SeedObligationReleased]
