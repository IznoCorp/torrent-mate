"""The whole reprise on invented stores, then a dry detection: it asks for nothing v0 had done.

An episode or a film the library holds must not be asked again, nor a season a closed row of v0's
answers.
"""

from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectOutcome, DetectService
from personalscraper.acquire.domain import AiredEpisode, SeriesCatalog
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.reprise.write import apply_reprise
from personalscraper.conf.models.api_config import TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.ownership import IndexerOwnershipChecker
from tests.unit.app.reprise.world import (
    KNOWN_TRACKER,
    V0,
    V1Index,
    external_ids,
    link_owner,
    mark_environment,
    media_ref,
)

TODAY = date(2024, 6, 1)


@pytest.fixture(autouse=True)
def _v0_is_not_in_pm2(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have PM2 hold nothing: the machine's own v0 is online, and no test may read it.

    Args:
        monkeypatch: The test's patcher.
    """
    monkeypatch.setattr("personalscraper.app.reprise.plan._pm2_listing", lambda: "[]")


def _catalog(tvdb: int, seasons: dict[int, int]) -> SeriesCatalog:
    """What the provider lists of a show, every episode aired long ago.

    Args:
        tvdb: The show.
        seasons: Season number to its episode count.

    Returns:
        The catalogue.
    """
    ref = MediaRef(tvdb_id=tvdb)
    episodes = [
        AiredEpisode(media_ref=ref, season=season, episode=number, air_date=TODAY - timedelta(days=100))
        for season, count in seasons.items()
        for number in range(1, count + 1)
    ]
    return SeriesCatalog(followed_id=None, media_ref=ref, series_status="Ended", episodes=episodes)


def test_a_dry_detection_after_the_reprise_asks_for_nothing_already_done(tmp_path: Path, test_config: Config) -> None:
    """Owned episodes, owned films and closed seasons are all left alone."""
    test_config.tracker.providers[KNOWN_TRACKER] = TrackerProviderConfig()
    mark_environment(test_config)
    link_owner(test_config)
    index = V1Index(test_config)
    index.movie("Owned Film", external_ids(tmdb=10))
    index.show("Show", external_ids(tvdb=100), owned={1: [1, 2, 3]})
    v0 = V0(tmp_path / "v0")
    ref = media_ref(tvdb=100)
    show = v0.follow("Show", ref)
    v0.follow("Owned Film", media_ref(tmdb=10), kind="movie")
    # Season 1 is owned. Season 2 was closed without being owned, as a row and episode by episode.
    # Season 3 is covered by an open season row.
    v0.wanted(show, ref, status="done", season=1, episode=1)
    v0.wanted(show, ref, status="done", kind="season", season=2, episode=None)
    v0.wanted(show, ref, status="done", season=2, episode=1)
    v0.wanted(show, ref, status="done", season=2, episode=2)
    v0.wanted(show, ref, status="pending", kind="season", season=3, episode=None)

    plan = apply_reprise(test_config, v0.root)
    assert not [line for line in plan.lines if line.differs]

    assert test_config.indexer.db_path is not None
    with closing(build_acquire_store(test_config.acquire)) as store:
        service = DetectService(
            store=store,
            ownership=IndexerOwnershipChecker(test_config.indexer.db_path),
            registry=MagicMock(),
            event_bus=EventBus(),
            config=test_config,
        )
        with patch(
            "personalscraper.acquire.detect.poll_catalog", return_value=[_catalog(100, {1: 3, 2: 2, 3: 2, 4: 2})]
        ):
            result = service.run(series=None, dry_run=True, today=TODAY, now=1_700_000_000)

    asked = {
        (action.kind, action.season, action.episode)
        for action in result.actions
        if action.outcome in (DetectOutcome.ENQUEUED, DetectOutcome.RESURRECTED)
    }
    # Season 4 is the control: v0 knew nothing of it, so the detection asks for it.
    assert asked == {("episode", 4, 1), ("episode", 4, 2), ("season", 4, None)}
