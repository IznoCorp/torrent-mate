"""The invented world the reprise's tests read: one line of each kind, one of each refusal."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from personalscraper.conf.models.api_config import TrackerProviderConfig
from personalscraper.conf.models.config import Config
from tests.unit.app.reprise.world import (
    KNOWN_TRACKER,
    REMOVED_TRACKER,
    V0,
    V1Index,
    external_ids,
    link_owner,
    mark_environment,
    media_ref,
)


@dataclass
class World:
    """v0's data folder and the configuration of v1 beside it.

    Attributes:
        v0: v0's data folder.
        index: v1's index.
        config: v1's configuration.
    """

    v0: V0
    index: V1Index
    config: Config


@pytest.fixture(autouse=True)
def _v1_names_its_tracker(test_config: Config) -> None:
    """Name the one tracker v1's configuration holds.

    Args:
        test_config: The synthetic configuration.
    """
    test_config.tracker.providers[KNOWN_TRACKER] = TrackerProviderConfig()


@pytest.fixture(autouse=True)
def _v0_is_not_in_pm2(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have PM2 hold nothing: the machine's own v0 is online, and no test of the reprise may read it.

    Args:
        monkeypatch: The test's patcher.
    """
    monkeypatch.setattr("personalscraper.app.reprise.plan._pm2_listing", lambda: "[]")


@pytest.fixture(autouse=True)
def _cli_loads_the_test_config(monkeypatch: pytest.MonkeyPatch, test_config: Config) -> None:
    """Have the CLI's callback load the test's configuration.

    Args:
        monkeypatch: The test's patcher.
        test_config: The synthetic configuration.
    """
    monkeypatch.setattr("personalscraper.conf.loader.resolve_config_path", lambda *_: Path("/fake/config.json5"))
    monkeypatch.setattr("personalscraper.conf.loader.load_config", lambda *_: test_config)


@pytest.fixture
def ready(tmp_path: Path, test_config: Config) -> World:
    """v1 ready for the reprise (marked folder, owner, linked index) beside an empty v0.

    Args:
        tmp_path: The test's folder.
        test_config: The synthetic configuration; v1's data folder is its ``data_dir``.

    Returns:
        The world.
    """
    mark_environment(test_config)
    link_owner(test_config)
    index = V1Index(test_config)
    index.movie("Owned Film", external_ids(tmdb=10))
    index.show("Owned Show", external_ids(tvdb=100), owned={1: [1, 2], 2: [1]})
    return World(v0=V0(tmp_path / "v0"), index=index, config=test_config)


@pytest.fixture
def filled(ready: World) -> World:
    """The world with one v0 line of each kind and one of each refusal of a line.

    Args:
        ready: The world, v0 empty.

    Returns:
        The same world, v0 filled.
    """
    v0 = ready.v0
    show = v0.follow("Owned Show", media_ref(tvdb=100))
    film = v0.follow("Wanted Film", media_ref(tmdb=20), kind="movie")
    nameless = v0.follow("No Id", media_ref())
    v0.aired(show, 1, 1)
    v0.aired(show, 1, 2)
    v0.aired(show, 2, 1)
    v0.aired(show, 2, 2)

    show_ref = media_ref(tvdb=100)
    v0.wanted(show, show_ref, status="pending", season=2, episode=2)
    v0.wanted(show, show_ref, status="done", season=1, episode=1)
    v0.wanted(show, show_ref, status="done", season=3, episode=1)
    v0.wanted(show, show_ref, status="fallback_episodes", kind="season", season=1, episode=None)
    v0.wanted(show, show_ref, status="fallback_episodes", kind="season", season=2, episode=None)
    v0.wanted(show, show_ref, status="abandoned", season=1, episode=2)
    v0.wanted(film, media_ref(tmdb=20), status="done", kind="movie", season=None, episode=None)
    v0.wanted(None, media_ref(tvdb=500), status="pending")
    v0.wanted(None, media_ref(tvdb=501), status="done")
    v0.wanted(nameless, media_ref(tvdb=502), status="pending")

    v0.obligation("aa01")
    v0.obligation("aa02", REMOVED_TRACKER)
    v0.ratio_state()
    v0.cross_seed("bb01", KNOWN_TRACKER)
    v0.cross_seed("bb01", REMOVED_TRACKER)
    v0.journal("/invented/old-folder")
    v0.ingested(cc01={"name": "Some.Film.2020", "action": "copied", "date": "2023-01-01T00:00:00"}, cc02="broken")
    v0.journey("dd01", status="dispatched")
    v0.journey("dd02", status="ingested")
    v0.title("Owned Film", external_ids(tmdb=10))
    v0.title("Gone Film", external_ids(tmdb=99))
    v0.run_and_decision()
    return ready
