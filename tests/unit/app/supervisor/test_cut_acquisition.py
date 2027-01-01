"""A pass whose worker is gone gives back the rows it was searching, at once.

A row claimed by a search stays ``searching`` until the search concludes. A worker killed in the middle
concludes nothing, and the stale sweep waits an hour and then for the next pass: the season could not be asked
meanwhile. Same fakes as the dead-worker tests, over a ``tmp_path`` ``app.db`` and acquisition store.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.acquisition.runner import grab_options_json
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.events import RunSettled
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import STALE_AFTER_S, AcquisitionJob, JobKind, RunTrigger, Settlement
from personalscraper.commands._cli_run_row import cli_run_row
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.pipeline_history import PipelineRunWriter
from tests.unit.app.supervisor.test_dead_worker import _ADMIN, _Machine

_HAND_PID = 7777


class _Passes:
    """A supervisor, the rows of two follows, and the claims a pass makes on them."""

    def __init__(self, machine: _Machine, config: Config) -> None:
        """Seed two follows, one pending season each.

        Args:
            machine: The supervisor over fakes.
            config: The configuration.
        """
        self.machine = machine
        self.config = config
        self.follows: list[int] = []
        self.rows: list[int] = []
        with closing(build_acquire_store(config.acquire)) as store:
            for number in (1, 2):
                ref = MediaRef(tvdb_id=9000 + number)
                follow = store.follow.add(FollowedSeries(media_ref=ref, title=f"Show {number}", added_at=10))
                self.follows.append(follow)
                self.rows.append(
                    store.wanted.add(
                        WantedItem(
                            media_ref=ref, kind="season", status="pending", enqueued_at=20, followed_id=follow, season=1
                        )
                    )
                )

    def start(self, followed_id: int | None, kind: JobKind = JobKind.SEARCH) -> tuple[RunUid, int]:
        """Ask a pass and admit it; its worker is alive and its row open.

        Args:
            followed_id: The follow it names, or ``None``.
            kind: The pass.

        Returns:
            The request's uid and its worker's process id.
        """
        uid = self.machine._runs.ask_acquisition(
            _ADMIN, AcquisitionJob(kind=kind, followed_id=followed_id), trigger=RunTrigger.WEB
        ).uid
        self.machine.supervisor.tick_admission()
        pid = self.machine.launcher.pid_of(uid)
        self.machine.alive.add(pid)
        self.machine.open_row(uid, pid)
        return uid, pid

    def claim(self, row: int, *, at: float | None = None, grabbed: str | None = None) -> None:
        """Claim a row as a search does.

        Args:
            row: The wanted row.
            at: When; the clock's time when ``None``.
            grabbed: A hash a grab reserved on it.
        """
        with closing(build_acquire_store(self.config.acquire)) as store:
            assert store.wanted.claim_for_search(row, int(self.machine.now if at is None else at))
            if grabbed is not None:
                assert store.wanted.record_grab_intent(row, grabbed)

    def state(self, row: int) -> tuple[str, int, int | None]:
        """Read a row.

        Args:
            row: The wanted row.

        Returns:
            ``(status, attempts, last_search_at)``.
        """
        with closing(build_acquire_store(self.config.acquire)) as store:
            item = store.wanted.get(row)
        assert item is not None
        return item.status, item.attempts, item.last_search_at

    def kill(self, uid: RunUid, pid: int) -> None:
        """Kill a worker under a living supervisor, and let it be judged.

        Args:
            uid: The request.
            pid: Its worker.
        """
        self.machine.launcher.exit(uid, -9)
        self.machine.alive.discard(pid)
        self.machine.supervisor.tick_admission()

    def hand_pass(self, followed_id: int | None) -> None:
        """Open the row of a search typed in a terminal, its process alive.

        Args:
            followed_id: The follow it names, or ``None``.
        """
        self.machine.alive.add(_HAND_PID)
        PipelineRunWriter(self.machine.history).insert(
            "by-hand",
            "cli",
            False,
            _HAND_PID,
            kind="maintenance",
            command="search",
            options_json=None if followed_id is None else grab_options_json(followed_id),
        )


@pytest.fixture
def passes(tmp_path: Path, test_config: Config) -> Iterator[_Passes]:
    """The supervisor and its rows.

    Args:
        tmp_path: The test's folder.
        test_config: The synthetic configuration.

    Yields:
        Them.
    """
    acquire = test_config.acquire.model_copy(update={"db_path": tmp_path / "acquire.db"})
    config = test_config.model_copy(update={"acquire": acquire})
    store = AppStore(tmp_path / "app.db")
    try:
        yield _Passes(_Machine(store, config), config)
    finally:
        store.close()


@pytest.mark.parametrize("death", ["killed under the supervisor", "gone with the supervisor"])
def test_the_row_a_dead_worker_was_searching_is_due_again(passes: _Passes, death: str) -> None:
    """``pending`` before the settlement is said, no attempt counted and no search dated."""
    uid, pid = passes.start(passes.follows[0])
    passes.claim(passes.rows[0])
    said: list[str] = []
    passes.machine.supervisor._bus.subscribe(RunSettled, lambda _event: said.append(passes.state(passes.rows[0])[0]))

    if death == "killed under the supervisor":
        passes.kill(uid, pid)
    else:
        passes.machine.alive.discard(pid)
        passes.machine.supervisor.tick_admission()

    assert passes.machine.settlement(uid)[1] in (Settlement.KILLED, Settlement.INTERRUPTED)
    assert passes.state(passes.rows[0]) == ("pending", 0, None)
    assert said == ["pending"]


def test_a_row_with_a_hash_is_left_to_the_reconciliation(passes: _Passes) -> None:
    """A torrent may have been added for it."""
    uid, pid = passes.start(passes.follows[0], JobKind.GRAB)
    passes.claim(passes.rows[0], grabbed="a" * 40)

    passes.kill(uid, pid)

    assert passes.state(passes.rows[0])[0] == "searching"


def test_only_the_claims_of_that_pass_are_given_back(passes: _Passes) -> None:
    """Not another follow's, and not one claimed before the pass was admitted."""
    uid, pid = passes.start(passes.follows[0])
    passes.claim(passes.rows[0], at=passes.machine.now - 100)
    passes.claim(passes.rows[1])

    passes.kill(uid, pid)

    assert [passes.state(row)[0] for row in passes.rows] == ["searching", "searching"]


@pytest.mark.parametrize(
    ("hand_follow", "left"),
    [(1, ["pending", "searching"]), (None, ["searching", "searching"])],
    ids=["a hand search of the other follow", "a hand search of every follow"],
)
def test_a_row_a_live_search_may_hold_is_not_taken_from_it(
    passes: _Passes, hand_follow: int | None, left: list[str]
) -> None:
    """A search typed in a terminal runs beside the dead pass."""
    uid, pid = passes.start(None)
    passes.claim(passes.rows[0])
    passes.claim(passes.rows[1])
    passes.hand_pass(None if hand_follow is None else passes.follows[hand_follow])

    passes.kill(uid, pid)

    assert [passes.state(row)[0] for row in passes.rows] == left


def test_a_silent_worker_that_lives_keeps_its_row(passes: _Passes) -> None:
    """Silence is no death: it may still conclude."""
    uid, _pid = passes.start(passes.follows[0])
    passes.claim(passes.rows[0])
    passes.machine.now += STALE_AFTER_S + 1

    # Not a child of this process any more, so nothing but its silence judges it.
    passes.machine.supervisor.tick_admission()

    assert passes.machine.settlement(uid)[1] is Settlement.INTERRUPTED
    assert passes.state(passes.rows[0])[0] == "searching"


def test_a_search_that_had_concluded_before_keeps_its_verdict(passes: _Passes) -> None:
    """The earlier verdict still says « searched »; the date alone is emptied, so the next pass takes it."""
    with closing(build_acquire_store(passes.config.acquire)) as store:
        store.wanted.record_search_outcome(passes.rows[0], "no_candidates", 0)
    uid, pid = passes.start(passes.follows[0])
    passes.claim(passes.rows[0])

    passes.kill(uid, pid)

    with closing(build_acquire_store(passes.config.acquire)) as store:
        item = store.wanted.get(passes.rows[0])
    assert item is not None
    assert (item.status, item.last_search_outcome, item.last_search_at) == ("pending", "no_candidates", None)


def test_a_search_typed_for_one_follow_says_so_on_its_row(passes: _Passes, monkeypatch: pytest.MonkeyPatch) -> None:
    """That is what lets the supervisor tell it from a search of every follow."""
    for name in ("PERSONALSCRAPER_RUN_UID", "PM2_HOME"):
        monkeypatch.delenv(name, raising=False)

    with cli_run_row(passes.config, "search", followed_id=passes.follows[1]):
        running = PipelineRunWriter(passes.config.app_db_path).running_commands()

    assert [(command, options) for _uid, command, _pid, options in running] == [
        ("search", grab_options_json(passes.follows[1]))
    ]
