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

import math

import pytest
import typer
from typer.testing import CliRunner

from personalscraper import cli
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


class TestRootCallbackAligns:
    """The hook is wired before anything journals."""

    def test_the_cli_aligns_before_it_loads_config_or_opens_a_row(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``main`` calls the hook first, so every PM2 cron command is covered at one place."""
        calls: list[str] = []
        monkeypatch.setattr(cli, "align_to_cron_minute", lambda: calls.append("aligned"))
        result = CliRunner().invoke(cli.app, ["--version"])
        assert result.exit_code == 0
        assert calls == ["aligned"]
