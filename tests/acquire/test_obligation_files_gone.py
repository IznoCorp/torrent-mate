"""What the sweep makes of a torrent whose files left the disk, one test per row of the judgement's table.

The torrent comes from the real qBittorrent mapper (state ``missingFiles``), the store is a real ``acquire.db``
on ``tmp_path``, and the files are real files: what is judged is what production reads.
"""

from __future__ import annotations

import itertools
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from qbittorrentapi import TorrentDictionary

from personalscraper.acquire import lost_files
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import (
    LostSeedMoved,
    SeedObligationBreached,
    SeedObligationReleased,
    SeedObligationSatisfied,
)
from personalscraper.acquire.lost_files import Loss, LossMarks
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, ObligationSweepReport, sweep_obligations
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.torrent.qbittorrent import _torrent_item
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.event_bus import Event, EventBus

HASH = "ab" * 20
FLOOR_S = 259_200
NOW = 1_800_000_000
CONFIRM_S = 1800
ECONOMIES = {"c411": TrackerEconomyConfig(target_ratio=1.0, min_seed_time=FLOOR_S)}


class _Client:
    """A client holding one torrent, mapped as the qBittorrent client maps it."""

    def __init__(self, file: Path) -> None:
        """Hold the torrent of *file*, seeding for an hour.

        Args:
            file: Its one file.
        """
        self.file = file
        self.state = "stalledUP"
        self.seeding_time = 3600
        self.progress = 1.0
        self.listed = True
        self.answers = True

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Answer the torrent, as qBittorrent's listing gives it.

        Args:
            hashes: The hashes asked.

        Returns:
            The torrent; nothing while it is not listed.

        Raises:
            ConnectionError: The client does not answer.
        """
        if not self.answers:
            raise ConnectionError("the client did not answer")
        if not self.listed:
            return []
        raw = TorrentDictionary(
            {
                "hash": HASH,
                "name": self.file.name,
                "size": 7,
                "total_size": 7,
                "progress": self.progress,
                "state": self.state,
                "content_path": str(self.file),
                "save_path": str(self.file.parent),
                "category": "",
                "tags": "",
                "added_on": NOW - 7200,
                "ratio": 0.2,
                "completion_on": NOW - 3600 if self.progress >= 1.0 else -1,
                "seeding_time": self.seeding_time,
            },
            client=None,  # type: ignore[arg-type]
        )
        return [item for item in [_torrent_item(raw)] if item.hash in hashes]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store holding one obligation of 72 h.

    Args:
        tmp_path: The test's directory.

    Yields:
        The store.
    """
    held = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    held.seed.add(
        SeedObligation(
            info_hash=HASH, source_tracker="c411", min_seed_time_s=FLOOR_S, min_ratio=1.0, added_at=NOW - 7200
        )
    )
    try:
        yield held
    finally:
        held.close()


@pytest.fixture
def client(tmp_path: Path) -> _Client:
    """A client seeding a file that is there.

    Args:
        tmp_path: The test's directory.

    Returns:
        The client.
    """
    folder = tmp_path / "downloads"
    folder.mkdir()
    file = folder / "Film.2020.mkv"
    file.write_bytes(b"content")
    return _Client(file)


def _pass(store: ConcreteAcquireStore, client: _Client, at: int) -> tuple[ObligationSweepReport, list[Event]]:
    """Run one sweep.

    Args:
        store: The store.
        client: The client.
        at: The pass's time.

    Returns:
        Its report, and the events it said.
    """
    bus, said = EventBus(), []
    for kind in (SeedObligationBreached, SeedObligationReleased, SeedObligationSatisfied, LostSeedMoved):
        bus.subscribe(kind, said.append)
    report = sweep_obligations(
        store,
        client,
        now=at,
        rule=DEFAULT_SEED_RULE,
        event_bus=bus,
        confirm_absent_after_s=CONFIRM_S,
        scope=None,
        economies=ECONOMIES,
    )
    assert report.client_error is not client.answers
    return report, said


def _row(store: ConcreteAcquireStore) -> SeedObligation:
    """The one obligation, never released here, and never both broken and met.

    Args:
        store: The store.

    Returns:
        The row.
    """
    (row,) = store.seed.list_unreleased()
    assert row.breached_at is None or row.satisfied_at is None, "a row is broken or met, never both"
    return row


def _stage(store: ConcreteAcquireStore) -> Loss:
    """Where the loss of its files stands.

    Args:
        store: The store.

    Returns:
        The stage, checked against the breach the row holds.
    """
    row = _row(store)
    stage = LossMarks(store).stage_of(row)
    assert (row.breached_at is not None) is (stage in (Loss.BROKEN, Loss.BACK))
    return stage


def _bring_to(store: ConcreteAcquireStore, client: _Client, stage: Loss) -> None:
    """Bring the obligation to a stage through the passes that lead there; the next one runs at ``LATER``.

    Args:
        store: The store.
        client: The client.
        stage: The stage.
    """
    if stage is not Loss.NONE:
        client.file.unlink()
        client.state = "missingFiles"
        _pass(store, client, NOW)
    if stage in (Loss.BROKEN, Loss.BACK):
        _pass(store, client, NOW + CONFIRM_S)
    if stage is Loss.BACK:
        client.file.write_bytes(b"content")
        _pass(store, client, NOW + CONFIRM_S + 60)
    assert _stage(store) is stage


LATER = NOW + 2 * CONFIRM_S
NONE, DOUBTED, BROKEN, BACK = Loss.NONE, Loss.DOUBTED, Loss.BROKEN, Loss.BACK
#: What each pair of answers leaves of the stages none, doubted (the delay over), broken and back, in that order.
KEPT = (NONE, DOUBTED, BROKEN, BACK)
WITHOUT_FILES = (DOUBTED, BROKEN, BROKEN, BROKEN)
WITH_FILES = (NONE, NONE, BACK, BACK)
TABLE = {
    ("missingFiles", "there"): WITH_FILES,
    ("missingFiles", "absent"): WITHOUT_FILES,
    ("missingFiles", "unknown"): KEPT,
    ("stoppedUP", "there"): WITH_FILES,
    ("stoppedUP", "absent"): WITHOUT_FILES,
    ("stoppedUP", "unknown"): KEPT,
    ("stalledUP", "there"): (NONE, NONE, NONE, NONE),
    ("stalledUP", "absent"): WITHOUT_FILES,
    ("stalledUP", "unknown"): KEPT,
    ("not listed", "there"): KEPT,
    ("not listed", "absent"): KEPT,
    ("not listed", "unknown"): KEPT,
    ("no answer", "there"): KEPT,
    ("no answer", "absent"): KEPT,
    ("no answer", "unknown"): KEPT,
}
#: What a pass says when it moves a row from one stage to another; every other move is silent.
SAID = {
    (DOUBTED, BROKEN): (SeedObligationBreached, None),
    (BROKEN, BACK): (LostSeedMoved, "back"),
    (BACK, BROKEN): (LostSeedMoved, "gone"),
    (BROKEN, NONE): (LostSeedMoved, "seeding"),
    (BACK, NONE): (LostSeedMoved, "seeding"),
}
ROWS = [
    pytest.param(state, disk, before, after, id=f"{state}-{disk}-{before.value}")
    for (state, disk), afters in TABLE.items()
    for before, after in zip(KEPT, afters, strict=True)
]


@pytest.mark.parametrize(("state", "disk", "before", "after"), ROWS)
def test_each_row_of_the_judgement(
    store: ConcreteAcquireStore,
    client: _Client,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    disk: str,
    before: Loss,
    after: Loss,
) -> None:
    """The stage a pass leaves, what it says and what it counts, for each answer of the client and of the disk."""
    _bring_to(store, client, before)
    client.listed, client.answers = state != "not listed", state != "no answer"
    if client.listed and client.answers:
        client.state = state
    if disk == "there":
        client.file.write_bytes(b"content")
    else:
        client.file.unlink(missing_ok=True)
    if disk == "unknown":
        monkeypatch.setattr(lost_files, "names_a_volume", lambda _path: True)
        monkeypatch.setattr(lost_files, "is_mounted", lambda _path: False)

    report, said = _pass(store, client, LATER)

    assert _stage(store) is after
    expected = SAID.get((before, after))
    assert [(type(one), getattr(one, "files", None)) for one in said] == ([] if expected is None else [expected])
    unread = disk == "unknown" if client.listed else before is not NONE
    assert report.files_unknown == int(unread and client.answers)


def test_the_loss_is_confirmed_by_a_reading_a_whole_delay_later(store: ConcreteAcquireStore, client: _Client) -> None:
    """One second short of the delay the row is only doubted; at the delay it is broken, dated from that pass."""
    _bring_to(store, client, DOUBTED)

    assert _pass(store, client, NOW + CONFIRM_S - 1)[1] == []
    assert _stage(store) is DOUBTED

    (said,) = _pass(store, client, NOW + CONFIRM_S)[1]
    assert isinstance(said, SeedObligationBreached)
    assert (said.info_hash, said.source_tracker, said.cause) == (HASH, "c411", "filesGone")
    assert _row(store).breached_at == NOW + CONFIRM_S


def test_files_seen_again_restart_the_delay(store: ConcreteAcquireStore, client: _Client) -> None:
    """Gone, back, gone again: the delay runs from the second loss."""
    _bring_to(store, client, DOUBTED)
    client.file.write_bytes(b"content")
    _pass(store, client, NOW + 600)
    client.file.unlink()

    _pass(store, client, NOW + CONFIRM_S)

    assert _stage(store) is DOUBTED


@pytest.mark.parametrize("state", ["checkingUP", "checkingResumeData", "error", "stoppedUP", "moving", "unknown"])
def test_no_state_of_the_client_withdraws_a_breach(store: ConcreteAcquireStore, client: _Client, state: str) -> None:
    """A torrent checked, stopped, moved or in error while its files are absent stays broken."""
    _bring_to(store, client, BROKEN)
    client.state = state

    _pass(store, client, LATER)

    assert _stage(store) is BROKEN


def test_a_listing_refused_is_unknown(
    store: ConcreteAcquireStore, client: _Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A save folder that cannot be read says nothing of the files: the breach stays."""
    _bring_to(store, client, BROKEN)
    listing = os.listdir

    def refused(path: str | os.PathLike[str] = ".") -> list[str]:
        if Path(path) == client.file.parent:
            raise PermissionError(1, "refused")
        return listing(path)

    monkeypatch.setattr(os, "listdir", refused)
    report, said = _pass(store, client, LATER)

    assert _stage(store) is BROKEN
    assert (report.files_unknown, said) == (1, [])


def test_a_save_folder_gone_is_counted_unknown(store: ConcreteAcquireStore, client: _Client) -> None:
    """The whole save folder deleted: nothing lists the files' absence, and the pass says it does not know."""
    client.file.unlink()
    client.file.parent.rmdir()
    client.state = "missingFiles"

    assert [_pass(store, client, at)[0].files_unknown for at in (NOW, NOW + CONFIRM_S)] == [1, 1]
    assert _stage(store) is NONE


def test_a_pass_without_the_torrent_leaves_a_breach_that_can_still_be_withdrawn(
    store: ConcreteAcquireStore, client: _Client
) -> None:
    """QBittorrent restarts: the card stays through the pass, and goes once the files are back and seeded."""
    _bring_to(store, client, BROKEN)
    client.listed = False
    _pass(store, client, LATER)
    assert _stage(store) is BROKEN

    client.listed, client.state = True, "stalledUP"
    client.file.write_bytes(b"content")
    _pass(store, client, LATER + 60)

    assert _stage(store) is NONE


def test_a_threshold_reached_while_the_files_are_back_is_met_once_seeded(
    store: ConcreteAcquireStore, client: _Client
) -> None:
    """Broken as long as nothing seeds, then withdrawn, then met at the next pass: one state at a time."""
    _bring_to(store, client, BACK)
    client.seeding_time = FLOOR_S + 7200
    _pass(store, client, LATER)
    assert (_stage(store), _row(store).satisfied_at) == (BACK, None)

    client.state = "stalledUP"
    said = _pass(store, client, LATER + 60)[1]
    assert [type(one) for one in said] == [LostSeedMoved]

    said = _pass(store, client, LATER + 120)[1]
    assert [type(one) for one in said] == [SeedObligationSatisfied]
    row = _row(store)
    assert (row.breached_at, row.satisfied_at) == (None, LATER + 120)


def test_a_breach_withdrawn_is_met_by_the_rule_in_force_and_not_by_the_one_recorded(
    store: ConcreteAcquireStore, client: _Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """72 h hardened to 144 h, 74 h seeded, files lost then put back and seeded: it is still owed."""
    economy = TrackerEconomyConfig(target_ratio=1.0, min_seed_time=2 * FLOOR_S)
    monkeypatch.setitem(ECONOMIES, "c411", economy)
    client.seeding_time = FLOOR_S + 7200
    _bring_to(store, client, BROKEN)

    client.file.write_bytes(b"content")
    client.state = "stalledUP"
    for at in (LATER, LATER + 60):
        said = _pass(store, client, at)[1]
        assert SeedObligationSatisfied not in [type(one) for one in said]

    assert (_stage(store), _row(store).satisfied_at) == (NONE, None)


@pytest.mark.parametrize("hardened_at", [NOW, NOW + CONFIRM_S, LATER])
def test_a_rule_hardened_since_never_leaves_a_row_broken_and_met(
    store: ConcreteAcquireStore, client: _Client, monkeypatch: pytest.MonkeyPatch, hardened_at: int
) -> None:
    """The tracker doubles its seed time before, during or after the loss: ``_row`` refuses the double state."""
    client.seeding_time = FLOOR_S + 7200
    client.file.unlink()
    client.state = "missingFiles"
    for at in (NOW, NOW + CONFIRM_S, LATER, LATER + 60):
        if at == hardened_at:
            economy = TrackerEconomyConfig(target_ratio=1.0, min_seed_time=2 * FLOOR_S)
            monkeypatch.setitem(ECONOMIES, "c411", economy)
        _pass(store, client, at)
        _row(store)


def test_a_download_never_completed_owes_no_seeding(store: ConcreteAcquireStore, client: _Client) -> None:
    """Its files gone before it completed: nothing is doubted, nothing is broken."""
    client.progress, client.seeding_time = 0.4, 0
    client.file.unlink()
    client.state = "missingFiles"

    for at in (NOW, NOW + CONFIRM_S):
        _pass(store, client, at)
        assert _stage(store) is NONE


def test_an_obligation_already_met_is_not_broken(store: ConcreteAcquireStore, client: _Client) -> None:
    """Seeded past its floor, then its files deleted: it owes nothing."""
    client.seeding_time = FLOOR_S
    client.file.unlink()
    client.state = "missingFiles"

    for at in (NOW, NOW + CONFIRM_S):
        _pass(store, client, at)
    assert (_stage(store), _row(store).satisfied_at) == (NONE, NOW)


def test_a_breach_of_another_cause_is_never_withdrawn(store: ConcreteAcquireStore, client: _Client) -> None:
    """A row broken otherwise, its files then lost, put back and seeded: the breach and its date stay."""
    row_id = _row(store).id
    assert row_id is not None
    store.seed.mark_breached(row_id, NOW - 60)
    client.file.unlink()
    client.state = "missingFiles"
    for at in (NOW, NOW + CONFIRM_S):
        assert _pass(store, client, at)[1] == []

    client.file.write_bytes(b"content")
    client.state = "stalledUP"
    assert _pass(store, client, LATER)[1] == []

    assert _row(store).breached_at == NOW - 60


def test_a_torrent_confirmed_gone_takes_its_marks_with_it(store: ConcreteAcquireStore, client: _Client) -> None:
    """Broken, then removed from the client: the row is released still broken, and no mark is left behind."""
    _bring_to(store, client, BROKEN)
    client.listed = False
    for at in (LATER, LATER + CONFIRM_S, LATER + 2 * CONFIRM_S):
        _pass(store, client, at)

    (record,) = store.seed.list_records()
    assert record.obligation.breached_at == NOW + CONFIRM_S
    assert record.obligation.released_at == LATER + CONFIRM_S
    prefixes = (lost_files.DOUBTED_MARK, lost_files.BROKEN_MARK, lost_files.BACK_MARK)
    assert list(itertools.chain.from_iterable(store.watch.get_marks(prefix) for prefix in prefixes)) == []
