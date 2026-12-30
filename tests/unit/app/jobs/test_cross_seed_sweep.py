"""The ``cross-seed-sweep`` job (K6 P11, DESIGN § 2.6), over the real engine on fakes.

It searches nothing: what is checked is what it asks of the supervisor's cross-seed lane, on a
``tmp_path`` ``app.db`` and ``acquire.db``.
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.acquire._title_keys import title_keys
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.jobs import cross_seed_sweep
from personalscraper.app.jobs.base import JobResult
from personalscraper.app.store.store import build_app_store
from personalscraper.app.supervisor.model import (
    CrossSeedAct,
    CrossSeedJob,
    Lane,
    RunRequest,
    RunTrigger,
    Settlement,
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelKind
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from tests.fixtures.torrent_scope import SCOPE, SCOPED_TORRENT_CONFIG
from tests.integration.acquire.test_cross_seed_service import (
    _TRACKER_C411,
    _TRACKER_DRAUPNIRR,
    FakeTorrentClient,
    FakeTracker,
    _build_service,
    _source_item,
    make_config,
    make_registry,
)

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

_DAY = 86_400.0


def _hash(number: int) -> str:
    """Name the info-hash of the origin *number*.

    Args:
        number: The origin.

    Returns:
        Its 40-hex info-hash.
    """
    return f"{number:040x}"


class _Client(FakeTorrentClient):
    """The fake client, counting the times its torrents are listed.

    Attributes:
        listings: How many times :meth:`get_completed` was called.
    """

    def __init__(self) -> None:
        """Start empty."""
        super().__init__()
        self.listings = 0

    def get_completed(self) -> list[TorrentItem]:
        """Count the listing, then answer it."""
        self.listings += 1
        return super().get_completed()


class _World:
    """The two stores, the fake client and the real engine the job is handed.

    Attributes:
        config: The configuration.
        acquire: The ``acquire.db``.
        client: The torrent client.
        engine: The engine over them.
        opened: One entry per context the job opened, its ``build_torrent_client``.
    """

    def __init__(self, tmp_path: Path, *, scoped: bool = False, **config: Any) -> None:
        """Build an empty client with one other tracker to search.

        Args:
            tmp_path: The test's temporary directory.
            scoped: The client is shared and this instance owns its scope's category alone.
            **config: Settings of the cross-seed engine (:func:`make_config`).
        """
        update: dict[str, Any] = {"acquire": AcquireConfig(db_path=tmp_path / "acquire.db")}
        if scoped:
            update["torrent"] = SCOPED_TORRENT_CONFIG
        self.config = make_config(tmp_path, **config).model_copy(update=update)
        self.acquire: ConcreteAcquireStore = build_acquire_store(self.config.acquire)
        self.app = build_app_store(self.config)
        self.runs = RunService(store=self.app, data_dir=self.config.paths.data_dir)
        self.client = _Client()
        registry = make_registry(
            {name: FakeTracker(provider=name) for name in (_TRACKER_C411, _TRACKER_DRAUPNIRR)},
        )
        self.engine = _build_service(self.config, self.acquire, self.client, registry)
        self.opened: list[bool] = []

    def origins(
        self,
        count: int,
        *,
        meta_version: int | None = None,
        start: int = 0,
        tags: list[str] | None = None,
        category: str | None = None,
    ) -> list[str]:
        """Give the client completed torrents from c411.

        Args:
            count: How many.
            meta_version: Their ``meta version``; ``None`` for plain v1 torrents.
            start: The first one's number.
            tags: Their tags; c411's alone when ``None``.
            category: Their client category.

        Returns:
            Their hashes, in the client's order.
        """
        hashes = []
        for number in range(start, start + count):
            info_hash = _hash(number)
            item = _source_item(info_hash=info_hash, name=f"Movie.{number}.2024.1080p-GROUP", tags=tags)
            self.client.seed_item(dataclasses.replace(item, category=category))
            self.client.seed_files(info_hash, [(f"Movie.{number}.mkv", 2_000_000_000)])
            props: dict[str, object] = {"piece_size": 262144}
            if meta_version is not None:
                props["meta_version"] = meta_version
            self.client.seed_properties(info_hash, props)
            hashes.append(info_hash)
        return hashes

    def searched(self, info_hash: str, days_ago: float, monkeypatch: pytest.MonkeyPatch) -> None:
        """Record a search of *info_hash* on the other tracker, *days_ago* days ago.

        Args:
            info_hash: The origin.
            days_ago: Its age.
            monkeypatch: The test's patcher.
        """
        at = time.time() - days_ago * _DAY
        with monkeypatch.context() as patch:
            patch.setattr("personalscraper.acquire._cross_seed_store.time.time", lambda: at)
            self.acquire.cross_seed.record_search(info_hash, _TRACKER_DRAUPNIRR)

    def use_quota(self, units: int) -> None:
        """Count *units* of today's searches.

        Args:
            units: How many.
        """
        for _ in range(units):
            self.acquire.cross_seed.claim_search(self.config.cross_seed.max_searches_per_day, 0, time.time())

    def run(self, *, engine: Any = "wired", at: float | None = None) -> JobResult:
        """Run one pass of the job.

        Args:
            engine: What the context holds as its engine; the real one by default.
            at: The wall clock's reading; now by default.

        Returns:
            Its result.
        """

        @contextmanager
        def boundary(
            _config: object, _settings: object, *, build_torrent_client: bool = False, trial: bool = False
        ) -> Iterator[Any]:
            """Hand the test's engine and store."""
            self.opened.append(build_torrent_client)
            held = self.engine if engine == "wired" else engine
            yield SimpleNamespace(acquire=SimpleNamespace(store=self.acquire, cross_seed=held), event_bus=EventBus())

        return cross_seed_sweep.run(
            self.config,
            Settings(_env_file=None),
            event_bus=EventBus(),
            row=None,
            step_boundary=boundary,
            clock=time.time if at is None else lambda: at,
        )

    def publication(
        self,
        number: int,
        state: str,
        *,
        tracker: str = _TRACKER_C411,
        at: float | None = None,
    ) -> str:
        """Write the publication of the origin *number*, as its passes would have left it.

        Args:
            number: The origin.
            state: ``prepared``, ``sending``, ``sent``, ``unanswered``, ``draft`` or ``draft_missing``.
            tracker: The tracker.
            at: When it was sent.

        Returns:
            The origin's hash.
        """
        store, source = self.acquire.publications, _hash(number)
        when = time.time() if at is None else at
        act = "draft" if state.startswith("draft") else "publication"
        assert store.prepare(source, tracker, title="Movie", sheet_digest="d", asked_by="a", at=when, act=act)  # type: ignore[arg-type]
        if state == "prepared":
            return source
        assert store.claim_sending(source, tracker, when)
        moves: dict[str, Any] = {
            "sending": lambda: True,
            "sent": lambda: store.answered_sent(source, tracker, when),
            "unanswered": lambda: store.unanswered(source, tracker),
            "draft": lambda: store.drafted(source, tracker, draft_id=str(number)),
            "draft_missing": lambda: store.draft_missing(source, tracker, when),
        }
        assert moves[state]()
        return source

    def follows(self) -> list[tuple[str, str | None]]:
        """Read the follow-ups waiting in the lane.

        Returns:
            Their ``(origin hash, tracker)``, oldest ask first.
        """
        jobs = [request.cross_seed_job for request in self.queued()]
        return [(job.info_hash, job.tracker) for job in jobs if job.act is CrossSeedAct.FOLLOW]

    def serve(self, at: float) -> None:
        """End every waiting request, as the lane's workers would: a follow-up of an origin dates it.

        Args:
            at: When they ran.
        """
        for request in self.queued():
            job = request.cross_seed_job
            if job.act is CrossSeedAct.FOLLOW and job.tracker is not None:
                self.acquire.publications.followed(job.info_hash, job.tracker, at)
            request.admit(1, at)
            assert self.app.runs.save(request)
            request.settle(Settlement.SUCCESS, at)
            assert self.app.runs.save(request)

    def queued(self) -> tuple[RunRequest, ...]:
        """Read the cross-seed lane's queue.

        Returns:
            The requests waiting, oldest first.
        """
        return self.app.runs.queued(Lane.CROSS_SEED)

    def asked(self) -> list[str]:
        """Read the hashes the sweep asked and that still wait.

        Returns:
            Them, oldest ask first.
        """
        return [r.cross_seed_job.info_hash for r in self.queued() if r.trigger is RunTrigger.SCHEDULE]

    def close(self) -> None:
        """Close both stores."""
        self.app.close()
        self.acquire.close()


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    """An empty client, the default quota of 250.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The harness.
    """
    built = _World(tmp_path)
    try:
        yield built
    finally:
        built.close()


class TestTheBound:
    """No burst towards a tracker (NE-DOIT-PAS-8)."""

    def test_300_due_and_a_quota_of_250_asks_11(self, world: _World) -> None:
        """A 24th of the day's searches, each for every due tracker, as the schedule's."""
        hashes = world.origins(300)

        result = world.run()

        assert result == JobResult(0, {"asked": 11})
        assert world.opened == [True]
        assert world.asked() == hashes[:11]
        assert {r.cross_seed_job for r in world.queued()} == {CrossSeedJob(h, None, False) for h in hashes[:11]}

    def test_nothing_is_searched(self, world: _World) -> None:
        """The lane searches: the job takes no unit of the quota and records no search."""
        (info_hash,) = world.origins(1)

        world.run()

        assert world.acquire.cross_seed.daily_searches_remaining(250) == 250
        assert not world.acquire.cross_seed.was_searched_recently(info_hash, _TRACKER_DRAUPNIRR, 3)

    def test_80_percent_of_the_quota_used_asks_none(self, world: _World) -> None:
        """The rest is the completions' and the hand searches'."""
        world.origins(3)
        world.use_quota(200)

        assert world.run() == JobResult(0, {"asked": 0})
        assert world.queued() == ()
        assert world.client.listings == 0

    def test_it_stops_at_the_80th_percent(self, world: _World) -> None:
        """Five units left before it: five asked."""
        world.origins(20)
        world.use_quota(195)

        assert world.run() == JobResult(0, {"asked": 5})

    def test_an_earlier_sweeps_request_still_waiting_asks_none(self, world: _World) -> None:
        """The lane is behind: it is not given more."""
        world.origins(30)
        world.run()

        assert world.run() == JobResult(0, {"asked": 0})
        assert len(world.queued()) == 11
        assert world.client.listings == 1

    def test_a_waiting_completion_holds_nothing_back_and_is_not_asked_again(self, world: _World) -> None:
        """Only the sweep's own backlog does; a torrent already asked takes no place of the 11."""
        hashes = world.origins(12)
        world.runs.ask_cross_seed(_ADMIN, CrossSeedJob(hashes[0], None, False), trigger=RunTrigger.COMPLETION)

        world.run()

        assert world.asked() == hashes[1:12]


class TestTheChoice:
    """Never searched first, then the oldest search."""

    def test_never_searched_first_then_the_oldest(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """A quota of 120 asks 5 an hour, one more than are due."""
        world = _World(tmp_path, max_searches_per_day=120)
        try:
            recent, old, older, never, fresh = world.origins(5)
            world.searched(recent, 4, monkeypatch)
            world.searched(old, 10, monkeypatch)
            world.searched(older, 30, monkeypatch)
            world.searched(fresh, 1, monkeypatch)

            world.run()

            # ``fresh`` was searched within the three days: it is not due.
            assert world.asked() == [never, older, old, recent]
        finally:
            world.close()

    def test_a_torrent_with_nothing_due_takes_no_place(self, world: _World) -> None:
        """Never searched and never to be, it would head the list at every pass: excluded, or already running."""
        excluded, running, due = world.origins(3)
        pairs = world.acquire.cross_seed_pairs
        pairs.exclude_pair(excluded, _TRACKER_DRAUPNIRR)
        pairs.write_outcome(running, _TRACKER_DRAUPNIRR, state="active", at=1.0, entry_hash="d" * 40)

        world.run()

        assert world.asked() == [due]

    def test_a_title_excluded_by_an_id_only_its_tunnel_knows_takes_no_place(self, world: _World) -> None:
        """The ids of ``app.db``'s tunnels name the title too."""
        excluded, due = world.origins(2)
        world.app.tunnels.save(
            Tunnel(
                id=TunnelId("tunnel-1"),
                created_at=1000,
                updated_at=1000,
                info_hash=excluded,
                release_name="Movie.0.2024.1080p-GROUP",
                kind=TunnelKind.MOVIE,
                media_key="tmdb:603",
            )
        )
        world.acquire.cross_seed_pairs.exclude_title(title_keys("e" * 40, "movie", MediaRef(tmdb_id=603)))

        world.run()

        assert world.asked() == [due]

    def test_a_seed_pure_torrent_takes_no_place(self, world: _World) -> None:
        """The check leaves it alone, so it records no search."""
        world.origins(1, tags=[_TRACKER_C411, SEED_PURE])
        (due,) = world.origins(1, start=1)

        world.run()

        assert world.asked() == [due]

    def test_under_a_scope_only_the_instances_own_downloads_are_asked(self, tmp_path: Path) -> None:
        """Neither another instance's torrent nor an own cross-seed entry."""
        world = _World(tmp_path, scoped=True)
        try:
            own = [_TRACKER_C411, *SCOPE.grab_tags]
            world.origins(1)
            world.origins(1, start=1, tags=[*own, SEED_ONLY], category=SCOPE.category)
            (due,) = world.origins(1, start=2, tags=own, category=SCOPE.category)

            world.run()

            assert world.asked() == [due]
        finally:
            world.close()

    def test_a_completion_whose_worker_failed_is_taken_back(self, world: _World) -> None:
        """Closed in error with nothing searched, it is never searched and so due (K6 P10's leftover)."""
        (info_hash,) = world.origins(1)
        uid = world.runs.ask_cross_seed(_ADMIN, CrossSeedJob(info_hash, None, False), trigger=RunTrigger.COMPLETION).uid
        request = world.app.runs.get(uid)
        assert request is not None
        request.admit(1, 1000.0)
        assert world.app.runs.save(request)
        request.settle(Settlement.ERROR, 1001.0)
        assert world.app.runs.save(request)

        world.run()

        assert world.asked() == [info_hash]

    def test_a_torrent_no_check_can_search_takes_no_place(self, world: _World) -> None:
        """A v2 torrent records no search: chosen, it would head the queue at every pass."""
        world.origins(11, meta_version=2)
        (searchable,) = world.origins(1, start=11)

        world.run()

        assert world.asked() == [searchable]

    def test_one_torrent_whose_files_cannot_be_read_does_not_stop_the_pass(
        self, world: _World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It is left for the next pass."""
        broken, other = world.origins(2)
        files = world.client.list_files

        def _files(info_hash: str) -> list[tuple[str, int]]:
            """Fail for the first torrent."""
            if info_hash == broken:
                raise RuntimeError("the client dropped the call")
            return files(info_hash)

        monkeypatch.setattr(world.client, "list_files", _files)

        assert world.run() == JobResult(0, {"asked": 1})
        assert world.asked() == [other]

    def test_a_client_that_fails_every_read_fails_the_pass(
        self, world: _World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A successful pass of a quiet job is not listed: asking nothing must not pass for one."""
        world.origins(3)

        def _files(info_hash: str) -> list[tuple[str, int]]:
            """Fail for every torrent."""
            raise RuntimeError("the client dropped the call")

        monkeypatch.setattr(world.client, "list_files", _files)

        with pytest.raises(RuntimeError, match="the client dropped the call"):
            world.run()
        assert world.queued() == ()


class TestTheEngineOff:
    """Off, nothing is asked and the client is not read, so no check's worker starts."""

    def test_it_asks_nothing_and_opens_no_context(self, tmp_path: Path) -> None:
        """No client is connected, let alone listed."""
        world = _World(tmp_path, cross_seed_enabled=False)
        try:
            world.origins(3)

            assert world.run() == JobResult(0, {"asked": 0})
            assert world.opened == []
            assert world.client.listings == 0
            assert world.queued() == ()
        finally:
            world.close()


_HOUR = 3_600.0


class TestTheFollowUps:
    """What a publication leaves to ask of the lane (K7 P12, DESIGN § 2.9 and § 2.13)."""

    @pytest.mark.parametrize("state", ["sent", "unanswered", "draft_missing"])
    def test_a_waiting_publication_is_asked_once_in_24_hourly_passes(self, world: _World, state: str) -> None:
        """Once a day, then again."""
        start = time.time()
        source = world.publication(1, state, at=start)
        asked = 0

        for hour in range(24):
            now = start + hour * _HOUR
            world.run(at=now)
            asked += world.follows().count((source, _TRACKER_C411))
            world.serve(now + 60)

        assert asked == 1
        world.run(at=start + 25 * _HOUR)
        assert world.follows() == [(source, _TRACKER_C411)]

    def test_after_30_days_it_is_not_asked_about(self, world: _World) -> None:
        """A publication the tracker has yet to list is left."""
        now = time.time()
        world.publication(1, "sent", at=now - 31 * _DAY)

        assert world.run(at=now) == JobResult(0, {"asked": 0})
        assert world.queued() == ()

    def test_a_tracker_switched_off_is_not_asked_about(self, tmp_path: Path) -> None:
        """Nothing is searched there."""
        world = _World(tmp_path)
        try:
            providers = dict(world.config.tracker.providers)
            providers[_TRACKER_C411] = providers[_TRACKER_C411].model_copy(update={"enabled": False})
            tracker = world.config.tracker.model_copy(update={"providers": providers})
            world.config = world.config.model_copy(update={"tracker": tracker})
            world.publication(1, "sent")

            world.run()

            assert world.queued() == ()
        finally:
            world.close()

    def test_one_follow_up_a_tracker_waits_at_a_time(self, world: _World) -> None:
        """One request towards a tracker each hour (NE-DOIT-PAS-8): the others take the next passes."""
        now = time.time()
        first = world.publication(1, "sent", at=now - 2 * _HOUR)
        second = world.publication(2, "sent", at=now - _HOUR)
        other = world.publication(3, "sent", tracker=_TRACKER_DRAUPNIRR, at=now)

        world.run(at=now)
        world.run(at=now + _HOUR)

        assert world.follows() == [(first, _TRACKER_C411), (other, _TRACKER_DRAUPNIRR)]
        world.serve(now + _HOUR)
        world.run(at=now + 2 * _HOUR)
        assert world.follows() == [(second, _TRACKER_C411)]

    def test_three_drafts_are_one_follow_up_an_hour(self, world: _World) -> None:
        """One read of the list, whatever the number of drafts; it names no origin."""
        for number in (1, 2, 3):
            world.publication(number, "draft")

        for hour in range(3):
            assert world.run(at=time.time() + hour * _HOUR) == JobResult(0, {"asked": 1})
            assert world.follows() == [("", _TRACKER_C411)]
            world.serve(time.time())

    def test_with_nothing_open_nothing_is_asked(self, world: _World) -> None:
        """No draft, no publication, no follow-up."""
        assert world.run() == JobResult(0, {"asked": 0})
        assert world.queued() == ()

    def test_a_draft_still_there_after_30_days_is_still_looked_at(self, world: _World) -> None:
        """The person may publish it on the site any day."""
        now = time.time()
        world.publication(1, "draft", at=now - 90 * _DAY)

        world.run(at=now)

        assert world.follows() == [("", _TRACKER_C411)]

    @pytest.mark.parametrize("state", ["prepared", "sending", "unanswered", "draft", "draft_missing"])
    def test_with_the_engine_off_only_the_settlement_and_the_lists_are_asked(self, tmp_path: Path, state: str) -> None:
        """A killed publication is still settled, a draft still looked at, and nothing is searched."""
        world = _World(tmp_path, cross_seed_enabled=False)
        try:
            world.origins(3)
            world.publication(5, state)

            assert world.run() == JobResult(0, {"asked": 1})
            assert world.follows() == [("", _TRACKER_C411)]
            assert (world.opened, world.client.listings) == ([], 0)
        finally:
            world.close()

    @pytest.mark.parametrize("state", ["sent", "refused"])
    def test_an_entry_a_dead_worker_left_claimed_is_settled(self, tmp_path: Path, state: str) -> None:
        """Taken and never finished, or refused and never removed: nothing else would pass over it."""
        world = _World(tmp_path, cross_seed_enabled=False)
        try:
            store, source, entry = world.acquire.publications, _hash(1), "e" * 40
            assert store.prepare(source, _TRACKER_C411, title="Movie", sheet_digest="d", asked_by="a", at=1.0)
            assert store.built(source, _TRACKER_C411, entry)
            assert world.acquire.cross_seed_pairs.begin_attempt(source, _TRACKER_C411, entry, 1.0)
            assert store.claim_sending(source, _TRACKER_C411, 1.0)
            answer = store.answered_sent if state == "sent" else store.answered_refused
            assert answer(source, _TRACKER_C411, 2.0)

            assert world.run() == JobResult(0, {"asked": 1})
            assert world.follows() == [("", _TRACKER_C411)]
        finally:
            world.close()

    def test_with_the_engine_off_a_published_one_is_not_asked_about(self, tmp_path: Path) -> None:
        """Taken by the tracker and finished, it only waited for a search."""
        world = _World(tmp_path, cross_seed_enabled=False)
        try:
            world.publication(1, "sent")

            assert world.run() == JobResult(0, {"asked": 0})
            assert world.queued() == ()
        finally:
            world.close()

    def test_a_pair_whose_request_still_runs_is_not_settled_over_it(self, world: _World) -> None:
        """The publication at work is not a dead one."""
        source = world.publication(1, "prepared")
        job = CrossSeedJob(source, _TRACKER_C411, True, CrossSeedAct.UPLOAD, "d", "account-admin")
        world.runs.ask_cross_seed(_ADMIN, job, trigger=RunTrigger.WEB)

        world.run()

        assert world.follows() == []

    def test_the_quota_share_does_not_hold_a_follow_up_back(self, world: _World) -> None:
        """The list costs no unit, and a settlement none."""
        world.origins(3)
        world.use_quota(250)
        world.publication(5, "draft")

        assert world.run() == JobResult(0, {"asked": 1})
        assert world.follows() == [("", _TRACKER_C411)]
        assert world.acquire.cross_seed.daily_searches_remaining(250) == 0

    def test_a_waiting_follow_up_holds_back_nothing_of_the_back_catalogue(self, world: _World) -> None:
        """Only a search of an earlier pass does."""
        hashes = world.origins(30)
        world.publication(99, "draft")
        world.runs.ask_cross_seed(
            _ADMIN, CrossSeedJob("", _TRACKER_C411, False, CrossSeedAct.FOLLOW), trigger=RunTrigger.SCHEDULE
        )

        assert world.run() == JobResult(0, {"asked": 11})
        assert [request.cross_seed_job.info_hash for request in world.queued()][1:] == hashes[:11]


def test_with_no_client_able_to_inject_the_pass_fails(world: _World) -> None:
    """The engine is not wired: the pass says so by its code."""
    assert world.run(engine=None) == JobResult(1)
    assert world.queued() == ()
