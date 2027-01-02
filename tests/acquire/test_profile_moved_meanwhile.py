"""A profile changed while a pass works on the acquisition: the pass answers the new one, once.

The write that changes a profile clears the rows that WAIT. A row a search or a grab holds at that instant was read
under the old profile: its verdict came back over the write, and the release picked under the old profile was
downloaded (the independent reading of torrent-mate#1593, points 6 and 7).
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.desired import (
    SUBTITLES_ACCEPTED,
    ProfileOverride,
    QualityProfile,
    Resolution,
    quality_profile_from_json,
    quality_profile_to_json,
)
from personalscraper.acquire.domain import CHOSEN_RELEASE_FAILED, WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator, GrabOutcome, SearchVerdict
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig
from personalscraper.core.identity import MediaRef
from tests._follows import seeded
from tests.fixtures.acquire_rows import remove_follow_row

DISC = ProfileOverride(sources=frozenset({"BluRay"}))
REFUSED = SearchVerdict(
    disposition="waiting", outcome="all_filtered", found=0, raw_count=1, refusals={RefusalCause.SOURCE: 1}
)
NOTHING_FOUND = SearchVerdict(disposition="waiting", outcome="no_candidates", found=0, raw_count=0)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    opened = seeded(build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")))
    try:
        yield opened
    finally:
        opened.close()


def _row(store: ConcreteAcquireStore, status: str) -> int:
    """A film's row of the first follow.

    Args:
        store: The store.
        status: Its status.

    Returns:
        Its rowid.
    """
    row = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=990099), kind="movie", status="pending", enqueued_at=1_700_000_000, followed_id=1
        )
    )
    if status == "available":
        store.wanted.claim_for_search(row, 1_700_000_100)
        store.wanted.record_search_outcome(row, "available", 5)
        store.wanted.set_status(row, "available")
    return row


def _service(store: ConcreteAcquireStore, orchestrator: MagicMock) -> AcquisitionService:
    """The passes over a scripted orchestrator.

    Args:
        store: The store.
        orchestrator: The fake.

    Returns:
        The service.
    """
    config = MagicMock()
    # A general profile that refuses nothing: the title's own choices are what these tests read.
    config.acquire = AcquireConfig(
        min_resolution="any", accepted_codecs=["x265", "x264", "AV1"], preferred_codec="ranking"
    )
    config.tracker = TrackerConfig()
    return AcquisitionService(store=store, orchestrator=orchestrator, event_bus=MagicMock(), config=config)


@pytest.mark.parametrize(
    ("verdict", "searches"), [(REFUSED, 2), (NOTHING_FOUND, 1)], ids=["refused", "nothing-on-the-trackers"]
)
def test_a_search_the_profile_overtook_is_searched_again_when_it_refused(
    store: ConcreteAcquireStore, verdict: SearchVerdict, searches: int
) -> None:
    """Refused by a profile that no longer stands, the row is searched at once under the new one; otherwise it waits."""
    row = _row(store, "pending")
    read: list[QualityProfile] = []

    def _search(_item: WantedItem, profile: QualityProfile, **_kwargs: object) -> SearchVerdict:
        read.append(profile)
        store.follow.set_profile_override(1, DISC)  # the person saves while the trackers are read
        store.follow.search_refused_again(1)
        return verdict

    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.search.side_effect = _search

    _service(store, orchestrator).run_search()

    assert [profile.override for profile in read] == [ProfileOverride(), DISC][:searches]
    item = store.wanted.get(row)
    assert item is not None and item.status == "pending"
    assert item.last_search_at is not None, "a verdict under the profile in force keeps its clock"


def test_a_release_the_new_profile_refuses_is_not_added(store: ConcreteAcquireStore) -> None:
    """Just before the add, the profile is read again: moved, the grab starts over under it and adds nothing."""
    row = _row(store, "available")
    read: list[QualityProfile] = []
    added: list[str] = []

    def _grab(_item: WantedItem, profile: QualityProfile, **kwargs: object) -> GrabOutcome:
        read.append(profile)
        if profile.override == DISC:
            return GrabOutcome(disposition="not_found", reason="all_filtered", found=0)
        store.follow.set_profile_override(1, DISC)  # saved between the choice and the add
        kwargs["on_intent"]("a" * 40, "c411")  # type: ignore[operator]
        added.append("a" * 40)
        return GrabOutcome(disposition="success", info_hash="a" * 40)

    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.grab.side_effect = _grab

    _service(store, orchestrator).run()

    assert (added, [profile.override for profile in read]) == ([], [ProfileOverride(), DISC])
    item = store.wanted.get(row)
    assert item is not None and (item.status, item.grabbed_hash) == ("pending", None)


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (GrabOutcome(disposition="not_found", reason="all_filtered", found=0, searched=REFUSED), "pending"),
        (GrabOutcome(disposition="retryable", reason="no_seeders"), "available"),
    ],
    ids=["nothing-takeable", "not-concluded"],
)
def test_a_grab_that_added_nothing_answers_the_profile_changed_meanwhile(
    store: ConcreteAcquireStore, outcome: GrabOutcome, status: str
) -> None:
    """No add, so no last reading: the row it hands back, refused under the old profile, is due again."""
    row = _row(store, "available")
    if status == "available":
        # A row kept for a person's choice, which the profile's floor had refused releases of.
        store.wanted.record_search_outcome(
            row, "all_filtered", 0, refusals=SearchRefusals(raw=1, causes={RefusalCause.SOURCE: 1})
        )

    def _grab(_item: WantedItem, _profile: QualityProfile, **_kwargs: object) -> GrabOutcome:
        store.follow.set_profile_override(1, DISC)
        store.follow.search_refused_again(1)
        return outcome

    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.grab.side_effect = _grab

    _service(store, orchestrator).run()

    item = store.wanted.get(row)
    assert item is not None and (item.status, item.grabbed_hash) == ("pending", None)
    assert (item.last_search_at, item.last_search_outcome) == (None, None)


def _turning(store: ConcreteAcquireStore) -> Callable[[], None]:
    """A profile changed at each call, never twice the same.

    Args:
        store: The store.

    Returns:
        The change.
    """
    turns = itertools.cycle([DISC, ProfileOverride()])

    def _turn() -> None:
        store.follow.set_profile_override(1, next(turns))
        store.follow.search_refused_again(1)

    return _turn


def test_a_profile_that_keeps_changing_does_not_hold_the_search(store: ConcreteAcquireStore) -> None:
    """The trackers are asked three times at most: the row stays due, and the next pass takes it."""
    row, turn = _row(store, "pending"), _turning(store)

    def _search(_item: WantedItem, _profile: QualityProfile, **_kwargs: object) -> SearchVerdict:
        assert orchestrator.search.call_count < 10, "without end"
        turn()
        return REFUSED

    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.search.side_effect = _search

    _service(store, orchestrator).run_search()

    assert orchestrator.search.call_count == 3
    item = store.wanted.get(row)
    assert item is not None and (item.status, item.last_search_at) == ("pending", None)


@pytest.mark.parametrize("release", [None, "Quiet.Harbour.2021-NOGRP"], ids=["the-engine-s", "a-person-s"])
def test_a_profile_that_keeps_changing_does_not_hold_the_grab(store: ConcreteAcquireStore, release: str | None) -> None:
    """Three choices at most, nothing added nor reserved: the row stays takeable, a person's pick held for them."""
    row, turn = _row(store, "available"), _turning(store)
    added: list[str] = []

    def _grab(_item: WantedItem, _profile: QualityProfile, **kwargs: object) -> GrabOutcome:
        assert orchestrator.grab.call_count < 10, "without end"
        turn()
        kwargs["on_intent"]("a" * 40, "c411")  # type: ignore[operator]
        added.append("a" * 40)
        return GrabOutcome(disposition="success", info_hash="a" * 40)

    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.grab.side_effect = _grab

    named = {} if release is None else {"release": release, "wanted_id": row, "followed_id": 1}
    _service(store, orchestrator).run(**named)  # type: ignore[arg-type]

    assert (added, orchestrator.grab.call_count) == ([], 3)
    assert store.wanted.ids_with_grab_reason({CHOSEN_RELEASE_FAILED}) == (set() if release is None else {row})
    item = store.wanted.get(row)
    assert item is not None and (item.status, item.grabbed_hash) == ("available", None)


def test_a_profile_that_did_not_move_adds_its_release(store: ConcreteAcquireStore) -> None:
    """The control: the reservation is written and the grab runs once."""
    row = _row(store, "available")

    def _grab(_item: WantedItem, _profile: QualityProfile, **kwargs: object) -> GrabOutcome:
        kwargs["on_intent"]("a" * 40, "c411")  # type: ignore[operator]
        return GrabOutcome(disposition="success", info_hash="a" * 40)

    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.grab.side_effect = _grab

    _service(store, orchestrator).run()

    assert orchestrator.grab.call_count == 1
    item = store.wanted.get(row)
    assert item is not None and (item.status, item.grabbed_hash) == ("grabbed", "a" * 40)


def test_a_medium_followed_again_from_the_command_line_starts_with_the_profile(store: ConcreteAcquireStore) -> None:
    """``follow add`` after a removal: floor, exception and override belonged to the ask that ended, as on the web."""
    asked = QualityProfile(min_resolution=Resolution.R1080P, required_audio=SUBTITLES_ACCEPTED, override=DISC)
    store.follow._conn.execute(
        "UPDATE followed_series SET quality_profile_json = ? WHERE id = 1", (quality_profile_to_json(asked),)
    )
    store.follow._conn.commit()
    remove_follow_row(store, 1, now=10)

    store.follow.refollow(1)

    row = store.follow.get(1)
    assert row is not None and row.quality_profile_json is not None
    assert quality_profile_from_json(row.quality_profile_json) == QualityProfile()
