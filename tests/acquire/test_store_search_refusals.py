"""The search refusals and the original language a follow stores (row 857, migration 042).

A search that found releases and kept none writes what refused them with its verdict; the next search
replaces it, a re-grab clears it. A follow's original language is healed once and never erased by an
answer that carries none. Every title below is invented.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from tests._follows import follow_of
from tests.conftest import LoggedEvents

_REF = MediaRef(tmdb_id=990002)
_REFUSED = SearchRefusals(raw=3, causes={RefusalCause.LANGUAGE: 3}, accepted_audio=("VF",))


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a fresh AcquireStore on a temp acquire.db and close it afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _add_wanted(store: ConcreteAcquireStore) -> int:
    """Insert one movie wanted row of an invented film and return its id."""
    return store.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind="movie",
            status="pending",
            enqueued_at=1,
            followed_id=follow_of(store, _REF, "movie"),
        )
    )


def _refusals(store: ConcreteAcquireStore, wanted_id: int) -> SearchRefusals | None:
    """Read the row's stored refusals back through the store."""
    item = store.wanted.get(wanted_id)
    assert item is not None
    return item.last_search_refusals


def test_the_refusals_round_trip(store: ConcreteAcquireStore) -> None:
    """Written with an ``all_filtered`` verdict, read back equal."""
    wid = _add_wanted(store)

    store.wanted.record_search_outcome(wid, "all_filtered", 0, refusals=_REFUSED)

    assert _refusals(store, wid) == _REFUSED


def test_the_title_cause_round_trips_beside_the_language_one(store: ConcreteAcquireStore) -> None:
    """Row 970: a ``title`` entry of the stored JSON reads back as the cause, no migration between."""
    wid = _add_wanted(store)
    refused = SearchRefusals(raw=5, causes={RefusalCause.TITLE: 3, RefusalCause.LANGUAGE: 2}, accepted_audio=("VF",))

    store.wanted.record_search_outcome(wid, "all_filtered", 0, refusals=refused)

    assert _refusals(store, wid) == refused
    row = store.wanted._conn.execute("SELECT last_search_refusals_json FROM wanted WHERE id = ?", (wid,)).fetchone()
    assert '"title": 3' in row[0]


def test_a_cause_this_code_does_not_know_is_set_aside_on_reading(store: ConcreteAcquireStore) -> None:
    """A cause a later version wrote reads back without it: the known causes stand, the follow still reads."""
    wid = _add_wanted(store)
    blob = '{"raw": 5, "causes": {"language": 2, "mystery": 3}, "accepted_audio": ["VF"]}'
    store.wanted._conn.execute("UPDATE wanted SET last_search_refusals_json = ? WHERE id = ?", (blob, wid))

    assert _refusals(store, wid) == SearchRefusals(raw=5, causes={RefusalCause.LANGUAGE: 2}, accepted_audio=("VF",))


def test_the_next_search_replaces_them(store: ConcreteAcquireStore) -> None:
    """A search that does not conclude clears them: a card never names an older pass's cause."""
    wid = _add_wanted(store)
    store.wanted.record_search_outcome(wid, "all_filtered", 0, refusals=_REFUSED)

    store.wanted.record_search_outcome(wid, "trackers_unavailable", None)

    assert _refusals(store, wid) is None


def test_a_regrab_clears_them(store: ConcreteAcquireStore) -> None:
    """The re-grab of a dead release requeues the row with no refusal left."""
    wid = _add_wanted(store)
    store.wanted.record_search_outcome(wid, "all_filtered", 0, refusals=_REFUSED)

    store.wanted._conn.execute("UPDATE wanted SET status = 'grabbed', grabbed_hash = 'deadbeef' WHERE id = ?", (wid,))

    assert store.wanted.requeue_for_reswitch(wid, "deadbeef", now=10)

    assert _refusals(store, wid) is None


def test_an_undecodable_column_reads_as_none_and_says_so(
    store: ConcreteAcquireStore, logged_events: LoggedEvents
) -> None:
    """A hand-edited column never breaks the follows page: no refusal, and a warning names the row's blob."""
    wid = _add_wanted(store)
    store.wanted._conn.execute("UPDATE wanted SET last_search_refusals_json = '{not json' WHERE id = ?", (wid,))

    with logged_events() as events:
        assert _refusals(store, wid) is None
    assert [e["event"] for e in events if e["event"] == "acquire.refusals.undecodable"] == [
        "acquire.refusals.undecodable"
    ]


def test_an_unknown_cause_is_dropped_not_fatal() -> None:
    """A cause a later version wrote is left out; the raw count and the known causes still read."""
    blob = '{"raw": 4, "causes": {"language": 2, "invented_cause": 2}, "accepted_audio": ["VF"]}'

    decoded = SearchRefusals.from_json(blob)

    assert decoded == SearchRefusals(raw=4, causes={RefusalCause.LANGUAGE: 2}, accepted_audio=("VF",))


def test_the_original_language_is_kept_by_an_answer_without_one(store: ConcreteAcquireStore) -> None:
    """Healed to ``en``, then merged with no language: it stays ``en``."""
    fid = store.follow.add(
        FollowedSeries(media_ref=_REF, title="Quiet Harbour", added_at=1, kind="movie", original_language=None)
    )
    store.follow.merge_metadata(fid, poster_url=None, overview=None, year=None, original_language="en")
    store.follow.merge_metadata(fid, poster_url=None, overview=None, year=None, original_language=None)

    row = store.follow.get(fid)
    assert row is not None
    assert row.original_language == "en"


def test_a_row_written_with_the_episodes_offered_alone_is_read_and_the_key_ignored() -> None:
    """Rows of the store still hold ``alone``, the proposal of the removed gesture: read, and left out."""
    blob = '{"raw": 3, "causes": {}, "accepted_audio": ["VF"], "alone": {"found": [1], "until": 1}}'

    read = SearchRefusals.from_json(blob)

    assert read == SearchRefusals(raw=3, accepted_audio=("VF",))
    assert "alone" not in json.loads(read.to_json())
