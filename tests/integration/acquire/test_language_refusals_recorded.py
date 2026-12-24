"""A search refused for its language records why on the row the follow card reads (row 857).

The search pass over one real ``acquire.db`` and the real resolvers: the follow's stored
original language reaches the hard filter, an untagged release of a foreign film is
refused, and the row holds the raw count, the language count and the accepted audio.
The tracker registry is a fake; every title is invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_orchestrator_resolvers
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

_NOW = 1_700_000_000
_REF = MediaRef(tmdb_id=990003)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _result(title: str, info_hash: str) -> TrackerResult:
    """A seeded 1080p release from a fake tracker."""
    return TrackerResult(
        provider="c411",
        tracker_id=info_hash,
        title=title,
        size=ByteSize(5_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash=info_hash,
        download_url=f"https://tracker.test/torrent/{info_hash}",
    )


def _search(store: ConcreteAcquireStore, original_language: str | None, results: list[TrackerResult]) -> WantedItem:
    """Follow an invented film of the given original language, search it once, return its row.

    Args:
        store: The acquire store.
        original_language: The follow's stored original language.
        results: What the fake trackers answer.

    Returns:
        The film's row after the search.
    """
    fid = store.follow.add(
        FollowedSeries(
            media_ref=_REF,
            title="Quiet Harbour",
            added_at=1,
            kind="movie",
            year=2021,
            original_title="Quiet Harbour",
            original_language=original_language,
        )
    )
    store.wanted.add(WantedItem(media_ref=_REF, kind="movie", status="pending", enqueued_at=1, followed_id=fid))
    registry = MagicMock()
    registry.search_candidates.return_value = SearchOutcome(results=results, trackers_queried=1, trackers_errored=0)
    orchestrator = GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        bandwidth=BandwidthConfig(),
        **build_orchestrator_resolvers(store, {}, lambda _ref: 2021),
    )
    service = AcquisitionService(
        store=store,
        orchestrator=orchestrator,
        event_bus=EventBus(),
        config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
    )
    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        service.run_search(limit=10)
    row = store.wanted.find(followed_id=fid, kind="movie", season=None, episode=None)
    assert row is not None
    return row


@pytest.mark.parametrize("original_language", ["en", "und", None])
def test_an_untagged_release_of_a_film_not_known_french_is_refused_and_counted(
    store: ConcreteAcquireStore, original_language: str | None
) -> None:
    """A foreign, undetermined or unhealed original: the untagged release refused, counted under language."""
    row = _search(store, original_language, [_result("Quiet.Harbour.2021.1080p.WEB-DL.x264-NOGRP", "h1")])

    assert row.last_search_outcome == "all_filtered"
    assert row.last_search_refusals == SearchRefusals(raw=1, causes={RefusalCause.LANGUAGE: 1}, accepted_audio=("VF",))


def test_a_french_release_is_kept_and_no_refusal_is_stored(store: ConcreteAcquireStore) -> None:
    """A MULTi release beside the untagged one: the search finds it, and stores no refusal."""
    row = _search(
        store,
        "en",
        [
            _result("Quiet.Harbour.2021.1080p.WEB-DL.x264-NOGRP", "h1"),
            _result("Quiet.Harbour.2021.MULTi.1080p.WEB-DL.x264-NOGRP", "h2"),
        ],
    )

    assert row.last_search_outcome == "available"
    assert row.last_search_refusals is None


def test_an_untagged_release_of_a_french_original_film_is_kept(store: ConcreteAcquireStore) -> None:
    """The stored ``fr`` reaches the filter through the resolvers: the untagged release is taken, nothing refused."""
    row = _search(store, "fr", [_result("Quiet.Harbour.2021.1080p.WEB-DL.x264-NOGRP", "h1")])

    assert row.last_search_outcome == "available"
    assert row.last_search_refusals is None


def test_trackers_returning_nothing_store_a_raw_count_of_zero_and_no_cause(store: ConcreteAcquireStore) -> None:
    """Nothing found on the trackers: the row says so, raw 0 and no cause, never a profile refusal."""
    row = _search(store, "en", [])

    assert row.last_search_outcome == "no_candidates"
    assert row.last_search_refusals == SearchRefusals(raw=0, causes={}, accepted_audio=("VF",))
