"""Tests for the ``pipeline.tunnels`` configuration (K4b P1, DESIGN § 2.3, ruling O-8 A).

The key is inert: nothing reads it yet. A configuration with no ``pipeline`` file loads with
tunnels off and two at a time; a bound below one is refused; the example file loads.
"""

import shutil
from pathlib import Path

import json5
import pytest
from pydantic import ValidationError

from personalscraper.conf.loader import load_config_dir
from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_EXAMPLE_DIR = _REPO_ROOT / "config.example"


def _example_without_pipeline(tmp_path: Path) -> Path:
    """Copy ``config.example/`` with no ``pipeline`` overlay, neither listed nor on disk.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The copied configuration directory.
    """
    config_dir = tmp_path / "config"
    shutil.copytree(_EXAMPLE_DIR, config_dir)
    (config_dir / "pipeline.json5").unlink(missing_ok=True)
    master_path = config_dir / "config.json5"
    master = json5.loads(master_path.read_text(encoding="utf-8"))
    master["overlays"] = [name for name in master["overlays"] if name != "pipeline.json5"]
    master_path.write_text(json5.dumps(master), encoding="utf-8")
    return config_dir


class TestTunnelsConfig:
    """The model's defaults and bounds."""

    def test_defaults_are_off_and_two_at_a_time(self) -> None:
        """``TunnelsConfig()`` is off, bounded at 2 (O-8 A), its settle left to ``watch.debounce_s``."""
        tunnels = TunnelsConfig()
        assert tunnels.enabled is False
        assert tunnels.max_parallel == 2
        assert tunnels.settle_s is None

    @pytest.mark.parametrize("bound", [0, -1])
    def test_a_bound_below_one_is_refused(self, bound: int) -> None:
        """``max_parallel`` < 1 would admit no tunnel at all: refused.

        Args:
            bound: The refused bound.
        """
        with pytest.raises(ValidationError):
            TunnelsConfig(max_parallel=bound)

    def test_an_unknown_key_is_refused(self) -> None:
        """A typo under ``tunnels`` is refused, as everywhere in the configuration."""
        with pytest.raises(ValidationError):
            PipelineConfig.model_validate({"tunnels": {"max_paralel": 3}})


class TestPipelineInConfig:
    """``Config.pipeline`` as the loader builds it."""

    def test_no_pipeline_file_loads_the_defaults(self, tmp_path: Path) -> None:
        """A configuration with no ``pipeline`` overlay loads unchanged: tunnels off, bound 2.

        Args:
            tmp_path: The test's temporary directory.
        """
        config = load_config_dir(_example_without_pipeline(tmp_path))
        assert config.pipeline.tunnels.enabled is False
        assert config.pipeline.tunnels.max_parallel == 2

    def test_the_example_file_loads(self) -> None:
        """``config.example/pipeline.json5`` is listed, loads, and leaves tunnels off."""
        master = json5.loads((_EXAMPLE_DIR / "config.json5").read_text(encoding="utf-8"))
        assert "pipeline.json5" in master["overlays"]
        assert "pipeline" in json5.loads((_EXAMPLE_DIR / "pipeline.json5").read_text(encoding="utf-8"))
        config = load_config_dir(_EXAMPLE_DIR)
        assert config.pipeline.tunnels.enabled is False
        assert config.pipeline.tunnels.max_parallel == 2

    def test_a_bound_below_one_in_the_file_is_refused(self, tmp_path: Path) -> None:
        """``pipeline.tunnels.max_parallel: 0`` in the file fails the load.

        Args:
            tmp_path: The test's temporary directory.
        """
        config_dir = tmp_path / "config"
        shutil.copytree(_EXAMPLE_DIR, config_dir)
        (config_dir / "pipeline.json5").write_text(
            json5.dumps({"pipeline": {"tunnels": {"max_parallel": 0}}}), encoding="utf-8"
        )
        with pytest.raises(Exception, match="max_parallel"):
            load_config_dir(config_dir)
