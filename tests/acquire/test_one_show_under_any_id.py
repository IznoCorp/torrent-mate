"""A show followed under one provider's id and held under both is one show: its follow learns the library's ids."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.catalogue import follow_keys, learn_library_ids
from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

#: Invented ids, one title throughout: nothing may be matched on it.
TMDB_ONLY = MediaRef(tmdb_id=579000)
BOTH = MediaRef(tvdb_id=468000, tmdb_id=579000)
NAMESAKE = MediaRef(tvdb_id=111000, tmdb_id=222000)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _library(*shows: tuple[str, MediaRef]) -> sqlite3.Connection:
    index = sqlite3.connect(":memory:")
    index.execute("CREATE TABLE media_item (kind TEXT, title TEXT, canonical_provider TEXT, external_ids_json TEXT)")
    for canonical, ref in shows:
        ids = {"tvdb": ref.tvdb_id, "tmdb": ref.tmdb_id}
        blob = {p: {"series_id": str(v)} for p, v in ids.items() if v}
        index.execute("INSERT INTO media_item VALUES ('show', 'Show', ?, ?)", (canonical, json.dumps(blob)))
    index.commit()  # a backup of a connection still in its transaction never ends
    return index


def _follow(store: ConcreteAcquireStore, ref: MediaRef, **kwargs: object) -> int:
    return store.follow.add(FollowedSeries(media_ref=ref, title="Show", added_at=1, **kwargs))  # type: ignore[arg-type]


def _ref(store: ConcreteAcquireStore, fid: int) -> MediaRef:
    row = store.follow.get(fid)
    assert row is not None
    return row.media_ref


#: case -> the follow's ids and how its row was written, the library's shows, the ids it must end with.
_CASES: dict[str, tuple[MediaRef, dict[str, object], list[tuple[str, MediaRef]], MediaRef]] = {
    "followed before the library held it": (TMDB_ONLY, {}, [("tvdb", BOTH)], BOTH),
    "added by the command line, never active": (TMDB_ONLY, {"active": False}, [("tvdb", BOTH)], BOTH),
    "a standing one-off request": (TMDB_ONLY, {"scope": "request"}, [("tvdb", BOTH)], BOTH),
    "another show of the same title": (TMDB_ONLY, {}, [("tvdb", NAMESAKE)], TMDB_ONLY),
    "two library rows that disagree": (TMDB_ONLY, {}, [("tvdb", BOTH), ("tvdb", MediaRef(333000, 579000))], TMDB_ONLY),
    "a library numbered by TMDB": (TMDB_ONLY, {}, [("tmdb", BOTH)], TMDB_ONLY),
    "a follow whose tvdb id differs": (MediaRef(444000, 579000), {}, [("tvdb", BOTH)], MediaRef(444000, 579000)),
}


@pytest.mark.parametrize("case", list(_CASES))
def test_a_follow_learns_the_librarys_ids_only_without_a_doubt(store: ConcreteAcquireStore, case: str) -> None:
    """Matched by a common id, never by a title, and left alone on any doubt; the second run changes nothing."""
    ref, written, shows, expected = _CASES[case]
    fid = _follow(store, ref, **written)
    index = _library(*shows)

    learn_library_ids(store.follow, index)

    assert _ref(store, fid) == expected
    assert learn_library_ids(store.follow, index) == 0
    if expected == BOTH:
        assert follow_keys(_ref(store, fid))[0] == ("tvdb", "468000")


def test_the_detection_pass_learns_them_before_it_polls(tmp_path: Path, store: ConcreteAcquireStore) -> None:
    """The application does it itself: a row written before the library held the show, completed by the pass."""
    fid = _follow(store, TMDB_ONLY)
    on_disk = sqlite3.connect(tmp_path / "library.db")
    _library(("tvdb", BOTH)).backup(on_disk)
    on_disk.close()
    registry = MagicMock()
    registry.chain.return_value = []
    config = SimpleNamespace(
        acquire=SimpleNamespace(cadence=CadenceConfig()),
        indexer=SimpleNamespace(db_path=tmp_path / "library.db"),
    )
    ownership = MagicMock()
    ownership.owns.return_value = False
    ownership.owned_pairs.return_value = set()

    service = DetectService(
        store=store,
        ownership=ownership,
        registry=registry,
        event_bus=EventBus(),
        config=config,  # type: ignore[arg-type]
    )
    service.run(series=None, dry_run=False, today=date(2026, 1, 1), now=2_000_000_000)

    assert _ref(store, fid) == BOTH


def test_two_rows_of_one_show_are_left_as_they_are(store: ConcreteAcquireStore) -> None:
    """A second row already names the show: completing the first would make two follows of one key."""
    first = _follow(store, TMDB_ONLY)
    second = _follow(store, MediaRef(tvdb_id=468000))

    assert learn_library_ids(store.follow, _library(("tvdb", BOTH))) == 0
    assert (_ref(store, first), _ref(store, second)) == (TMDB_ONLY, MediaRef(tvdb_id=468000))


def test_a_removed_follow_holds_no_id_against_a_live_one(
    store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
) -> None:
    """A removed follow is not a second follow of the show: the live one learns its ids, and nothing is warned."""
    live = _follow(store, TMDB_ONLY)
    # Under the other id alone, so that the two rows are not one when the second is added.
    removed = _follow(store, MediaRef(tvdb_id=468000))
    store.wanted.add(
        WantedItem(
            followed_id=removed,
            media_ref=MediaRef(tvdb_id=468000),
            kind="episode",
            status="done",
            season=1,
            episode=1,
            enqueued_at=1,
        )
    )
    store.follow.delete(removed)
    assert live != removed

    with caplog.at_level(logging.WARNING):
        assert learn_library_ids(store.follow, _library(("tvdb", BOTH))) == 1

    assert _ref(store, live) == BOTH
    assert "identity_held_twice" not in caplog.text
