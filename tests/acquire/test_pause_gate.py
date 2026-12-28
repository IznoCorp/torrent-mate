"""The pause gate (K3 P5, DESIGN § 2.4, O-3 A): a paused follow is neither searched nor grabbed.

The operator's ruling: « un suivi en pause n'est plus ni cherché ni téléchargé ; ses épisodes en
attente restent en attente et repartent à la reprise ». The gate sits in the queue both passes
share, BEFORE the ``limit``, so a capped pass counts takeable rows only. A paused follow's rows
keep their status untouched. A REMOVED follow (``removed_at`` set, ``active = 0``) is gated the same way
(k9 P17b: a follow is marked removed, never deleted under its closed rows).
"""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator, GrabOutcome, SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from tests.fixtures.acquire_rows import remove_follow_row

#: The items' enqueue clock and the pinned service clock one hour later: every fresh row is in
#: the Hot tier, due, and far from the cutoff.
_ENQUEUED_AT = 1_700_000_000
_PINNED_NOW = _ENQUEUED_AT + 3600


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


@pytest.fixture(autouse=True)
def _pin_service_clock() -> Iterator[None]:
    """Pin ``service.time.time`` so the fixture rows stay due."""
    with patch("personalscraper.acquire.service.time.time", return_value=_PINNED_NOW):
        yield


def _follow(store: ConcreteAcquireStore, tvdb_id: int, *, active: bool = True) -> int:
    """Add a show follow, paused when ``active`` is false.

    Args:
        store: The acquire store.
        tvdb_id: The follow's TVDB id (a distinct one per follow).
        active: Whether the follow takes work.

    Returns:
        The follow's rowid.
    """
    fid = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=tvdb_id), title=f"Show {tvdb_id}", added_at=1))
    if not active:
        store.follow.set_active(fid, False)
    return fid


def _row(store: ConcreteAcquireStore, fid: int, tvdb_id: int, episode: int, *, status: str = "pending") -> int:
    """Insert an episode ``wanted`` row in the given status, the way the search pass leaves it.

    Args:
        store: The acquire store.
        fid: The owning follow's rowid.
        tvdb_id: The row's TVDB id.
        episode: The episode number.
        status: ``pending`` or ``available``.

    Returns:
        The row's rowid.
    """
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=tvdb_id),
            kind="episode",
            status="pending",
            enqueued_at=_ENQUEUED_AT,
            followed_id=fid,
            season=1,
            episode=episode,
        )
    )
    if status == "available":
        store.wanted.claim_for_search(wid, _PINNED_NOW)
        store.wanted.record_search_outcome(wid, "available", 3)
        store.wanted.set_status(wid, "available")
    return wid


def _status(store: ConcreteAcquireStore, wid: int) -> str:
    """Return a row's current status.

    Args:
        store: The acquire store.
        wid: The row's rowid.

    Returns:
        The status string.
    """
    row = store.wanted.get(wid)
    assert row is not None
    return row.status


def _orchestrator() -> MagicMock:
    """Build an orchestrator mock whose search finds nothing and whose grab succeeds.

    Returns:
        The mock; ``search`` and ``grab`` are the calls the tests watch.
    """
    orch = MagicMock(spec=GrabOrchestrator)
    orch.scope_allows_grab.return_value = True
    orch.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    orch.grab.return_value = GrabOutcome(disposition="success", info_hash="abc123", found=3)
    return orch


def _service(store: ConcreteAcquireStore, orchestrator: MagicMock) -> AcquisitionService:
    """Build an acquisition service over a mock orchestrator.

    Args:
        store: The acquire store.
        orchestrator: The mock orchestrator.

    Returns:
        The service.
    """
    config = MagicMock()
    config.acquire = AcquireConfig()
    return AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=orchestrator,  # type: ignore[arg-type]
        event_bus=MagicMock(),
        config=config,
    )


# --- the grab pass ------------------------------------------------------------


def test_grab_pass_leaves_an_available_row_of_a_paused_follow(
    store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
) -> None:
    """An ``available`` row of an inactive follow is not grabbed and stays ``available``."""
    fid = _follow(store, 11, active=False)
    wid = _row(store, fid, 11, 1, status="available")
    orch = _orchestrator()

    with caplog.at_level(logging.INFO):
        summary = _service(store, orch).run()

    orch.grab.assert_not_called()
    assert _status(store, wid) == "available"
    assert (summary.grabbed, summary.skipped) == (0, 1)
    paused = [r.getMessage() for r in caplog.records if "acquire.service.follow_paused_skip" in r.getMessage()]
    assert len(paused) == 1
    # The renderer decides between `wanted_id=1` and a dict repr: accept both.
    assert re.search(rf"wanted_id['\"]?[:=] ?{wid}\b", paused[0])
    assert re.search(rf"followed_id['\"]?[:=] ?{fid}\b", paused[0])


def test_grab_pass_takes_the_row_again_once_the_follow_resumes(store: ConcreteAcquireStore) -> None:
    """Reactivated, the waiting ``available`` row is grabbed at the next pass."""
    fid = _follow(store, 11, active=False)
    wid = _row(store, fid, 11, 1, status="available")
    orch = _orchestrator()
    svc = _service(store, orch)

    svc.run()
    orch.grab.assert_not_called()

    store.follow.set_active(fid, True)
    summary = svc.run()

    orch.grab.assert_called_once()
    assert summary.grabbed == 1
    assert _status(store, wid) == "grabbed"


def test_grab_pass_cap_counts_takeable_rows_only(store: ConcreteAcquireStore) -> None:
    """``limit=1`` whose first row is a paused follow's takes the next row: the gate is before the cap."""
    paused = _follow(store, 11, active=False)
    live = _follow(store, 12)
    first = _row(store, paused, 11, 1, status="available")
    second = _row(store, live, 12, 1, status="available")
    orch = _orchestrator()

    summary = _service(store, orch).run(limit=1)

    assert [c.args[0].id for c in orch.grab.call_args_list] == [second]
    assert _status(store, first) == "available"
    assert summary.grabbed == 1


def test_grab_pass_scoped_to_a_paused_follow_takes_nothing(store: ConcreteAcquireStore) -> None:
    """A per-series manual trigger on a paused follow grabs nothing and counts only its own rows."""
    paused = _follow(store, 11, active=False)
    other = _follow(store, 12, active=False)
    _row(store, paused, 11, 1, status="available")
    _row(store, other, 12, 1, status="available")
    orch = _orchestrator()

    summary = _service(store, orch).run(followed_id=paused)

    orch.grab.assert_not_called()
    assert (summary.grabbed, summary.skipped) == (0, 1)


# --- the search pass ----------------------------------------------------------


def test_search_pass_leaves_a_pending_row_of_a_paused_follow(
    store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
) -> None:
    """A ``pending`` row of an inactive follow is not searched and stays ``pending`` (not claimed)."""
    fid = _follow(store, 11, active=False)
    wid = _row(store, fid, 11, 1)
    orch = _orchestrator()

    with caplog.at_level(logging.INFO):
        summary = _service(store, orch).run_search()

    orch.search.assert_not_called()
    assert _status(store, wid) == "pending"
    row = store.wanted.get(wid)
    assert row is not None and row.attempts == 0 and row.last_search_at is None
    assert summary.skipped == 1
    paused = [r.getMessage() for r in caplog.records if "acquire.service.follow_paused_skip" in r.getMessage()]
    assert len(paused) == 1
    # The renderer decides between `wanted_id=1` and a dict repr: accept both.
    assert re.search(rf"wanted_id['\"]?[:=] ?{wid}\b", paused[0])
    assert re.search(rf"followed_id['\"]?[:=] ?{fid}\b", paused[0])


def test_search_pass_takes_the_row_again_once_the_follow_resumes(store: ConcreteAcquireStore) -> None:
    """Reactivated, the waiting ``pending`` row is searched at the next pass."""
    fid = _follow(store, 11, active=False)
    wid = _row(store, fid, 11, 1)
    orch = _orchestrator()
    svc = _service(store, orch)

    svc.run_search()
    orch.search.assert_not_called()

    store.follow.set_active(fid, True)
    svc.run_search()

    assert [c.args[0].id for c in orch.search.call_args_list] == [wid]


def test_search_pass_cap_counts_takeable_rows_only(store: ConcreteAcquireStore) -> None:
    """``limit=1`` whose first row is a paused follow's searches the next row."""
    paused = _follow(store, 11, active=False)
    live = _follow(store, 12)
    first = _row(store, paused, 11, 1)
    second = _row(store, live, 12, 1)
    orch = _orchestrator()

    _service(store, orch).run_search(limit=1)

    assert [c.args[0].id for c in orch.search.call_args_list] == [second]
    assert _status(store, first) == "pending"


def test_search_pass_leaves_a_stale_searching_row_of_a_paused_follow(store: ConcreteAcquireStore) -> None:
    """The stale-searching sweep is gated too: a paused follow's orphan is not reclaimed."""
    fid = _follow(store, 11, active=False)
    wid = _row(store, fid, 11, 1)
    store.wanted.claim_for_search(wid, _ENQUEUED_AT - 3600)  # claimed long before the pinned clock
    orch = _orchestrator()

    _service(store, orch).run_search()

    orch.search.assert_not_called()
    assert _status(store, wid) == "searching"


def test_search_pass_skips_the_rows_of_a_removed_follow(store: ConcreteAcquireStore) -> None:
    """A removed follow is inactive by the projection (``active = 0``): its kept open rows wait too."""
    fid = _follow(store, 11)
    wid = _row(store, fid, 11, 1)
    store.follow.set_active(fid, False)  # what the projection writes for a removed follow
    orch = _orchestrator()

    _service(store, orch).run_search()

    orch.search.assert_not_called()
    assert _status(store, wid) == "pending"


# --- the search command's dry-run preview --------------------------------------


def test_search_dry_run_preview_leaves_out_a_paused_follows_rows(store: ConcreteAcquireStore) -> None:
    """The preview builds its queue like the pass, so a paused follow's row is not listed as « would search »."""
    from personalscraper.commands.search import _run_dry

    paused = _follow(store, 11, active=False)
    live = _follow(store, 12)
    _row(store, paused, 11, 1)
    _row(store, live, 12, 1)
    config = MagicMock()
    config.acquire = AcquireConfig()
    out = io.StringIO()

    _run_dry(
        SimpleNamespace(store=store),  # type: ignore[arg-type]
        config,
        Console(file=out, width=300),
        _service(store, _orchestrator()),
        limit=None,
    )

    text = out.getvalue()
    assert "tvdb_id=12" in text
    assert "tvdb_id=11" not in text


# --- a removed follow (k9 P17b) -----------------------------------------------


def _closed_row(store: ConcreteAcquireStore, fid: int, tvdb_id: int, status: str = "done") -> int:
    """Insert an episode row already closed (its torrent landed), under a follow.

    Args:
        store: The acquire store.
        fid: The owning follow's rowid.
        tvdb_id: The row's TVDB id.
        status: The closed status.

    Returns:
        The row's rowid.
    """
    return store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=tvdb_id),
            kind="episode",
            status=status,  # type: ignore[arg-type]
            enqueued_at=_ENQUEUED_AT,
            followed_id=fid,
            season=1,
            episode=9,
        )
    )


def test_removing_a_follow_keeps_its_closed_rows_under_it_and_marks_it_removed(store: ConcreteAcquireStore) -> None:
    """The queued rows go, the closed one keeps its follow, which stays as a removed row (no orphan)."""
    fid = _follow(store, 11)
    queued = _row(store, fid, 11, 1)
    closed = _closed_row(store, fid, 11)

    store.follow.delete(fid)

    assert store.wanted.get(queued) is None
    kept = store.wanted.get(closed)
    assert kept is not None and kept.followed_id == fid
    removed = store.follow.get(fid)
    assert removed is not None and removed.removed_at is not None and removed.active is False


def test_removing_a_follow_with_no_closed_row_deletes_it(store: ConcreteAcquireStore) -> None:
    """Nothing is left to keep a follow for: it goes, as before."""
    fid = _follow(store, 11)
    _row(store, fid, 11, 1)

    store.follow.delete(fid)

    assert store.follow.get(fid) is None


def test_a_removed_follow_is_not_listed_as_followed(store: ConcreteAcquireStore) -> None:
    """The lists a pass or a card reads leave a removed follow out; ``list_all`` (titles by id) keeps it."""
    kept = _follow(store, 12)
    gone = _follow(store, 11)
    _closed_row(store, gone, 11)

    store.follow.delete(gone)

    assert [f.id for f in store.follow.list_active()] == [kept]
    assert store.follow.list_requests() == []
    assert [f.id for f in store.follow.list_all()] == sorted([gone, kept])


def test_the_passes_pick_no_row_of_a_removed_follow(store: ConcreteAcquireStore) -> None:
    """A removed follow whose rows were left open (an app removal keeps them) is neither searched nor grabbed."""
    fid = _follow(store, 11)
    pending = _row(store, fid, 11, 1)
    available = _row(store, fid, 11, 2, status="available")
    remove_follow_row(store, fid, now=_PINNED_NOW)
    orch = _orchestrator()

    searched = _service(store, orch).run_search()
    grabbed = _service(store, orch).run()

    orch.search.assert_not_called()
    orch.grab.assert_not_called()
    assert (searched.skipped, grabbed.skipped) == (1, 1)
    assert (_status(store, pending), _status(store, available)) == ("pending", "available")


def test_the_pass_logs_a_removed_follows_skip_at_debug_not_info(
    store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
) -> None:
    """A removed follow's skipped row is debug noise: no INFO line each pass (a paused follow keeps INFO)."""
    fid = _follow(store, 11)
    _row(store, fid, 11, 1)
    remove_follow_row(store, fid, now=_PINNED_NOW)
    orch = _orchestrator()

    with caplog.at_level(logging.DEBUG):
        _service(store, orch).run_search()

    skipped = [r for r in caplog.records if "acquire.service.follow_paused_skip" in r.getMessage()]
    assert len(skipped) == 1
    assert skipped[0].levelno == logging.DEBUG


def test_the_follow_a_row_belongs_to_is_never_deleted_under_it(store: ConcreteAcquireStore) -> None:
    """The foreign key refuses what ``delete`` no longer does: a hard delete under a closed row."""
    import sqlite3

    fid = _follow(store, 11)
    _closed_row(store, fid, 11)

    with pytest.raises(sqlite3.IntegrityError):
        store._ensure_open().execute("DELETE FROM followed_series WHERE id = ?", (fid,))
