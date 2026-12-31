"""The end of a search that took nothing is told to the open screens.

Preprod, 2026-12-31: five seasons asked, one released. The four others kept « recherche » 12 to 52 seconds after their
search had ended: no event said so, and the queue was read again at the end of the whole pass.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.events import AcquisitionChanged
from personalscraper.acquire.orchestrator import SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

SHOW = MediaRef(tvdb_id=81189)
FILM = MediaRef(tmdb_id=603)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An empty acquire store.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


@pytest.mark.parametrize(
    ("disposition", "outcome", "found"),
    [("not_found", "no_candidates", 0), ("retryable", "trackers_unavailable", None)],
)
def test_the_end_of_a_search_is_said_once_a_season(
    store: ConcreteAcquireStore, disposition: str, outcome: str, found: int | None
) -> None:
    """Two seasons, a season asked by episodes and a film: four ends, each said once its last row is written."""
    now = int(time.time())
    show = store.follow.add(FollowedSeries(media_ref=SHOW, title="Show", added_at=now, kind="show"))
    film = store.follow.add(FollowedSeries(media_ref=FILM, title="Film", added_at=now, kind="movie"))

    def ask(followed_id: int, ref: MediaRef, kind: str, season: int | None = None, episode: int | None = None) -> int:
        """Write one row that waits for its search."""
        return store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind=kind,  # type: ignore[arg-type]
                status="pending",
                enqueued_at=now,
                followed_id=followed_id,
                season=season,
                episode=episode,
            )
        )

    rows = [
        {ask(show, SHOW, "season", 1)},
        {ask(show, SHOW, "season", 3)},
        {ask(show, SHOW, "episode", 4, number) for number in (1, 2, 3)},
        {ask(film, FILM, "movie")},
    ]
    bus = EventBus()
    ends: list[tuple[MediaRef, set[int]]] = []

    def said(event: AcquisitionChanged) -> None:
        """Note the rows already searched when an end is said."""
        ends.append((event.media_ref, {one for group in rows for one in group if _searched(store, one)}))

    bus.subscribe(AcquisitionChanged, said)
    orchestrator = MagicMock()
    orchestrator.search.return_value = SearchVerdict(disposition=disposition, outcome=outcome, found=found)  # type: ignore[arg-type]
    config = MagicMock()
    config.acquire = AcquireConfig()
    service = AcquisitionService(store=store, orchestrator=orchestrator, event_bus=bus, config=config)

    service.run_search()

    assert orchestrator.search.call_count == 6
    assert sorted(ref == FILM for ref, _ in ends) == [False, False, False, True]
    # Each end finds one more whole season searched, and nothing of a season half searched is said.
    assert sorted(sum(group <= done for group in rows) for _, done in ends) == [1, 2, 3, 4]


def _searched(store: ConcreteAcquireStore, row: int) -> bool:
    """Whether a row's search has its verdict, and the row waits again."""
    item = store.wanted.get(row)
    return item is not None and item.last_search_outcome is not None and item.status == "pending"


def test_a_row_the_cadence_holds_back_says_nothing(store: ConcreteAcquireStore) -> None:
    """Nothing was searched, nothing moved: a scheduled pass over a long queue stays silent."""
    now = int(time.time())
    show = store.follow.add(FollowedSeries(media_ref=SHOW, title="Show", added_at=now, kind="show"))
    store.wanted.add(
        WantedItem(
            media_ref=SHOW,
            kind="season",
            status="pending",
            enqueued_at=now,
            followed_id=show,
            season=1,
            last_search_at=now - 5,
            attempts=1,
        )
    )
    bus = EventBus()
    ends: list[AcquisitionChanged] = []
    bus.subscribe(AcquisitionChanged, ends.append)
    orchestrator = MagicMock()
    config = MagicMock()
    config.acquire = AcquireConfig()

    AcquisitionService(store=store, orchestrator=orchestrator, event_bus=bus, config=config).run_search()

    assert orchestrator.search.call_count == 0
    assert ends == []
