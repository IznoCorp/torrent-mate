"""What the worker keeps around an acquisition pass: what the commands did around the engine call.

The queued path must lose nothing of the direct one: the pass's ``pipeline_run`` row with its counts
(under the request's uid, so a supervisor adopting the worker settles it from there), the ownership
reconcile before a search, the reconcile then the reswitch before a grab, and the Redis
subscriber. Each test falls when its behaviour is removed.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._ports import AcquireStore
from personalscraper.acquire.detect import (
    DetectAction,
    DetectOutcome,
    DetectResult,
    DetectService,
    DetectStatus,
    DetectSummary,
)
from personalscraper.acquire.domain import FollowedSeries, WantedItem, WantedStatus
from personalscraper.acquire.reconcile import ReconcileSummary
from personalscraper.acquire.service import RunSummary
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent import TorrentUnreachableError
from personalscraper.app.composition import build_ownership_checker
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.acquisition_execution import AcquisitionEngine, PassRefused
from personalscraper.app.supervisor.events import RunProgressed
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    JobKind,
    RequestState,
    RunKind,
    RunTrigger,
    Settlement,
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.app.tunnels.closures import VanishedTunnels
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests.conftest import LoggedEvents
from tests.fixtures.torrent_scope import SCOPE, SCOPED_TORRENT_CONFIG
from tests.unit.app.supervisor import test_acquisition_kind as kind
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher
from tests.unit.app.supervisor.test_acquisition_kind import (
    _ADMIN,
    _Acquire,
    _Context,
    _Fake,
    _GrabCore,
    _run_worker,
    _running,
)

#: Each job and the ``pipeline_run`` command its pass is recorded under (v0's names).
_JOBS = [
    pytest.param(AcquisitionJob(JobKind.DETECT), "follow-detect", ["follow-detect"], id="detect"),
    pytest.param(AcquisitionJob(JobKind.SEARCH), "search", ["search"], id="search"),
    pytest.param(AcquisitionJob(JobKind.GRAB), "grab", ["grab"], id="grab"),
    pytest.param(
        AcquisitionJob(JobKind.PRIME, followed_id=7), "prime", ["follow-detect", "search", "grab"], id="prime"
    ),
]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


def _row(config: Config, uid: str) -> dict[str, Any]:
    """The ``pipeline_run`` row of a request.

    Args:
        config: The configuration.
        uid: The request's uid.

    Returns:
        The row, its ``steps_json`` parsed as ``steps``.
    """
    with sqlite3.connect(str(config.app_db_path)) as conn:
        conn.row_factory = sqlite3.Row
        found = conn.execute("SELECT * FROM pipeline_run WHERE run_uid = ?", (uid,)).fetchone()
    assert found is not None, "the worker wrote no row"
    row = dict(found)
    row["steps"] = json.loads(row["steps_json"] or "[]")
    return row


def _hooked(order: list[str], fake: _Fake, **extra: Any) -> AcquisitionEngine:
    """An engine whose passes and surroundings all append to one log.

    Args:
        order: The log.
        fake: The fake serving every pass; its calls go to *order* too.
        **extra: Engine fields to override.

    Returns:
        The engine.
    """

    def _before_search() -> ReconcileSummary:
        """Record the reconcile before a search.

        Returns:
            What it settled.
        """
        order.append("before_search")
        return ReconcileSummary(closed_owned=3, fell_back_to_episodes=1)

    def _before_grab() -> ReconcileSummary:
        """Record the reconcile and reswitch before a grab.

        Returns:
            What the reconcile settled.
        """
        order.append("before_grab")
        return ReconcileSummary(closed_owned=2, requeued_missing=4, confirmed_grabbed=5, fell_back_to_episodes=6)

    fields: dict[str, Any] = {
        "detect": fake,
        "search": fake,
        "grab": fake,
        "before_search": _before_search,
        "before_grab": _before_grab,
    }
    fields.update(extra)
    return AcquisitionEngine(**fields)


class _Logging(_Fake):
    """An engine fake that writes the name of each pass into the shared order log."""

    def __init__(self, order: list[str]) -> None:
        """Log into *order*.

        Args:
            order: The log.
        """
        super().__init__([])
        self.order = order

    def run(self, **kwargs: object) -> Any:
        """Record a detect or grab pass.

        Args:
            **kwargs: The call's keywords.

        Returns:
            The scripted answer.
        """
        self.order.append("detect" if "series" in kwargs else "grab")
        return super().run(**kwargs)

    def run_search(self, **kwargs: object) -> Any:
        """Record a search pass.

        Args:
            **kwargs: The call's keywords.

        Returns:
            The scripted answer.
        """
        self.order.append("search")
        return super().run_search(**kwargs)


class TestTheRow:
    """The worker's row is the pass's ``pipeline_run`` row, as the command's was."""

    @pytest.mark.parametrize(("job", "command", "steps"), _JOBS)
    def test_a_pass_writes_its_row_under_the_requests_uid(
        self, job: AcquisitionJob, command: str, steps: list[str], store: AppStore, test_config: Config
    ) -> None:
        """Kind ``maintenance``, v0's command name, the request's trigger, success, one counts entry per pass."""
        request = _running(store, job)

        assert _run_worker(store, test_config, request.uid, _hooked([], _Fake([]))) == 0

        row = _row(test_config, request.uid)
        assert (row["kind"], row["command"], row["trigger"], row["outcome"]) == (
            "maintenance",
            command,
            RunTrigger.WEB.value,
            "success",
        )
        assert [step["name"] for step in row["steps"]] == steps

    def test_a_commands_request_is_recorded_as_the_commands(self, store: AppStore, test_config: Config) -> None:
        """A pass the CLI asked reads ``cli`` on its row, not the row factory's default ``web``."""
        request = _running(store, AcquisitionJob(JobKind.GRAB), trigger=RunTrigger.CLI)

        assert _run_worker(store, test_config, request.uid, _hooked([], _Fake([]))) == 0

        assert _row(test_config, request.uid)["trigger"] == RunTrigger.CLI.value

    def test_the_counts_of_each_pass_are_the_commands(self, store: AppStore, test_config: Config) -> None:
        """Detect, search and grab carry the numbers their commands recorded, the reconcile's included."""
        fake = _Fake([])
        request = _running(store, AcquisitionJob(JobKind.PRIME, followed_id=7))

        _run_worker(store, test_config, request.uid, _hooked([], fake))

        detect, search, grab = (step["counts"] for step in _row(test_config, request.uid)["steps"])
        assert detect == {
            "detected": 2,
            "enqueued": 2,
            "skipped_owned": 0,
            "skipped_dup": 0,
            "skipped_covered": 0,
            "resurrected": 0,
            "closed_owned": 0,
            "ownership_unknown": 0,
            "skipped_partial": 0,
            "skipped_set_aside": 0,
            "follows_ended": 0,
        }
        assert search == {
            "available": 1,
            "waiting": 0,
            "unverified": 0,
            "abandoned": 0,
            "skipped": 0,
            "absorbed": 0,
            "closed_owned": 3,
            "fell_back_to_episodes": 1,
        }
        assert grab == {
            "grabbed": 1,
            "retried": 0,
            "abandoned": 0,
            "skipped": 0,
            "absorbed": 0,
            "closed_owned": 2,
            "requeued_missing": 4,
            "confirmed_grabbed": 5,
            "fell_back_to_episodes": 6,
        }

    def test_a_detect_on_a_blind_index_records_what_it_left_untouched(
        self, store: AppStore, test_config: Config, tmp_path: Path
    ) -> None:
        """A supervised detect over an index nobody can read says so on its row: not a bare success."""
        library = tmp_path / "library.db"
        library.write_bytes(b"this is not a sqlite database" * 64)
        acquire = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        acquire.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=1184918), title="Film", added_at=1, kind="movie"))

        class _RealDetect:
            """The production detect service over the production checker, its poll faked."""

            def run(self, **kwargs: Any) -> DetectResult:
                """Run the real service.

                Args:
                    **kwargs: The pass's keywords.

                Returns:
                    The real result.
                """
                service = DetectService(
                    store=acquire,
                    ownership=build_ownership_checker(
                        SimpleNamespace(  # type: ignore[arg-type]
                            indexer=SimpleNamespace(db_path=library), paths=SimpleNamespace(data_dir=tmp_path)
                        )
                    ),
                    registry=MagicMock(),
                    event_bus=EventBus(),
                    config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
                )
                with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
                    return service.run(**kwargs)

        request = _running(store, AcquisitionJob(JobKind.DETECT))
        try:
            _run_worker(store, test_config, request.uid, _hooked([], _Fake([]), detect=_RealDetect()))
        finally:
            acquire.close()

        (detect,) = (step["counts"] for step in _row(test_config, request.uid)["steps"])
        assert detect["ownership_unknown"] == 1
        assert detect["enqueued"] == 0

    def test_a_detect_names_the_follows_it_ended(self, store: AppStore, test_config: Config) -> None:
        """Counted among the owned, or said by the log alone: the run's page names the film and the show that left."""
        fake = _Fake([])
        actions = [
            DetectAction("movie", "Ferrari", None, None, None, None, DetectOutcome.FILM_ACQUIRED),
            DetectAction("movie", "Kept", None, None, None, None, DetectOutcome.SKIPPED_OWNED),
            DetectAction("show", "Nebula", None, None, None, None, DetectOutcome.SHOW_ENDED),
        ]
        fake.detected = DetectResult(DetectStatus.OK, actions, DetectSummary(skipped_owned=2))
        request = _running(store, AcquisitionJob(JobKind.DETECT))

        _run_worker(store, test_config, request.uid, _hooked([], fake))

        (step,) = _row(test_config, request.uid)["steps"]
        assert [(one["code"], one["params"]) for one in step["reason_codes"]] == [
            ("step.follow.film_ended", {"name": "Ferrari"}),
            ("step.follow.show_ended", {"name": "Nebula"}),
        ]
        assert step["counts"]["follows_ended"] == 2

    def test_a_grab_names_the_download_it_switched(self, store: AppStore, test_config: Config) -> None:
        """The run's page said « récupérés : 2 » and no title."""
        request = _running(store, AcquisitionJob(JobKind.GRAB))
        named = StepReason(StepReasonCode.GRAB_STOPPED, {"name": "Nebula", "stopped": "Nebula.S01E01"})

        _run_worker(store, test_config, request.uid, _hooked([], _Fake([]), replaced=lambda: [named]))

        (step,) = _row(test_config, request.uid)["steps"]
        assert [(one["code"], one["params"]) for one in step["reason_codes"]] == [
            ("step.grab.stopped", {"name": "Nebula", "stopped": "Nebula.S01E01"})
        ]

    @pytest.mark.parametrize("ended", [0, 3])
    def test_a_detect_gives_one_notice_for_all_the_follows_it_ended(
        self, ended: int, store: AppStore, test_config: Config
    ) -> None:
        """Nine follows left on the first morning and nobody was told; one notice, or none when nothing ended."""
        fake, told = _Fake([]), []
        actions = [
            DetectAction("show", f"Show {one}", None, None, None, None, DetectOutcome.SHOW_ENDED)
            for one in range(ended)
        ]
        fake.detected = DetectResult(DetectStatus.OK, actions, DetectSummary())
        request = _running(store, AcquisitionJob(JobKind.DETECT))

        def tell(run_uid: str, follows: object) -> None:
            """Keep the notice."""
            told.append((run_uid, follows))

        _run_worker(store, test_config, request.uid, _hooked([], fake, follows_ended=tell))

        assert told == ([(request.uid, tuple(actions))] if ended else [])

    def test_a_detect_that_polled_nothing_records_no_counts(self, store: AppStore, test_config: Config) -> None:
        """``no_active`` / ``no_match`` is a success row with no numbers, as the command's was."""
        fake = _Fake([])
        fake.detected = DetectResult(DetectStatus.NO_ACTIVE, [], DetectSummary())
        request = _running(store, AcquisitionJob(JobKind.DETECT))

        _run_worker(store, test_config, request.uid, _hooked([], fake))

        row = _row(test_config, request.uid)
        assert (row["outcome"], row["steps"]) == ("success", [])

    def test_a_pass_that_exits_non_zero_closes_its_row_in_error(self, store: AppStore, test_config: Config) -> None:
        """A follow the detect cannot find ends the request in error, and its row says so."""
        fake = _Fake([])
        fake.detected = DetectResult(DetectStatus.NO_MATCH, [], DetectSummary())
        request = _running(store, AcquisitionJob(JobKind.DETECT, followed_id=7))

        assert _run_worker(store, test_config, request.uid, _hooked([], fake)) == worker.FAILED_EXIT

        assert _row(test_config, request.uid)["outcome"] == "error"

    def test_a_pass_that_raises_closes_its_row_in_error(self, store: AppStore, test_config: Config) -> None:
        """An exception from the engine is the row's error."""

        def _boom() -> ReconcileSummary:
            """Fail.

            Raises:
                RuntimeError: Always.
            """
            raise RuntimeError("tracker exploded")

        request = _running(store, AcquisitionJob(JobKind.SEARCH))

        code = _run_worker(store, test_config, request.uid, _hooked([], _Fake([]), before_search=_boom))

        assert code == worker.FAILED_EXIT
        row = _row(test_config, request.uid)
        assert (row["outcome"], row["error"]) == ("error", "tracker exploded")

    def test_an_adopted_worker_is_settled_from_its_row(self, store: AppStore, test_config: Config) -> None:
        """A supervisor that finds the finished worker gone settles ``success`` from the row, not ``interrupted``."""
        request = _running(store, AcquisitionJob(JobKind.GRAB))
        assert _run_worker(store, test_config, request.uid, _hooked([], _Fake([]))) == 0
        runs = RunService(store=store, data_dir=test_config.paths.data_dir)
        adopter = Supervisor(
            store=store,
            runs=runs,
            system_actor=lambda: _ADMIN,
            event_bus=EventBus(),
            config=test_config,
            launcher=FakeWorkerLauncher(),
            pid=100,
            host="host-a",
            pid_alive=lambda _pid: False,
        )

        adopter.tick_admission()

        settled = store.runs.get(request.uid)
        assert settled is not None
        assert (settled.state, settled.settlement) == (RequestState.SETTLED, Settlement.SUCCESS)


class TestTheSurroundings:
    """What ran around the engine call in the commands runs around it in the worker."""

    def test_a_search_is_reconciled_first(self, store: AppStore, test_config: Config) -> None:
        """The ownership reconcile precedes the search."""
        order: list[str] = []
        request = _running(store, AcquisitionJob(JobKind.SEARCH))

        _run_worker(store, test_config, request.uid, _hooked(order, _Logging(order)))

        assert order == ["before_search", "search"]

    def test_a_grab_is_reconciled_and_reswitched_first(self, store: AppStore, test_config: Config) -> None:
        """The reconcile and the reswitch precede the grab."""
        order: list[str] = []
        request = _running(store, AcquisitionJob(JobKind.GRAB))

        _run_worker(store, test_config, request.uid, _hooked(order, _Logging(order)))

        assert order == ["before_grab", "grab"]

    def test_a_primes_grab_is_reconciled_after_its_search(self, store: AppStore, test_config: Config) -> None:
        """As v0's three processes: detect, then the search and its reconcile, then the grab and its own."""
        order: list[str] = []
        request = _running(store, AcquisitionJob(JobKind.PRIME, followed_id=7))

        _run_worker(store, test_config, request.uid, _hooked(order, _Logging(order)))

        assert order == ["detect", "before_search", "search", "before_grab", "grab"]


class _Closing:
    """A publisher that records its closing.

    Attributes:
        log: Where it records.
        name: Its name in the log.
    """

    def __init__(self, log: list[str], name: str) -> None:
        """Record into *log*.

        Args:
            log: The log.
            name: The name.
        """
        self.log = log
        self.name = name

    def close(self) -> None:
        """Record the closing."""
        self.log.append(f"{self.name}_closed")


#: What each stand-in was handed: its positional and keyword arguments, by recorded name.
_Handed = dict[str, tuple[tuple[object, ...], dict[str, object]]]


@contextmanager
def _opened(
    test_config: Config,
    job: AcquisitionJob,
    order: list[str],
    *,
    context: _Context | None = None,
    settings: object | None = None,
    handed: _Handed | None = None,
    reconciled: ReconcileSummary | None = None,
) -> Iterator[AcquisitionEngine]:
    """The default opener over a fake CLI boundary, its surroundings replaced by recorders.

    Args:
        test_config: The configuration.
        job: The job.
        order: Where the surroundings record.
        context: The boundary's context; a fresh one when ``None``.
        settings: The settings the opener is given.
        handed: Receives what each stand-in is handed, when a test reads it.
        reconciled: What the reconcile stand-ins answer; one closed row when ``None``.

    Yields:
        The engine.
    """

    def _recorder(name: str, answer: object) -> Any:
        """A stand-in that records its call.

        Args:
            name: The name recorded.
            answer: What it returns.

        Returns:
            The stand-in.
        """

        def _call(*args: object, **kwargs: object) -> object:
            """Record and answer.

            Args:
                *args: The call's positional arguments.
                **kwargs: The call's keywords.

            Returns:
                The scripted answer.
            """
            order.append(name)
            if handed is not None:
                handed[name] = (args, kwargs)
            return answer

        return _call

    context = context if context is not None else _Context(_Acquire(grab=_GrabCore()))
    surroundings = "personalscraper.commands.acquisition_surroundings"
    reconciled = reconciled if reconciled is not None else ReconcileSummary(closed_owned=1)
    with (
        patch("personalscraper.cli_helpers.per_step_boundary", kind.TestOpenEngine._boundary(context, [])),
        patch("personalscraper.acquire.build_search_service", lambda *_: _Fake([])),
        patch(f"{surroundings}.reconcile_before_search", _recorder("reconcile_before_search", reconciled)),
        patch(f"{surroundings}.reconcile_before_run", _recorder("reconcile_before_run", reconciled)),
        patch(f"{surroundings}.reswitch_before_run", _recorder("reswitch_before_run", ())),
        patch(
            "personalscraper.subscribers.redis_stream.build_redis_publisher",
            _recorder("redis_built", _Closing(order, "redis")),
        ),
        worker.open_engine(test_config, settings, job) as engine,  # type: ignore[arg-type]
    ):
        yield engine


def _assert_same(actual: tuple[object, ...], *expected: object) -> None:
    """Assert that *actual* holds the very objects expected, in order: an equal stand-in is not the same wiring.

    Args:
        actual: What a stand-in was handed.
        *expected: The objects it must be.
    """
    assert len(actual) == len(expected), actual
    for got, wanted in zip(actual, expected, strict=True):
        assert got is wanted, f"handed {got!r}, expected {wanted!r}"


class TestOpenEngineSurroundings:
    """The default opener wires the commands' own surroundings."""

    def test_the_search_reconcile_is_the_commands(self, test_config: Config) -> None:
        """``before_search`` is the search command's ownership sweep."""
        order: list[str] = []
        with _opened(test_config, AcquisitionJob(JobKind.SEARCH), order) as engine:
            assert engine.before_search() == ReconcileSummary(closed_owned=1)

        assert order == ["redis_built", "reconcile_before_search", "redis_closed"]

    def test_the_grab_reconciles_then_reswitches(self, test_config: Config) -> None:
        """``before_grab`` is the grab command's reconcile, then its reswitch, and answers the reconcile."""
        order: list[str] = []
        with _opened(test_config, AcquisitionJob(JobKind.GRAB), order) as engine:
            assert engine.before_grab() == ReconcileSummary(closed_owned=1)

        assert order == ["redis_built", "reconcile_before_run", "reswitch_before_run", "redis_closed"]

    def test_a_check_reconciles_and_never_reswitches(self, test_config: Config) -> None:
        """A reswitch moves torrents a check did not detect: it stays with the scheduled grab."""
        order: list[str] = []
        with _opened(test_config, AcquisitionJob(JobKind.CHECK), order) as engine:
            assert engine.detect is not None and engine.search is not None and engine.grab is not None
            assert engine.before_grab() == ReconcileSummary(closed_owned=1)

        assert order == ["redis_built", "reconcile_before_run", "redis_closed"]

    def test_a_search_by_hand_is_given_the_grab_and_never_reswitches(self, test_config: Config) -> None:
        """It takes what it found (the operator, 2026-12-31), and no older download is burnt nor removed for it."""
        order: list[str] = []
        with _opened(test_config, AcquisitionJob(JobKind.SEARCH, followed_id=7), order) as engine:
            assert engine.search is not None and engine.grab is not None
            assert engine.before_grab() == ReconcileSummary(closed_owned=1)
        assert order == ["redis_built", "reconcile_before_run", "redis_closed"]

        with _opened(test_config, AcquisitionJob(JobKind.SEARCH), []) as engine:
            assert engine.grab is None, "the schedule's search takes nothing"

    def test_a_prime_held_to_rows_reconciles_and_never_reswitches(self, test_config: Config) -> None:
        """A reswitch removes torrents: a pass limited to the requests a profile refused never runs it."""
        order: list[str] = []
        held = AcquisitionJob(JobKind.PRIME, followed_id=7, wanted_ids=(3,))
        with _opened(test_config, held, order) as engine:
            assert engine.before_grab() == ReconcileSummary(closed_owned=1)
        assert order == ["redis_built", "reconcile_before_run", "redis_closed"]

        order.clear()
        with _opened(test_config, AcquisitionJob(JobKind.PRIME, followed_id=7), order) as engine:
            engine.before_grab()
        assert "reswitch_before_run" in order, "the whole amorce of a follow keeps it"

    def test_a_check_says_on_its_own_bus_that_its_figures_moved(self, test_config: Config) -> None:
        """The screen that is open reads the figures again at each of them."""
        context = _Context(_Acquire(grab=_GrabCore()))
        heard: list[RunProgressed] = []
        context.event_bus.subscribe(RunProgressed, heard.append)
        with _opened(test_config, AcquisitionJob(JobKind.CHECK), [], context=context) as engine:
            engine.progressed(RunUid("check-1"))

        assert [(one.uid, one.kind) for one in heard] == [("check-1", RunKind.ACQUISITION)]

    @pytest.mark.parametrize("kind_", [JobKind.GRAB, JobKind.PRIME])
    def test_a_blind_reconcile_is_not_followed_by_the_reswitch(self, test_config: Config, kind_: JobKind) -> None:
        """A grab (or a prime's grab) whose reconcile could not read the library reswitches nothing.

        The reconcile closed no owned row, so a reswitch would requeue rows, burn a release and delete a
        torrent on a pass that opens, closes and requeues nothing. The CLI exits before its reswitch; the
        supervised pass answers the blind sweep the same way.
        """
        order: list[str] = []
        blind = ReconcileSummary(unknown=1, unknown_reason="never_scanned")
        with _opened(test_config, AcquisitionJob(kind_, followed_id=7), order, reconciled=blind) as engine:
            assert engine.before_grab() is blind

        assert order == ["redis_built", "reconcile_before_run", "redis_closed"]

    def test_the_redis_publisher_is_closed_when_the_pass_raises(self, test_config: Config) -> None:
        """The publisher streams every event of the pass and is closed whatever happens."""
        order: list[str] = []
        with pytest.raises(RuntimeError), _opened(test_config, AcquisitionJob(JobKind.DETECT), order):
            raise RuntimeError("detect failed")

        assert order == ["redis_built", "redis_closed"]

    def test_the_search_reconcile_and_the_publisher_are_on_the_passs_bus(self, test_config: Config) -> None:
        """On another bus the publisher would stream nothing and the sweep's events would be lost."""
        context = _Context(_Acquire(grab=_GrabCore()))
        handed: _Handed = {}
        with _opened(test_config, AcquisitionJob(JobKind.SEARCH), [], context=context, handed=handed) as engine:
            engine.before_search()

        _assert_same(handed["redis_built"][0], context.event_bus, test_config.web)
        _assert_same(handed["reconcile_before_search"][0][:2], context.acquire, context.event_bus)

    def test_the_grabs_reconcile_and_reswitch_are_on_the_passs_bus(self, test_config: Config) -> None:
        """The download and reswitch events of a grab reach the subscribers of its own bus."""
        context = _Context(_Acquire(grab=_GrabCore()))
        handed: _Handed = {}
        with _opened(test_config, AcquisitionJob(JobKind.GRAB), [], context=context, handed=handed) as engine:
            engine.before_grab()

        for name in ("reconcile_before_run", "reswitch_before_run"):
            _assert_same(handed[name][0][:2], context.acquire, context.event_bus)

    def test_the_grab_reconciles_and_reswitches_under_the_instances_torrent_scope(self, test_config: Config) -> None:
        """In a shared client, an unscoped reswitch could delete another instance's torrent."""
        scoped = test_config.model_copy(update={"torrent": SCOPED_TORRENT_CONFIG})
        handed: _Handed = {}
        with _opened(scoped, AcquisitionJob(JobKind.GRAB), [], handed=handed) as engine:
            engine.before_grab()

        for name in ("reconcile_before_run", "reswitch_before_run"):
            assert handed[name][1] == {"scope": SCOPE}, name

    def test_with_the_tunnels_on_the_grab_s_reconcile_is_handed_the_environment_s_tunnels(
        self, test_config: Config, tmp_path: Path
    ) -> None:
        """A vanished torrent closes its tunnel before its row is requeued (K4b P10): the sweep gets the tunnels."""
        tunnels_on = test_config.model_copy(deep=True)
        tunnels_on.pipeline.tunnels.enabled = True
        tunnels_on.paths.data_dir = tmp_path / "data"
        tunnels_on.paths.data_dir.mkdir()
        handed: _Handed = {}
        with _opened(tunnels_on, AcquisitionJob(JobKind.GRAB), [], handed=handed) as engine:
            engine.before_grab()

        assert isinstance(handed["reconcile_before_run"][1]["vanished"], VanishedTunnels)


class TestAPassRefusedBeforeItRan:
    """An obstacle the engine knows is named in the run's row, and is no crash in the log."""

    def test_a_library_that_cannot_be_read_is_named_and_leaves_no_trace_of_a_crash(
        self, store: AppStore, test_config: Config, logged_events: LoggedEvents
    ) -> None:
        """It was recorded « engine_error », under a traceback: a disk to plug in read as a breakdown."""
        job = AcquisitionJob(JobKind.SEARCH)
        request = _running(store, job)
        blind = ReconcileSummary(unknown=1, unknown_reason="never_scanned")
        with logged_events() as events, _opened(test_config, job, [], reconciled=blind) as engine:
            code = _run_worker(store, test_config, request.uid, engine)

        assert (code, _row(test_config, request.uid)["error_code"]) == (worker.FAILED_EXIT, "library_unread")
        named = {event["event"] for event in events if event["log_level"] == "error"}
        assert named == {"worker.acquisition_pass_blind", "worker.refused"}


class TestAFollowLeftWhileItsRequestWaited:
    """A follow paused or removed before its pass ran leaves nothing to do; one that never existed is an error.

    Each passes through the real opener, store and detection: whether the follow left is read where its pass
    finds it, not told by a fake.
    """

    #: What a person had chosen for the follow, in the named-release cases.
    _RELEASE = "Show.S01E01.1080p"

    def _ran(
        self,
        app: AppStore,
        config: Config,
        tmp_path: Path,
        logged_events: LoggedEvents,
        *,
        kind_asked: JobKind,
        leave: Callable[[AcquireStore, int], None],
        release: str | None = None,
        unknown: bool = False,
        row_status: WantedStatus | None = None,
    ) -> tuple[int, dict[str, Any], list[dict[str, Any]]]:
        """Follow a show, ask a pass of it, let it leave, then run the pass.

        Args:
            app: The runs' store.
            config: The configuration.
            tmp_path: Where the acquire store lives.
            logged_events: The log's capture.
            kind_asked: The pass.
            leave: What happens to the follow before the pass runs.
            release: The release named, for a grab.
            unknown: Whether the job names a follow that never existed.
            row_status: Where the wanted row the release was picked on stands when the pass runs; ``None`` for a
                job that names no row.

        Returns:
            The exit code, the run's row and what the worker logged at warning or above.
        """
        acquire = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        core = _GrabCore()
        core.service = _Fake([])
        core.service.grabbed = RunSummary()
        context = _Context(_Acquire(grab=core))
        context.acquire.store = acquire  # type: ignore[attr-defined]
        try:
            follow = acquire.follow.add(
                FollowedSeries(media_ref=MediaRef(tvdb_id=5000001), title="Autumn Quarry", added_at=1, kind="show")
            )
            wanted_id = None
            if row_status is not None:
                ref = MediaRef(tvdb_id=5000001)
                picked = WantedItem(
                    media_ref=ref,
                    kind="episode",
                    status=row_status,
                    enqueued_at=1,
                    followed_id=follow,
                    season=1,
                    episode=1,
                )
                wanted_id = acquire.wanted.add(picked)
            target = follow + 40 if unknown else follow
            job = AcquisitionJob(kind_asked, followed_id=target, release=release, wanted_id=wanted_id)
            request = _running(app, job)
            leave(acquire, follow)
            with logged_events() as events, _opened(config, job, [], context=context) as engine:
                code = _run_worker(app, config, request.uid, engine)
        finally:
            acquire.close()
        # The fake boundary has no push relay, which warns on its own: the worker's events alone are read.
        alerts = [e for e in events if e["log_level"] in ("warning", "error") and e["event"].startswith("worker.")]
        return code, _row(config, request.uid), alerts

    @pytest.mark.parametrize("asked", [JobKind.PRIME, JobKind.DETECT])
    @pytest.mark.parametrize("removed", [False, True], ids=["paused", "removed"])
    def test_its_check_ends_done_with_no_alert(
        self,
        store: AppStore,
        test_config: Config,
        tmp_path: Path,
        logged_events: LoggedEvents,
        asked: JobKind,
        removed: bool,
    ) -> None:
        """Paused or removed: exit 0, a row that succeeded, and nothing the hourly health check counts."""
        code, row, alerts = self._ran(
            store, test_config, tmp_path, logged_events, kind_asked=asked, leave=_removes if removed else _pauses
        )

        assert (code, row["outcome"], row["error_code"], alerts) == (0, "success", None, [])

    def test_the_release_a_person_named_ends_done_with_no_alert(
        self, store: AppStore, test_config: Config, tmp_path: Path, logged_events: LoggedEvents
    ) -> None:
        """A grab of a named release whose follow was paused since took nothing: that is what the pause asked."""
        code, row, alerts = self._ran(
            store,
            test_config,
            tmp_path,
            logged_events,
            kind_asked=JobKind.GRAB,
            leave=_pauses,
            release=self._RELEASE,
        )

        assert (code, row["outcome"], [one["status"] for one in row["steps"]], alerts) == (
            0,
            "success",
            ["success"],
            [],
        )

    def test_the_release_named_for_a_follow_at_work_still_fails(
        self, store: AppStore, test_config: Config, tmp_path: Path, logged_events: LoggedEvents
    ) -> None:
        """The follow is there and its release was not taken: the person is told, as before."""
        code, row, _ = self._ran(
            store,
            test_config,
            tmp_path,
            logged_events,
            kind_asked=JobKind.GRAB,
            leave=lambda *_: None,
            release=self._RELEASE,
        )

        assert (code, row["error_code"]) == (worker.FAILED_EXIT, "release_not_taken")

    @pytest.mark.parametrize(
        ("status", "said"),
        [
            ("grabbed", "release_already_chosen"),
            ("absorbed", "release_already_chosen"),
            ("done", "release_already_chosen"),
            ("available", "release_not_taken"),
        ],
    )
    def test_a_release_picked_after_another_was_taken_says_so(
        self,
        store: AppStore,
        test_config: Config,
        tmp_path: Path,
        logged_events: LoggedEvents,
        status: WantedStatus,
        said: str,
    ) -> None:
        """Another pick, or the engine, took one first: the run says that, and it is no error to look into."""
        code, row, alerts = self._ran(
            store,
            test_config,
            tmp_path,
            logged_events,
            kind_asked=JobKind.GRAB,
            leave=lambda *_: None,
            release=self._RELEASE,
            row_status=status,
        )

        assert (code, row["error_code"]) == (worker.FAILED_EXIT, said)
        assert ("worker.acquisition_release_not_taken" in [one["event"] for one in alerts]) is (status == "available")

    def test_a_follow_that_never_existed_stays_an_error(
        self, store: AppStore, test_config: Config, tmp_path: Path, logged_events: LoggedEvents
    ) -> None:
        """No row holds the id asked: something is wrong, and the log says so at error."""
        code, row, alerts = self._ran(
            store,
            test_config,
            tmp_path,
            logged_events,
            kind_asked=JobKind.PRIME,
            leave=lambda *_: None,
            unknown=True,
        )

        assert (code, row["error_code"]) == (worker.FAILED_EXIT, "follow_not_active")
        assert "worker.acquisition_follow_not_found" in [e["event"] for e in alerts if e["log_level"] == "error"]


def _pauses(acquire: AcquireStore, follow: int) -> None:
    """Pause a follow, as « Mettre en pause » writes it.

    Args:
        acquire: The store.
        follow: The follow's row.
    """
    acquire.follow.set_active(follow, False)


def _removes(acquire: AcquireStore, follow: int) -> None:
    """Remove a follow, as « Retirer le suivi » leaves its row: kept, marked and inactive.

    Args:
        acquire: The store.
        follow: The follow's row.
    """
    acquire.requesters.save_follow(follow, [], removed_at=5, min_resolution=None, active=False, scope="follow")


class TestAPassWhoseTorrentClientDoesNotAnswer:
    """A follow made while qBittorrent is down is detected and searched; only its grab waits."""

    @pytest.mark.parametrize("kind_", [JobKind.PRIME, JobKind.CHECK, JobKind.GRAB])
    def test_the_engine_opens_and_only_the_grab_is_refused(self, test_config: Config, kind_: JobKind) -> None:
        """The three services are there; the grab says the client did not answer, before trying any release."""
        client = MagicMock()
        client.get_all_hashes.side_effect = TorrentUnreachableError(
            provider="qbittorrent", http_status=0, message="refused"
        )
        context = _Context(_Acquire(grab=_GrabCore()))
        context.torrent_client = client  # type: ignore[attr-defined]
        order: list[str] = []
        job = AcquisitionJob(kind_, followed_id=None if kind_ is JobKind.CHECK else 7)

        with _opened(test_config, job, order, context=context) as engine:
            client.get_all_hashes.assert_not_called()
            if kind_ is not JobKind.GRAB:
                assert engine.detect is not None and engine.search is not None
                engine.before_search()
            with pytest.raises(PassRefused) as refused:
                engine.before_grab()

        assert refused.value.code is RunErrorCode.TORRENT_CLIENT_UNREAD
        assert "reconcile_before_run" not in order and "reswitch_before_run" not in order
