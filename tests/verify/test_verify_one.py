"""Tests for ``verify_one`` — the verify step on one medium, a tunnel's verify rung (K4b P7).

``verify_one`` verifies one staged folder, chosen by its category, and emits around it what
``run_verify`` emits for each folder: ``VerifyItemDone`` and the ``started`` and terminal
progress events.
"""

from pathlib import Path

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.verify.events import VerifyItemDone
from personalscraper.verify.run import verify_one
from personalscraper.verify.verifier import Verifier, VerifyResult
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose staging is under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


def _staged(config: Config, category: str, name: str) -> Path:
    """Stage one medium folder holding a video.

    Args:
        config: The test's config.
        category: The category folder.
        name: The medium's folder name.

    Returns:
        The folder.
    """
    folder = config.paths.staging_dir / category / name
    folder.mkdir(parents=True)
    (folder / f"{name}.mkv").write_bytes(b"\x00" * 1024)
    return folder


def _recorded(bus: EventBus) -> list[Event]:
    """Subscribe a list to the verify events of *bus*.

    Args:
        bus: The bus.

    Returns:
        The list the events are appended to.
    """
    events: list[Event] = []
    bus.subscribe(VerifyItemDone, events.append)
    bus.subscribe(ItemProgressed, events.append)
    return events


def test_an_unscraped_movie_is_blocked_with_its_events(config: Config) -> None:
    """A movie folder with no NFO is blocked; its done event, then its started and terminal events."""
    folder = _staged(config, "001-MOVIES", "Inception (2010)")
    bus = EventBus()
    events = _recorded(bus)

    result = verify_one(folder, Settings(), config, event_bus=bus)

    assert result.media_type == "movie"
    assert result.status == "blocked"
    assert result.errors
    assert [type(e) for e in events] == [VerifyItemDone, ItemProgressed, ItemProgressed]
    assert [e.status for e in events] == ["blocked", "started", "blocked"]


def test_a_tv_show_is_verified_as_one(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A folder under the TV category goes to the TV verifier."""
    folder = _staged(config, "002-TVSHOWS", "Dark (2017)")
    seen: list[Path] = []

    def _verify_tvshow(self: Verifier, show_dir: Path) -> VerifyResult:
        seen.append(show_dir)
        return VerifyResult(media_path=show_dir, media_type="tvshow", category="tv_shows", status="valid")

    monkeypatch.setattr(Verifier, "verify_tvshow", _verify_tvshow)

    result = verify_one(folder, Settings(), config, event_bus=EventBus())

    assert seen == [folder]
    assert result.status == "valid"


def test_a_folder_outside_the_movie_and_tv_categories_is_refused(config: Config) -> None:
    """Only a medium of the movie or TV category is verified."""
    folder = _staged(config, "097-TEMP", "Inception (2010)")

    with pytest.raises(ValueError, match="not a staged movie or TV medium"):
        verify_one(folder, Settings(), config, event_bus=EventBus())
