"""The carried write of a cross-seed search: its date kept, never an overwrite, never a pair."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.trackers.carried import carry_search
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.carried import CarriedAnswer

HASH = "b" * 40
SEARCHED_AT = 1_600_000_000.25


@pytest.fixture
def open_store(tmp_path: Path) -> Callable[[], ConcreteAcquireStore]:
    """A fresh handle on the test's acquire store per call.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The opener.
    """
    return lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))


def _rows(tmp_path: Path, table: str) -> list[tuple[object, ...]]:
    """Every row of a table of the test's store.

    Args:
        tmp_path: The test's temporary directory.
        table: The table.

    Returns:
        The rows.
    """
    conn = sqlite3.connect(tmp_path / "acquire.db")
    try:
        return conn.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608 — fixed names
    finally:
        conn.close()


def test_a_carried_search_keeps_its_date_and_makes_no_pair(
    tmp_path: Path, open_store: Callable[[], ConcreteAcquireStore]
) -> None:
    """The date is written as given, under the hash in lower case; no pair, no quota is counted."""
    assert carry_search(open_store, HASH.upper(), "c411", SEARCHED_AT) is CarriedAnswer.CARRIED

    assert _rows(tmp_path, "cross_seed_history") == [(HASH, "c411", SEARCHED_AT)]
    assert _rows(tmp_path, "cross_seed_pair") == []
    assert _rows(tmp_path, "cross_seed_quota") == []


def test_a_tracker_the_code_no_longer_knows_is_carried(
    tmp_path: Path, open_store: Callable[[], ConcreteAcquireStore]
) -> None:
    """The history is a date: no tracker is refused."""
    assert carry_search(open_store, HASH, "gonetracker", SEARCHED_AT) is CarriedAnswer.CARRIED
    assert _rows(tmp_path, "cross_seed_history") == [(HASH, "gonetracker", SEARCHED_AT)]


def test_a_search_carried_twice_is_already_there_and_another_date_differs(
    tmp_path: Path, open_store: Callable[[], ConcreteAcquireStore]
) -> None:
    """A second run writes nothing; v1's own date is kept."""
    carry_search(open_store, HASH, "c411", SEARCHED_AT)

    assert carry_search(open_store, HASH.upper(), "c411", SEARCHED_AT) is CarriedAnswer.ALREADY_THERE
    assert carry_search(open_store, HASH, "c411", SEARCHED_AT + 1) is CarriedAnswer.DIFFERS
    assert _rows(tmp_path, "cross_seed_history") == [(HASH, "c411", SEARCHED_AT)]


def test_two_searches_of_two_keys_are_both_carried(
    tmp_path: Path, open_store: Callable[[], ConcreteAcquireStore]
) -> None:
    """The hash and the tracker are both part of the key."""
    for info_hash, tracker in ((HASH, "c411"), (HASH, "tr4"), ("d" * 40, "c411")):
        assert carry_search(open_store, info_hash, tracker, SEARCHED_AT) is CarriedAnswer.CARRIED

    assert len(_rows(tmp_path, "cross_seed_history")) == 3


@pytest.mark.parametrize(
    ("info_hash", "tracker", "searched_at", "field"),
    [
        (" ", "c411", SEARCHED_AT, "infoHash"),
        (HASH, " ", SEARCHED_AT, "tracker"),
        (HASH, "c411", 0.0, "date"),
        (HASH, "c411", float("nan"), "date"),
    ],
)
def test_a_value_that_cannot_be_a_search_is_refused(
    tmp_path: Path,
    open_store: Callable[[], ConcreteAcquireStore],
    info_hash: str,
    tracker: str,
    searched_at: float,
    field: str,
) -> None:
    """The refusal names the field, as a route does, and nothing is written."""
    with pytest.raises(AppRefusal) as caught:
        carry_search(open_store, info_hash, tracker, searched_at)

    assert (caught.value.code, caught.value.params) == (RefusalCode.REQUEST_INVALID, {"fields": [field]})
    assert not (tmp_path / "acquire.db").exists()
