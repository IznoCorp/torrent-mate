"""The one quota and the one delay every cross-seed search claims (K6 DESIGN § 2.4).

A real store on ``tmp_path``, the fakes of :mod:`tests.integration.acquire.test_cross_seed_service`.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import pytest

from personalscraper.acquire.cross_seed import CrossSeedService
from personalscraper.acquire.domain import SearchClaim
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.tags import SEED_PURE
from tests.integration.acquire.test_cross_seed_pass import _CountingTracker, _scene, _torrent
from tests.integration.acquire.test_cross_seed_service import (
    _SOURCE_HASH,
    FakeTorrentClient,
    FakeTracker,
    _build_service,
    _source_item,
    make_config,
    make_registry,
)

pytestmark = pytest.mark.usefixtures("far_from_midnight")

_PER_DAY = 250
_DELAY = 30


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real store on ``tmp_path/acquire.db``, closed afterwards."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _counted(store: ConcreteAcquireStore) -> int:
    """Return today's ``cross_seed_quota.count``."""
    return _PER_DAY - store.cross_seed.daily_searches_remaining(_PER_DAY)


def _service(
    tmp_path: Path,
    store: ConcreteAcquireStore,
    *,
    torrents: int = 1,
    max_searches_per_day: int = _PER_DAY,
    sleep: Callable[[float], None] | None = None,
) -> tuple[CrossSeedService, FakeTorrentClient, _CountingTracker]:
    """Build a service over *torrents* c411 grabs and one other tracker that counts and offers nothing.

    Args:
        tmp_path: Pytest temporary directory.
        store: Real acquire store.
        torrents: How many completed torrents the client holds; the first is ``_SOURCE_HASH``.
        max_searches_per_day: The daily quota.
        sleep: What the service's sleeps are also told to.

    Returns:
        The service, its client and the other tracker.
    """
    hashes = [_SOURCE_HASH, *(str(index) * 40 for index in range(1, torrents))]
    items = [
        _source_item(info_hash=info_hash, name=f"Movie.{index}.2024", save_path=f"/data/Movie.{index}.2024")
        for index, info_hash in enumerate(hashes)
    ]
    client = FakeTorrentClient(completed=items)
    for item in items:
        client.seed_files(item.hash, [(f"{item.name}.mkv", 2_000_000_000)])
        client.seed_properties(item.hash, {"piece_size": 262144})
    other = _CountingTracker(provider="draupnirr", results=[])
    registry = make_registry({"c411": FakeTracker(provider="c411", results=[]), "draupnirr": other})
    config = make_config(tmp_path, max_searches_per_day=max_searches_per_day, min_delay_between_searches_s=_DELAY)
    return _build_service(config, store, client, registry, sleep=sleep), client, other


class TestClaimSearch:
    """``store.cross_seed.claim_search``: one transaction over the quota and the clock."""

    def test_two_stores_claiming_at_the_same_instant_one_goes_one_waits(self, tmp_path: Path) -> None:
        """Two processes share the clock: of two claims at one instant, one is told to wait."""
        config = AcquireConfig(db_path=tmp_path / "acquire.db")
        first = build_acquire_store(config)
        now = time.time()
        assert first.cross_seed.daily_searches_remaining(_PER_DAY) == _PER_DAY  # migrated before the race
        start = threading.Barrier(2)
        answers: list[SearchClaim] = []

        def claim() -> None:
            """Claim from a store of this thread's own."""
            own = build_acquire_store(config)
            try:
                sub_store = own.cross_seed
                start.wait(timeout=10)
                answers.append(sub_store.claim_search(_PER_DAY, _DELAY, now))
            finally:
                own.close()

        threads = [threading.Thread(target=claim) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        try:
            assert sorted(answers, key=lambda a: a.wait_s) == [SearchClaim(), SearchClaim(wait_s=_DELAY)]
            assert _counted(first) == 1
        finally:
            first.close()

    def test_the_wait_is_what_remains_of_the_delay(self, store: ConcreteAcquireStore) -> None:
        """A claim inside the delay waits the rest of it, rounded up; past it, the claim goes."""
        now = time.time()
        assert store.cross_seed.claim_search(_PER_DAY, _DELAY, now) == SearchClaim()
        assert store.cross_seed.claim_search(_PER_DAY, _DELAY, now + 10.5) == SearchClaim(wait_s=20)
        assert store.cross_seed.claim_search(_PER_DAY, _DELAY, now + _DELAY) == SearchClaim()

    def test_a_spent_quota_is_said_before_the_delay_and_counts_nothing(self, store: ConcreteAcquireStore) -> None:
        """With no unit left the claim is told so at once, not told to wait."""
        now = time.time()
        assert store.cross_seed.claim_search(1, _DELAY, now) == SearchClaim()
        assert store.cross_seed.claim_search(1, _DELAY, now + 1) == SearchClaim(spent=True)
        assert _counted(store) == 1

    def test_the_quota_opens_again_at_local_midnight(self, store: ConcreteAcquireStore) -> None:
        """The day is the local calendar day of the claim."""
        evening = datetime(2026, 12, 1, 23, 0, 0).timestamp()
        assert store.cross_seed.claim_search(1, _DELAY, evening) == SearchClaim()
        last_minute = datetime(2026, 12, 1, 23, 59, 59).timestamp()
        assert store.cross_seed.claim_search(1, _DELAY, last_minute) == SearchClaim(spent=True)
        after_midnight = datetime(2026, 12, 2, 0, 0, 1).timestamp()
        assert store.cross_seed.claim_search(1, _DELAY, after_midnight) == SearchClaim()


class TestEverySearchCounts:
    """``cross_seed_quota.count`` equals the searches sent, whoever asked."""

    @pytest.mark.parametrize("by_hand", [False, True], ids=["completion", "by_hand"])
    def test_one_search_counts_one(self, tmp_path: Path, store: ConcreteAcquireStore, by_hand: bool) -> None:
        """A completion's search and a hand search each cost one unit."""
        service, _, other = _service(tmp_path, store)
        service.check(_SOURCE_HASH, by_hand=by_hand)
        assert other.searches == 1
        assert _counted(store) == 1

    def test_three_trackers_count_one(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """One unit is one torrent's search, whatever the number of trackers."""
        offers = {name: [_torrent(name)] for name in ("draupnirr", "lacale", "torr9")}
        scene = _scene(tmp_path, store, offers)
        scene.service.check(_SOURCE_HASH)
        assert sum(scene.trackers[name].searches for name in offers) == 3
        assert _counted(store) == 1

    def test_a_skipped_torrent_counts_none(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Nothing is searched, so nothing is counted and the delay is not started."""
        service, client, other = _service(tmp_path, store)
        client._completed[0].tags = [SEED_PURE]
        assert service.check(_SOURCE_HASH).skip_reason == "seed_pure"
        assert other.searches == 0
        assert _counted(store) == 0
        assert store.cross_seed.claim_search(_PER_DAY, _DELAY, time.time()) == SearchClaim()

    def test_a_sweep_counts_each_torrent_once(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The sweep counts nothing of its own on top of its checks."""
        service, _, other = _service(tmp_path, store, torrents=3)
        service.sweep()
        assert other.searches == 3
        assert _counted(store) == 3

    def test_a_check_failing_before_its_search_costs_nothing_and_the_sweep_ends(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """The torrent is counted in ``item_errors``, no unit is taken, the next ones are searched."""
        service, client, other = _service(tmp_path, store, torrents=3)
        list_files = client.list_files

        def failing_list_files(info_hash: str) -> list[tuple[str, int]]:
            """Refuse the second torrent's file list."""
            if info_hash == "1" * 40:
                raise RuntimeError("simulated file list failure")
            return list_files(info_hash)

        client.list_files = failing_list_files  # type: ignore[method-assign]

        result = service.sweep()

        assert (result.item_errors, result.checked, result.quota_exhausted) == (1, 2, False)
        assert other.searches == 2
        assert _counted(store) == 2


class TestCheckClaimsBeforeItsSearch:
    """``check`` waits the shared delay out, and does not go out on a spent quota."""

    def test_check_waits_out_the_delay_another_process_started(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """A search just claimed elsewhere holds this one back until the delay is over."""
        store.cross_seed.claim_search(_PER_DAY, _DELAY, time.time())
        slept: list[tuple[float, int]] = []
        service, _, other = _service(tmp_path, store, sleep=lambda s: slept.append((s, other.searches)))

        service.check(_SOURCE_HASH)

        assert slept == [(_DELAY, 0)]
        assert other.searches == 1
        assert _counted(store) == 2

    def test_check_claims_again_after_a_wait(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Another process takes the turn during the wait, so this check waits a second delay."""
        other_process = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        try:
            other_process.cross_seed.claim_search(_PER_DAY, _DELAY, time.time())
            slept: list[tuple[float, int]] = []
            taken: list[SearchClaim] = []

            def during_the_wait(seconds: float) -> None:
                """On the first wait only, the other process claims the turn that just opened."""
                slept.append((seconds, other.searches))
                if len(slept) == 1:
                    taken.append(other_process.cross_seed.claim_search(_PER_DAY, _DELAY, service._wall_clock()))

            service, _, other = _service(tmp_path, store, sleep=during_the_wait)

            service.check(_SOURCE_HASH)

            assert taken == [SearchClaim()]
            assert slept == [(_DELAY, 0), (_DELAY, 0)]
            assert other.searches == 1
            assert _counted(store) == 3
        finally:
            other_process.close()

    def test_a_spent_quota_sends_no_search(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The torrent is skipped as it is: no search, no pair, no history."""
        store.cross_seed.claim_search(1, _DELAY, time.time())
        service, _, other = _service(tmp_path, store, max_searches_per_day=1)

        result = service.check(_SOURCE_HASH)

        assert (result.skipped, result.skip_reason) == (True, "quota_spent")
        assert other.searches == 0
        assert store.cross_seed_pairs.of_source(_SOURCE_HASH) == []
        assert not store.cross_seed.was_searched_recently(_SOURCE_HASH, "draupnirr", days=3)
