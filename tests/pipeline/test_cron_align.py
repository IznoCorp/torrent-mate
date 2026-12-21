"""PM2 fires a cron app early, then again on the minute: the early start waits for the minute.

PM2 6's ``cron_restart`` (croner) fires up to ~10 s BEFORE the scheduled minute (1 s in
98 % of the 2 692 early starts of ``~/.pm2/pm2.log``), re-registers the job, and — the next
occurrence being the very same minute — fires a SECOND time at ``:00``, which stops the app
the first fire just started (SIGINT, then SIGKILL after PM2's 1.6 s ``kill_timeout``) and
starts it again. The first instance's journal row stayed ``running`` (killed) or ``error``
(interrupted) on every such fire. An instance PM2 started for a cron therefore waits out the
minute boundary BEFORE it opens its row: the second fire stops it while it sleeps, row-less.
"""

from __future__ import annotations

import fcntl
import math
import os
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from personalscraper import cli, cron_align
from personalscraper.cron_align import (
    ALIGN_GRACE_S,
    ALIGN_WINDOW_S,
    align_to_cron_minute,
    seconds_to_cron_minute,
)

#: An epoch that is exactly on a minute (2026-12-06 04:30:00 UTC): any ``BOUNDARY + s`` is ``s`` s past it.
BOUNDARY = 1_796_099_400.0
assert BOUNDARY % 60 == 0

CRON_ENV = {"cron_restart": "30 4 * * 0"}


class _Clock:
    """A clock the fake ``sleep`` advances, so no test waits."""

    def __init__(self, now: float) -> None:
        """Start at ``now``."""
        self.now = now
        self.slept: list[float] = []

    def time(self) -> float:
        """Current fake epoch."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Record the nap and move the clock."""
        self.slept.append(seconds)
        self.now += seconds


class TestSecondsToCronMinute:
    """How long an instance started at a given second must wait."""

    @pytest.mark.parametrize("second", [0.0, 0.4, 1.0, 30.0, 49.9])
    def test_outside_the_window_nothing_to_wait(self, second: float) -> None:
        """Only the last ``ALIGN_WINDOW_S`` seconds before a minute are early-fire territory."""
        assert seconds_to_cron_minute(BOUNDARY + second) == 0.0

    @pytest.mark.parametrize("early", [1.0, 4.0, 7.0, ALIGN_WINDOW_S])
    def test_inside_the_window_waits_for_the_boundary_and_a_grace(self, early: float) -> None:
        """``early`` s before the minute: wait that long, plus the grace the second fire needs to arrive."""
        wait = seconds_to_cron_minute(BOUNDARY - early)
        assert math.isclose(wait, early + ALIGN_GRACE_S)

    def test_grace_outlasts_a_second_fire_that_lands_just_after_the_minute(self) -> None:
        """The second fire lands at ``:00`` plus a few ms; the sleeper must still be asleep then."""
        assert ALIGN_GRACE_S >= 1.0


class TestAlignToCronMinute:
    """The hook the CLI runs first thing."""

    def test_pm2_cron_app_started_one_second_early_sleeps_past_the_minute(self) -> None:
        """The 04:29:59 start of the logs: it sleeps, and wakes after the minute."""
        clock = _Clock(BOUNDARY - 1.0)
        slept = align_to_cron_minute(environ=CRON_ENV, clock=clock.time, sleep=clock.sleep)
        assert math.isclose(slept, 1.0 + ALIGN_GRACE_S)
        assert clock.now >= BOUNDARY + 1.0

    def test_the_minute_itself_does_not_wait(self) -> None:
        """The second fire's instance (started at ``:00``) runs at once."""
        clock = _Clock(BOUNDARY + 0.3)
        assert align_to_cron_minute(environ=CRON_ENV, clock=clock.time, sleep=clock.sleep) == 0.0
        assert clock.slept == []

    def test_a_process_that_is_not_a_pm2_cron_never_waits(self) -> None:
        """A shell, the web, the watch daemon carry no ``cron_restart``: no delay at any second."""
        clock = _Clock(BOUNDARY - 1.0)
        assert align_to_cron_minute(environ={}, clock=clock.time, sleep=clock.sleep) == 0.0
        assert clock.slept == []

    @pytest.mark.parametrize("value", ["", "0"])
    def test_cron_restart_off_does_not_wait(self, value: str) -> None:
        """PM2 spells « no cron » ``0`` (or empty)."""
        clock = _Clock(BOUNDARY - 1.0)
        assert align_to_cron_minute(environ={"cron_restart": value}, clock=clock.time, sleep=clock.sleep) == 0.0

    def test_the_second_fire_stopping_the_sleeper_exits_clean_without_a_row(self) -> None:
        """SIGINT during the nap (PM2's restart at ``:00``) is a normal end, not a traceback."""

        def interrupted(_seconds: float) -> None:
            raise KeyboardInterrupt

        with pytest.raises(typer.Exit) as raised:
            align_to_cron_minute(environ=CRON_ENV, clock=lambda: BOUNDARY - 1.0, sleep=interrupted)
        assert raised.value.exit_code == 0


class TestOneProcessPerCronInstant:
    """The two ways the alignment alone let a cron instant run twice (``pipeline_run``, 12-16 → 12-21)."""

    def test_a_slow_start_that_crossed_the_minute_still_waits_for_the_grace(self) -> None:
        """Started 1 s early, imports ended 0.3 s past the minute: the clock says « not early », the start says early.

        The row ``follow-detect`` 1810 (2026-12-19) was opened at ``:00.58`` by such an instance, which the
        second fire then SIGKILLed mid-run.
        """
        clock = _Clock(BOUNDARY + 0.3)
        slept = align_to_cron_minute(environ=CRON_ENV, clock=clock.time, sleep=clock.sleep, started_at=BOUNDARY - 1.0)
        assert math.isclose(slept, ALIGN_GRACE_S - 0.3, abs_tol=1e-3)
        assert math.isclose(clock.now, BOUNDARY + ALIGN_GRACE_S, abs_tol=1e-3)

    def test_a_second_live_instance_of_the_app_leaves_without_working(self, tmp_path: Path) -> None:
        """PM2 fired the second time while the first was ``launching`` and stopped nothing: only one runs.

        The first instance holds the app's slot (here an open ``flock`` on the same file); the second waits
        for it, still finds it held, and ends clean, no row opened.
        """
        env = {**CRON_ENV, "name": "personalscraper-seed-sweep"}
        holder = os.open(tmp_path / "personalscraper-cron-personalscraper-seed-sweep.lock", os.O_CREAT | os.O_RDWR)
        fcntl.flock(holder, fcntl.LOCK_EX)
        try:
            clock = _Clock(BOUNDARY + 0.3)
            with pytest.raises(typer.Exit) as raised:
                align_to_cron_minute(environ=env, clock=clock.time, sleep=clock.sleep, lock_dir=tmp_path)
            assert raised.value.exit_code == 0
            assert sum(clock.slept) >= 5.0
        finally:
            os.close(holder)

    def test_the_instance_replacing_a_stopped_one_takes_the_slot_once_it_is_gone(self, tmp_path: Path) -> None:
        """The normal fire: the second fire stops the first (SIGINT), whose lock goes with it; the next runs."""
        env = {**CRON_ENV, "name": "personalscraper-grab"}
        holder = os.open(tmp_path / "personalscraper-cron-personalscraper-grab.lock", os.O_CREAT | os.O_RDWR)
        fcntl.flock(holder, fcntl.LOCK_EX)
        clock = _Clock(BOUNDARY + 0.3)

        def sleep_until_the_first_dies(seconds: float) -> None:
            clock.sleep(seconds)
            if sum(clock.slept) >= 1.0 and holder >= 0:
                os.close(holder)

        slept = align_to_cron_minute(environ=env, clock=clock.time, sleep=sleep_until_the_first_dies, lock_dir=tmp_path)
        assert slept == 0.0
        assert 1.0 <= sum(clock.slept) < 5.0


def _end_the_holding_process() -> None:
    """Stand for the exit of the process that took the slot: its open lock file closes, the lock goes."""
    if cron_align._held_slot is not None:
        os.close(cron_align._held_slot)
        cron_align._held_slot = None


class TestInstantRunsOnceWhateverTheWorkTakes:
    """The duplicate is decided on the cron instant, not on the first instance still being alive."""

    def test_a_second_instance_arriving_during_short_work_still_leaves_when_the_first_is_done(
        self, tmp_path: Path
    ) -> None:
        """``seed-sweep`` works 0.3 s, class B (12-18, 12-19): the second waits, the first ends, the second leaves.

        Without the stamp of the instant, the second takes the freed lock and works the same minute again.
        """
        env = {**CRON_ENV, "name": "personalscraper-seed-sweep"}
        first = _Clock(BOUNDARY + 0.3)
        assert align_to_cron_minute(environ=env, clock=first.time, sleep=first.sleep, lock_dir=tmp_path) == 0.0
        second = _Clock(BOUNDARY + 0.35)

        def first_instance_ends_after_its_short_work(seconds: float) -> None:
            second.sleep(seconds)
            if sum(second.slept) >= 0.3:
                _end_the_holding_process()

        try:
            with pytest.raises(typer.Exit) as raised:
                align_to_cron_minute(
                    environ=env, clock=second.time, sleep=first_instance_ends_after_its_short_work, lock_dir=tmp_path
                )
            assert raised.value.exit_code == 0
            assert sum(second.slept) < 5.0
        finally:
            _end_the_holding_process()

    def test_the_early_instance_arriving_after_the_on_time_one_is_done_leaves_too(self, tmp_path: Path) -> None:
        """Slow imports put the early instance (started ``:59``) at the hook after the other's short work."""
        env = {**CRON_ENV, "name": "personalscraper-seed-sweep"}
        on_time = _Clock(BOUNDARY + 0.3)
        align_to_cron_minute(environ=env, clock=on_time.time, sleep=on_time.sleep, lock_dir=tmp_path)
        _end_the_holding_process()
        late = _Clock(BOUNDARY + 2.0)
        with pytest.raises(typer.Exit) as raised:
            align_to_cron_minute(
                environ=env, clock=late.time, sleep=late.sleep, started_at=BOUNDARY - 1.0, lock_dir=tmp_path
            )
        assert raised.value.exit_code == 0

    def test_a_sleeper_the_second_fire_stopped_leaves_no_stamp_so_its_replacement_works(self, tmp_path: Path) -> None:
        """The normal double fire: the early instance dies in its sleep, the one PM2 starts on the minute runs."""
        env = {**CRON_ENV, "name": "personalscraper-seed-sweep"}

        def interrupted(_seconds: float) -> None:
            raise KeyboardInterrupt

        with pytest.raises(typer.Exit):
            align_to_cron_minute(environ=env, clock=lambda: BOUNDARY - 1.0, sleep=interrupted, lock_dir=tmp_path)
        _end_the_holding_process()
        replacement = _Clock(BOUNDARY + 0.3)
        try:
            assert (
                align_to_cron_minute(environ=env, clock=replacement.time, sleep=replacement.sleep, lock_dir=tmp_path)
                == 0.0
            )
        finally:
            _end_the_holding_process()


class TestRootCallbackAligns:
    """The hook is wired before anything journals."""

    def test_the_cli_aligns_before_it_loads_config_or_opens_a_row(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``main`` calls the hook first, so every PM2 cron command is covered at one place."""
        calls: list[str] = []
        monkeypatch.setattr(cli, "align_to_cron_minute", lambda: calls.append("aligned"))
        result = CliRunner().invoke(cli.app, ["--version"])
        assert result.exit_code == 0
        assert calls == ["aligned"]
