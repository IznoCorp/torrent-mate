"""The cross-seed pair store and the keys a title is excluded by."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire._ports import AcquireStore, CrossSeedPairSubStore
from personalscraper.acquire._title_keys import title_keys
from personalscraper.acquire.domain import CrossSeedPair
from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.core.identity import MediaRef


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A temporary acquire store.

    Args:
        tmp_path: Pytest's temporary directory.

    Yields:
        The store, closed afterwards.
    """
    acquire = ConcreteAcquireStore(tmp_path / "acquire.db")
    yield acquire
    acquire.close()


def _activate(store: ConcreteAcquireStore, source: str, tracker: str, entry: str, at: float = 100.0) -> None:
    """Write an active pair.

    Args:
        store: The store.
        source: The origin's hash.
        tracker: The other tracker.
        entry: The cross-seed's own entry.
        at: The injection's instant.
    """
    store.cross_seed_pairs.write_outcome(
        source, tracker, state="active", at=at, candidate="Some.Release", via="search", entry_hash=entry
    )


def test_the_store_satisfies_its_port(store: ConcreteAcquireStore) -> None:
    """``store.cross_seed_pairs`` is the port's implementation."""
    assert isinstance(store.cross_seed_pairs, CrossSeedPairSubStore)
    assert isinstance(store, AcquireStore)


def test_a_pair_with_no_row_is_none(store: ConcreteAcquireStore) -> None:
    """Nothing is stored for a pair never searched."""
    assert store.cross_seed_pairs.get("aa", "v3x") is None
    assert store.cross_seed_pairs.all() == []


def test_an_outcome_is_read_back_with_its_hashes_in_lower_case(store: ConcreteAcquireStore) -> None:
    """The row carries the outcome; a hash is found whatever the case it is asked in."""
    _activate(store, "AA", "v3x", "EE")

    expected = CrossSeedPair(
        source_hash="aa",
        tracker="v3x",
        state="active",
        candidate="Some.Release",
        via="search",
        at=100.0,
        entry_hash="ee",
    )
    assert store.cross_seed_pairs.get("Aa", "v3x") == expected
    assert store.cross_seed_pairs.by_entry("Ee") == [expected]


def test_a_new_outcome_replaces_the_whole_earlier_one(store: ConcreteAcquireStore) -> None:
    """The pair's state is its last attempt's: nothing of a stop or an entry survives it."""
    _activate(store, "aa", "v3x", "ee")
    store.cross_seed_pairs.stop("aa", "v3x", "removed", 200.0)

    store.cross_seed_pairs.write_outcome("aa", "v3x", state="error", reason="fetch_failed", at=300.0)

    assert store.cross_seed_pairs.get("aa", "v3x") == CrossSeedPair(
        source_hash="aa", tracker="v3x", state="error", reason="fetch_failed", at=300.0
    )


def test_the_pairs_are_listed_by_origin_by_tracker_and_whole(store: ConcreteAcquireStore) -> None:
    """Each list holds its own pairs and no other."""
    _activate(store, "aa", "v3x", "e1")
    _activate(store, "aa", "draupnirr", "e2")
    _activate(store, "bb", "v3x", "e3")
    pairs = store.cross_seed_pairs

    assert [(p.source_hash, p.tracker) for p in pairs.of_source("AA")] == [("aa", "draupnirr"), ("aa", "v3x")]
    assert [(p.source_hash, p.tracker) for p in pairs.of_tracker("v3x")] == [("aa", "v3x"), ("bb", "v3x")]
    assert [(p.source_hash, p.tracker) for p in pairs.all()] == [("aa", "draupnirr"), ("aa", "v3x"), ("bb", "v3x")]
    assert pairs.by_entry("none") == []


def test_a_second_attempt_is_refused_while_one_is_open(store: ConcreteAcquireStore) -> None:
    """``begin_attempt`` twice: the second answers false and the first is kept."""
    pairs = store.cross_seed_pairs

    assert pairs.begin_attempt("aa", "v3x", "C1", 10.0) is True
    assert pairs.begin_attempt("aa", "v3x", "c2", 11.0) is False

    assert pairs.open_attempts() == [CrossSeedPair(source_hash="aa", tracker="v3x", attempt_hash="c1", attempt_at=10.0)]


def test_an_attempt_over_an_active_pair_is_refused(store: ConcreteAcquireStore) -> None:
    """A second release of one tracker never takes the place of the entry the pair already names."""
    pairs = store.cross_seed_pairs
    _activate(store, "aa", "v3x", "e1")

    assert pairs.begin_attempt("AA", "v3x", "c2", 11.0) is False

    assert pairs.open_attempts() == []
    pair = pairs.get("aa", "v3x")
    assert pair is not None and (pair.state, pair.entry_hash) == ("active", "e1")


def test_one_candidate_is_attempted_by_one_pair_at_a_time(store: ConcreteAcquireStore) -> None:
    """Two origins of the same files never inject the same entry at once."""
    pairs = store.cross_seed_pairs

    assert pairs.begin_attempt("aa", "v3x", "c1", 10.0) is True
    assert pairs.begin_attempt("bb", "v3x", "C1", 11.0) is False
    assert pairs.get("bb", "v3x") is None


def test_a_rival_claim_waits_for_the_first_and_is_refused(tmp_path: Path) -> None:
    """The claim reads and writes under one writer lock: a second store cannot read between the two.

    The first claim is held uncommitted until the rival asks for the writer lock, so whatever the rival
    read before asking, it read without that claim. The timeouts only bound a failure.

    Args:
        tmp_path: Pytest's temporary directory.
    """
    first = ConcreteAcquireStore(tmp_path / "acquire.db")
    second = ConcreteAcquireStore(tmp_path / "acquire.db")
    first_pairs, second_pairs = first.cross_seed_pairs, second.cross_seed_pairs
    asked_for_the_lock = threading.Event()
    answers: list[bool] = []

    def _watch(statement: str) -> None:
        """Signal the rival's ``BEGIN IMMEDIATE``, traced before it waits for the lock.

        Args:
            statement: The SQL the rival's connection starts running.
        """
        if statement == "BEGIN IMMEDIATE":
            asked_for_the_lock.set()

    def _claim() -> None:
        """Claim the same pair with another candidate, from the second store."""
        answers.append(second_pairs.begin_attempt("aa", "v3x", "c2", 11.0))

    second._ensure_open().set_trace_callback(_watch)  # noqa: SLF001 — the statement is the observable
    rival = threading.Thread(target=_claim, daemon=True)
    try:
        with first.transaction():
            assert first_pairs.begin_attempt("aa", "v3x", "c1", 10.0) is True
            rival.start()
            assert asked_for_the_lock.wait(timeout=10)
        rival.join(timeout=10)

        assert answers == [False]
        assert first_pairs.open_attempts() == [
            CrossSeedPair(source_hash="aa", tracker="v3x", attempt_hash="c1", attempt_at=10.0)
        ]
    finally:
        if rival.is_alive():
            rival.join(timeout=10)
        first.close()
        second.close()


def test_clearing_an_attempt_leaves_no_row_where_there_was_none(store: ConcreteAcquireStore) -> None:
    """A pair that only ever had an attempt reads « not searched » again."""
    pairs = store.cross_seed_pairs
    pairs.begin_attempt("aa", "v3x", "c1", 10.0)

    pairs.clear_attempt("AA", "v3x")

    assert pairs.get("aa", "v3x") is None
    assert pairs.open_attempts() == []
    assert pairs.begin_attempt("aa", "v3x", "c1", 12.0) is True


def test_clearing_an_attempt_keeps_the_earlier_outcome(store: ConcreteAcquireStore) -> None:
    """The attempt goes; what the pair already said stays."""
    pairs = store.cross_seed_pairs
    pairs.write_outcome("aa", "v3x", state="noMatch", at=5.0)
    pairs.begin_attempt("aa", "v3x", "c1", 10.0)

    pairs.clear_attempt("aa", "v3x")

    assert pairs.get("aa", "v3x") == CrossSeedPair(source_hash="aa", tracker="v3x", state="noMatch", at=5.0)


def test_an_outcome_closes_the_attempt(store: ConcreteAcquireStore) -> None:
    """The attempt is cleared with the outcome."""
    pairs = store.cross_seed_pairs
    pairs.begin_attempt("aa", "v3x", "c1", 10.0)

    _activate(store, "aa", "v3x", "c1")

    assert pairs.open_attempts() == []


def test_a_stop_dates_the_pair_and_keeps_its_injection(store: ConcreteAcquireStore) -> None:
    """A stopped pair keeps the instant it was injected at and holds no entry."""
    _activate(store, "aa", "v3x", "ee")

    assert store.cross_seed_pairs.stop("AA", "v3x", "gone", 200.0) is True

    assert store.cross_seed_pairs.get("aa", "v3x") == CrossSeedPair(
        source_hash="aa",
        tracker="v3x",
        state="stopped",
        candidate="Some.Release",
        via="search",
        at=100.0,
        stopped_at=200.0,
        stop_cause="gone",
    )


def test_a_stop_ends_an_attempt_in_progress(store: ConcreteAcquireStore) -> None:
    """A pair excluded while its first check runs ends stopped."""
    pairs = store.cross_seed_pairs
    pairs.begin_attempt("aa", "v3x", "c1", 10.0)

    assert pairs.stop("aa", "v3x", "removed", 20.0) is True

    assert pairs.get("aa", "v3x") == CrossSeedPair(
        source_hash="aa", tracker="v3x", state="stopped", stopped_at=20.0, stop_cause="removed"
    )


def test_only_a_running_pair_is_stopped(store: ConcreteAcquireStore) -> None:
    """A second stop does not rewrite the first's cause, and a pair that never ran is not « stopped »."""
    pairs = store.cross_seed_pairs
    _activate(store, "aa", "v3x", "ee")
    pairs.stop("aa", "v3x", "removed", 200.0)
    pairs.write_outcome("bb", "v3x", state="noMatch", at=5.0)

    assert pairs.stop("aa", "v3x", "gone", 300.0) is False
    assert pairs.stop("bb", "v3x", "gone", 300.0) is False
    assert pairs.stop("cc", "v3x", "gone", 300.0) is False

    first = pairs.get("aa", "v3x")
    assert first is not None and (first.stop_cause, first.stopped_at) == ("removed", 200.0)


def test_the_keys_of_a_torrent_are_its_hash_and_one_per_known_id() -> None:
    """``hash:<hash>``, then ``<kind>:<provider>:<id>`` for each id known."""
    ref = MediaRef(tvdb_id=1, tmdb_id=2, imdb_id="tt0000003")

    assert title_keys("AA", "show", ref) == ("hash:aa", "show:tvdb:1", "show:tmdb:2", "show:imdb:tt0000003")
    assert title_keys("aa", "movie", MediaRef(tmdb_id=2)) == ("hash:aa", "movie:tmdb:2")


def test_an_unidentified_torrent_is_keyed_by_its_hash_alone() -> None:
    """Without an id, or without knowing what kind the id numbers, only the hash speaks."""
    assert title_keys("aa") == ("hash:aa",)
    assert title_keys("aa", "movie") == ("hash:aa",)
    assert title_keys("aa", None, MediaRef(tmdb_id=2)) == ("hash:aa",)


def test_a_pair_exclusion_holds_for_that_pair_alone_until_undone(store: ConcreteAcquireStore) -> None:
    """Another tracker and another origin stay searchable."""
    pairs = store.cross_seed_pairs
    pairs.exclude_pair("AA", "v3x")
    pairs.exclude_pair("aa", "v3x")

    assert pairs.is_excluded("aa", "v3x", title_keys("aa")) is True
    assert pairs.is_excluded("aa", "draupnirr", title_keys("aa")) is False
    assert pairs.is_excluded("bb", "v3x", title_keys("bb")) is False

    pairs.undo_pair("Aa", "v3x")

    assert pairs.is_excluded("aa", "v3x", title_keys("aa")) is False


@pytest.mark.parametrize("undone_through", ["first", "second"])
def test_a_title_excluded_through_one_hash_is_excluded_and_undone_for_another(
    store: ConcreteAcquireStore, undone_through: str
) -> None:
    """One shared provider id is enough, and one undo frees both releases, asked from either."""
    pairs = store.cross_seed_pairs
    first = title_keys("aa", "show", MediaRef(tvdb_id=1, tmdb_id=2))
    second = title_keys("bb", "show", MediaRef(tvdb_id=1))

    pairs.exclude_title(first)

    assert pairs.is_excluded("aa", "v3x", first) is True
    assert pairs.is_excluded("bb", "draupnirr", second) is True

    pairs.undo_title(first if undone_through == "first" else second)

    assert pairs.is_excluded("aa", "v3x", first) is False
    assert pairs.is_excluded("bb", "draupnirr", second) is False


def test_a_title_excluded_twice_is_undone_whole(store: ConcreteAcquireStore) -> None:
    """A second release excluded on top of the first leaves nothing behind after one undo."""
    pairs = store.cross_seed_pairs
    first = title_keys("aa", "show", MediaRef(tvdb_id=1))
    second = title_keys("bb", "show", MediaRef(tvdb_id=1, imdb_id="tt0000003"))
    pairs.exclude_title(first)
    pairs.exclude_title(second)

    pairs.undo_title(first)

    assert pairs.is_excluded("aa", "v3x", first) is False
    assert pairs.is_excluded("bb", "v3x", second) is False


def test_a_release_bridging_two_exclusions_makes_them_one(store: ConcreteAcquireStore) -> None:
    """Two exclusions that shared nothing are undone together once a third release holds both ids."""
    pairs = store.cross_seed_pairs
    by_tvdb = title_keys("aa", "show", MediaRef(tvdb_id=1))
    by_tmdb = title_keys("bb", "show", MediaRef(tmdb_id=2))
    by_both = title_keys("cc", "show", MediaRef(tvdb_id=1, tmdb_id=2))
    pairs.exclude_title(by_tvdb)
    pairs.exclude_title(by_tmdb)
    pairs.exclude_title(by_both)

    pairs.undo_title(by_tvdb)

    assert pairs.is_excluded("aa", "v3x", by_tvdb) is False
    assert pairs.is_excluded("bb", "v3x", by_tmdb) is False
    assert pairs.is_excluded("cc", "v3x", by_both) is False


def test_undoing_one_title_leaves_the_others_excluded(store: ConcreteAcquireStore) -> None:
    """Two titles excluded at the same instant of the clock stay two exclusions."""
    pairs = store.cross_seed_pairs
    one = title_keys("aa", "movie", MediaRef(tmdb_id=1))
    other = title_keys("bb", "movie", MediaRef(tmdb_id=2))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("time.time", lambda: 1000.0)
        pairs.exclude_title(one)
        pairs.exclude_title(other)

    pairs.undo_title(one)

    assert pairs.is_excluded("aa", "v3x", one) is False
    assert pairs.is_excluded("bb", "v3x", other) is True


def test_a_film_and_a_series_of_the_same_number_do_not_exclude_each_other(store: ConcreteAcquireStore) -> None:
    """TMDB numbers films and series apart."""
    pairs = store.cross_seed_pairs
    film = title_keys("aa", "movie", MediaRef(tmdb_id=42))
    series = title_keys("bb", "show", MediaRef(tmdb_id=42))

    pairs.exclude_title(film)

    assert pairs.is_excluded("bb", "v3x", series) is False
    assert pairs.is_excluded("aa", "v3x", film) is True


def test_a_pair_and_a_title_are_undone_apart(store: ConcreteAcquireStore) -> None:
    """Lifting the title keeps the pair's own cut."""
    pairs = store.cross_seed_pairs
    keys = title_keys("aa", "movie", MediaRef(tmdb_id=1))
    pairs.exclude_pair("aa", "v3x")
    pairs.exclude_title(keys)

    pairs.undo_title(keys)

    assert pairs.is_excluded("aa", "v3x", keys) is True
    assert pairs.is_excluded("aa", "draupnirr", keys) is False


def test_an_absence_is_marked_once_on_a_running_pair_and_cleared(store: ConcreteAcquireStore) -> None:
    """The first sighting of an absence stands; a return forgets it."""
    pairs = store.cross_seed_pairs
    _activate(store, "aa", "v3x", "ee")

    assert pairs.mark_absent("AA", "v3x", 200.0)
    assert not pairs.mark_absent("aa", "v3x", 300.0)
    marked = pairs.get("aa", "v3x")
    assert marked is not None and marked.absent_since == 200.0

    pairs.clear_absent("AA", "v3x")
    cleared = pairs.get("aa", "v3x")
    assert cleared is not None and cleared.absent_since is None


def test_a_new_outcome_forgets_the_absence(store: ConcreteAcquireStore) -> None:
    """The absence was the replaced entry's: the new one is not already half-way to gone."""
    pairs = store.cross_seed_pairs
    _activate(store, "aa", "v3x", "ee")
    pairs.mark_absent("aa", "v3x", 200.0)

    _activate(store, "aa", "v3x", "ff", at=300.0)

    replaced = pairs.get("aa", "v3x")
    assert replaced is not None and (replaced.entry_hash, replaced.absent_since) == ("ff", None)


def test_a_stopped_pair_keeps_no_absence_and_takes_none(store: ConcreteAcquireStore) -> None:
    """Stopping drops the mark, and nothing marks a pair that no longer runs."""
    pairs = store.cross_seed_pairs
    _activate(store, "aa", "v3x", "ee")
    pairs.mark_absent("aa", "v3x", 200.0)

    assert pairs.stop("aa", "v3x", "removed", 300.0)

    stopped = pairs.get("aa", "v3x")
    assert stopped is not None and stopped.absent_since is None
    assert not pairs.mark_absent("aa", "v3x", 400.0)


def test_an_upload_outcome_keeps_the_trackers_words_and_the_issue(store: ConcreteAcquireStore) -> None:
    """The two upload columns are read back, and the next outcome clears them."""
    store.cross_seed_pairs.write_outcome(
        "aa", "c411", state="error", reason="publish_failed", at=100.0, tracker_reason="Already uploaded"
    )
    store.cross_seed_pairs.write_outcome(
        "bb", "c411", state="error", reason="creation_failed", at=100.0, upload_issue="sheet_changed"
    )

    assert store.cross_seed_pairs.get("aa", "c411") == CrossSeedPair(
        source_hash="aa",
        tracker="c411",
        state="error",
        reason="publish_failed",
        at=100.0,
        tracker_reason="Already uploaded",
    )
    assert store.cross_seed_pairs.get("bb", "c411") == CrossSeedPair(
        source_hash="bb",
        tracker="c411",
        state="error",
        reason="creation_failed",
        at=100.0,
        upload_issue="sheet_changed",
    )

    store.cross_seed_pairs.write_outcome("bb", "c411", state="noMatch", at=200.0)

    assert store.cross_seed_pairs.get("bb", "c411") == CrossSeedPair(
        source_hash="bb", tracker="c411", state="noMatch", at=200.0
    )
