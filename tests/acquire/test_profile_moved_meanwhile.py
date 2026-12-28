"""A profile changed while a pass works on the acquisition: the pass answers the new one, once.

The write that changes a profile clears the rows that WAIT. A row a search or a grab holds at that instant was read
under the old profile: its verdict came back over the write, and the release picked under the old profile was
downloaded (the independent reading of torrent-mate#1593, points 6 and 7).
"""

from __future__ import annotations

from collections.abc import Iterator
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
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator, GrabOutcome, SearchVerdict
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from tests._follows import seeded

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
    config.acquire = AcquireConfig()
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
        kwargs["on_intent"]("a" * 40)  # type: ignore[operator]
        added.append("a" * 40)
        return GrabOutcome(disposition="success", info_hash="a" * 40)

    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.grab.side_effect = _grab

    _service(store, orchestrator).run()

    assert (added, [profile.override for profile in read]) == ([], [ProfileOverride(), DISC])
    item = store.wanted.get(row)
    assert item is not None and (item.status, item.grabbed_hash) == ("pending", None)


def test_a_profile_that_did_not_move_adds_its_release(store: ConcreteAcquireStore) -> None:
    """The control: the reservation is written and the grab runs once."""
    row = _row(store, "available")

    def _grab(_item: WantedItem, _profile: QualityProfile, **kwargs: object) -> GrabOutcome:
        kwargs["on_intent"]("a" * 40)  # type: ignore[operator]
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
    store.follow.mark_removed(1, now=10)

    store.follow.refollow(1)

    row = store.follow.get(1)
    assert row is not None and row.quality_profile_json is not None
    assert quality_profile_from_json(row.quality_profile_json) == QualityProfile()
