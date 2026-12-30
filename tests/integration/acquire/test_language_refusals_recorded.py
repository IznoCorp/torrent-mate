"""A search refused for its language records why on the row the follow card reads (row 857).

The search pass over one real ``acquire.db`` and the real resolvers: the follow's stored
original language reaches the hard filter, an untagged release of a foreign film is
refused, and the row holds the raw count, the language count and the accepted audio.
The tracker registry is a fake; every title is invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_orchestrator_resolvers
from personalscraper.acquire.cost_limits import CostLimits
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


def _search(
    store: ConcreteAcquireStore,
    original_language: str | None,
    results: list[TrackerResult],
    limits: CostLimits | None = None,
    *,
    errored: tuple[str, ...] = (),
    held_off: tuple[str, ...] = (),
) -> WantedItem:
    """Follow an invented film of the given original language, search it once, return its row.

    Args:
        store: The acquire store.
        original_language: The follow's stored original language.
        results: What the fake trackers answer.
        limits: The cost limits the search runs under, none by default.
        errored: The trackers asked beside, that did not answer.
        held_off: The trackers not asked, held off for an earlier failure.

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
    registry.search_candidates.return_value = SearchOutcome(
        results=results,
        trackers_queried=1 + len(errored),
        trackers_errored=len(errored),
        errored_names=list(errored),
        queried_names=["c411", *errored],
        held_off_names=list(held_off),
    )
    orchestrator = GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        bandwidth=BandwidthConfig(),
        cost_limits=limits or CostLimits(),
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


def test_a_french_release_is_kept_and_the_refusal_beside_it_is_stored(store: ConcreteAcquireStore) -> None:
    """A MULTi release beside the untagged one: the search finds it, and keeps what it refused beside it.

    A search that took a release stored none of its refusals, so no screen said why the others were left
    (film journey of 2026-12-26).
    """
    row = _search(
        store,
        "en",
        [
            _result("Quiet.Harbour.2021.1080p.WEB-DL.x264-NOGRP", "h1"),
            _result("Quiet.Harbour.2021.MULTi.1080p.WEB-DL.x264-NOGRP", "h2"),
        ],
    )

    assert row.last_search_outcome == "available"
    assert row.last_search_refusals == SearchRefusals(raw=2, causes={RefusalCause.LANGUAGE: 1}, accepted_audio=("VF",))


def test_a_release_found_while_trackers_do_not_answer_keeps_their_names_on_the_row(store: ConcreteAcquireStore) -> None:
    """One tracker in error, one held off: the release is offered at once, and the row names both.

    The choice was only in the log: nobody reading the search could tell a better release might be elsewhere.
    """
    row = _search(
        store,
        "en",
        [_result("Quiet.Harbour.2021.MULTi.1080p.WEB-DL.x264-NOGRP", "h2")],
        errored=("v3x",),
        held_off=("draupnirr",),
    )

    assert (row.status, row.last_search_outcome, row.last_search_found) == ("available", "available", 1)
    assert row.last_search_refusals is not None
    assert row.last_search_refusals.unanswered_trackers == ("draupnirr", "v3x")


def test_a_release_found_while_every_tracker_answers_names_none(store: ConcreteAcquireStore) -> None:
    """Nothing refused, nobody silent: the row keeps nothing beside its release."""
    row = _search(store, "en", [_result("Quiet.Harbour.2021.MULTi.1080p.WEB-DL.x264-NOGRP", "h2")])

    assert row.last_search_outcome == "available"
    assert row.last_search_refusals is None


def test_a_search_that_takes_the_one_release_under_the_ceiling_stores_the_ceiling_that_refused_the_others(
    store: ConcreteAcquireStore,
) -> None:
    """Two releases of 5 GB, one of 1.2 GB, a ceiling of 1.5 GB: the small one is kept, the ceiling is on the row."""
    small = replace(_result("Quiet.Harbour.2021.MULTi.720p.WEB-DL.x264-NOGRP", "h3"), size=ByteSize(1_200_000_000))
    row = _search(
        store,
        "en",
        [
            _result("Quiet.Harbour.2021.MULTi.1080p.WEB-DL.x264-NOGRP", "h1"),
            _result("Quiet.Harbour.2021.MULTi.2160p.WEB-DL.x265-NOGRP", "h2"),
            small,
        ],
        CostLimits(max_film_gb=1.5),
    )

    assert (row.status, row.last_search_outcome, row.last_search_found) == ("available", "available", 1)
    assert row.last_search_refusals == SearchRefusals(
        raw=3,
        causes={RefusalCause.OVER_SIZE: 2},
        accepted_audio=("VF",),
        max_release_size_gb=1.5,
        max_release_size_for="movie",
    )


def test_a_search_whose_every_release_a_cost_limit_refuses_stores_what_the_card_words(
    store: ConcreteAcquireStore,
) -> None:
    """The cost limits' refusal, from the search pass to the row the follow card reads: never seen on a real search.

    One release above the ceiling, one counted on a freeleech-only tracker: the row waits, and holds both
    counts, the ceiling and the tracker, which is what the card's sentence names.
    """
    counted = replace(
        _result("Quiet.Harbour.2021.MULTi.720p.WEB-DL.x264-NOGRP", "h2"),
        size=ByteSize(1_200_000_000),
        is_freeleech=False,
        freeleech_stated=True,
    )
    large = replace(
        _result("Quiet.Harbour.2021.MULTi.1080p.WEB-DL.x264-NOGRP", "h1"), is_freeleech=True, freeleech_stated=True
    )
    row = _search(store, "en", [large, counted], CostLimits(max_film_gb=1.5, freeleech_only=frozenset({"c411"})))

    assert (row.status, row.last_search_outcome) == ("pending", "all_filtered")
    assert row.last_search_refusals == SearchRefusals(
        raw=2,
        causes={RefusalCause.OVER_SIZE: 1, RefusalCause.NOT_FREELEECH: 1},
        accepted_audio=("VF",),
        max_release_size_gb=1.5,
        max_release_size_for="movie",
        freeleech_only_trackers=("c411",),
    )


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
