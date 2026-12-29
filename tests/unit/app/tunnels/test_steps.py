"""Unit tests for the rung runner, :func:`run_tunnel` (K4b P7, DESIGN § 2.2, § 2.7).

A fake staging and fake kernels: the runner climbs the rungs in order, each persisted on entry and
on exit, under the tunnel's lock; a kernel that raises blocks the tunnel ``step_error`` with its
rung named; a resumed tunnel starts at its persisted rung, never back at ingest.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger, TunnelAction
from personalscraper.app.tunnels.blocks import DETAIL_STEP_REASON, RungRefused, RungWithout
from personalscraper.app.tunnels.events import TunnelBlocked, TunnelClosed, TunnelDone
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    Resumes,
    Rung,
    RungState,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.read_model import _failed_reason
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.app.tunnels.steps import (
    PlacementChanged,
    RungKernel,
    RungSuperseded,
    TunnelRunContext,
    TunnelRunOutcome,
    block_failed_execution,
    run_tunnel,
)
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.dispatch.filing_signal import stop_if_asked
from personalscraper.lock import acquire_tunnel_lock, any_tunnel_active, release_tunnel_lock, tunnel_locks_dir_for
from personalscraper.reports.reasons import StepReason, StepReasonCode

#: The rungs these tunnels climb: every one but Plex, whose kernel is only there with a Plex token.
_ENGINE_RUNGS = [rung for rung in Rung if rung is not Rung.PLEX]


class _Clock:
    """A clock that ticks one second at each read."""

    def __init__(self) -> None:
        """Start at epoch 1000."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Read it, then move it on.

        Returns:
            The epoch.
        """
        self.now += 1
        return self.now


class _Kernels:
    """Fake kernels over a fake staging: each moves the medium into a folder named after its rung.

    Attributes:
        calls: The rungs run, in order, with the medium each was handed.
        seen: What the store held for the tunnel while each kernel ran: its rung and that stay's state.
        locked: Whether a tunnel lock was live while each kernel ran.
        raises_on: The rung whose kernel raises, if any.
        raises: What it raises; a ``RuntimeError`` by default.
    """

    def __init__(self, repository: TunnelRepository, staging: Path, data_dir: Path) -> None:
        """Record nothing yet.

        Args:
            repository: The store the kernels read the tunnel back from.
            staging: The fake staging root.
            data_dir: The data directory the tunnel locks live under.
        """
        self.calls: list[tuple[Rung, Path | None]] = []
        self.seen: list[tuple[Rung | None, RungState]] = []
        self.locked: list[bool] = []
        self.raises_on: Rung | None = None
        self.raises: Exception | None = None
        self._repository = repository
        self._staging = staging
        self._data_dir = data_dir

    def kernel(self, rung: Rung) -> RungKernel:
        """The fake kernel of one rung.

        Args:
            rung: The rung.

        Returns:
            A kernel that records its call and moves the medium to ``<staging>/<rung>``.
        """

        def run(tunnel: Tunnel, medium: Path | None) -> Path | None:
            stored = self._repository.get(tunnel.id)
            assert stored is not None
            self.seen.append((stored.rung, stored.rungs[-1].state))
            self.locked.append(any_tunnel_active(tunnel_locks_dir_for(self._data_dir)))
            self.calls.append((rung, medium))
            if rung is self.raises_on:
                raise self.raises or RuntimeError(f"the {rung} kernel broke")
            moved = self._staging / rung.value
            moved.mkdir(parents=True, exist_ok=True)
            return moved

        return run

    def all(self) -> dict[Rung, RungKernel]:
        """Every engine rung's fake kernel; none for Plex.

        Returns:
            The kernels by rung.
        """
        return {rung: self.kernel(rung) for rung in _ENGINE_RUNGS}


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


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """The data directory the locks live under.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        ``<tmp>/data``, created.
    """
    path = tmp_path / "data"
    path.mkdir()
    return path


@pytest.fixture
def kernels(store: AppStore, tmp_path: Path, data_dir: Path) -> _Kernels:
    """The fake kernels over a fake staging.

    Args:
        store: The store.
        tmp_path: The test's temporary directory.
        data_dir: The data directory.

    Returns:
        The fakes.
    """
    return _Kernels(store.tunnels, tmp_path / "staging", data_dir)


def _queued(store: AppStore, tunnel_id: str = "tunnel-1") -> Tunnel:
    """Store a tunnel queued for its first rung, as an arrival opens it.

    Args:
        store: The store.
        tunnel_id: Its id.

    Returns:
        The stored tunnel.
    """
    tunnel = Tunnel(id=TunnelId(tunnel_id), created_at=900, updated_at=900, info_hash="a" * 40)
    store.tunnels.save(tunnel)
    return tunnel


def _context(store: AppStore, kernels: _Kernels, data_dir: Path) -> TunnelRunContext:
    """The runner's context over the test's store, fakes and clock.

    Args:
        store: The store.
        kernels: The fake kernels.
        data_dir: The data directory.

    Returns:
        The context.
    """
    return TunnelRunContext(
        tunnels=store.tunnels,
        kernels=kernels.all(),
        data_dir=data_dir,
        event_bus=EventBus(),
        clock=_Clock(),
        writer_running=lambda: False,
    )


def _read(store: AppStore, tunnel_id: str = "tunnel-1") -> Tunnel:
    """Read a tunnel back.

    Args:
        store: The store.
        tunnel_id: Its id.

    Returns:
        The tunnel.
    """
    tunnel = store.tunnels.get(TunnelId(tunnel_id))
    assert tunnel is not None
    return tunnel


class TestTheClimb:
    """A tunnel runs its rungs in order, each persisted, and ends done."""

    def test_the_rungs_run_in_order_each_persisted(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path
    ) -> None:
        """Every engine rung once, in order; each stay saved running before its kernel, done after."""
        _queued(store)

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        assert outcome is TunnelRunOutcome.DONE
        assert [rung for rung, _ in kernels.calls] == _ENGINE_RUNGS
        assert kernels.seen == [(rung, RungState.RUNNING) for rung in _ENGINE_RUNGS]
        tunnel = _read(store)
        assert tunnel.state is TunnelState.DONE
        assert [(entry.rung, entry.state) for entry in tunnel.rungs] == [
            (rung, RungState.DONE) for rung in _ENGINE_RUNGS
        ]
        assert all(entry.left_at is not None for entry in tunnel.rungs)

    def test_a_trailer_that_did_not_come_never_stops_the_filing(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path
    ) -> None:
        """The tunnel files its medium and ends done; its trailers stay is left, never said done.

        Design: docs/reference/trailers.md#what-the-journey-says
        Contract: A filing never waits on its trailer nor fails for it.
        """
        _queued(store)
        kernels.raises_on, kernels.raises = Rung.TRAILERS, RungWithout("no trailer came")

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        tunnel = _read(store)
        assert (outcome, tunnel.state) == (TunnelRunOutcome.DONE, TunnelState.DONE)
        assert [rung for rung, _ in kernels.calls] == _ENGINE_RUNGS
        assert [stay.rung for stay in tunnel.rungs if stay.state is not RungState.DONE] == [Rung.TRAILERS]
        assert tunnel.without_trailer
        assert not tunnel.blocks

    def test_each_rung_is_handed_the_medium_the_one_before_left(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path
    ) -> None:
        """The medium moves between rungs (ingest, sort, a rename): each kernel gets where the last put it."""
        _queued(store)

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        staging = tmp_path / "staging"
        handed = [medium for _, medium in kernels.calls]
        assert handed == [None, *(staging / rung.value for rung in _ENGINE_RUNGS[:-1])]
        assert _read(store).staging_path == str(staging / Rung.DISPATCH.value)

    def test_the_tunnel_lock_is_held_for_the_run_and_released_after(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """Every kernel runs under a live tunnel lock (a pipeline run backs off from it); none is left after."""
        _queued(store)

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        assert kernels.locked == [True] * len(_ENGINE_RUNGS)
        assert not any_tunnel_active(tunnel_locks_dir_for(data_dir))

    def test_a_tunnel_already_locked_runs_nothing(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """Its lock held by a live process: no kernel runs, the tunnel is left as it was."""
        _queued(store)
        held = acquire_tunnel_lock(Path("tunnel-1"), lambda: False, tunnel_locks_dir_for(data_dir))
        assert held is not None
        try:
            outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))
        finally:
            release_tunnel_lock(held)

        assert outcome is TunnelRunOutcome.LOCKED
        assert kernels.calls == []
        assert _read(store).state is TunnelState.QUEUED

    def test_an_ended_tunnel_runs_nothing(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """A tunnel already done (or closed) is not run again: no kernel, nothing written."""
        tunnel = _queued(store)
        tunnel.done(950)
        store.tunnels.save(tunnel)

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        assert outcome is TunnelRunOutcome.IDLE
        assert kernels.calls == []

    def test_an_unknown_tunnel_runs_nothing(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """No such tunnel: nothing to run."""
        assert run_tunnel(TunnelId("nobody"), _context(store, kernels, data_dir)) is TunnelRunOutcome.IDLE
        assert kernels.calls == []


def test_a_context_built_without_a_writer_read_is_refused(store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
    """No silent « no writer »: the read of the writer is a required argument of the run's context."""
    with pytest.raises(TypeError, match="writer_running"):
        TunnelRunContext(  # type: ignore[call-arg]
            tunnels=store.tunnels, kernels=kernels.all(), data_dir=data_dir, event_bus=EventBus()
        )


class TestTheWriter:
    """A tunnel is refused while a writer of the pipeline lane runs, read from ``app.db`` and not from a file."""

    def _admitted_not_started(self, store: AppStore) -> None:
        """Store a pipeline request the supervisor admitted and whose worker has not started.

        Args:
            store: The store.
        """
        request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), time.time())
        request.admit(None, time.time())
        store.runs.insert(request)

    def _context_reading(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> TunnelRunContext:
        """The runner's context, its writer read from the store as the worker reads it.

        Args:
            store: The store.
            kernels: The fake kernels.
            data_dir: The data directory.

        Returns:
            The context.
        """
        read = hold.reader(store, pid_alive=lambda pid: True)
        return TunnelRunContext(
            tunnels=store.tunnels,
            kernels=kernels.all(),
            data_dir=data_dir,
            event_bus=EventBus(),
            clock=_Clock(),
            writer_running=lambda: hold.excludes(read()),
        )

    def test_a_request_admitted_and_not_started_refuses_the_tunnel(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """The worker is not started yet, and the tunnel's lock is refused."""
        _queued(store)
        self._admitted_not_started(store)

        outcome = run_tunnel(TunnelId("tunnel-1"), self._context_reading(store, kernels, data_dir))

        assert outcome is TunnelRunOutcome.LOCKED
        assert kernels.calls == []
        assert not any_tunnel_active(tunnel_locks_dir_for(data_dir))

    def test_no_writer_leaves_the_tunnel_to_run(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """Nothing writes: the same context lets the tunnel climb."""
        _queued(store)

        outcome = run_tunnel(TunnelId("tunnel-1"), self._context_reading(store, kernels, data_dir))

        assert outcome is TunnelRunOutcome.DONE


class TestAStepError:
    """A kernel's exception blocks the tunnel on its rung, ``step_error``, its step named."""

    def test_a_kernel_raising_blocks_step_error_with_its_rung_named(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """The scrape kernel raises: the tunnel is blocked ``step_error`` on scrape, by hand; nothing after ran."""
        _queued(store)
        kernels.raises_on = Rung.SCRAPE

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        assert outcome is TunnelRunOutcome.BLOCKED
        assert [rung for rung, _ in kernels.calls] == [Rung.INGEST, Rung.SORT, Rung.CLEAN, Rung.SCRAPE]
        tunnel = _read(store)
        assert tunnel.state is TunnelState.BLOCKED
        assert tunnel.block_reason is BlockReason.STEP_ERROR
        assert tunnel.failed_step is Rung.SCRAPE
        assert tunnel.resumes is Resumes.HAND
        assert tunnel.rung is Rung.SCRAPE
        assert tunnel.rungs[-1].state is RungState.BLOCKED
        assert "the scrape kernel broke" in str(tunnel.block_details["error"])
        assert not any_tunnel_active(tunnel_locks_dir_for(data_dir)), "a blocked run left its lock behind"

    def test_any_rungs_refusal_carrying_a_step_reason_is_stored_and_read_back(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """A scrape refusal that says why keeps its reason in the block's details, and the card's read-back gives it."""
        _queued(store)
        kernels.raises_on = Rung.SCRAPE
        said = StepReason(StepReasonCode.SCRAPE_REPAIRED, {"name": "Dune (2021)"})
        kernels.raises = RungRefused("scrape refused", step_reason=said)

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        tunnel = _read(store)
        assert DETAIL_STEP_REASON in tunnel.block_details
        assert _failed_reason(tunnel) == said

    @pytest.mark.parametrize("fault", [RungRefused("no poster"), OSError("the disk went away")])
    def test_a_folder_renamed_before_the_refusal_is_followed_by_every_tunnel_on_it(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path, fault: Exception
    ) -> None:
        """Two episodes share the show's folder: renamed, then refused, both follow, and a relaunch works.

        Args:
            store: The store.
            kernels: The fake kernels.
            data_dir: The data directory.
            tmp_path: The test's temporary directory.
            fault: What stops the rung after the rename.
        """
        show = tmp_path / "staging" / "002-TVSHOWS" / "Show"
        renamed = show.with_name("Show (2031)")
        show.mkdir(parents=True)
        for tunnel_id in ("tunnel-1", "tunnel-2"):
            waiting = (
                _queued(store, tunnel_id)
                if tunnel_id == "tunnel-1"
                else Tunnel(id=TunnelId(tunnel_id), created_at=900, updated_at=900, info_hash="b" * 40)
            )
            waiting.advance(Rung.ENFORCE, 1000)
            waiting.staging_path = str(show)
            waiting.pass_rung(1001)
            store.tunnels.save(waiting)
        handed: list[Path | None] = []

        def verify(tunnel: Tunnel, medium: Path | None) -> Path | None:
            """Rename the folder and refuse it, the first time only."""
            handed.append(medium)
            if medium != show:
                return None
            show.rename(renamed)
            tunnel.staging_path = str(renamed)
            raise fault

        context = replace(_context(store, kernels, data_dir), kernels={**kernels.all(), Rung.VERIFY: verify})

        assert run_tunnel(TunnelId("tunnel-1"), context) is TunnelRunOutcome.BLOCKED

        assert [_read(store, one).staging_path for one in ("tunnel-1", "tunnel-2")] == [str(renamed)] * 2
        relaunched = _read(store)
        relaunched.resume(2000)
        store.tunnels.save(relaunched)
        assert run_tunnel(TunnelId("tunnel-1"), context) is TunnelRunOutcome.DONE
        assert handed == [show, renamed]

    def test_a_refusal_with_no_step_reason_keeps_none(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """A refusal that gave no reason stores none: the card words the step alone."""
        _queued(store)
        kernels.raises_on = Rung.SCRAPE
        kernels.raises = RungRefused("scrape refused")

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        tunnel = _read(store)
        assert DETAIL_STEP_REASON not in tunnel.block_details
        assert _failed_reason(tunnel) is None

    def test_a_stop_kept_before_stops_had_a_reason_is_read_as_one(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """A block an older worker wrote « killed » is a stop asked by hand, by nobody named: nothing failed."""
        tunnel = _queued(store)
        tunnel.advance(Rung.SCRAPE, 1100)
        tunnel.block(BlockReason.STEP_ERROR, {"error": "killed"}, 1200)

        assert _failed_reason(tunnel) == StepReason(StepReasonCode.STOPPED)

    @pytest.mark.parametrize(
        "kept",
        [
            '{"code": "step.no.such_code", "params": {}}',
            "not json at all",
            '{"params": {}}',
            '{"code": "step.scrape.repaired", "params": 3}',
        ],
    )
    def test_a_stored_reason_that_does_not_read_gives_none(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, kept: str
    ) -> None:
        """An unknown code or an unreadable record reads back as ``None``: the step alone is worded."""
        _queued(store)
        kernels.raises_on = Rung.SCRAPE
        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))
        tunnel = _read(store)
        tunnel.block_details = {**tunnel.block_details, DETAIL_STEP_REASON: kept}

        assert _failed_reason(tunnel) is None


class TestAResume:
    """A resumed tunnel climbs on from its persisted rung."""

    def test_a_resume_starts_at_the_persisted_rung_not_at_ingest(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path
    ) -> None:
        """Blocked on scrape, then resumed: the run starts at scrape, with the medium where it was left."""
        _queued(store)
        kernels.raises_on = Rung.SCRAPE
        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))
        tunnel = _read(store)
        tunnel.resume(2000)
        store.tunnels.save(tunnel)
        kernels.calls.clear()
        kernels.raises_on = None

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir), action=TunnelAction.RESUME)

        assert outcome is TunnelRunOutcome.DONE
        assert [rung for rung, _ in kernels.calls] == _ENGINE_RUNGS[_ENGINE_RUNGS.index(Rung.SCRAPE) :]
        assert kernels.calls[0][1] == tmp_path / "staging" / Rung.CLEAN.value
        assert _read(store).state is TunnelState.DONE

    def test_an_interrupted_run_resumes_at_the_rung_it_was_on(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """A worker killed inside verify left the tunnel running on verify: the next run reruns verify."""
        tunnel = _queued(store)
        for at, rung in enumerate(_ENGINE_RUNGS[: _ENGINE_RUNGS.index(Rung.VERIFY) + 1]):
            tunnel.advance(rung, 1000 + at)
        store.tunnels.save(tunnel)

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        assert [rung for rung, _ in kernels.calls] == [Rung.VERIFY, Rung.TRAILERS, Rung.DISPATCH]

    def test_a_rung_left_done_before_the_interruption_is_not_rerun(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """A worker killed between a rung's exit and the next entry: the next run starts at the next rung."""
        tunnel = _queued(store)
        tunnel.advance(Rung.INGEST, 1000)
        tunnel.pass_rung(1001)
        store.tunnels.save(tunnel)

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        assert [rung for rung, _ in kernels.calls] == _ENGINE_RUNGS[1:]

    def test_a_rescrape_starts_back_at_the_scrape(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """A tunnel blocked on verify, rescraped: the run starts at scrape, not at verify."""
        _queued(store)
        kernels.raises_on = Rung.VERIFY
        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))
        tunnel = _read(store)
        tunnel.resume(2000)
        store.tunnels.save(tunnel)
        kernels.calls.clear()
        kernels.raises_on = None

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir), action=TunnelAction.RESCRAPE)

        assert [rung for rung, _ in kernels.calls] == _ENGINE_RUNGS[_ENGINE_RUNGS.index(Rung.SCRAPE) :]

    def test_a_rescrape_of_a_tunnel_paused_on_its_finished_scrape_scrapes_again(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """Paused between its scrape and the next rung, then corrected: the scrape runs again, never skipped.

        The correction was accepted and the run went on at the clean with the identity corrected
        (replay of 2026-12-28, D1).
        """
        tunnel = _queued(store)
        tunnel.advance(Rung.SCRAPE, 1100)
        tunnel.pass_rung(1150)
        store.tunnels.save(tunnel)

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir), action=TunnelAction.RESCRAPE)

        assert kernels.calls[0][0] is Rung.SCRAPE

    def test_a_rescrape_queued_behind_a_run_that_blocked_still_rescrapes(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """Asked while a start ran, the rescrape finds the tunnel blocked: it lifts the block and climbs from scrape."""
        _queued(store)
        kernels.raises_on = Rung.VERIFY
        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))
        kernels.calls.clear()
        kernels.raises_on = None

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir), action=TunnelAction.RESCRAPE)

        assert outcome is TunnelRunOutcome.DONE
        assert [rung for rung, _ in kernels.calls] == _ENGINE_RUNGS[_ENGINE_RUNGS.index(Rung.SCRAPE) :]
        tunnel = _read(store)
        assert [block.reason for block in tunnel.blocks] == [BlockReason.STEP_ERROR]

    def test_a_resume_finding_the_tunnel_blocked_runs_nothing(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """Only a rescrape lifts a block at run time: a resume is the lift watch's, asked once it lifted."""
        _queued(store)
        kernels.raises_on = Rung.VERIFY
        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))
        kernels.calls.clear()

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir), action=TunnelAction.RESUME)

        assert outcome is TunnelRunOutcome.IDLE
        assert kernels.calls == []

    def test_an_interrupted_stay_is_not_recorded_done(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """The stay a killed worker left open is closed as it stood, running, before the rung is entered again."""
        tunnel = _queued(store)
        tunnel.advance(Rung.INGEST, 1000)
        store.tunnels.save(tunnel)

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        first, again = _read(store).rungs[:2]
        assert (first.rung, first.state, first.left_at is not None) == (Rung.INGEST, RungState.RUNNING, True)
        assert (again.rung, again.state) == (Rung.INGEST, RungState.DONE)

    def test_a_rescrape_from_a_later_open_rung_does_not_record_it_done(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """Left open on verify, rescraped: the verify stay is closed unfinished, not done."""
        tunnel = _queued(store)
        tunnel.advance(Rung.VERIFY, 1000)
        store.tunnels.save(tunnel)

        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir), action=TunnelAction.RESCRAPE)

        verify, scrape = _read(store).rungs[:2]
        assert (verify.rung, verify.state) == (Rung.VERIFY, RungState.RUNNING)
        assert (scrape.rung, scrape.state) == (Rung.SCRAPE, RungState.DONE)


class _RecordingStore:
    """The tunnel store, recording what each save wrote: the rung and the state of each stay.

    Attributes:
        saved: Per save, the ``(rung, state, left)`` of every stay.
    """

    def __init__(self, inner: TunnelRepository) -> None:
        """Wrap the real repository.

        Args:
            inner: The repository written through.
        """
        self.saved: list[list[tuple[Rung, RungState, bool]]] = []
        self._inner = inner

    def get(self, tunnel_id: TunnelId) -> Tunnel | None:
        """Read through.

        Args:
            tunnel_id: The tunnel.

        Returns:
            The tunnel, or ``None``.
        """
        return self._inner.get(tunnel_id)

    def save(self, tunnel: Tunnel) -> None:
        """Record the stays, then write through.

        Args:
            tunnel: The tunnel.
        """
        self.saved.append([(entry.rung, entry.state, entry.left_at is not None) for entry in tunnel.rungs])
        self._inner.save(tunnel)


def test_each_rung_is_saved_done_before_the_next_is_entered(store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
    """A save of every rung's exit of its own: a worker killed before the next entry does not run it again."""
    _queued(store)
    recording = _RecordingStore(store.tunnels)
    context = TunnelRunContext(
        tunnels=recording,
        kernels=kernels.all(),
        data_dir=data_dir,
        event_bus=EventBus(),
        clock=_Clock(),
        writer_running=lambda: False,
    )

    run_tunnel(TunnelId("tunnel-1"), context)

    exits = [stays for stays in recording.saved if stays and stays[-1][1:] == (RungState.DONE, True)]
    for rung in _ENGINE_RUNGS:
        assert any(len(stays) == _ENGINE_RUNGS.index(rung) + 1 and stays[-1][0] is rung for stays in exits), (
            f"no save left {rung} done before the next rung was entered"
        )


class TestTwoTunnelsOnOneMedium:
    """Two tunnels whose media share one folder (two episodes of one show) never work on it at once (§ 2.3)."""

    def test_a_second_tunnel_waits_while_the_first_works_on_their_folder(
        self, store: AppStore, data_dir: Path, tmp_path: Path
    ) -> None:
        """B's sort lands in the folder A is cleaning: B stops LOCKED after its sort, no later rung of it runs."""
        show = tmp_path / "staging" / "002-TVSHOWS" / "Show"
        show.mkdir(parents=True)
        ran: list[tuple[str, Rung]] = []
        inner: list[TunnelRunOutcome] = []

        def kernel_of(rung: Rung) -> RungKernel:
            def run(tunnel: Tunnel, medium: Path | None) -> Path | None:
                ran.append((tunnel.id, rung))
                if tunnel.id == "tunnel-a" and rung is Rung.CLEAN:
                    # While A works on the show's folder, B climbs: its sort files its episode there too.
                    inner.append(run_tunnel(TunnelId("tunnel-b"), context))
                return show if rung is Rung.SORT else None

            return run

        context = TunnelRunContext(
            tunnels=store.tunnels,
            kernels={rung: kernel_of(rung) for rung in _ENGINE_RUNGS},
            data_dir=data_dir,
            event_bus=EventBus(),
            clock=_Clock(),
            writer_running=lambda: False,
        )
        _queued(store, "tunnel-a")
        store.tunnels.save(Tunnel(id=TunnelId("tunnel-b"), created_at=900, updated_at=900, info_hash="b" * 40))

        assert run_tunnel(TunnelId("tunnel-a"), context) is TunnelRunOutcome.DONE

        assert inner == [TunnelRunOutcome.LOCKED]
        assert [rung for tunnel_id, rung in ran if tunnel_id == "tunnel-b"] == [Rung.INGEST, Rung.SORT]
        b = _read(store, "tunnel-b")
        assert (b.state, b.rung, b.rungs[-1].state) == (TunnelState.RUNNING, Rung.SORT, RungState.DONE)
        assert b.staging_path == str(show)

    def test_the_waiting_tunnel_climbs_on_once_the_folder_is_free(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path
    ) -> None:
        """Its folder held: nothing runs; released: the next run starts at the rung after its sort."""
        show = tmp_path / "staging" / "002-TVSHOWS" / "Show"
        show.mkdir(parents=True)
        tunnel = _queued(store)
        tunnel.advance(Rung.SORT, 1000)
        tunnel.staging_path = str(show)
        tunnel.pass_rung(1001)
        store.tunnels.save(tunnel)
        held = acquire_tunnel_lock(show, lambda: False, tunnel_locks_dir_for(data_dir))
        assert held is not None
        try:
            assert run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir)) is TunnelRunOutcome.LOCKED
            assert kernels.calls == []
        finally:
            release_tunnel_lock(held)

        assert run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir)) is TunnelRunOutcome.DONE
        assert kernels.calls[0] == (Rung.CLEAN, show)
        assert not any_tunnel_active(tunnel_locks_dir_for(data_dir)), "a medium lock was left behind"


class TestSuperseded:
    """A dispatch a later choice outranks closes the tunnel with its winner (K4b P11, DESIGN § 2.8, BK4)."""

    def test_a_superseded_dispatch_closes_the_tunnel_with_its_winner(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """The dispatch kernel says a later choice holds the place: closed ``superseded``, the winner named."""
        _queued(store)
        context = _context(store, kernels, data_dir)
        bus = EventBus()
        seen: list[Event] = []
        bus.subscribe(Event, seen.append)

        def superseded(tunnel: Tunnel, medium: Path | None) -> Path | None:
            raise RungSuperseded("Dune.2021.2160p.WEB")

        context = TunnelRunContext(
            tunnels=store.tunnels,
            kernels={**context.kernels, Rung.DISPATCH: superseded},
            data_dir=data_dir,
            event_bus=bus,
            clock=_Clock(),
            writer_running=lambda: False,
        )

        outcome = run_tunnel(TunnelId("tunnel-1"), context)

        assert outcome is TunnelRunOutcome.CLOSED
        tunnel = _read(store)
        assert tunnel.state is TunnelState.CLOSED
        assert tunnel.closure_reason is ClosureReason.SUPERSEDED
        assert tunnel.closure_winner == "Dune.2021.2160p.WEB"
        assert tunnel.rung is Rung.DISPATCH
        assert tunnel.block_reason is None
        assert not any_tunnel_active(tunnel_locks_dir_for(data_dir))
        (closed,) = [event for event in seen if isinstance(event, TunnelClosed)]
        assert closed.reason is ClosureReason.SUPERSEDED
        assert not [event for event in seen if isinstance(event, TunnelBlocked | TunnelDone)]


class _PlacedSort:
    """A fake sort kernel that says where it will file the medium before it moves it (the engine's dry run).

    Attributes:
        placements: The tunnels it was asked a placement for, in order.
        confined_to: The folders each confined run was held to, in order.
    """

    def __init__(self, run: RungKernel, folder: Path) -> None:
        """Wrap a sort kernel.

        Args:
            run: The kernel that sorts.
            folder: The media folder it files every medium into.
        """
        self.placements: list[str] = []
        self.confined_to: list[Path] = []
        self._run = run
        self._folder = folder

    def __call__(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Sort.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            What the wrapped kernel returns.
        """
        return self._run(tunnel, medium)

    def placement(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Say where the sort will file the medium, moving nothing.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            The media folder.
        """
        self.placements.append(tunnel.id)
        return self._folder

    def run_into(self, tunnel: Tunnel, medium: Path | None, folder: Path) -> Path | None:
        """Sort into the folder held; the fake always files where it said.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.
            folder: The folder held.

        Returns:
            What the wrapped kernel returns.
        """
        self.confined_to.append(folder)
        return self._run(tunnel, medium)


class TestTheSortUnderTheFolderLock:
    """The sort moves nothing into a folder another tunnel holds: its destination is locked first (P7 review, 1)."""

    def _context(
        self, store: AppStore, data_dir: Path, show: Path, inner: list[TunnelRunOutcome]
    ) -> tuple[TunnelRunContext, list[tuple[str, Rung]], _PlacedSort]:
        """Kernels over one show folder; A's clean climbs B inside it.

        Args:
            store: The store.
            data_dir: The data directory.
            show: The show's folder both tunnels file into.
            inner: Where B's outcome, climbed inside A's clean, is put.

        Returns:
            The context, the rungs run per tunnel, and the placed sort.
        """
        ran: list[tuple[str, Rung]] = []
        holder: list[TunnelRunContext] = []

        def kernel_of(rung: Rung) -> RungKernel:
            def run(tunnel: Tunnel, medium: Path | None) -> Path | None:
                ran.append((tunnel.id, rung))
                if tunnel.id == "tunnel-a" and rung is Rung.CLEAN:
                    inner.append(run_tunnel(TunnelId("tunnel-b"), holder[0]))
                return show if rung is Rung.SORT else None

            return run

        kernels: dict[Rung, RungKernel] = {rung: kernel_of(rung) for rung in _ENGINE_RUNGS}
        sort = _PlacedSort(kernels[Rung.SORT], show)
        kernels[Rung.SORT] = sort
        context = TunnelRunContext(
            tunnels=store.tunnels,
            kernels=kernels,
            data_dir=data_dir,
            clock=_Clock(),
            event_bus=EventBus(),
            writer_running=lambda: False,
        )
        holder.append(context)
        return context, ran, sort

    def test_a_second_tunnel_s_sort_waits_while_the_first_holds_its_destination(
        self, store: AppStore, data_dir: Path, tmp_path: Path
    ) -> None:
        """B, climbing inside A's clean, comes back LOCKED with its sort NOT run; nothing of it lands in A's folder."""
        show = tmp_path / "staging" / "002-TVSHOWS" / "Show"
        show.mkdir(parents=True)
        inner: list[TunnelRunOutcome] = []
        context, ran, sort = self._context(store, data_dir, show, inner)
        _queued(store, "tunnel-a")
        store.tunnels.save(Tunnel(id=TunnelId("tunnel-b"), created_at=900, updated_at=900, info_hash="b" * 40))

        assert run_tunnel(TunnelId("tunnel-a"), context) is TunnelRunOutcome.DONE

        assert inner == [TunnelRunOutcome.LOCKED]
        assert [rung for tunnel_id, rung in ran if tunnel_id == "tunnel-b"] == [Rung.INGEST]
        assert sort.placements == ["tunnel-a", "tunnel-b"]
        b = _read(store, "tunnel-b")
        assert (b.state, b.rung, b.rungs[-1].state) == (TunnelState.RUNNING, Rung.INGEST, RungState.DONE)

    def test_the_waiting_sort_runs_once_the_folder_is_released(
        self, store: AppStore, data_dir: Path, tmp_path: Path
    ) -> None:
        """A done and its folder released: B's next execution sorts and climbs to the end."""
        show = tmp_path / "staging" / "002-TVSHOWS" / "Show"
        show.mkdir(parents=True)
        inner: list[TunnelRunOutcome] = []
        context, ran, _ = self._context(store, data_dir, show, inner)
        _queued(store, "tunnel-a")
        store.tunnels.save(Tunnel(id=TunnelId("tunnel-b"), created_at=900, updated_at=900, info_hash="b" * 40))
        run_tunnel(TunnelId("tunnel-a"), context)
        ran.clear()

        assert run_tunnel(TunnelId("tunnel-b"), context) is TunnelRunOutcome.DONE

        assert [rung for _, rung in ran][:2] == [Rung.SORT, Rung.CLEAN]
        assert not any_tunnel_active(tunnel_locks_dir_for(data_dir)), "a medium lock was left behind"

    def test_a_sort_refused_at_its_destination_records_what_it_waits_on(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path
    ) -> None:
        """The refusal is recorded for the supervisor; the next execution that holds its own lock forgets it."""
        from personalscraper.lock import tunnel_waits_on_held

        show = tmp_path / "staging" / "002-TVSHOWS" / "Show"
        show.mkdir(parents=True)
        all_kernels = kernels.all()
        all_kernels[Rung.SORT] = _PlacedSort(all_kernels[Rung.SORT], show)
        context = TunnelRunContext(
            tunnels=store.tunnels,
            kernels=all_kernels,
            data_dir=data_dir,
            clock=_Clock(),
            event_bus=EventBus(),
            writer_running=lambda: False,
        )
        _queued(store)
        locks = tunnel_locks_dir_for(data_dir)
        held = acquire_tunnel_lock(show, lambda: False, locks)
        assert held is not None
        try:
            assert run_tunnel(TunnelId("tunnel-1"), context) is TunnelRunOutcome.LOCKED
            assert tunnel_waits_on_held("tunnel-1", locks)
        finally:
            release_tunnel_lock(held)

        assert not tunnel_waits_on_held("tunnel-1", locks)
        assert run_tunnel(TunnelId("tunnel-1"), context) is TunnelRunOutcome.DONE
        assert not (locks / "waits").exists() or not any((locks / "waits").iterdir())


class _MovedSort(_PlacedSort):
    """A placed sort whose real move would file elsewhere than the folder it placed (the fuzzy match moved on)."""

    def __init__(self, run: RungKernel, folder: Path, real: Path) -> None:
        """Wrap a sort kernel.

        Args:
            run: The kernel that sorts.
            folder: The folder it places the medium in.
            real: The folder its real move would choose.
        """
        super().__init__(run, folder)
        self._real = real

    def run_into(self, tunnel: Tunnel, medium: Path | None, folder: Path) -> Path | None:
        """Refuse, as the engine's sort does when its destination is not the folder held.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.
            folder: The folder held.

        Raises:
            PlacementChanged: Always, naming the real folder.
        """
        self.confined_to.append(folder)
        raise PlacementChanged(self._real)


class TestTheSortMovesOnlyIntoTheFolderHeld:
    """A real move that would land elsewhere than the folder locked moves nothing (P8 review, 8)."""

    def test_a_moved_placement_stops_locked_and_waits_on_the_real_folder(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path
    ) -> None:
        """The sort is run held to its placement, refuses, and the execution stops LOCKED, waiting on the real one."""
        from personalscraper.lock import tunnel_waits_on_held

        placed = tmp_path / "staging" / "002-TVSHOWS" / "Show"
        real = tmp_path / "staging" / "002-TVSHOWS" / "Show (2015)"
        all_kernels = kernels.all()
        sort = _MovedSort(all_kernels[Rung.SORT], placed, real)
        all_kernels[Rung.SORT] = sort
        context = TunnelRunContext(
            tunnels=store.tunnels,
            kernels=all_kernels,
            data_dir=data_dir,
            clock=_Clock(),
            event_bus=EventBus(),
            writer_running=lambda: False,
        )
        _queued(store)
        locks = tunnel_locks_dir_for(data_dir)
        holder = acquire_tunnel_lock(real, lambda: False, locks)
        assert holder is not None
        try:
            assert run_tunnel(TunnelId("tunnel-1"), context) is TunnelRunOutcome.LOCKED
            assert sort.confined_to == [placed]
            assert tunnel_waits_on_held("tunnel-1", locks)
        finally:
            release_tunnel_lock(holder)

        assert [rung for rung, _ in kernels.calls] == [Rung.INGEST]
        assert _read(store).rung is Rung.SORT


class TestARescrapeBehindARunThatFiled:
    """A rescrape queued behind a run that ended ``done`` is never settled as run (P7 review, 3)."""

    def test_a_rescrape_over_a_done_tunnel_is_not_run(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """The start before it filed the medium: the rescrape runs nothing and says so (``not_run``), never idle."""
        _queued(store)
        assert run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir)) is TunnelRunOutcome.DONE
        kernels.calls.clear()

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir), action=TunnelAction.RESCRAPE)

        assert outcome is TunnelRunOutcome.NOT_RUN
        assert kernels.calls == []
        assert _read(store).state is TunnelState.DONE

    def test_a_start_over_a_done_tunnel_stays_idle(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """Only the rescrape is answered ``not_run``: any other ask of an ended tunnel has nothing to run."""
        _queued(store)
        run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir))

        assert run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir)) is TunnelRunOutcome.IDLE


class TestAPause:
    """``pipeline.pause`` stops a running tunnel at its next rung boundary, never mid-rung (K4b P21, § 2.13)."""

    def test_a_pause_stops_the_climb_before_the_next_rung(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """The sentinel lands during the sort: the sort ends done, no later rung runs, the tunnel stays running."""
        _queued(store)
        context = _context(store, kernels, data_dir)
        sort = context.kernels[Rung.SORT]

        def sort_then_pause(tunnel: Tunnel, medium: Path | None) -> Path | None:
            moved = sort(tunnel, medium)
            (data_dir / "pipeline.pause").write_text("")
            return moved

        paused = TunnelRunContext(
            tunnels=context.tunnels,
            kernels={**context.kernels, Rung.SORT: sort_then_pause},
            data_dir=data_dir,
            event_bus=context.event_bus,
            clock=_Clock(),
            writer_running=lambda: False,
        )

        outcome = run_tunnel(TunnelId("tunnel-1"), paused)

        assert outcome is TunnelRunOutcome.PAUSED
        assert [rung for rung, _ in kernels.calls] == [Rung.INGEST, Rung.SORT]
        tunnel = _read(store)
        assert (tunnel.state, tunnel.rung, tunnel.rungs[-1].state) == (TunnelState.RUNNING, Rung.SORT, RungState.DONE)
        assert not any_tunnel_active(tunnel_locks_dir_for(data_dir))

        # The pause lifted, the next execution starts at the rung after the boundary, never back at ingest.
        (data_dir / "pipeline.pause").unlink()
        kernels.calls.clear()
        assert run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir)) is TunnelRunOutcome.DONE
        assert [rung for rung, _ in kernels.calls] == _ENGINE_RUNGS[2:]

    def test_a_pause_before_the_first_rung_runs_nothing(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """Admitted as the pause lands: no rung is entered, the tunnel stays queued for its first one."""
        _queued(store)
        (data_dir / "pipeline.pause").write_text("")

        assert run_tunnel(TunnelId("tunnel-1"), _context(store, kernels, data_dir)) is TunnelRunOutcome.PAUSED

        assert kernels.calls == []
        tunnel = _read(store)
        assert (tunnel.state, tunnel.rung) == (TunnelState.QUEUED, None)


class TestAKillAtABoundary:
    """A kill asked (its mark standing) stops the climb at the next boundary, whatever swallowed its signal."""

    def test_a_kill_asked_during_a_rung_stops_the_climb_before_the_next(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """The kill is asked during the sort (a nested handler took its signal): no later rung runs, ``killed``."""
        _queued(store)
        context = _context(store, kernels, data_dir)
        sort = context.kernels[Rung.SORT]
        asked: list[bool] = []

        def sort_then_kill(tunnel: Tunnel, medium: Path | None) -> Path | None:
            moved = sort(tunnel, medium)
            asked.append(True)
            return moved

        killed = TunnelRunContext(
            tunnels=context.tunnels,
            kernels={**context.kernels, Rung.SORT: sort_then_kill},
            data_dir=data_dir,
            event_bus=context.event_bus,
            clock=_Clock(),
            killed=lambda: bool(asked),
            writer_running=lambda: False,
        )

        outcome = run_tunnel(TunnelId("tunnel-1"), killed)

        assert outcome is TunnelRunOutcome.KILLED
        assert [rung for rung, _ in kernels.calls] == [Rung.INGEST, Rung.SORT]
        tunnel = _read(store)
        assert (tunnel.state, tunnel.rung, tunnel.rungs[-1].state) == (TunnelState.RUNNING, Rung.SORT, RungState.DONE)
        assert not any_tunnel_active(tunnel_locks_dir_for(data_dir))

    def test_a_kill_asked_while_the_dispatch_waits_for_its_disk_files_nothing(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """Asked inside the dispatch, before its copy: ``killed`` on that rung, no folder filed."""
        _queued(store)
        context = _context(store, kernels, data_dir)
        asked: list[bool] = []

        def dispatch_waiting(_tunnel: Tunnel, _medium: Path | None) -> Path | None:
            asked.append(True)
            stop_if_asked()
            raise AssertionError("the copy began")

        killed = TunnelRunContext(
            tunnels=context.tunnels,
            kernels={**context.kernels, Rung.DISPATCH: dispatch_waiting},
            data_dir=data_dir,
            event_bus=context.event_bus,
            clock=_Clock(),
            killed=lambda: bool(asked),
            writer_running=lambda: False,
        )

        assert run_tunnel(TunnelId("tunnel-1"), killed) is TunnelRunOutcome.KILLED

        tunnel = _read(store)
        assert (tunnel.state, tunnel.rung, tunnel.filed_path) == (TunnelState.RUNNING, Rung.DISPATCH, None)

    def test_the_kill_wins_over_the_pause(self, store: AppStore, kernels: _Kernels, data_dir: Path) -> None:
        """Both stand at a boundary: the climb stops ``killed``, never only ``paused``."""
        _queued(store)
        (data_dir / "pipeline.pause").write_text("")
        context = _context(store, kernels, data_dir)
        killed = TunnelRunContext(
            tunnels=context.tunnels,
            kernels=context.kernels,
            data_dir=data_dir,
            event_bus=context.event_bus,
            clock=_Clock(),
            killed=lambda: True,
            writer_running=lambda: False,
        )

        assert run_tunnel(TunnelId("tunnel-1"), killed) is TunnelRunOutcome.KILLED
        assert kernels.calls == []


class TestAFailureAfterTheFiling:
    """A failure outside the kernels, the filing complete: the block stands past the dispatch."""

    def test_it_blocks_the_next_rung_and_leaves_the_dispatch_done(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """The rung's exit never saved: the tunnel is blocked on its Plex check, not to dispatch again."""
        tunnel = _queued(store)
        tunnel.advance(Rung.DISPATCH, 950)
        tunnel.filing_complete("/disk1/movies/Dune (2021)", 960)
        store.tunnels.save(tunnel)

        blocked = block_failed_execution(
            tunnel.id, _context(store, kernels, data_dir), action=TunnelAction.START, error=OSError("disk gone")
        )

        assert blocked
        tunnel = _read(store)
        assert (tunnel.state, tunnel.rung, tunnel.failed_step) == (TunnelState.BLOCKED, Rung.PLEX, Rung.PLEX)
        assert [(entry.rung, entry.state, entry.left_at) for entry in tunnel.rungs][0] == (
            Rung.DISPATCH,
            RungState.DONE,
            960,
        )

    def test_a_tunnel_resumed_past_its_filing_has_the_library_told_again(
        self, store: AppStore, kernels: _Kernels, data_dir: Path
    ) -> None:
        """What stopped it may have stopped what follows the filing: the resumed tunnel always asks for it.

        Killed by: taking the filing for done, all of it.
        """
        tunnel = _queued(store)
        tunnel.advance(Rung.DISPATCH, 950)
        tunnel.filing_complete("/disk1/movies/Dune (2021)", 960)
        store.tunnels.save(tunnel)
        owed: list[Path] = []

        run_tunnel(tunnel.id, replace(_context(store, kernels, data_dir), owe_filed=owed.append))

        assert owed == [Path("/disk1/movies/Dune (2021)")]


class TestAFiledMediumsCorrection:
    """A tunnel opened on a filed medium's library folder (ruling O-11 A) climbs no rung of the staging."""

    def test_it_runs_its_scrape_in_place_then_its_plex_check(
        self, store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path
    ) -> None:
        """Resumed on its scrape, it scrapes the library folder and checks Plex; every rung between is passed."""
        library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
        library.mkdir(parents=True)
        correction = Tunnel(
            id=TunnelId("tunnel-1"),
            created_at=900,
            updated_at=900,
            staging_path=str(library),
            filed_path=str(library),
        )
        correction.advance(Rung.SCRAPE, 950)
        correction.block(BlockReason.IDENTITY_PENDING, {}, 950)
        correction.resume(960)
        store.tunnels.save(correction)
        context = TunnelRunContext(
            tunnels=store.tunnels,
            kernels={**kernels.all(), Rung.PLEX: kernels.kernel(Rung.PLEX)},
            data_dir=data_dir,
            event_bus=EventBus(),
            clock=_Clock(),
            writer_running=lambda: False,
        )

        outcome = run_tunnel(TunnelId("tunnel-1"), context, action=TunnelAction.RESUME)

        assert outcome is TunnelRunOutcome.DONE
        assert [rung for rung, _ in kernels.calls] == [Rung.SCRAPE, Rung.PLEX]
        assert kernels.calls[0][1] == library


def test_a_filing_tunnel_given_its_plex_check_back_runs_it_again(
    store: AppStore, kernels: _Kernels, data_dir: Path, tmp_path: Path
) -> None:
    """A dismissed correction gives the filing tunnel its Plex check back: it runs the Plex rung alone."""
    library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
    library.mkdir(parents=True)
    filing = Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, staging_path=str(library))
    filing.advance(Rung.DISPATCH, 950)
    filing.filing_complete(str(library), 960)
    filing.advance(Rung.PLEX, 970)
    filing.block(BlockReason.PLEX_MATCH, {}, 980)
    filing.done(990)
    filing.recheck_plex(1000)
    store.tunnels.save(filing)
    context = TunnelRunContext(
        tunnels=store.tunnels,
        kernels={**kernels.all(), Rung.PLEX: kernels.kernel(Rung.PLEX)},
        data_dir=data_dir,
        event_bus=EventBus(),
        clock=_Clock(),
        writer_running=lambda: False,
    )

    outcome = run_tunnel(TunnelId("tunnel-1"), context, action=TunnelAction.RESUME)

    assert outcome is TunnelRunOutcome.DONE
    assert [rung for rung, _ in kernels.calls] == [Rung.PLEX]
