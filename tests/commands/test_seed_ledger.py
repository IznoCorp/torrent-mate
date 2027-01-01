"""``personalscraper seed ledger``: the read of what a tracker's account moves (ratio module, form B part 1).

Every figure is invented; ``acquire.db`` is on the test's directory and no tracker is called.
"""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import Result
from typer.testing import CliRunner

from personalscraper.acquire.domain import TrackerObservation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.cli import app
from personalscraper.cli_helpers.volume import volume
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.i18n import Language, use_language

_GIB = 1024**3


@pytest.fixture
def config(test_config: Config, tmp_path: Path) -> Config:
    """Two trackers switched on and one off, over a store on the test's directory.

    Args:
        test_config: The synthetic configuration.
        tmp_path: Pytest temp directory.

    Returns:
        The configuration.
    """
    economy = TrackerEconomyConfig(target_ratio=2.0, min_seed_time=0)
    trackers = TrackerConfig(
        providers={
            "v3x": TrackerProviderConfig(enabled=True, economy=economy),
            "c411": TrackerProviderConfig(enabled=True),
            "draupnirr": TrackerProviderConfig(enabled=False),
        }
    )
    acquire = AcquireConfig(db_path=tmp_path / "acquire.db")
    return test_config.model_copy(update={"tracker": trackers, "acquire": acquire})


def _run(config: Config, *args: str) -> Result:
    """Run ``seed ledger``.

    Args:
        config: The configuration.
        *args: Its arguments.

    Returns:
        The result.
    """
    # The root callback loads the configuration itself: the patched loader hands it this one.
    with patch("personalscraper.conf.loader.load_config", return_value=config):
        return CliRunner().invoke(app, ["seed", "ledger", *args])


def test_it_says_the_days_the_rate_and_the_room(config: Config) -> None:
    """Five days at 1 GiB downloaded an hour and nothing uploaded, from a ratio of 4."""
    now = int(time.time())
    store = build_acquire_store(config.acquire)
    for hour in range(121):
        up, down = 4_000 * _GIB, (1_000 + hour) * _GIB
        store.tracker_observations.append(
            TrackerObservation("v3x", now - 3600 * (120 - hour), up, down, ratio=up / down)
        )
    store.close()

    result = _run(config, "v3x", "--days", "10")

    assert result.exit_code == 0, result.output
    # A whole day is 24 GiB, 23 or 25 the days the clock changes.
    assert "24,0 Gio" in result.output or "24.0 GiB" in result.output
    # 4000 / 2 - 1120: the room before the target.
    assert "880,0 Gio" in result.output or "880.0 GiB" in result.output


@pytest.mark.parametrize(
    ("size", "written"),
    [
        (0, "0 B"),
        (3, "3 B"),
        (40 * 1024**2, "40.0 MiB"),
        (5 * 1024, "5.0 KiB"),
        (_GIB, "1.0 GiB"),
        # Rounded before its unit is chosen: never « 1024.0 MiB ».
        (_GIB - 1, "1.0 GiB"),
        (1536 * _GIB, "1.500 TiB"),
        (None, "unknown"),
    ],
)
def test_a_small_volume_is_never_written_as_a_measured_zero(size: int | None, written: str) -> None:
    """It is said in the unit that shows it; only 0 reads 0."""
    with use_language(Language.EN):
        assert volume(size) == written


def test_an_account_read_once_is_not_said_to_have_no_reading(config: Config) -> None:
    """Today holds a reading and no step to measure: too few readings, not none."""
    store = build_acquire_store(config.acquire)
    store.tracker_observations.append(TrackerObservation("v3x", int(time.time()), 300, 100, ratio=3.0))
    store.close()

    with use_language(Language.EN):
        result = _run(config, "v3x", "--days", "1")

    assert result.exit_code == 0, result.output
    assert "not enough readings" in result.output
    assert "no reading" not in result.output


def test_an_account_never_read_is_said_so_and_a_tracker_off_is_left_out(config: Config) -> None:
    """Without a name, every tracker switched on."""
    result = _run(config)

    assert result.exit_code == 0, result.output
    assert "v3x" in result.output and "c411" in result.output
    assert "draupnirr" not in result.output


def test_a_tracker_not_configured_exits_1(config: Config) -> None:
    """The name is said back."""
    result = _run(config, "elsewhere")

    assert result.exit_code == 1
    assert "elsewhere" in result.output
