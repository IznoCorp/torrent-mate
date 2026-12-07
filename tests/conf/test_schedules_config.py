"""Tests for the ``schedules`` configuration (K8 P7, DESIGN § 2.2).

The key is inert: nothing reads it yet. A configuration with no ``schedules`` file loads with
the scheduler off; a cron the scheduler's arithmetic refuses fails the load and names its key;
the example file loads.
"""

import shutil
from pathlib import Path

import json5
import pytest
from pydantic import ValidationError

from personalscraper.conf.loader import ConfigValidationError, load_config_dir
from personalscraper.conf.models.schedules import JobId, JobScheduleConfig, SchedulesConfig

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_EXAMPLE_DIR = _REPO_ROOT / "config.example"


def _example_with(tmp_path: Path, schedules: dict[str, object] | None) -> Path:
    """Copy ``config.example/`` with the given ``schedules`` overlay, or with none.

    Args:
        tmp_path: The test's temporary directory.
        schedules: The ``schedules`` key to write, or ``None`` for no file, neither listed
            nor on disk.

    Returns:
        The copied configuration directory.
    """
    config_dir = tmp_path / "config"
    shutil.copytree(_EXAMPLE_DIR, config_dir)
    overlay = config_dir / "schedules.json5"
    if schedules is not None:
        overlay.write_text(json5.dumps({"schedules": schedules}), encoding="utf-8")
        return config_dir
    overlay.unlink(missing_ok=True)
    master_path = config_dir / "config.json5"
    master = json5.loads(master_path.read_text(encoding="utf-8"))
    master["overlays"] = [name for name in master["overlays"] if name != "schedules.json5"]
    master_path.write_text(json5.dumps(master), encoding="utf-8")
    return config_dir


class TestSchedulesConfig:
    """The model's defaults and what it refuses."""

    def test_defaults_are_off_with_no_job_overridden(self) -> None:
        """``SchedulesConfig()`` fires nothing and leaves every job to the catalogue."""
        schedules = SchedulesConfig()
        assert schedules.enabled is False
        assert schedules.jobs == {}

    def test_a_job_may_override_one_key_alone(self) -> None:
        """A save of one setting writes one key: the other stays unset."""
        schedules = SchedulesConfig.model_validate(
            {"jobs": {"search": {"enabled": False}, "grab": {"cron": "5 * * * *"}}}
        )
        assert schedules.jobs[JobId.SEARCH].enabled is False
        assert schedules.jobs[JobId.SEARCH].cron is None
        assert schedules.jobs[JobId.GRAB].enabled is None
        assert schedules.jobs[JobId.GRAB].cron == "5 * * * *"

    @pytest.mark.parametrize("cron", ["", "* * * *", "61 * * * *", "daily", "0 0 30 2 *"])
    def test_a_cron_the_scheduler_refuses_is_refused(self, cron: str) -> None:
        """A malformed expression, or one that never matches, is refused.

        Args:
            cron: The refused expression.
        """
        with pytest.raises(ValidationError):
            JobScheduleConfig(cron=cron)

    def test_an_unknown_job_is_refused(self) -> None:
        """A typo in a job's id is refused, as everywhere in the configuration."""
        with pytest.raises(ValidationError):
            SchedulesConfig.model_validate({"jobs": {"index-ful": {"enabled": True}}})

    def test_the_cron_is_marked_schedule(self) -> None:
        """Réglages reads the setting's type from the marker on the field."""
        assert JobScheduleConfig.model_fields["cron"].json_schema_extra == {"schedule": True}


class TestSchedulesInConfig:
    """``Config.schedules`` as the loader builds it."""

    def test_no_schedules_file_loads_the_scheduler_off(self, tmp_path: Path) -> None:
        """A configuration with no ``schedules`` overlay loads unchanged: nothing is fired.

        Args:
            tmp_path: The test's temporary directory.
        """
        config = load_config_dir(_example_with(tmp_path, None))
        assert config.schedules.enabled is False
        assert config.schedules.jobs == {}

    def test_the_example_file_loads_and_names_every_job(self) -> None:
        """``config.example/schedules.json5`` is listed, loads, is off and shows each job."""
        master = json5.loads((_EXAMPLE_DIR / "config.json5").read_text(encoding="utf-8"))
        assert "schedules.json5" in master["overlays"]
        text = (_EXAMPLE_DIR / "schedules.json5").read_text(encoding="utf-8")
        assert [job for job in JobId if f'"{job.value}"' not in text] == []
        config = load_config_dir(_EXAMPLE_DIR)
        assert config.schedules.enabled is False

    def test_a_wrong_cron_in_the_file_is_refused_naming_its_key(self, tmp_path: Path) -> None:
        """The load fails and says which job's cron is wrong.

        Args:
            tmp_path: The test's temporary directory.
        """
        config_dir = _example_with(tmp_path, {"jobs": {"index-full": {"cron": "0 25 * * *"}}})
        with pytest.raises(ConfigValidationError, match=r"schedules\.jobs\.index-full\.cron"):
            load_config_dir(config_dir)
