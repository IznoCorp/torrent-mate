"""A tunnel's passage in the history (K8 DESIGN § 2.3, O-4): one settled row per medium processed.

The real supervisor admits and settles, the real tunnel body climbs fake kernels in between, over a
``tmp_path`` ``app.db`` and ``library.db``; nothing starts a process.
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.domain import FollowedSeries
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.composition import _build_system_services
from personalscraper.app.history.passages import completed_steps, passage_journey, running_passages
from personalscraper.app.history.reads import RunHistory, RunOutcome
from personalscraper.app.history.run_reader import PipelineStepRecord, RunHistoryIndex, RunRow
from personalscraper.app.library.one_title import OneTitle, TitleBook
from personalscraper.app.store.filing_board import RUN_OWNER, AppFilingBoard
from personalscraper.app.store.owed_repository import ClosedLane, OwedRow
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import PAUSED_EXIT, mark_killed
from personalscraper.app.supervisor.model import (
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    Settlement,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.app.tunnels.blocks import RungBlocked, RungRefused, RungVanished, RungWithout
from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Rung, RungState, Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.plex import PlexMatchRung
from personalscraper.app.tunnels.remarks import keep_follow_remark, keep_remarks, keep_trailer_remark
from personalscraper.app.tunnels.steps import RungKernel, RungWaiting
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.dispatch.filing_progress import FilingProgress, FilingState
from personalscraper.dispatch.filing_signal import announce_filing_complete
from personalscraper.http_v1.models.pipeline import RunDetail, StepCounts, StepTiming
from personalscraper.indexer.db import ensure_library_schema
from personalscraper.pipeline_history import PipelineRunWriter
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)
_TUNNEL = TunnelId("tunnel-1")


class _Clock:
    """A clock the test moves.

    Attributes:
        now: The epoch it reads.
    """

    def __init__(self) -> None:
        """Start at epoch 1000."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Read it.

        Returns:
            The epoch.
        """
        return self.now


class _World:
    """One environment: its stores, a supervisor over a fake launcher, and the tunnel's runs.

    Attributes:
        config: The configuration, tunnels on.
        store: The ``app.db``.
        clock: The clock.
        launcher: The fake launcher.
        supervisor: The supervisor.
    """

    def __init__(self, config: Config, store: AppStore, monkeypatch: pytest.MonkeyPatch) -> None:
        """Build the supervisor; the tunnel's clock is the test's.

        Args:
            config: The configuration.
            store: The ``app.db``.
            monkeypatch: Pytest's patcher.
        """
        self.config = config
        self.store = store
        self.clock = _Clock()
        self.launcher = FakeWorkerLauncher()
        self.supervisor = Supervisor(
            store=store,
            runs=RunService(store=store, data_dir=config.paths.data_dir, clock=self.clock),
            system_actor=lambda: _ADMIN,
            event_bus=EventBus(),
            config=config,
            launcher=self.launcher,
            clock=self.clock,
            pid=100,
            host="host-a",
            pid_alive=lambda _pid: True,
        )
        # The tunnel dates its stays with ``time.time``, read through the context's default clock.
        monkeypatch.setattr("personalscraper.app.tunnels.steps.TunnelRunContext.now", lambda _self: int(self.clock.now))

    @property
    def app_db(self) -> Path:
        """The environment's ``app.db``, where the history is written (k9 P17a)."""
        return self.config.app_db_path

    @property
    def library_db(self) -> Path:
        """The environment's ``library.db``."""
        path = self.config.indexer.db_path
        assert path is not None
        return Path(path)

    def tunnel(self, tunnel_id: TunnelId = _TUNNEL, **fields: Any) -> None:
        """Store a tunnel.

        Args:
            tunnel_id: Its id.
            **fields: Its fields beside its id and its times.
        """
        self.store.tunnels.save(Tunnel(id=tunnel_id, created_at=900, updated_at=900, **fields))

    def ask(self, action: TunnelAction = TunnelAction.START, tunnel_id: TunnelId = _TUNNEL) -> RunUid:
        """Queue a request of a tunnel.

        Args:
            action: What it asks.
            tunnel_id: The tunnel.

        Returns:
            Its uid.
        """
        self.clock.now += 10
        request = RunRequest.ask(
            RunKind.TUNNEL,
            RunTrigger.SYSTEM,
            TunnelJob(action, tunnel_id),
            AccountId("account-admin"),
            self.clock.now,
        )
        self.store.runs.insert(request)
        return request.uid

    def execute(self, uid: RunUid, kernels: Mapping[Rung, RungKernel]) -> int:
        """Admit the request, then run its worker's body over *kernels*.

        Args:
            uid: The request.
            kernels: The fake kernels.

        Returns:
            The worker's exit code.
        """
        self.supervisor.tick_admission()
        request = self.store.runs.get(uid)
        assert request is not None

        @contextmanager
        def open_kernels(config: Config, settings: object) -> Iterator[Mapping[Rung, RungKernel]]:
            yield kernels

        @contextmanager
        def events(config: Config) -> Iterator[EventBus]:
            yield EventBus()

        body = worker.tunnel_body(open_kernels, events)  # type: ignore[arg-type] — the fake ignores the settings
        settings: Settings = None  # type: ignore[assignment] — the fake opener never reads it
        return body(self.config, settings, request, self.store)

    def settle(self, uid: RunUid, code: int) -> None:
        """End the request's worker with *code* and let the supervisor settle it.

        Args:
            uid: The request.
            code: The exit code.
        """
        self.launcher._exits[self.launcher.pid_of(uid)] = code
        self.supervisor.tick_admission()

    def run(self, kernels: Mapping[Rung, RungKernel], action: TunnelAction = TunnelAction.START) -> RunUid:
        """Ask, execute and settle one request.

        Args:
            kernels: The fake kernels.
            action: What it asks.

        Returns:
            The request's uid.
        """
        uid = self.ask(action)
        code = self.execute(uid, kernels)
        self.settle(uid, code)
        return uid

    def rows(self) -> list[Any]:
        """The runs the history lists, newest first.

        Returns:
            Them.
        """
        return list(RunHistory(self.app_db, self.library_db).page().runs)


def _passes(world: _World, *rungs: Rung) -> dict[Rung, RungKernel]:
    """Kernels that pass their rung, each lasting ten seconds.

    Args:
        world: The environment, whose clock they move.
        *rungs: The rungs.

    Returns:
        The kernels.
    """

    def run(tunnel: Tunnel, medium: Path | None) -> Path | None:
        world.clock.now += 10
        return medium

    return dict.fromkeys(rungs, run)


def _pausing_after(world: _World) -> RungKernel:
    """A kernel that passes its rung and asks the pause: the climb stops at the next boundary.

    Args:
        world: The environment.

    Returns:
        The kernel.
    """

    def run(tunnel: Tunnel, medium: Path | None) -> Path | None:
        pause = world.config.paths.data_dir / "pipeline.pause"
        pause.parent.mkdir(parents=True, exist_ok=True)
        pause.touch()
        return medium

    return run


def _plex_waiting(tunnel: Tunnel, medium: Path | None) -> Path | None:
    """A Plex check that has nothing to read yet."""
    raise RungWaiting("not scanned yet")


def _plex_refusing(tunnel: Tunnel, medium: Path | None) -> Path | None:
    """A Plex check whose match is refused."""
    raise RungBlocked(BlockReason.PLEX_MATCH, {}, "matched another medium")


def _plex_failing(tunnel: Tunnel, medium: Path | None) -> Path | None:
    """A Plex check that fails."""
    raise OSError("plex answered nothing")


@contextmanager
def _refused_writes(world: _World, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make the history writer's connection refused, as another writer's lock on ``app.db`` does.

    The application's own store writes the same file, so a real lock on it would refuse the store
    too: the writer's opening is refused, which is what its lock timeout comes to.

    Args:
        world: The environment.
        monkeypatch: Pytest's patcher.

    Yields:
        While the writer is refused.
    """

    def locked(db_path: Path) -> sqlite3.Connection:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr("personalscraper.pipeline_history.connect_for_write", locked)
        yield


def _resume(world: _World) -> None:
    """Lift the tunnel's block.

    Args:
        world: The environment.
    """
    tunnel = world.store.tunnels.get(_TUNNEL)
    assert tunnel is not None
    tunnel.resume(int(world.clock.now))
    world.store.tunnels.save(tunnel)


def _close(world: _World) -> None:
    """Close the tunnel, its torrent gone from the client.

    Args:
        world: The environment.
    """
    tunnel = world.store.tunnels.get(_TUNNEL)
    assert tunnel is not None
    tunnel.close(ClosureReason.TORRENT_REMOVED, None, int(world.clock.now))
    world.store.tunnels.save(tunnel)


def _lines(world: _World) -> list[tuple[str, list[tuple[str, str]]]]:
    """Each listed run's uid with its steps' names and statuses, newest first.

    Args:
        world: The environment.

    Returns:
        Them.
    """
    return [(row.run_uid, [(step.name, step.status) for step in row.steps]) for row in world.rows()]


@pytest.fixture
def config(test_config: Config, tmp_path: Path) -> Config:
    """The synthetic configuration with the tunnels on, its own ``library.db`` and its own ``app.db``.

    Args:
        test_config: The synthetic configuration.
        tmp_path: The test's temporary directory.

    Returns:
        The copy.
    """
    db_path = tmp_path / "library.db"
    ensure_library_schema(db_path)
    return test_config.model_copy(
        update={
            "pipeline": PipelineConfig(tunnels=TunnelsConfig(enabled=True, max_parallel=2)),
            "indexer": test_config.indexer.model_copy(update={"db_path": db_path}),
            "paths": test_config.paths.model_copy(update={"data_dir": tmp_path}),
        }
    )


@pytest.fixture
def world(config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    """The environment.

    Args:
        config: The configuration.
        tmp_path: The test's temporary directory.
        monkeypatch: Pytest's patcher.

    Yields:
        It.
    """
    store = AppStore(config.app_db_path)
    try:
        yield _World(config, store, monkeypatch)
    finally:
        store.close()


def test_a_filed_medium_is_one_settled_line_with_its_title_and_its_duration(world: _World) -> None:
    """Filed: one pipeline row under the request's uid, titled by its release, from its first rung to its last."""
    world.tunnel(release_name="Some.Movie.2024.1080p")

    uid = world.run(_passes(world, Rung.INGEST, Rung.SORT, Rung.DISPATCH))

    (row,) = world.rows()
    assert (row.run_uid, row.kind, row.trigger) == (uid, "pipeline", "system")
    assert row.subject == "Some.Movie.2024.1080p"
    assert row.outcome is RunOutcome.SUCCESS
    assert row.duration_s == 30
    assert [(step.name, step.status, step.success_count) for step in row.steps] == [
        ("ingest", "success", 1),
        ("sort", "success", 1),
        ("dispatch", "success", 1),
    ]
    assert (row.failed_step, row.blocked_count) == (None, 0)
    # An empty list of reasons, never « the reasons were not kept ».
    detail = RunHistory(world.app_db, world.library_db).run(uid)
    assert detail is not None
    assert [step.reasons for step in detail.steps] == [(), (), ()]
    assert detail.subject == "Some.Movie.2024.1080p"


def test_a_passage_says_what_its_scrape_left_for_a_person(world: _World) -> None:
    """On the scrape's step alone."""
    said = StepReason(StepReasonCode.SCRAPE_SUBTITLE_LANGUAGE_UNKNOWN, {"files": ["Some Movie.sup"]})

    def scrape(tunnel: Tunnel, medium: Path | None) -> Path | None:
        keep_remarks(world.config.paths.data_dir, tunnel.id, "Some Movie (2024)", [said])
        return medium

    world.tunnel(release_name="Some.Movie.2024.1080p")
    uid = world.run({**_passes(world, Rung.INGEST), Rung.SCRAPE: scrape, **_passes(world, Rung.DISPATCH)})
    detail = RunHistory(world.app_db, world.library_db).run(uid)
    assert detail is not None
    assert detail.outcome is RunOutcome.SUCCESS
    named = StepReason(said.code, {"name": "Some Movie (2024)", "files": ["Some Movie.sup"]})
    assert [(step.name, step.reasons) for step in detail.steps] == [
        ("ingest", ()),
        ("scrape", (named,)),
        ("dispatch", ()),
    ]


def test_a_scrape_that_failed_says_nothing_of_what_the_one_before_left(world: _World) -> None:
    """Its line says why it failed: what a former scrape left is not of this passage."""
    said = StepReason(StepReasonCode.SCRAPE_SUBTITLE_LEFT, {"files": ["Subs/eng.srt"]})
    keep_remarks(world.config.paths.data_dir, _TUNNEL, "Some Movie (2024)", [said])

    def broken(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RuntimeError("no provider")

    world.tunnel(release_name="Some.Movie.2024.1080p")
    uid = world.run({**_passes(world, Rung.INGEST), Rung.SCRAPE: broken})
    detail = RunHistory(world.app_db, world.library_db).run(uid)
    assert detail is not None
    assert [step.reasons for step in detail.steps if step.name == "scrape"] == [()]


def test_a_filing_without_its_trailer_is_a_success_with_that_step_skipped(world: _World) -> None:
    """The trailer did not come: the passage is no failure, and its step does not say it was fetched."""
    world.tunnel(release_name="Some.Movie.2024.1080p")

    def without(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RungWithout("no trailer came")

    world.run({**_passes(world, Rung.INGEST, Rung.DISPATCH), Rung.TRAILERS: without})

    (row,) = world.rows()
    assert row.outcome is RunOutcome.SUCCESS
    assert (row.failed_step, row.blocked_count) == (None, 0)
    assert [(step.name, step.status) for step in row.steps] == [
        ("ingest", "success"),
        ("trailers", "skipped"),
        ("dispatch", "success"),
    ]


def _without_trailer(world: _World, kind: TunnelKind | None = None) -> RunRow:
    """A passage that filed its film without the trailer, YouTube having refused.

    Args:
        world: The environment.
        kind: What the journey says it carries.

    Returns:
        Its run, as recorded.
    """
    refused = StepReason(StepReasonCode.TRAILERS_MISSING, {"name": "Some Movie", "cause": "refused", "at": 9000})

    def without(tunnel: Tunnel, medium: Path | None) -> Path | None:
        world.clock.now += 10
        keep_trailer_remark(world.config.paths.data_dir, tunnel.id, [refused])
        raise RungWithout("no trailer came")

    world.tunnel(release_name="Some.Movie.2024.1080p", media_key="tmdb:593", kind=kind)
    uid = world.run({**_passes(world, Rung.INGEST, Rung.DISPATCH), Rung.TRAILERS: without})
    with RunHistoryIndex(world.app_db).reader() as reader:
        row = reader.run(uid)
    assert row is not None
    return row


def _trailer_step(world: _World, row: RunRow, now: float) -> tuple[str | None, tuple[StepReason, ...] | None]:
    """The trailers step of a passage, read at an instant.

    Args:
        world: The environment.
        row: The run.
        now: When.

    Returns:
        How it stands, and why.
    """
    [step] = [one for one in completed_steps(world.store, row, now=now).steps if one.name == "trailers"]
    return step.status, step.reasons


def test_a_filing_without_its_trailer_says_why_and_when_it_is_asked_for_again(world: _World) -> None:
    """« Bandes-annonces : sautée, 1 ignoré », and nothing else (dev, 2026-12-29).

    Design: docs/reference/trailers.md#what-the-journey-says
    Contract: a run whose trailer did not come says why, and when it is asked for again.
    """
    row = _without_trailer(world)

    def said(**facts: Any) -> StepReason:
        """The reason expected."""
        return StepReason(StepReasonCode.TRAILERS_MISSING, {"name": "Some Movie", **facts})

    assert _trailer_step(world, row, 1500) == ("skipped", (said(cause="refused", at=9000),))

    owed = OwedRow("movie:tmdb:593", "trailer", 1000, cause="failed", next_try=20_000)
    world.store.owed.save(owed)
    assert _trailer_step(world, row, 1500) == ("skipped", (said(cause="failed", at=20_000),))
    world.store.owed.close_lane(ClosedLane("youtube", 1000, 2, 30_000))
    assert _trailer_step(world, row, 1500) == ("skipped", (said(cause="refused", at=30_000),))
    world.store.owed.open_lane("youtube")
    world.store.owed.save(dataclasses.replace(owed, cause="none_found", next_try=None))
    assert _trailer_step(world, row, 1500) == ("skipped", (said(cause="none", ended=1),))


def test_a_trailer_that_came_since_leaves_no_reason(world: _World) -> None:
    """The step is done: the page says nothing of it any more."""
    row = _without_trailer(world)
    tunnel = world.store.tunnels.get(_TUNNEL)
    assert tunnel is not None
    world.store.tunnels.save(
        dataclasses.replace(
            tunnel,
            rungs=[
                dataclasses.replace(stay, state=RungState.DONE) if stay.rung is Rung.TRAILERS else stay
                for stay in tunnel.rungs
            ],
        )
    )

    assert _trailer_step(world, row, 1500) == ("success", ())


def test_a_medium_nothing_asks_for_any_more_promises_no_trailer(world: _World) -> None:
    """Gone from the library since: no next try is told, for there is none."""
    [reason] = _trailer_step(world, _without_trailer(world), 9000 + 2 * 86_400)[1] or ()

    assert "at" not in reason.params
    assert reason.params["ended"] == 1


@pytest.mark.parametrize(("title", "said"), [("A Show", "A Show"), ("", "tvdb:1")])
def test_a_followed_medium_is_titled_by_its_follow(world: _World, title: str, said: str) -> None:
    """A tunnel of a follow is titled by it, not by its release's name; one with no title by its id, never blank."""
    acquire = build_acquire_store(world.config.acquire)
    try:
        followed = acquire.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title=title, added_at=10))
    finally:
        acquire.close()
    world.tunnel(release_name="A.Show.S01E01", followed_id=followed)

    world.run(_passes(world, Rung.INGEST))

    assert [row.subject for row in world.rows()] == [said]


def test_a_passage_names_the_release_its_request_took(world: _World) -> None:
    """The name its card says before and after the arrival, never the one the torrent gives itself."""
    acquire = build_acquire_store(world.config.acquire)
    try:
        acquire.provenance.upsert_grab(
            "a" * 40, followed_id=None, media_ref=None, kind="movie", grabbed_at=1, release_name="Nebula.2021-GRP"
        )
    finally:
        acquire.close()
    world.tunnel(release_name="Nebula (2021)", info_hash="a" * 40, wanted_id=1)

    world.run(_passes(world, Rung.INGEST))

    with sqlite3.connect(world.app_db) as conn:
        (options,) = conn.execute("SELECT options_json FROM pipeline_run").fetchone()
    assert json.loads(options)["release"] == "Nebula.2021-GRP"


def test_a_medium_the_library_holds_is_titled_as_every_screen_says_it(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The history said the follow's title where « Suivis » and the library said the library's."""
    acquire = build_acquire_store(world.config.acquire)
    try:
        followed = acquire.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title="A Show", added_at=10))
    finally:
        acquire.close()
    held = TitleBook({("show", "tvdb", "1"): "The Held Show"})
    monkeypatch.setattr(OneTitle, "book", lambda _self: held)
    world.tunnel(release_name="A.Show.S01E01", followed_id=followed)

    world.run(_passes(world, Rung.INGEST))

    assert [row.subject for row in world.rows()] == ["The Held Show"]


def test_a_blocked_medium_says_the_step_it_stopped_at(world: _World) -> None:
    """An external block: the rung is ``blocked`` and counted so; the passage itself did not fail."""
    world.tunnel(release_name="Blocked")
    kernels = _passes(world, Rung.INGEST)

    def full(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RungBlocked(BlockReason.LIBRARY_FULL, {}, "no disk has room")

    kernels[Rung.DISPATCH] = full

    world.run(kernels)

    (row,) = world.rows()
    assert row.outcome is RunOutcome.SUCCESS
    assert [(step.name, step.status, step.counts) for step in row.steps][-1] == ("dispatch", "blocked", {"blocked": 1})
    assert (row.failed_step, row.blocked_count) == (None, 1)


def test_a_failed_step_is_a_failed_passage_with_its_error(world: _World) -> None:
    """A step error: the row ends ``error`` on that step, its message kept."""
    world.tunnel(release_name="Broken")
    kernels = _passes(world, Rung.INGEST)

    def broken(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise OSError("disk went away")

    kernels[Rung.SORT] = broken

    uid = world.run(kernels)

    (row,) = world.rows()
    assert row.outcome is RunOutcome.ERROR
    assert (row.failed_step, row.blocked_count) == ("sort", 1)
    detail = RunHistory(world.app_db, world.library_db).run(uid)
    assert detail is not None
    assert detail.error == "disk went away"


def test_an_nfo_naming_no_id_fails_the_passage_with_a_code_the_interface_words(world: _World, tmp_path: Path) -> None:
    """Row 607: the Plex rung's refusal of an NFO naming no id carries ``nfo_no_id``, not a bare English line."""
    folder = tmp_path / "Metropolis (1927)"
    folder.mkdir()
    (folder / "Metropolis.nfo").write_text("<movie><title>Metropolis</title></movie>", encoding="utf-8")
    world.tunnel(release_name="Metropolis", filed_path=str(folder))

    uid = world.run({Rung.PLEX: PlexMatchRung(MagicMock(), clock=world.clock)})

    detail = RunHistory(world.app_db, world.library_db).run(uid)
    assert detail is not None
    assert detail.error == "the NFO of Metropolis (1927) names no id to compare with Plex's match"
    assert (detail.error_code, detail.error_params) == (RunErrorCode.NFO_NO_ID, {"folder": "Metropolis (1927)"})
    assert detail.failed_reason == StepReason(StepReasonCode.NFO_NO_ID, {"name": "Metropolis (1927)"})


def test_a_refusal_with_the_steps_own_reason_records_it_under_the_reserved_key(world: _World) -> None:
    """Row 949: the dispatch's skip keeps its step reason; the run row stores it as the block's own JSON text."""
    world.tunnel(release_name="Dune")
    kernels = _passes(world, Rung.INGEST)
    said = StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": "Dune (2021)", "cause": "no_id"})

    def skipped(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RungRefused(
            "dispatch skipped: Replace blocked: raw English",
            code=RunErrorCode.DISPATCH_REFUSED,
            params={"action": "skipped", "reason": "Replace blocked: raw English"},
            step_reason=said,
        )

    kernels[Rung.SORT] = skipped

    uid = world.run(kernels)

    detail = RunHistory(world.app_db, world.library_db).run(uid)
    assert detail is not None
    assert detail.error_code is RunErrorCode.DISPATCH_REFUSED
    assert detail.failed_reason == said
    assert detail.error_params == {"action": "skipped", "reason": "Replace blocked: raw English"}


def test_a_refusal_that_said_nothing_records_no_reason(world: _World) -> None:
    """A refusal with no step reason stores none: the row reads as it always did."""
    world.tunnel(release_name="Dune")
    kernels = _passes(world, Rung.INGEST)

    def skipped(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RungRefused(
            "dispatch skipped: disk full",
            code=RunErrorCode.DISPATCH_REFUSED,
            params={"action": "skipped", "reason": "disk full"},
        )

    kernels[Rung.SORT] = skipped

    detail = RunHistory(world.app_db, world.library_db).run(world.run(kernels))

    assert detail is not None
    assert (detail.failed_reason, detail.error_params) == (None, {"action": "skipped", "reason": "disk full"})


def test_a_killed_passage_ends_killed_on_its_step(world: _World) -> None:
    """``killPipeline``: the row ends ``killed``, the rung it was on blocked, nothing said to have failed."""
    world.tunnel(release_name="Killed")
    uid = world.ask()
    kernels = _passes(world, Rung.INGEST, Rung.SORT)

    def kill_after(tunnel: Tunnel, medium: Path | None) -> Path | None:
        mark_killed(world.config.paths.data_dir, uid)
        return medium

    kernels[Rung.INGEST] = kill_after
    code = world.execute(uid, kernels)
    world.settle(uid, code)

    (row,) = world.rows()
    assert row.outcome is RunOutcome.KILLED
    assert [(step.name, step.status) for step in row.steps] == [("ingest", "success"), ("sort", "blocked")]
    assert (row.failed_step, row.blocked_count) == (None, 1)


def test_a_medium_whose_release_vanished_mid_climb_is_not_said_filed(world: _World) -> None:
    """The tunnel closes inside a rung: the passage was cut short, not a success."""
    world.tunnel(release_name="Vanished")

    def vanished(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RungVanished(ClosureReason.TORRENT_REMOVED, "removed from the client")

    world.run({**_passes(world, Rung.INGEST), Rung.SORT: vanished})

    (row,) = world.rows()
    assert row.outcome is RunOutcome.KILLED
    assert [(step.name, step.status) for step in row.steps] == [("ingest", "success"), ("sort", "unfinished")]


def test_a_plex_recheck_that_climbs_no_rung_writes_no_line(world: _World) -> None:
    """The wait's stay is left open by the filing's passage; going back into it is no new passage."""
    world.tunnel(release_name="Waiting")

    def waiting(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RungWaiting("not scanned yet")

    kernels = _passes(world, Rung.DISPATCH)
    kernels[Rung.PLEX] = waiting
    first = world.run(kernels)
    world.run({Rung.PLEX: waiting}, TunnelAction.RESUME)

    (row,) = world.rows()
    assert row.run_uid == first
    assert [(step.name, step.status) for step in row.steps] == [("dispatch", "success"), ("plex", "unfinished")]


def test_a_resume_is_a_second_line_holding_its_own_rungs_only(world: _World) -> None:
    """Each request's line holds what that request climbed."""
    world.tunnel(release_name="Twice")

    def broken(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise OSError("no")

    first = world.run({**_passes(world, Rung.INGEST), Rung.SORT: broken})
    tunnel = world.store.tunnels.get(_TUNNEL)
    assert tunnel is not None
    tunnel.resume(int(world.clock.now))
    world.store.tunnels.save(tunnel)

    second = world.run(_passes(world, Rung.INGEST, Rung.SORT), TunnelAction.RESUME)

    newest, oldest = world.rows()
    assert (newest.run_uid, oldest.run_uid) == (second, first)
    assert [step.name for step in newest.steps] == ["sort"]
    assert [step.name for step in oldest.steps] == ["ingest", "sort"]


def test_a_paused_request_is_one_line_for_all_its_executions_never_seen_running(world: _World) -> None:
    """Queued again at a boundary, nothing is written; its one line is written settled, with every rung."""
    world.tunnel(release_name="Paused")
    uid = world.ask()
    pause = world.config.paths.data_dir / "pipeline.pause"
    kernels = _passes(world, Rung.INGEST, Rung.SORT)

    def pause_after(tunnel: Tunnel, medium: Path | None) -> Path | None:
        pause.parent.mkdir(parents=True, exist_ok=True)
        pause.touch()
        return medium

    code = world.execute(uid, {**kernels, Rung.INGEST: pause_after})
    assert code == PAUSED_EXIT
    world.settle(uid, code)
    assert world.rows() == []

    pause.unlink()
    code = world.execute(uid, kernels)
    assert world.rows() == []  # the worker writes no row: none is ever seen running
    world.settle(uid, code)

    (row,) = world.rows()
    assert row.outcome is RunOutcome.SUCCESS
    assert [step.name for step in row.steps] == ["ingest", "sort"]


def test_a_request_abandoned_from_the_web_still_has_its_line(world: _World) -> None:
    """A paused request given up by an act on its tunnel keeps the line of what it climbed."""
    world.tunnel(release_name="Given up")
    uid = world.ask()
    pause = world.config.paths.data_dir / "pipeline.pause"

    def pause_after(tunnel: Tunnel, medium: Path | None) -> Path | None:
        pause.parent.mkdir(parents=True, exist_ok=True)
        pause.touch()
        return medium

    world.settle(uid, world.execute(uid, {**_passes(world, Rung.SORT), Rung.INGEST: pause_after}))
    request = world.store.runs.get(uid)
    assert request is not None
    request.abandon(world.clock.now)
    world.store.runs.save(request)

    world.supervisor.tick_admission()

    (row,) = world.rows()
    assert (row.run_uid, row.outcome) == (uid, RunOutcome.KILLED)


def test_the_last_run_of_the_pipeline_is_the_latest_passage(world: _World) -> None:
    """``readPipeline``'s last run reads the passage."""
    world.tunnel(release_name="Last")

    uid = world.run(_passes(world, Rung.INGEST))

    with RunHistoryIndex(world.app_db).reader() as reader:
        last = reader.last_pipeline_run()
    assert last is not None
    assert last.run_uid == uid


def test_with_the_tunnels_off_nothing_is_written(world: _World) -> None:
    """A tunnel request settled while the tunnels are off writes no line."""
    world.tunnel(release_name="Off")
    uid = world.ask()
    code = world.execute(uid, _passes(world, Rung.INGEST))
    world.config.pipeline.tunnels.enabled = False

    world.settle(uid, code)

    assert world.rows() == []


def test_a_plex_recheck_that_ends_blocked_says_the_step_it_stayed_at(world: _World) -> None:
    """The re-check blocks the wait in place, adding no stay: its line is the Plex rung, blocked."""
    world.tunnel(release_name="Refused")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_waiting})

    second = world.run({Rung.PLEX: _plex_refusing}, TunnelAction.RESUME)

    assert _lines(world) == [
        (second, [("plex", "blocked")]),
        (first, [("dispatch", "success"), ("plex", "unfinished")]),
    ]
    newest = world.rows()[0]
    assert (newest.outcome, newest.blocked_count) == (RunOutcome.SUCCESS, 1)


def test_a_refused_write_is_made_at_a_later_tick(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """``app.db`` held while the request settles: its line is still owed, and written once it is free."""
    world.tunnel(release_name="Locked")
    uid = world.ask()
    code = world.execute(uid, _passes(world, Rung.INGEST))
    with _refused_writes(world, monkeypatch):
        world.settle(uid, code)
    assert world.rows() == []

    world.supervisor.tick_admission()

    assert _lines(world) == [(uid, [("ingest", "success")])]


def test_a_line_written_late_holds_its_own_stays_only(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Written after a later request climbed, the line takes none of that request's rungs."""
    world.tunnel(release_name="Late")

    def broken(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise OSError("no")

    with _refused_writes(world, monkeypatch):
        first = world.run({**_passes(world, Rung.INGEST), Rung.SORT: broken})
        _resume(world)
        second = world.run(_passes(world, Rung.SORT), TunnelAction.RESUME)

    world.supervisor.tick_admission()

    assert _lines(world) == [
        (second, [("sort", "success")]),
        (first, [("ingest", "success"), ("sort", "error")]),
    ]


def test_a_recheck_line_written_late_keeps_its_own_blocked_wait(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The refused re-check's line is written after the block was lifted and Plex blocked again."""
    world.tunnel(release_name="Refused late")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_waiting})
    with _refused_writes(world, monkeypatch):
        second = world.run({Rung.PLEX: _plex_refusing}, TunnelAction.RESUME)
        _resume(world)
        third = world.run({Rung.PLEX: _plex_refusing}, TunnelAction.RESUME)

    world.supervisor.tick_admission()

    assert _lines(world) == [
        (third, [("plex", "blocked")]),
        (second, [("plex", "blocked")]),
        (first, [("dispatch", "success"), ("plex", "unfinished")]),
    ]


def test_a_medium_closed_between_two_rungs_is_not_said_filed(world: _World) -> None:
    """Paused at a boundary, its torrent removed meanwhile: the passage was cut short, not a success."""
    world.tunnel(release_name="Removed")
    uid = world.ask()
    code = world.execute(uid, {**_passes(world, Rung.SORT), Rung.INGEST: _pausing_after(world)})
    assert code == PAUSED_EXIT
    world.settle(uid, code)
    _close(world)
    (world.config.paths.data_dir / "pipeline.pause").unlink()

    world.settle(uid, world.execute(uid, _passes(world, Rung.SORT)))

    (row,) = world.rows()
    assert row.outcome is RunOutcome.KILLED
    assert _lines(world) == [(uid, [("ingest", "success")])]


def test_a_closure_after_the_settlement_leaves_a_late_line_as_it_ended(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line written late says how its request ended, not what became of the tunnel since."""
    world.tunnel(release_name="Closed later")

    def full(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RungBlocked(BlockReason.LIBRARY_FULL, {}, "no disk has room")

    with _refused_writes(world, monkeypatch):
        uid = world.run({**_passes(world, Rung.INGEST), Rung.SORT: full})
        world.clock.now += 10
        _close(world)

    world.supervisor.tick_admission()

    (row,) = world.rows()
    assert row.outcome is RunOutcome.SUCCESS
    assert _lines(world) == [(uid, [("ingest", "success"), ("sort", "blocked")])]


def test_a_torn_mark_is_dropped_at_once(world: _World) -> None:
    """A mark that says no count (its worker died writing it) is removed, never read again."""
    world.tunnel(release_name="Torn")
    uid = world.ask()
    code = world.execute(uid, _passes(world, Rung.INGEST))
    mark = world.config.paths.data_dir / "passage_marks" / uid
    mark.write_text("")

    world.settle(uid, code)

    assert world.rows() == []
    assert not mark.exists()


def test_a_line_written_late_keeps_the_wait_a_recheck_blocked_since(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The open wait a later re-check blocks in place stays unfinished on the line that left it open."""
    world.tunnel(release_name="Waited")
    with _refused_writes(world, monkeypatch):
        first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_waiting})
        world.clock.now += 3600
        second = world.run({Rung.PLEX: _plex_refusing}, TunnelAction.RESUME)

    world.supervisor.tick_admission()

    assert _lines(world) == [
        (second, [("plex", "blocked")]),
        (first, [("dispatch", "success"), ("plex", "unfinished")]),
    ]
    oldest = world.rows()[1]
    assert (oldest.duration_s, oldest.blocked_count) == (10, 0)


def test_a_line_written_late_keeps_the_failure_a_resume_passed_since(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dispatch that filed and failed is marked done by the resume: its own line still says it failed."""
    world.tunnel(release_name="Filed, then failed")

    def files_then_fails(tunnel: Tunnel, medium: Path | None) -> Path | None:
        announce_filing_complete(Path("/library/Filed"))
        raise OSError("scan failed")

    with _refused_writes(world, monkeypatch):
        first = world.run({**_passes(world, Rung.INGEST), Rung.DISPATCH: files_then_fails})
        _resume(world)
        second = world.run({Rung.PLEX: _plex_waiting}, TunnelAction.RESUME)

    world.supervisor.tick_admission()

    assert _lines(world) == [
        (second, [("plex", "unfinished")]),
        (first, [("ingest", "success"), ("dispatch", "error")]),
    ]
    assert world.rows()[1].outcome is RunOutcome.ERROR


def test_a_held_library_costs_one_write_a_tick_and_every_line_is_computed_at_once(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two requests the supervisor stopped before recording: computed at the next tick, one write tried."""
    other = TunnelId("tunnel-2")
    world.tunnel(release_name="One")
    world.tunnel(other, release_name="Two")
    uids = [world.ask(), world.ask(tunnel_id=other)]
    for uid in uids:
        world.execute(uid, _passes(world, Rung.INGEST))
    for uid in uids:  # settled, the supervisor gone before it wrote anything: the marks hold their counts
        request = world.store.runs.get(uid)
        assert request is not None
        request.settle(Settlement.SUCCESS, world.clock.now)
        world.store.runs.save(request)
    tried: list[str] = []
    insert = PipelineRunWriter.insert_settled

    def counted(writer: PipelineRunWriter, run_uid: str, **line: Any) -> bool:
        tried.append(run_uid)
        return insert(writer, run_uid, **line)

    monkeypatch.setattr(PipelineRunWriter, "insert_settled", counted)
    with _refused_writes(world, monkeypatch):
        world.supervisor.tick_admission()
    assert len(tried) == 1
    # What the tunnels become afterwards is read by neither line.
    for tunnel_id in (_TUNNEL, other):
        tunnel = world.store.tunnels.get(tunnel_id)
        assert tunnel is not None
        tunnel.release_name = "Renamed"
        world.store.tunnels.save(tunnel)

    world.supervisor.tick_admission()

    assert sorted((row.run_uid, row.subject) for row in world.rows()) == sorted(zip(uids, ("One", "Two"), strict=True))


def test_a_climbing_tunnel_is_a_running_line_on_its_rung_and_its_filed_line_names_season_and_release(
    world: _World,
) -> None:
    """D22: while it dispatches, the tunnel reads running on that rung; settled, its line names season and release."""
    world.tunnel(release_name="A.Show.S04.1080p", season=4)
    seen: list[RunRow] = []
    kernels = _passes(world, Rung.INGEST, Rung.SORT)

    def dispatch(tunnel: Tunnel, medium: Path | None) -> Path | None:
        seen.extend(running_passages(world.config, world.store))
        world.clock.now += 10
        return medium

    uid = world.ask()
    world.settle(uid, world.execute(uid, {**kernels, Rung.DISPATCH: dispatch}))

    (live,) = seen
    assert (live.run_uid, live.outcome, live.ended_at, live.command) == (uid, "running", None, "tunnel")
    assert json.loads(live.options_json or "{}") == {
        "subject": "A.Show.S04.1080p",
        "season": 4,
        "release": "A.Show.S04.1080p",
    }
    assert [(step.name, step.status) for step in live.steps] == [("dispatch", "running")]
    assert running_passages(world.config, world.store) == ()
    (row,) = world.rows()
    assert (row.run_uid, row.season, row.release) == (uid, 4, "A.Show.S04.1080p")


def _served(world: _World) -> RunHistory:
    """The history as the application composes it, the tunnel read behind the recorded rows.

    Args:
        world: The environment.

    Returns:
        The history the routes read.
    """
    return _build_system_services(world.config, world.store, MagicMock()).history


_FILING = FilingProgress(
    item="Film (2024)",
    disk="disk1",
    folder="movies/Film (2024)",
    state=FilingState.COPYING,
    since=1000.0,
    arrived_at=990.0,
    bytes_done=5,
    bytes_total=12,
    eta_s=480,
)


def test_a_passage_says_the_copy_it_makes_on_its_line_and_its_page_until_it_ends(world: _World) -> None:
    """While its dispatch copies, the list and the page read the same copy; settled, neither does."""
    world.tunnel(release_name="A.Film.2024.1080p")
    seen: list[tuple[FilingProgress | None, FilingProgress | None]] = []

    def dispatch(tunnel: Tunnel, medium: Path | None) -> Path | None:
        AppFilingBoard(world.app_db, tunnel.id).write(_FILING)
        history = _served(world)
        (line,) = history.page().runs
        detail = history.run(line.run_uid)
        assert detail is not None
        seen.append((line.filing, detail.filing))
        return medium

    uid = world.ask()
    world.settle(uid, world.execute(uid, {**_passes(world, Rung.INGEST, Rung.SORT), Rung.DISPATCH: dispatch}))

    assert seen == [(_FILING, _FILING)]
    # The row still stands, as a killed worker leaves it: a passage that ended copies nothing.
    (line,) = _served(world).page().runs
    assert line.filing is None


def test_a_pipeline_run_says_what_it_copies_and_a_maintenance_run_does_not(world: _World) -> None:
    """The run that files several media reads its own copy, no other running run borrows it."""
    assert world.store.filings.of_run(0) is None  # opens the store
    AppFilingBoard(world.app_db, RUN_OWNER).write(_FILING)
    with sqlite3.connect(world.app_db) as conn:
        for uid, kind, command in (("run", "pipeline", None), ("scan", "maintenance", "library-index")):
            conn.execute(
                "INSERT INTO pipeline_run (run_uid, trigger, dry_run, started_at, pid, outcome, kind, command)"
                " VALUES (?, 'web', 0, 1000, 1, 'running', ?, ?)",
                (uid, kind, command),
            )

    filings = {run.run_uid: run.filing for run in _served(world).page().runs}

    assert filings == {"run": _FILING, "scan": None}


def _plex_step(history: RunHistory, uid: RunUid) -> tuple[PipelineStepRecord, PipelineStepRecord]:
    """The Plex step of one passage, as the run page and as the list read it.

    Args:
        history: The history.
        uid: The passage.

    Returns:
        The run page's step, then the list's.
    """
    run = history.run(uid)
    assert run is not None
    listed = next(row for row in history.page().runs if row.run_uid == uid)
    return run.steps[-1], listed.steps[-1]


def test_a_plex_check_settled_after_its_passage_reads_done_when_it_ended(world: _World) -> None:
    """Row 882: the wait the passage left open ended well since: success, one verified, ended after the run."""
    world.tunnel(release_name="Scanned later")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_waiting})
    world.clock.now += 300
    world.run(_passes(world, Rung.PLEX), TunnelAction.RESUME)
    tunnel = world.store.tunnels.get(_TUNNEL)
    assert tunnel is not None
    ended = tunnel.rungs[-1].left_at
    assert ended is not None

    page, listed = _plex_step(_served(world), first)
    listed_run = next(row for row in _served(world).page().runs if row.run_uid == first)

    assert (page.status, page.success_count, page.ended_at) == ("success", 1, ended)
    assert (listed.status, listed.success_count) == ("success", 1)
    assert (page.ended_after_run, listed.ended_after_run) == (True, True)
    assert StepTiming.of(page).ended_after_run is True
    run = _served(world).run(first)
    assert run is not None
    assert run.ended_at is not None and run.ended_at < ended
    # The headline stays the recorded passage's: its dispatch's ten seconds, never the Plex wait after it.
    assert (run.duration_s, listed_run.duration_s) == (10.0, 10.0)


def test_the_list_serves_the_hour_a_step_ended_after_its_passage(world: _World) -> None:
    """Row 906: the list's step carries its end, so the list line says the hour of a late end, as the page does."""
    world.tunnel(release_name="Hour on the list")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_waiting})
    world.clock.now += 300
    world.run({Rung.PLEX: _plex_failing}, TunnelAction.RESUME)

    page, listed = _plex_step(_served(world), first)

    assert page.ended_at is not None
    assert StepCounts.of(listed).ended_at == StepTiming.of(page).ended_at
    assert StepCounts.of(listed).ended_at == datetime.fromtimestamp(page.ended_at, tz=UTC).isoformat()


def test_a_passage_serves_the_journey_its_card_is_found_by(world: _World) -> None:
    """Row 906: the run page names the tunnel the passage climbed, the id its card serves in ``journeyId``."""
    world.tunnel(release_name="Card to point at")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_failing})

    run = _served(world).run(first)

    assert run is not None
    assert (run.journey_id, RunDetail.of(run).journey_id) == (str(_TUNNEL), str(_TUNNEL))


def test_a_run_that_is_no_passage_or_whose_request_is_gone_names_no_journey(world: _World) -> None:
    """Row 906: no journey for a pipeline run, nor for a passage whose request ``app.db`` no longer holds."""

    def row(command: str | None) -> RunRow:
        """A recorded run of that command."""
        return RunRow("gone-uid", "web", False, 1.0, 2.0, "success", "pipeline", command, None, ())

    assert passage_journey(world.store, row(None)) is None
    assert passage_journey(world.store, row("tunnel")) is None


def _recorded(uid: str, command: str | None) -> RunRow:
    """A recorded run of that uid and command.

    Args:
        uid: Its uid.
        command: Its command; ``"tunnel"`` for one medium's passage.

    Returns:
        The row.
    """
    return RunRow(uid, "web", False, 1.0, 2.0, "success", "pipeline", command, None, ())


def test_a_run_that_is_no_passage_names_no_journey_even_when_its_uid_holds_a_tunnel_request(world: _World) -> None:
    """Row 906: the command decides, not the request's presence: a run of another command names no card."""
    world.tunnel(release_name="Not a passage")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_failing})

    assert passage_journey(world.store, _recorded(str(first), "tunnel")) == str(_TUNNEL)
    assert passage_journey(world.store, _recorded(str(first), None)) is None
    assert passage_journey(world.store, _recorded(str(first), "maintenance")) is None


def test_a_passage_whose_request_is_of_another_kind_names_no_journey(world: _World) -> None:
    """Row 906: a ``tunnel`` row over a request that carries no tunnel job names no card, and is never refused."""
    request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.SYSTEM, RunOptions(), AccountId("account-admin"), 1.0)
    world.store.runs.insert(request)

    assert passage_journey(world.store, _recorded(str(request.uid), "tunnel")) is None


def test_a_journey_that_cannot_be_read_answers_the_run_without_it_and_says_so(
    world: _World, caplog: pytest.LogCaptureFixture
) -> None:
    """Row 906: the journey unread: the page is answered, its ``journey_id`` null, and a warning logged."""
    world.tunnel(release_name="Journey unread")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_failing})

    def unread(row: RunRow) -> str | None:
        """A journey read whose ``app.db`` is gone."""
        raise sqlite3.OperationalError("unable to open database file")

    run = RunHistory(world.app_db, world.library_db, journey=unread).run(first)

    assert run is not None
    assert run.journey_id is None
    events = [
        dict(record.msg)
        for record in caplog.records
        if record.name == "app.history.reads" and isinstance(record.msg, dict)
    ]
    assert [
        (event["event"], event["run_uid"]) for event in events if event["event"] == "app.history.journey_unread"
    ] == [("app.history.journey_unread", str(first))]


@pytest.mark.parametrize(
    ("kernel", "status"),
    [(_plex_refusing, "blocked"), (_plex_failing, "error")],
    ids=["refused", "failed"],
)
def test_a_plex_check_refused_or_failed_after_its_passage_reads_so(
    world: _World, kernel: RungKernel, status: str
) -> None:
    """Row 882: a wait that ended refused or failed reads that end, after the run; never success nor unfinished."""
    world.tunnel(release_name="Refused later")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_waiting})
    world.clock.now += 300
    world.run({Rung.PLEX: kernel}, TunnelAction.RESUME)

    page, listed = _plex_step(_served(world), first)

    assert (page.status, page.counts, page.success_count, listed.status) == (status, {"blocked": 1}, None, status)
    assert (page.ended_after_run, listed.ended_after_run) == (True, True)


def test_a_plex_check_still_waiting_stays_unfinished(world: _World) -> None:
    """Row 882: the wait still open, the step is unfinished, which is then true."""
    world.tunnel(release_name="Still waiting")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_waiting})
    world.run({Rung.PLEX: _plex_waiting}, TunnelAction.RESUME)

    page, listed = _plex_step(_served(world), first)

    assert (page.status, page.ended_after_run, listed.status) == ("unfinished", False, "unfinished")


@pytest.mark.parametrize("stays", ["none", "two", "left-without-end"])
def test_a_plex_step_whose_stay_is_not_found_once_or_left_without_an_end_stays_as_recorded(
    world: _World, monkeypatch: pytest.MonkeyPatch, stays: str
) -> None:
    """Row 882: no stay of the rung entered at the step's instant, two, or one left running: never guessed.

    ``app.db`` refuses two stays of one rung entered at one instant, so the tunnel holding two is read, not stored.
    """
    world.tunnel(release_name="Ambiguous")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_waiting})
    world.clock.now += 300
    world.run(_passes(world, Rung.PLEX), TunnelAction.RESUME)
    tunnel = world.store.tunnels.get(_TUNNEL)
    assert tunnel is not None
    done = tunnel.rungs[-1]
    tunnel.rungs[-1:] = {
        "none": [dataclasses.replace(done, entered_at=done.entered_at + 1)],
        "two": [done, done],
        "left-without-end": [dataclasses.replace(done, state=RungState.RUNNING)],
    }[stays]
    monkeypatch.setattr(world.store.tunnels, "get", lambda _tunnel_id: tunnel)

    page, listed = _plex_step(_served(world), first)

    assert (page.status, page.success_count, page.ended_after_run, listed.status) == (
        "unfinished",
        None,
        False,
        "unfinished",
    )


def test_a_passage_whose_tunnel_cannot_be_read_is_answered_as_recorded(world: _World) -> None:
    """Row 882: the tunnel's read failing, the run and the list answer the row as recorded, never refused."""
    world.tunnel(release_name="Unread")
    first = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: _plex_waiting})

    def unread(row: RunRow) -> RunRow:
        raise sqlite3.OperationalError("database is locked")

    history = RunHistory(world.app_db, world.library_db, completed=unread)

    page, listed = _plex_step(history, first)
    assert (page.status, listed.status) == ("unfinished", "unfinished")


@pytest.mark.parametrize(("cause", "said"), [("unanswered", "unanswered"), ("blocked", "disk"), ("failed", "failed")])
def test_a_retry_that_did_not_come_says_what_stopped_it(world: _World, cause: str, said: str) -> None:
    """A full disk and a silent source both read « son téléchargement a échoué » (review of 2026-12-29).

    Design: docs/reference/trailers.md#what-the-journey-says
    Contract: the run says of its missing trailer what the last retry met.
    """
    row = _without_trailer(world)
    world.store.owed.save(OwedRow("movie:tmdb:593", "trailer", 1000, cause=cause, next_try=20_000))

    [reason] = _trailer_step(world, row, 1500)[1] or ()

    assert (reason.params["cause"], reason.params["at"]) == (said, 20_000)


_LONG_AFTER = 9000 + 2 * 86_400


def test_a_film_and_a_show_of_one_number_are_told_apart(world: _World) -> None:
    """The journey says what it filed: the film's own row speaks for it."""
    row = _without_trailer(world, kind=TunnelKind.MOVIE)
    world.store.owed.save(OwedRow("movie:tmdb:593", "trailer", 1000, cause="failed", next_try=_LONG_AFTER + 60))
    world.store.owed.save(OwedRow("tvshow:tmdb:593", "trailer", 1000, cause="none_found", next_try=None))

    [reason] = _trailer_step(world, row, _LONG_AFTER)[1] or ()

    assert (reason.params["cause"], reason.params.get("at")) == ("failed", _LONG_AFTER + 60)


def test_a_retry_whose_row_cannot_be_told_still_promises_the_next_one(world: _World) -> None:
    """A film and a show bear the number and the journey does not say which: after a day nothing was announced."""
    row = _without_trailer(world)
    for medium in ("movie:tmdb:593", "tvshow:tmdb:593"):
        world.store.owed.save(OwedRow(medium, "trailer", 1000, cause="failed", next_try=_LONG_AFTER + 60))

    [reason] = _trailer_step(world, row, _LONG_AFTER)[1] or ()

    assert "ended" not in reason.params
    assert _LONG_AFTER < int(str(reason.params["at"])) <= _LONG_AFTER + 3600


def test_a_show_known_by_an_id_it_is_not_owed_under_is_not_said_gone(world: _World) -> None:
    """A show is owed under its TVDB id: no row under its TMDB one proves nothing."""
    [reason] = _trailer_step(world, _without_trailer(world, kind=TunnelKind.SEASON), _LONG_AFTER)[1] or ()

    assert "ended" not in reason.params and int(str(reason.params["at"])) > _LONG_AFTER


_LEFT = StepReason(StepReasonCode.FOLLOW_SHOW_ENDED, {"name": "Nebula"})


def test_a_plex_check_that_ended_a_follow_says_so_on_the_run_s_page(world: _World) -> None:
    """The follow ended by itself and nothing told the person (the replay of 2026-12-29)."""

    def plex(tunnel: Tunnel, medium: Path | None) -> Path | None:
        keep_follow_remark(world.config.paths.data_dir, tunnel.id, _LEFT)
        return medium

    world.tunnel(release_name="Nebula.S02E02")
    uid = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: plex})

    detail = RunHistory(world.app_db, world.library_db).run(uid)

    assert detail is not None
    assert [(step.name, step.reasons) for step in detail.steps] == [("dispatch", ()), ("plex", (_LEFT,))]


@pytest.mark.parametrize("check", [_plex_waiting, _plex_refusing], ids=["still waiting", "to confirm by hand"])
def test_a_follow_ended_once_the_passage_was_recorded_is_said_too(world: _World, check: Any) -> None:
    """Plex saw it an hour later, or a person confirmed the match: the passage's page says what it led to."""
    world.tunnel(release_name="Nebula.S02E02")
    uid = world.run({**_passes(world, Rung.DISPATCH), Rung.PLEX: check})
    data_dir = world.config.paths.data_dir
    history = RunHistory(
        world.app_db, world.library_db, completed=lambda row: completed_steps(world.store, row, data_dir=data_dir)
    )
    assert _plex_step(history, uid)[0].reasons == ()

    keep_follow_remark(data_dir, _TUNNEL, _LEFT)

    assert _plex_step(history, uid)[0].reasons == (_LEFT,)


def test_the_retry_told_is_the_pass_that_makes_it(world: _World) -> None:
    """A quarter past the hour was told, and the pass runs at five to (2026-12-29)."""
    row = _without_trailer(world)
    world.store.owed.save(OwedRow("movie:tmdb:593", "trailer", 1000, cause="failed", next_try=20_000))

    [step] = [
        one
        for one in completed_steps(world.store, row, now=1500, next_pass=lambda due: due + 4080).steps
        if one.name == "trailers"
    ]

    assert (step.reasons or ())[0].params["at"] == 22_280


def test_a_first_retry_gone_by_is_the_next_pass_s(world: _World) -> None:
    """Due at 13:45 and read at 13:50, it told 14:55 while the pass of 13:55 takes it."""
    row = _without_trailer(world)  # asked again from 9000 on
    steps = completed_steps(world.store, row, now=9300, next_pass=lambda due: 9600 if due <= 9600 else 13_200).steps
    [step] = [one for one in steps if one.name == "trailers"]

    assert (step.reasons or ())[0].params["at"] == 9600
