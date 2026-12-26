"""The carried write of a seed obligation: its dates kept, never an overwrite."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.trackers.carried import carry_obligation
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.carried import CarriedAnswer

TRACKERS = frozenset({"c411"})
HASH = "c" * 40
OWED = SeedObligation(
    info_hash=HASH,
    source_tracker="c411",
    min_seed_time_s=172_800,
    min_ratio=1.0,
    added_at=1_600_000_000,
    dispatched_path="/library/Invented (2020)",
)


@pytest.fixture
def open_store(tmp_path: Path) -> Callable[[], ConcreteAcquireStore]:
    """A fresh handle on the test's acquire store per call.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The opener.
    """
    return lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))


@pytest.fixture
def store(open_store: Callable[[], ConcreteAcquireStore]) -> Iterator[ConcreteAcquireStore]:
    """The handle the test reads through.

    Args:
        open_store: The opener.

    Yields:
        The store.
    """
    with closing(open_store()) as opened:
        yield opened


def _held(store: ConcreteAcquireStore) -> list[SeedObligation]:
    """Every obligation the store holds, without its row id.

    Args:
        store: The store.

    Returns:
        The obligations.
    """
    return [replace(record.obligation, id=None) for record in store.seed.list_records()]


def test_a_carried_obligation_keeps_its_dates(
    open_store: Callable[[], ConcreteAcquireStore], store: ConcreteAcquireStore
) -> None:
    """The floors, the added date and a met date are written as given."""
    met = replace(OWED, satisfied_at=1_600_500_000)

    assert carry_obligation(open_store, TRACKERS, met) is CarriedAnswer.CARRIED
    assert _held(store) == [met]


def test_an_obligation_carried_twice_is_already_there(
    open_store: Callable[[], ConcreteAcquireStore], store: ConcreteAcquireStore
) -> None:
    """A second run writes nothing, whatever the case of the hash."""
    carry_obligation(open_store, TRACKERS, OWED)

    answer = carry_obligation(open_store, TRACKERS, replace(OWED, info_hash=HASH.upper()))

    assert answer is CarriedAnswer.ALREADY_THERE
    assert _held(store) == [OWED]


@pytest.mark.parametrize(
    "other",
    [replace(OWED, source_tracker="draupnirr"), replace(OWED, info_hash="e" * 40)],
    ids=["same hash, another tracker", "same tracker, another hash"],
)
def test_two_obligations_are_two_lines(
    open_store: Callable[[], ConcreteAcquireStore], store: ConcreteAcquireStore, other: SeedObligation
) -> None:
    """The hash and the tracker together are the key: a debt is never taken for another."""
    both = TRACKERS | {"draupnirr"}
    carry_obligation(open_store, both, OWED)

    assert carry_obligation(open_store, both, other) is CarriedAnswer.CARRIED
    assert sorted(_held(store), key=repr) == sorted([OWED, other], key=repr)


def test_an_obligation_v1_judged_differs_and_is_left(
    open_store: Callable[[], ConcreteAcquireStore], store: ConcreteAcquireStore
) -> None:
    """What v1's sweep settled since is kept."""
    carry_obligation(open_store, TRACKERS, OWED)
    [record] = store.seed.list_records()
    store.seed.mark_satisfied(record.obligation.id or 0, 1_600_900_000)

    assert carry_obligation(open_store, TRACKERS, OWED) is CarriedAnswer.DIFFERS
    assert _held(store) == [replace(OWED, satisfied_at=1_600_900_000)]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"source_tracker": "gone-tracker"}, "tracker"),
        ({"info_hash": " "}, "infoHash"),
        ({"min_ratio": float("nan")}, "minimumRatio"),
    ],
)
def test_an_obligation_the_api_would_refuse_is_refused(
    open_store: Callable[[], ConcreteAcquireStore],
    store: ConcreteAcquireStore,
    changes: dict[str, object],
    field: str,
) -> None:
    """An unknown tracker, a blank hash or a ratio that is no number: nothing is written."""
    with pytest.raises(AppRefusal) as refused:
        carry_obligation(open_store, TRACKERS, replace(OWED, **changes))  # type: ignore[arg-type]

    assert refused.value.code is RefusalCode.REQUEST_INVALID
    assert refused.value.params["fields"] == [field]
    assert _held(store) == []


def test_a_tracker_with_no_client_is_unknown(
    open_store: Callable[[], ConcreteAcquireStore], store: ConcreteAcquireStore
) -> None:
    """A configured block of a tracker the code no longer speaks to is refused, as the roster lists none."""
    dead = replace(OWED, source_tracker="lacale")

    with pytest.raises(AppRefusal) as refused:
        carry_obligation(open_store, frozenset({"c411", "lacale"}), dead)

    assert refused.value.params["fields"] == ["tracker"]
    assert _held(store) == []


def test_a_hash_carried_in_capitals_is_stored_lower_case_and_takes_its_filed_path(
    open_store: Callable[[], ConcreteAcquireStore], store: ConcreteAcquireStore
) -> None:
    """Row 922: v0's letter case is not kept, and a path written in the other case reaches the row."""
    carry_obligation(open_store, TRACKERS, replace(OWED, info_hash=HASH.upper(), dispatched_path=None))

    assert [one.info_hash for one in _held(store)] == [HASH]
    assert store.seed.set_dispatched_path(HASH.upper(), "/library/Invented (2020)") == 1
    assert [one.dispatched_path for one in _held(store)] == ["/library/Invented (2020)"]


def test_a_row_stored_in_capitals_takes_the_path_asked_in_lower_case(store: ConcreteAcquireStore) -> None:
    """Row 922: the path write folds the case as the reads do; byte-exact, the row stayed path-less."""
    store.seed.add(replace(OWED, info_hash=HASH.upper(), dispatched_path=None))

    assert store.seed.set_dispatched_path(HASH, "/library/Invented (2020)") == 1
    assert [one.dispatched_path for one in _held(store)] == ["/library/Invented (2020)"]
