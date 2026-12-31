"""A season's card says why the engine asked it whole, as recorded when it did, and never a reason read back from rows.

Two cases a guess got wrong (the review of 2026-12-30): a season the detection asked, whose rows look the same once
two of its episodes arrive, and a season a person asked, split, which the engine opened again alone.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog, WantedItem
from personalscraper.acquire.orchestrator import SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.tunnels.facts import AcquireFacts
from personalscraper.app.tunnels.read_model import WholeSeason
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests._aired import seed_aired

_REF = MediaRef(tvdb_id=99)
_NOW = 1_700_003_600
_LONG_AGO = _NOW - 60 * 86_400


class _Library:
    """The episodes of the season the library holds, more of which may come."""

    def __init__(self, held: Collection[int]) -> None:
        """Bind them."""
        self.held = set(held)

    def owns(self, media_ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Answer for one episode."""
        return episode in self.held

    def owned_pairs(self, media_ref: MediaRef) -> set[tuple[int, int]]:
        """List them."""
        return {(3, one) for one in self.held}

    def close(self) -> None:
        """Release nothing."""


def _world(tmp_path: Path, aired: int) -> AcquireConfig:
    """Follow a show whose third season is over, *aired* episodes long."""
    config = AcquireConfig(db_path=tmp_path / "acquire.db")
    store = build_acquire_store(config)
    store.follow.add(FollowedSeries(media_ref=_REF, title="Show", added_at=1))
    seed_aired(store, 1, [(3, n, f"E{n}", "2023-01-01") for n in range(1, aired + 1)], now=1)
    store.close()
    return config


def _ask(config: AcquireConfig, episode: int | None, *, trigger: str, attempts: int = 0) -> int:
    """Write an old request of the season, or of one of its episodes."""
    store = build_acquire_store(config)
    try:
        return store.wanted.add(
            WantedItem(
                media_ref=_REF,
                kind="season" if episode is None else "episode",
                status="pending",
                enqueued_at=_LONG_AGO,
                followed_id=1,
                season=3,
                episode=episode,
                attempts=attempts,
                trigger=trigger,  # type: ignore[arg-type]
            )
        )
    finally:
        store.close()


def _said(config: AcquireConfig, library: _Library, wanted_id: int) -> WholeSeason | None:
    """Read what the season's card is told."""
    facts = AcquireFacts(
        open_store=lambda: build_acquire_store(config),
        name_of=lambda account: (str(account), False),
        owner=lambda: AccountId("owner"),
        open_ownership=lambda: library,
    )
    read = facts.acquisition(wanted_id)
    assert read is not None and read.status == "pending"
    return read.whole_season


def test_a_season_the_detection_asked_gives_no_reason_it_did_not_have(tmp_path: Path) -> None:
    """Ten aired, four held: asked whole for that. Two arrive meanwhile: nothing proved the four left impossible."""
    config, library = _world(tmp_path, 10), _Library(range(1, 5))
    for episode in range(5, 11):
        _ask(config, episode, trigger="automatic")
    catalogue = SeriesCatalog(
        followed_id=1,
        media_ref=_REF,
        series_status="Ended",
        episodes=[AiredEpisode(_REF, 3, n, date(2023, 1, 1), f"E{n}") for n in range(1, 11)],
    )
    store = build_acquire_store(config)
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[catalogue]):
        DetectService(
            store=store,
            ownership=library,
            registry=MagicMock(),
            event_bus=EventBus(),
            config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
        ).run(series=None, dry_run=False, today=date(2023, 6, 1), now=_NOW)
    [season] = store.wanted.list_for_followed(1, kind="season")
    absorbed = [row.absorbed_by for row in store.wanted.list_for_followed(1, kind="episode")]
    store.close()
    assert season.id is not None and absorbed == [season.id] * 6

    library.held |= {5, 6}

    assert _said(config, library, season.id) is None


@pytest.mark.parametrize("by_person", [True, False], ids=["asked by a person, split since", "never asked"])
def test_a_season_the_engine_asks_for_an_episode_says_which_and_what_was_held(tmp_path: Path, by_person: bool) -> None:
    """Four of six held, the fifth searched in vain for sixty days: whoever asked the season first, the engine did now.

    The sixth, never searched yet, comes with the pack: it is no reason for it.
    """
    config, library = _world(tmp_path, 6), _Library(range(1, 5))
    if by_person:
        first = _ask(config, None, trigger="manual")
        store = build_acquire_store(config)
        assert store.wanted.fallback_season(first)
        store.close()
    _ask(config, 5, trigger="automatic", attempts=13)
    _ask(config, 6, trigger="automatic")
    pack = MagicMock(info_hash="ab" * 20)
    orchestrator = MagicMock()
    orchestrator.search.side_effect = lambda item, *_a, **_k: (
        SearchVerdict(disposition="available", outcome="available", found=1, chosen=pack, ranked=((pack, 1),))
        if item.kind == "season"
        else SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    )
    store = build_acquire_store(config)
    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        AcquisitionService(
            store=store,
            orchestrator=orchestrator,
            event_bus=MagicMock(),
            config=MagicMock(acquire=config),
            ownership=library,
        ).run_search()
    [season] = store.wanted.list_for_followed(1, kind="season")
    store.close()
    assert season.id is not None and season.trigger == ("manual" if by_person else "automatic")

    said = _said(config, library, season.id)

    assert said is not None
    assert (said.reason.episodes, said.reason.aired, said.reason.held) == ((5,), 6, 4)


def test_a_season_the_detection_takes_up_again_forgets_the_reason(tmp_path: Path) -> None:
    """Abandoned, then missing: the detection asks it, for no episode in particular."""
    from personalscraper.acquire.domain import SeasonReason

    config = _world(tmp_path, 6)
    store = build_acquire_store(config)
    season = store.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind="season",
            status="abandoned",
            enqueued_at=1,
            followed_id=1,
            season=3,
            season_reason=SeasonReason((5,), 6, 4),
        )
    )
    assert store.wanted.resurrect(season, _NOW)
    read = store.wanted.get(season)
    store.close()

    assert read is not None and read.season_reason is None
