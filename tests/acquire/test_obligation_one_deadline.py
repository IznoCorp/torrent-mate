"""One deadline per obligation, stored once: the card's, the dialog's and the refusal's (preprod reading, 2026-12-26).

The date an obligation is met by seed time was computed three ways: from each hourly sweep's reading of the
client's seed counter (the card and the deletion dialog), so it moved at each sweep, since an idle torrent's
counter does not run with the wall clock; and from the row's writing (the deletion's refusal). The permit
also read an unstamped row met by the wall clock since its writing, while the panel read it owed (row 976).
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.delete_authority import build_delete_authority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.obligations import (
    DEFAULT_SEED_RULE,
    binding_rule,
    deadline_of,
    judge,
    owed_now,
    sweep_obligations,
)
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.trackers.downloads import _met_by_time_at
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.event_bus import EventBus

_FLOOR_S = 259_200
_HASH = "aaaa1111aaaa"
_ECONOMIES = {"c411": TrackerEconomyConfig(target_ratio=1.0, min_seed_time=_FLOOR_S)}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp file, closed afterwards."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


class _Client:
    """A torrent client holding one torrent whose seed counter the test sets."""

    def __init__(self, seeding_time_s: int) -> None:
        """Keep the counter.

        Args:
            seeding_time_s: The torrent's seed time, as the client reports it.
        """
        self.seeding_time_s = seeding_time_s

    def get_by_hashes(self, hashes: set[str]) -> list[SimpleNamespace]:
        """Answer the one torrent when asked for it.

        Args:
            hashes: The hashes asked.

        Returns:
            The torrent, or nothing.
        """
        return (
            [
                SimpleNamespace(
                    hash=_HASH,
                    seeding_time_s=self.seeding_time_s,
                    ratio=0.0,
                    error_code=None,
                    state="uploading",
                    progress=1.0,
                    completion_on=None,
                    downloaded_bytes=None,
                    content_path=None,
                    save_path="",
                )
            ]
            if _HASH in hashes
            else []
        )


def _folder(tmp_path: Path) -> Path:
    """Make a library folder holding one file.

    Args:
        tmp_path: The test's directory.

    Returns:
        The folder.
    """
    folder = tmp_path / "library" / "Film (2020)"
    folder.mkdir(parents=True)
    (folder / "film.mkv").write_bytes(b"x")
    return folder


def _add(store: ConcreteAcquireStore, folder: Path, added_at: int) -> None:
    """Write an open obligation filed under *folder*.

    Args:
        store: The store.
        folder: The folder its medium is filed in.
        added_at: When it was written.
    """
    store.seed.add(
        SeedObligation(
            info_hash=_HASH,
            source_tracker="c411",
            min_seed_time_s=_FLOOR_S,
            min_ratio=1.0,
            added_at=added_at,
            dispatched_path=str(folder / "film.mkv"),
        )
    )


def _sweep(store: ConcreteAcquireStore, client: _Client, now: int) -> None:
    """Run one sweep at *now*.

    Args:
        store: The store.
        client: The client.
        now: The pass's instant.
    """
    sweep_obligations(
        store,  # type: ignore[arg-type]
        client,  # type: ignore[arg-type]
        now=now,
        rule=DEFAULT_SEED_RULE,
        event_bus=EventBus(),
        confirm_absent_after_s=1800,
        scope=None,
        economies=_ECONOMIES,
    )


def _row(store: ConcreteAcquireStore) -> SeedObligation:
    """Read the one obligation back.

    Args:
        store: The store.

    Returns:
        The row.
    """
    (row,) = store.seed.list_unreleased()
    return row


def test_the_deadline_does_not_move_when_the_seed_counter_runs_unevenly(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The counter gains 4 164 s in an hour, as read on the preprod: the date said is the first sweep's."""
    folder = _folder(tmp_path)
    now = int(time.time())
    _add(store, folder, added_at=now - 90_000)
    _sweep(store, _Client(80_000), now - 3_600)
    first = deadline_of(_row(store), _FLOOR_S)

    _sweep(store, _Client(84_164), now)

    row = _row(store)
    assert first == now - 3_600 - 80_000 + _FLOOR_S
    assert deadline_of(row, _FLOOR_S) == first
    # The card, read with the client's live counter a minute later, says the same date.
    assert _met_by_time_at(row, _FLOOR_S, 84_300, now + 60) == first


def test_the_refusal_names_the_date_the_card_serves(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A refused deletion's « owed until » is the stored deadline, not the row's writing plus its seed time."""
    folder = _folder(tmp_path)
    now = int(time.time())
    _add(store, folder, added_at=now - 90_000)
    _sweep(store, _Client(80_000), now)
    row = _row(store)

    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)

    assert decision is not ALLOW
    assert decision.owed_until == _met_by_time_at(row, _FLOOR_S, 80_000, now)  # type: ignore[union-attr]
    assert decision.owed_until != row.added_at + _FLOOR_S  # type: ignore[union-attr]


def test_the_permit_never_frees_by_the_wall_clock_a_row_the_sweep_reads_owed(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Written four days ago, seeded one: the panel's judge and the permit's both say owed (row 976)."""
    folder = _folder(tmp_path)
    now = int(time.time())
    _add(store, folder, added_at=now - 4 * 86_400)
    _sweep(store, _Client(86_400), now)
    row = _row(store)

    panel = judge(row, _ECONOMIES)
    permit = judge(row, _ECONOMIES, now=now)
    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)

    assert (panel.met, permit.met) == (False, False)
    assert decision is not ALLOW


def test_a_deadline_gone_by_with_the_row_still_owed_is_written_again(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """A torrent paused for a day: once its stored date has passed unmet, the next sweep dates it again."""
    folder = _folder(tmp_path)
    now = int(time.time())
    _add(store, folder, added_at=now - 400_000)
    _sweep(store, _Client(200_000), now - 100_000)
    stale = deadline_of(_row(store), _FLOOR_S)

    _sweep(store, _Client(210_000), now)

    row = _row(store)
    assert stale is not None and stale < now
    assert deadline_of(row, binding_rule(row, _ECONOMIES).binding.min_seed_time_s) == now + _FLOOR_S - 210_000


def test_a_row_no_sweep_read_is_dated_by_the_wall_clock_that_judges_it(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Never read by a sweep: the permit judges it on its writing, and the refusal dates it there."""
    folder = _folder(tmp_path)
    now = int(time.time())
    _add(store, folder, added_at=now - 1_000)

    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)

    assert decision is not ALLOW
    assert decision.owed_until == now - 1_000 + _FLOOR_S  # type: ignore[union-attr]


def test_a_row_whose_torrent_left_the_client_waits_for_the_sweep_with_no_date(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Row 976: read seeding once, then gone from the client: no wall clock frees it, and no date is named.

    The permit freed its files on the wall clock while Trackers said the row owed. The sweep settles the row
    once the absence is confirmed; until then it is owed for the permit and the panel alike. The settlement
    still reads the wall clock (``owed_now``): a row past its floor is released, never stamped broken.
    """
    folder = _folder(tmp_path)
    now = int(time.time())
    _add(store, folder, added_at=now - 90_000)
    _sweep(store, _Client(40_000), now - 3_600)
    gone = dataclasses.replace(_row(store), absent_since=now)

    said = deadline_of(gone, _FLOOR_S)

    assert gone.seeding_since is not None and gone.seeding_since > gone.added_at
    assert said is None
    past_floor = gone.added_at + _FLOOR_S
    assert judge(gone, _ECONOMIES, now=past_floor).met is False
    assert judge(gone, _ECONOMIES).met is False  # what Trackers reads: the same answer
    assert owed_now(gone, _ECONOMIES, past_floor) is False  # settled met by the sweep: released, not broken
    assert owed_now(gone, _ECONOMIES, past_floor - 1) is True
