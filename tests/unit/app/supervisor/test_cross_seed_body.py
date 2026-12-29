"""The worker's body of a cross-seed request (K6 P10, DESIGN § 2.5), over the real engine on fakes.

The request is run through :func:`~personalscraper.app.supervisor.worker.run_request`, as the worker runs
it, on a ``tmp_path`` ``app.db`` and ``acquire.db``; the torrent client and the trackers are fakes.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire._cross_seed_injection import AttemptLocks
from personalscraper.acquire._title_keys import title_keys
from personalscraper.acquire.cross_seed import CrossSeedService
from personalscraper.acquire.publication_sheet import build_sheet
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import _bencode_info_hash
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.cross_seed_execution import cross_seed_body, open_cross_seed
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import QUOTA_SPENT_EXIT
from personalscraper.app.supervisor.model import CrossSeedAct, CrossSeedJob, RunTrigger
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.worker import FAILED_EXIT, HELD_EXIT, Bodies, run_request
from personalscraper.app.trackers.corrected import CorrectedMediaRead
from personalscraper.app.trackers.sheet_medium import LibrarySheetMedium
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.plex import held_key
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import LibraryIndex
from tests.acquire.test_publication import Publisher, Streams, World
from tests.fixtures.acquire_rows import file_journey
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
from tests.unit.app.library.world import FixtureIndex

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

    def run(self, job: CrossSeedJob | None = None, *, engine: Any = None, publications: Any = None) -> int:
        """Run one request through the worker.

        Args:
            job: What is asked; every due tracker of the origin when ``None``.
            engine: The engine the body is handed; the real one when ``None``.
            publications: The publication service the body is handed; the engine's own when ``None``.

        Returns:
            The worker's exit code.
        """

        @contextmanager
        def opener(config: Config, settings: Any, store: AppStore) -> Iterator[Any]:
            """Hand the test's engine."""
            yield self.engine if engine is None else engine

        body = (
            cross_seed_body(opener)
            if publications is None
            else cross_seed_body(opener, lambda config, store, engine: publications)
        )
        return run_request(
            self.admitted(job or CrossSeedJob(_SOURCE_HASH, None, False)),
            config=self.config,
            settings=MagicMock(),
            store=self.app,
            bodies=Bodies(cross_seed=body),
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
    """It runs the engine's check, with no hold on the staging and no history run."""

    def test_it_runs_and_writes_no_run_row(self, world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
        """The pair is the record."""
        writer = MagicMock()
        monkeypatch.setattr("personalscraper.app.supervisor.worker.PipelineRunWriter", writer)

        code = world.run()

        assert code == 0
        assert world.client.injected_hashes == [world.candidate]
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
        tunnel = SimpleNamespace(info_hash=_SOURCE_HASH, chosen_at=None, kind=TunnelKind.MOVIE, media_key="tmdb:603")
        app = SimpleNamespace(tunnels=SimpleNamespace(by_hash=lambda info_hash: tunnel, library_corrections=list))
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


def _publishing(act: CrossSeedAct, tracker: str = _TRACKER_C411) -> CrossSeedJob:
    """A confirmed upload or draft of the origin.

    Args:
        act: Upload or draft.
        tracker: The tracker.

    Returns:
        The job.
    """
    return CrossSeedJob(_SOURCE_HASH, tracker, True, act, sheet_digest="digest-1", asked_by="account-1")


def _services(result: str = "published") -> tuple[MagicMock, MagicMock, MagicMock]:
    """An engine and a publication service whose calls are recorded in one order.

    Args:
        result: What a publication ends in.

    Returns:
        The record, the engine and the publication service.
    """
    record = MagicMock()
    record.engine.check.return_value = SimpleNamespace(skip_reason=None)
    record.publications.publish.return_value = result
    return record, record.engine, record.publications


class TestTheAct:
    """The body does what the request's act asks, after settling what a dead worker left (K7 DESIGN § 2.9)."""

    @pytest.mark.parametrize("act", list(CrossSeedAct))
    def test_every_request_settles_the_publications_first(self, world: _World, act: CrossSeedAct) -> None:
        """Before it searches, sends or follows."""
        record, engine, publications = _services()
        job = (
            _publishing(act)
            if act in (CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT)
            else CrossSeedJob(_SOURCE_HASH, _TRACKER_C411, False, act)
        )

        assert world.run(job, engine=engine, publications=publications) == 0

        assert record.mock_calls[0][0] == "publications.settle_publications"

    @pytest.mark.parametrize(("act", "asked"), [(CrossSeedAct.UPLOAD, "publication"), (CrossSeedAct.DRAFT, "draft")])
    def test_an_upload_and_a_draft_publish_with_their_act(self, world: _World, act: CrossSeedAct, asked: str) -> None:
        """The digest and the account are the request's; nothing is searched on its own."""
        _record, engine, publications = _services()

        assert world.run(_publishing(act), engine=engine, publications=publications) == 0

        publications.publish.assert_called_once_with(_SOURCE_HASH, _TRACKER_C411, "digest-1", "account-1", act=asked)
        engine.check.assert_not_called()
        publications.follow.assert_not_called()
        publications.follow_drafts.assert_not_called()

    def test_a_follow_up_reads_the_drafts_and_the_publication(self, world: _World) -> None:
        """Nothing is sent and nothing is searched on its own."""
        _record, engine, publications = _services()
        job = CrossSeedJob(_SOURCE_HASH, _TRACKER_C411, False, CrossSeedAct.FOLLOW)

        assert world.run(job, engine=engine, publications=publications) == 0

        publications.follow_drafts.assert_called_once_with(_TRACKER_C411)
        publications.follow.assert_called_once_with(_SOURCE_HASH, _TRACKER_C411)
        publications.publish.assert_not_called()
        engine.check.assert_not_called()

    def test_a_search_publishes_nothing(self, world: _World) -> None:
        """It only settles beside its check."""
        _record, engine, publications = _services()

        assert world.run(engine=engine, publications=publications) == 0

        engine.check.assert_called_once_with(_SOURCE_HASH, trackers=None, by_hand=False)
        publications.publish.assert_not_called()
        publications.follow.assert_not_called()
        publications.follow_drafts.assert_not_called()

    @pytest.mark.parametrize(
        "result",
        ["published", "found", "refused", "unanswered", "unfinished", "nothing", "drafted", "draft_missing"],
    )
    def test_only_a_publication_that_waits_keeps_its_request(self, world: _World, result: str) -> None:
        """Every other end is the end of the request."""
        _record, engine, publications = _services(result)

        assert world.run(_publishing(CrossSeedAct.UPLOAD), engine=engine, publications=publications) == 0

    def test_a_publication_that_waits_for_the_quota_keeps_its_request(self, world: _World) -> None:
        """Else it would be lost: nothing was sent."""
        _record, engine, publications = _services("waiting")

        code = world.run(_publishing(CrossSeedAct.UPLOAD), engine=engine, publications=publications)

        assert code == QUOTA_SPENT_EXIT

    def test_a_publication_that_raised_fails_its_request_and_does_not_ask_to_run_again(self, world: _World) -> None:
        """The client went away after the sending: the next settlement finishes it."""
        _record, engine, publications = _services()
        publications.publish.side_effect = OSError("the client went away")

        code = world.run(_publishing(CrossSeedAct.UPLOAD), engine=engine, publications=publications)

        assert code == FAILED_EXIT
        assert code not in (HELD_EXIT, QUOTA_SPENT_EXIT)


class _Worker:
    """The worker's own composition over the publication fakes: engine, service, medium and exclusions.

    Attributes:
        world: The publication's world: client, tracker, publisher and ``acquire.db``.
        app: The ``app.db``.
        library: The ``library.db`` holding the origin's film.
    """

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Make the origin an acquired film of the library, and fake only what leaves the machine.

        Args:
            tmp_path: The test's temporary directory.
            monkeypatch: Pytest monkeypatch fixture.
        """
        acquire = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        self.world = World(tmp_path, acquire)
        self.app = AppStore(tmp_path / "app.db")
        self.library = FixtureIndex(tmp_path / "library.db")
        self.library.item("Movie", year=2024, tmdb="1")
        self.world.config = self.world.config.model_copy(
            update={"indexer": self.world.config.indexer.model_copy(update={"db_path": self.library.path})}
        )
        self.app.tunnels.save(
            Tunnel(
                id=TunnelId("tunnel-1"),
                info_hash=self.world.origin.hash,
                kind=TunnelKind.MOVIE,
                media_key="tmdb:1",
                created_at=1.0,
                updated_at=1.0,
            )
        )
        self.world.config.paths.data_dir.mkdir(parents=True, exist_ok=True)
        self.runs = RunService(store=self.app, data_dir=self.world.config.paths.data_dir)
        module = "personalscraper.app.supervisor.cross_seed_execution"
        publisher: Publisher = self.world.publisher
        monkeypatch.setattr(f"{module}.C411Publisher.from_env", lambda env, *, event_bus: publisher)
        monkeypatch.setattr(f"{module}.MediaInfoWrapper", lambda *, min_size_mb: Streams())
        monkeypatch.setattr(f"{module}.load_config", lambda: self.world.config)
        engine = self.world.cross_seed()
        context = SimpleNamespace(acquire=SimpleNamespace(store=acquire, cross_seed=engine), event_bus=self.world.bus)

        @contextmanager
        def boundary(config: Config, settings: Any, **kwargs: Any) -> Iterator[Any]:
            """Yield the context, as the real boundary does with the client built."""
            yield context

        monkeypatch.setattr("personalscraper.cli_helpers.per_step_boundary", boundary)

    def correct(self, folder: Path, *, finished: bool, title: str = "Other", held: str = "tmdb:2") -> None:
        """Correct the film's library folder into another one, as « Corriger » leaves the stores.

        Args:
            folder: The library folder.
            finished: Its scrape passed; else it waits for the person's choice.
            title: The film chosen's title, listed by the library once finished.
            held: Its key.
        """
        if finished:
            self.library.item(title, year=2024, tmdb=held.removeprefix("tmdb:"))
        self.app.tunnels.save(
            Tunnel(
                id=TunnelId("correction"),
                media_key=held if finished else "tmdb:1",
                kind=TunnelKind.MOVIE,
                staging_path=str(folder),
                filed_path=str(folder),
                rung=Rung.PLEX if finished else Rung.SCRAPE,
                created_at=2,
                updated_at=2,
            )
        )
        self.world.store.provenance.upsert_grab(
            self.world.origin.hash, followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=1
        )
        file_journey(self.world.store, self.world.origin.hash, dispatch_path=str(folder), dispatched_at=1)

    def digest(self) -> str:
        """Return the digest of the sheet the person read, drawn through the same reader."""
        corrected = CorrectedMediaRead(self.app.tunnels, held_key)
        medium = LibrarySheetMedium(
            self.world.store, self.app.tunnels, LibraryIndex(self.library.path), corrected=corrected
        )
        files = self.world.client.list_files(self.world.origin.hash)
        return build_sheet(self.world.origin, medium, files, Streams(), self.world.publisher).digest

    def run(self, digest: str, *, started: Config | None = None) -> int:
        """Run one confirmed upload through the worker as it is composed.

        Args:
            digest: The digest the person read.
            started: The configuration the worker started on; the files' own when ``None``.

        Returns:
            The worker's exit code.
        """
        job = CrossSeedJob(
            self.world.origin.hash, "c411", True, CrossSeedAct.UPLOAD, sheet_digest=digest, asked_by="account-1"
        )
        uid = self.runs.ask_cross_seed(_ADMIN, job, trigger=RunTrigger.WEB).uid
        request = self.app.runs.get(uid)
        assert request is not None
        request.admit(os.getpid(), 1000.0)
        assert self.app.runs.save(request)
        return run_request(
            uid,
            config=started or self.world.config,
            settings=MagicMock(),
            store=self.app,
            bodies=Bodies(cross_seed=cross_seed_body(partial(open_cross_seed, streaming=lambda b, c: nullcontext()))),
        )

    def close(self) -> None:
        """Close the stores."""
        self.library.conn.close()
        self.app.close()
        self.world.store.close()


@pytest.fixture
def worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Worker]:
    """The composed worker.

    Args:
        tmp_path: The test's temporary directory.
        monkeypatch: Pytest monkeypatch fixture.

    Yields:
        The harness.
    """
    built = _Worker(tmp_path, monkeypatch)
    try:
        yield built
    finally:
        built.close()


class TestTheWorkersPublication:
    """What the worker composes: the sheet, the exclusions and the configuration it publishes under."""

    def test_the_sheet_read_is_the_sheet_sent(self, worker: _Worker) -> None:
        """One request, for the sheet drawn through the same reader."""
        assert worker.run(worker.digest()) == 0

        assert [sent.title for sent in worker.world.publisher.sent] == ["Movie.2024.MULTi.1080p.WEB-DL.x264-GRP"]
        pair = worker.world.store.cross_seed_pairs.of_source(worker.world.origin.hash)[0]
        assert (pair.tracker, pair.state, pair.via) == ("c411", "active", "upload")

    def test_a_switch_turned_off_since_the_worker_started_is_read(self, worker: _Worker) -> None:
        """The configuration is read afresh: the publication is withdrawn and nothing leaves."""
        digest = worker.digest()
        started = worker.world.config
        worker.world.switch(accepts_uploads=False)

        assert worker.run(digest, started=started) == 0

        assert worker.world.publisher.sent == []

    def test_a_title_excluded_by_an_id_only_its_tunnel_knows_is_not_published(self, worker: _Worker) -> None:
        """Excluded once the search is past: only the publication's own gates can see it, by the tunnel's ids."""
        digest = worker.digest()
        pairs = worker.world.store.cross_seed_pairs
        worker.world.client.on_announce = lambda: pairs.exclude_title(
            title_keys("e" * 40, "movie", MediaRef(tmdb_id=1))
        )

        assert worker.run(digest) == 0

        assert worker.world.client.announces
        assert worker.world.publisher.sent == []

    @pytest.mark.parametrize(
        ("finished", "issue"), [(True, "sheet_changed"), (False, "correction_unfinished")], ids=["done", "under way"]
    )
    def test_a_sheet_read_before_a_correction_is_not_sent(
        self, worker: _Worker, tmp_path: Path, finished: bool, issue: str
    ) -> None:
        """What was read describes the former film: nothing leaves, and the pair says why."""
        digest = worker.digest()
        worker.correct(tmp_path / "Movie (2024)", finished=finished)

        assert worker.run(digest) == 0

        assert worker.world.publisher.sent == []
        assert worker.world.pair().upload_issue == issue

    def test_a_correction_made_while_the_files_are_announced_sends_nothing(
        self, worker: _Worker, tmp_path: Path
    ) -> None:
        """The medium is read again just before the sending, as the gates are."""
        digest = worker.digest()
        worker.world.client.on_announce = lambda: worker.correct(tmp_path / "Movie (2024)", finished=False)

        assert worker.run(digest) == 0

        assert worker.world.client.announces
        assert worker.world.publisher.sent == []
        assert worker.world.pair().upload_issue == "sheet_changed"

    def test_a_corrected_film_is_sent_as_the_library_holds_it(self, worker: _Worker, tmp_path: Path) -> None:
        """The ids and the presentation are the new film's, whose title the release's name bears too."""
        worker.library.conn.execute("DELETE FROM media_item")
        worker.library.conn.commit()
        worker.correct(tmp_path / "Movie (2024)", finished=True, title="Movie")

        assert worker.run(worker.digest()) == 0

        [sent] = worker.world.publisher.sent
        assert sent.tmdb_id == 2

    @pytest.mark.parametrize("read_before", [True, False], ids=["read before it", "read after it"])
    def test_a_corrected_film_the_release_does_not_name_is_not_sent(
        self, worker: _Worker, tmp_path: Path, read_before: bool
    ) -> None:
        """What the person has to settle is said, rather than the change it made to the sheet."""
        before = worker.digest()
        tunnel = worker.app.tunnels.by_hash(worker.world.origin.hash)
        assert tunnel is not None
        tunnel.staging_path = "/staging/Movie (2024)"
        worker.app.tunnels.save(tunnel)
        worker.correct(tmp_path / "Movie (2024)", finished=True)

        assert worker.run(before if read_before else worker.digest()) == 0

        assert worker.world.publisher.sent == []
        assert worker.world.pair().upload_issue == "other_medium_named"

    def test_a_title_excluded_as_the_medium_held_is_not_published(self, worker: _Worker, tmp_path: Path) -> None:
        """The exclusion of the film the folder was corrected into; the former one's stops nothing any more."""
        worker.library.conn.execute("DELETE FROM media_item")
        worker.library.conn.commit()
        worker.correct(tmp_path / "Movie (2024)", finished=True, title="Movie")
        digest = worker.digest()
        pairs = worker.world.store.cross_seed_pairs
        worker.world.client.on_announce = lambda: pairs.exclude_title(
            title_keys("e" * 40, "movie", MediaRef(tmdb_id=2))
        )

        assert worker.run(digest) == 0

        assert worker.world.client.announces
        assert worker.world.publisher.sent == []

    def test_a_spent_quota_keeps_the_request_and_the_next_day_publishes_once(self, worker: _Worker) -> None:
        """The publication waits with the lane."""
        digest = worker.digest()
        limit = worker.world.config.cross_seed.max_searches_per_day
        for _ in range(limit):
            assert not worker.world.store.cross_seed.claim_search(limit, 0, worker.world.wall()).spent

        assert worker.run(digest) == QUOTA_SPENT_EXIT
        assert worker.world.publisher.sent == []

        worker.world.wall.sleep(86_400)

        assert worker.run(digest) == 0
        assert len(worker.world.publisher.sent) == 1
