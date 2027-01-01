"""RWK's request in the queue: its turn, its schedule and its switch."""

from __future__ import annotations

import pytest

from personalscraper.app.schedulers.jobs import JOBS, PASS_JOBS
from personalscraper.app.supervisor.acquisition_execution import PASS_COMMANDS
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind
from personalscraper.conf.models.schedules import JobId
from personalscraper.conf.models.rwk import RwkConfig, RwkTracker, RwkTrackerConfig


def test_only_rwk_takes_a_candidate() -> None:
    """A candidate beside any other pass is refused."""
    assert AcquisitionJob(JobKind.RATIO, candidate="v3x:1").grabs is False
    with pytest.raises(ValueError, match="only RWK"):
        AcquisitionJob(JobKind.GRAB, candidate="v3x:1")


def test_its_pass_is_a_job_of_the_acquisition_queue_with_its_own_cadence() -> None:
    """Every four hours, recorded under its own command."""
    assert JobId.RWK in PASS_JOBS
    assert JOBS[JobId.RWK].id is JobId.RWK
    assert PASS_COMMANDS[JobKind.RATIO] == "rwk"


def test_it_arrives_off_and_names_no_tracker_to_search() -> None:
    """Off by default; a tracker on while ``mode`` is off is still not searched."""
    assert RwkConfig().mode == "off"
    assert RwkConfig().active_trackers() == ()
    assert not any(block.enabled for block in RwkConfig().trackers.values())
    on = {RwkTracker.V3X: RwkTrackerConfig(enabled=True)}
    assert RwkConfig(trackers=on).active_trackers() == ()
    assert RwkConfig(mode="trial", trackers=on).active_trackers() == (RwkTracker.V3X,)
