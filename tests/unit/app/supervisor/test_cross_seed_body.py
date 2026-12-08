"""The worker's body of a cross-seed request (K6 P10, DESIGN § 2.5), over the real engine on fakes.

The request is run through :func:`~personalscraper.app.supervisor.worker.run_request`, as the worker runs
it, on a ``tmp_path`` ``app.db`` and ``acquire.db``; the torrent client and the trackers are fakes.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire._cross_seed_injection import AttemptLocks
from personalscraper.acquire._title_keys import title_keys
from personalscraper.acquire.cross_seed import CrossSeedService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import _bencode_info_hash
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.cross_seed_execution import cross_seed_body, open_cross_seed
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import QUOTA_SPENT_EXIT
from personalscraper.app.supervisor.model import CrossSeedJob, RunTrigger
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.worker import FAILED_EXIT, Bodies, run_request
from personalscraper.app.tunnels.model import TunnelKind
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from tests.integration.acquire.test_cross_seed_service import (
    _SOURCE_HASH,
    _TRACKER_C411,
    _TRACKER_DRAUPNIRR,
    FakeTorrentClient,
    FakeTracker,
    FakeTransport,
    _build_service,
    _candidate_result,
    _source_item,
    make_config,
    make_registry,
    make_torrent_bytes,
)

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

_URL = "https://draupnirr.example.com/dl/123"
_FILES = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]


class _World:
    """The two stores, the fake client and trackers, and the engine the body is handed.

    Attributes:
        config: The engine's configuration.
        app: The ``app.db``.
        acquire: The ``acquire.db``.
        client: The torrent client.
        registry: The trackers.
        searches: The names searched, one entry per search.
        engine: The real engine over them.
        candidate: The matching candidate's info-hash.
    """

    def __init__(self, tmp_path: Path, **config: Any) -> None:
        """Build one origin on c411 and one matching release on draupnirr.

        Args:
            tmp_path: The test's temporary directory.
            **config: Settings of the cross-seed engine (:func:`make_config`).
        """
        self.config = make_config(tmp_path, **config)
        self.app = AppStore(tmp_path / "app.db")
        self.acquire: ConcreteAcquireStore = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        self.client = FakeTorrentClient(completed=[_source_item()])
        self.client.seed_files(_SOURCE_HASH, _FILES)
        self.client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})
        data = make_torrent_bytes(name=_source_item().name, files=_FILES, piece_length=262144)
        self.candidate = _bencode_info_hash(data).lower()
        transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        transport.seed(_URL, data)
        self.registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR, transport=transport, results=[_candidate_result(download_url=_URL)]
                ),
            }
        )
        self.searches: list[list[str]] = []
        search = self.registry.search_candidates

        def _search(*args: Any, **kwargs: Any) -> Any:
            """Count the search, then answer it."""
            self.searches.append(sorted(kwargs.get("only") or []))
            return search(*args, **kwargs)

        self.registry.search_candidates = _search  # type: ignore[method-assign]
        self.engine = _build_service(self.config, self.acquire, self.client, self.registry)
        self.runs = RunService(store=self.app, data_dir=self.config.paths.data_dir)

    def admitted(self, job: CrossSeedJob) -> RunUid:
        """Ask one check and admit it, as the supervisor does before it starts the worker.

        Args:
            job: What is asked.

        Returns:
            The running request's uid.
        """
        uid = self.runs.ask_cross_seed(_ADMIN, job, trigger=RunTrigger.COMPLETION).uid
        request = self.app.runs.get(uid)
        assert request is not None
        request.admit(os.getpid(), 1000.0)
        assert self.app.runs.save(request)
        return uid

    def run(self, job: CrossSeedJob | None = None, *, engine: Any = None) -> int:
        """Run one request through the worker.

        Args:
            job: What is asked; every due tracker of the origin when ``None``.
            engine: The engine the body is handed; the real one when ``None``.

        Returns:
            The worker's exit code.
        """

        @contextmanager
        def opener(config: Config, settings: Any, store: AppStore) -> Iterator[Any]:
            """Hand the test's engine."""
            yield self.engine if engine is None else engine

        return run_request(
            self.admitted(job or CrossSeedJob(_SOURCE_HASH, None, False)),
            config=self.config,
            settings=MagicMock(),
            store=self.app,
            bodies=Bodies(cross_seed=cross_seed_body(opener)),
        )

    def close(self) -> None:
        """Close both stores."""
        self.app.close()
        self.acquire.close()


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    """One origin, one match.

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


class TestTheBody:
    """It runs the engine's check, under no lock and with no history run."""

    def test_it_runs_beside_a_held_pipeline_lock_and_writes_no_run_row(
        self, world: _World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The pair is the record."""
        lock = world.config.paths.data_dir / "pipeline.lock"
        lock.write_text(str(os.getpid()))
        writer = MagicMock()
        monkeypatch.setattr("personalscraper.app.supervisor.worker.PipelineRunWriter", writer)

        code = world.run()

        assert code == 0
        assert world.client.injected_hashes == [world.candidate]
        assert lock.read_text() == str(os.getpid())
        writer.assert_not_called()

    @pytest.mark.parametrize(
        ("job", "trackers", "by_hand"),
        [
            (CrossSeedJob(_SOURCE_HASH, None, False), None, False),
            (CrossSeedJob(_SOURCE_HASH, "v3x", True), ("v3x",), True),
        ],
    )
    def test_the_check_is_asked_as_the_request_says(
        self, world: _World, job: CrossSeedJob, trackers: tuple[str, ...] | None, by_hand: bool
    ) -> None:
        """The hash, the one tracker if any, and whether a person asks."""
        engine = MagicMock()
        engine.check.return_value = SimpleNamespace(skip_reason=None)

        assert world.run(job, engine=engine) == 0

        engine.check.assert_called_once_with(_SOURCE_HASH, trackers=trackers, by_hand=by_hand)

    def test_a_completion_asked_again_sends_no_second_search(self, world: _World) -> None:
        """A restarted supervisor sees the completion anew: the engine already knows it was searched."""
        assert world.run() == 0
        assert world.run() == 0

        assert world.searches == [[_TRACKER_DRAUPNIRR]]
        assert world.client.injected_hashes == [world.candidate]

    def test_a_spent_quota_is_its_own_exit(self, tmp_path: Path) -> None:
        """The request is not done: nothing was searched."""
        world = _World(tmp_path, max_searches_per_day=1)
        try:
            assert not world.acquire.cross_seed.claim_search(1, 0, world.engine._wall_clock()).spent

            assert world.run() == QUOTA_SPENT_EXIT

            assert world.searches == []
        finally:
            world.close()

    def test_the_attempt_a_dead_worker_left_is_settled_by_the_next_one(self, world: _World) -> None:
        """Unverified and held by nobody: removed without its files."""
        assert world.acquire.cross_seed_pairs.of_source(_SOURCE_HASH) == []  # opens and migrates the database
        with AttemptLocks(world.acquire.db_path) as locks:
            assert locks.take(world.candidate)
            assert world.acquire.cross_seed_pairs.begin_attempt(_SOURCE_HASH, _TRACKER_DRAUPNIRR, world.candidate, 1.0)
        world.client.seed_item(_source_item(info_hash=world.candidate, tags=[_TRACKER_DRAUPNIRR], progress=0.5))

        world.run(CrossSeedJob("f" * 40, None, False))

        assert world.client.deleted == [(world.candidate, False)]
        assert world.acquire.cross_seed_pairs.open_attempts() == []


class TestTheEngineOfTheWorker:
    """What :func:`open_cross_seed` builds."""

    @staticmethod
    def _boundary(monkeypatch: pytest.MonkeyPatch, acquire: Any, bus: Any) -> None:
        """Make the per-invocation boundary yield a context over *acquire*.

        Args:
            monkeypatch: Pytest monkeypatch fixture.
            acquire: The context's acquisition handle.
            bus: The context's event bus.
        """

        @contextmanager
        def boundary(config: Config, settings: Any, **kwargs: Any) -> Iterator[Any]:
            """Yield the context, as the real boundary does with the client built."""
            assert kwargs == {"build_torrent_client": True}
            yield SimpleNamespace(acquire=acquire, event_bus=bus)

        monkeypatch.setattr("personalscraper.cli_helpers.per_step_boundary", boundary)

    def test_it_reads_the_title_s_ids_off_the_tunnels(self, world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
        """A title excluded by an id only the tunnel knows is not searched."""
        self._boundary(monkeypatch, SimpleNamespace(store=world.acquire, cross_seed=world.engine), MagicMock())
        tunnel = SimpleNamespace(kind=TunnelKind.MOVIE, media_key="tmdb:603")
        app = SimpleNamespace(tunnels=SimpleNamespace(by_hash=lambda info_hash: tunnel))
        world.acquire.cross_seed_pairs.exclude_title(title_keys("e" * 40, "movie", MediaRef(tmdb_id=603)))

        streamed: list[Any] = []

        def streaming(bus: Any, config: Config) -> Any:
            """Record the bus streamed."""
            streamed.append(bus)
            return nullcontext()

        opened = open_cross_seed(world.config, MagicMock(), app, streaming=streaming)  # type: ignore[arg-type]
        with opened as engine:
            result = engine.check(_SOURCE_HASH)

        assert len(streamed) == 1

        assert isinstance(engine, CrossSeedService)
        assert (result.skipped, result.skip_reason) == (True, "nothing_due")
        assert world.searches == []

    def test_a_client_that_cannot_cross_seed_fails_the_request(
        self, world: _World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """As the command exits 1 with no compatible client."""
        self._boundary(monkeypatch, SimpleNamespace(store=world.acquire, cross_seed=None), MagicMock())

        code = run_request(
            world.admitted(CrossSeedJob(_SOURCE_HASH, None, False)),
            config=world.config,
            settings=MagicMock(),
            store=world.app,
        )

        assert code == FAILED_EXIT
