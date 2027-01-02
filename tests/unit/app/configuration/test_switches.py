"""K6 P15 — the cross-seed switches read again from the files, and the restart a save of them does not owe."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.configuration.restart import BootProcess, ConfigurationRestart, record_boot
from personalscraper.app.configuration.switches import LiveEconomies, LiveSwitches
from personalscraper.app.store.store import AppStore
from personalscraper.conf.loader import load_config_dir
from personalscraper.conf.models.config import Config


@pytest.fixture
def loaded(config_dir: Path) -> Config:
    """The configuration a process booted with: the example's, its engine off and C411's switch off.

    Args:
        config_dir: The configuration directory.

    Returns:
        The configuration.
    """
    return load_config_dir(config_dir)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db`` of the test's own.

    Args:
        tmp_path: The test's directory.

    Yields:
        The store.
    """
    built = AppStore(tmp_path / "app.db")
    try:
        yield built
    finally:
        built.close()


def _edit(path: Path, old: str, new: str) -> None:
    """Change one text of a file, which holds it at least once.

    Args:
        path: The file.
        old: The text.
        new: What replaces its first occurrence.
    """
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _switches(config: Config) -> tuple[bool, bool]:
    """Read the engine's switch and C411's.

    Args:
        config: A configuration.

    Returns:
        ``(cross_seed.enabled, c411's cross_seed)``.
    """
    return config.cross_seed.enabled, config.tracker.providers["c411"].cross_seed


def test_a_switch_written_shows_at_the_next_read(config_dir: Path, loaded: Config) -> None:
    """Both switches are the files'; every other setting stays as the process booted with it."""
    live = LiveSwitches(config_dir, loaded)
    assert _switches(live.read()) == (False, False)

    _edit(config_dir / "watch_seed.json5", "enabled: false", "enabled: true")
    _edit(config_dir / "tracker.json5", "cross_seed: false", "cross_seed: true")
    _edit(config_dir / "tracker.json5", 'priority: ["c411", "draupnirr"', 'priority: ["draupnirr", "c411"')
    read = live.read()

    assert _switches(read) == (True, True)
    assert read.tracker.priority == ["c411", "draupnirr", "v3x", "digitalcore"]


def test_rwks_ceiling_written_shows_at_the_next_read(config_dir: Path, loaded: Config) -> None:
    """The page that sets it shows it at once."""
    live = LiveSwitches(config_dir, loaded)
    assert live.read().rwk.disk_ceiling_gb == 100

    _edit(config_dir / "watch_seed.json5", "disk_ceiling_gb: 100", "disk_ceiling_gb: 80")

    assert live.read().rwk.disk_ceiling_gb == 80


def test_a_tracker_taken_out_of_the_files_reads_switched_off(config_dir: Path, loaded: Config) -> None:
    """A process still holds it: nothing more runs towards it."""
    provider = loaded.tracker.providers["c411"].model_copy(update={"cross_seed": True})
    providers = {**loaded.tracker.providers, "c411": provider}
    switched = loaded.model_copy(update={"tracker": loaded.tracker.model_copy(update={"providers": providers})})
    live = LiveSwitches(config_dir, switched)

    (config_dir / "tracker.json5").write_text("{ tracker: { providers: {}, priority: [] } }", encoding="utf-8")

    assert live.read().tracker.providers["c411"].cross_seed is False


def test_the_general_profile_written_shows_at_the_next_read(config_dir: Path, loaded: Config) -> None:
    """Every acquisition starts from it: a floor saved applies without a restart."""
    live = LiveSwitches(config_dir, loaded)
    assert live.read().acquire.min_resolution == "1080p"

    _edit(config_dir / "acquire.json5", 'min_resolution: "1080p"', 'min_resolution: "720p"')

    assert live.read().acquire.min_resolution == "720p"


def test_a_resolution_the_model_refuses_keeps_the_former_floor(config_dir: Path, loaded: Config) -> None:
    """A wrong file changes nothing."""
    live = LiveSwitches(config_dir, loaded)
    _edit(config_dir / "acquire.json5", 'min_resolution: "1080p"', 'min_resolution: "720p"')
    assert live.read().acquire.min_resolution == "720p"

    _edit(config_dir / "acquire.json5", 'min_resolution: "720p"', 'min_resolution: "4320p"')

    assert live.read().acquire.min_resolution == "720p"


def test_the_files_as_they_were_leave_what_was_loaded(config_dir: Path, loaded: Config) -> None:
    """A configuration built apart from the files is not overwritten by files nobody changed."""
    switched = loaded.model_copy(update={"cross_seed": loaded.cross_seed.model_copy(update={"enabled": True})})

    assert LiveSwitches(config_dir, switched).read().cross_seed.enabled is True


def test_a_refused_file_keeps_the_last_switches(config_dir: Path, loaded: Config) -> None:
    """A file half written does not switch anything."""
    live = LiveSwitches(config_dir, loaded)
    _edit(config_dir / "watch_seed.json5", "enabled: false", "enabled: true")
    assert live.read().cross_seed.enabled is True

    (config_dir / "watch_seed.json5").write_text("{ cross_seed: ", encoding="utf-8")

    assert live.read().cross_seed.enabled is True


@pytest.mark.parametrize(
    ("name", "old", "new", "owed"),
    [
        ("watch_seed", "enabled: false", "enabled: true", False),
        ("tracker", "cross_seed: false", "cross_seed: true", False),
        ("watch_seed", "disk_ceiling_gb: 100", "disk_ceiling_gb: 80", False),
        ("watch_seed", "// max_searches_per_day: 250", "max_searches_per_day: 100", True),
        ("watch_seed", "watch: {\n    enabled: false", "watch: {\n    enabled: true", True),
        ("tracker", 'priority: ["c411", "draupnirr"', 'priority: ["draupnirr", "c411"', True),
        ("tracker", "enabled: false", "enabled: true", True),
        ("tracker", "accepts_uploads: false", "accepts_uploads: true", False),
        ("acquire", 'min_resolution: "1080p"', 'min_resolution: "720p"', False),
        ("acquire", 'accepted_codecs: ["x265", "x264"]', 'accepted_codecs: ["x265"]', False),
        ("acquire", 'preferred_codec: "x265"', 'preferred_codec: "ranking"', False),
    ],
)
def test_only_the_switches_read_again_owe_no_restart(
    config_dir: Path, tmp_path: Path, store: AppStore, name: str, old: str, new: str, owed: bool
) -> None:
    """A write of a switch asks no process to start again; any other key of the same file does."""
    env_path = tmp_path / ".env"
    record_boot(store.boots, BootProcess.WEB, config_dir=config_dir, env_path=env_path)
    restart = ConfigurationRestart(config_dir, env_path=env_path, boots=store.boots)

    _edit(config_dir / f"{name}.json5", old, new)

    assert restart.owed() is owed


def test_the_uploads_switch_written_shows_at_the_next_read(config_dir: Path, loaded: Config) -> None:
    """``accepts_uploads`` is the files', like the cross-seed switch (K7 DESIGN § 2.10)."""
    live = LiveSwitches(config_dir, loaded)
    assert live.read().tracker.providers["c411"].accepts_uploads is False

    _edit(config_dir / "tracker.json5", "accepts_uploads: false", "accepts_uploads: true")

    assert live.read().tracker.providers["c411"].accepts_uploads is True


@pytest.mark.parametrize("tracker", ["c411", "v3x"])
def test_every_publisher_ships_its_uploads_switch_off(loaded: Config, tracker: str) -> None:
    """The example configuration publishes nothing until the operator turns a tracker's switch on."""
    assert loaded.tracker.providers[tracker].accepts_uploads is False


def test_a_tracker_taken_out_of_the_files_accepts_no_upload(config_dir: Path, loaded: Config) -> None:
    """A process still holds it: nothing is published there."""
    provider = loaded.tracker.providers["c411"].model_copy(update={"accepts_uploads": True})
    providers = {**loaded.tracker.providers, "c411": provider}
    switched = loaded.model_copy(update={"tracker": loaded.tracker.model_copy(update={"providers": providers})})
    live = LiveSwitches(config_dir, switched)

    (config_dir / "tracker.json5").write_text("{ tracker: { providers: {}, priority: [] } }", encoding="utf-8")

    assert live.read().tracker.providers["c411"].accepts_uploads is False


_NO_BLOCK = "        // economy: {                 // fill from the site's rules, signed in"
_A_BLOCK = '        economy: { target_ratio: 1.5, min_seed_time: "72h" },\n' + _NO_BLOCK


def test_an_economy_written_after_the_start_is_read_without_a_restart(config_dir: Path, loaded: Config) -> None:
    """Row 868: the delete permit's rules are the files' now, not the map of the process's start."""
    economies = LiveEconomies(config_dir, loaded)
    assert "draupnirr" not in economies.read()

    _edit(config_dir / "tracker.json5", _NO_BLOCK, _A_BLOCK)

    rule = economies.read()["draupnirr"]
    assert (rule.target_ratio, rule.min_seed_time) == (1.5, 72 * 3_600)


def test_an_economy_removed_after_the_start_is_no_longer_a_rule(config_dir: Path) -> None:
    """A block the files no longer hold stops freeing a deletion: its tracker's rules are unknown again."""
    _edit(config_dir / "tracker.json5", _NO_BLOCK, _A_BLOCK)
    economies = LiveEconomies(config_dir, load_config_dir(config_dir))
    assert "draupnirr" in economies.read()

    _edit(config_dir / "tracker.json5", _A_BLOCK, _NO_BLOCK)

    assert "draupnirr" not in economies.read()


def test_files_that_cannot_be_read_give_no_rule_at_all(config_dir: Path) -> None:
    """A refused file is not the past's rules: no rule is known, so the permit refuses what may be owed."""
    _edit(config_dir / "tracker.json5", _NO_BLOCK, _A_BLOCK)
    economies = LiveEconomies(config_dir, load_config_dir(config_dir))

    (config_dir / "tracker.json5").write_text("{ tracker: ", encoding="utf-8")

    assert economies.read() == {}
