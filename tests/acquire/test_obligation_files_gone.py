"""The sweep's reading of files deleted by hand while their torrent stays in qBittorrent.

The torrent comes from the real qBittorrent mapper (state ``missingFiles``), the store is a real ``acquire.db``
on ``tmp_path``, and the files are real files: what is judged is what production reads.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from qbittorrentapi import TorrentDictionary

from personalscraper.acquire import obligations
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import SeedObligationBreached, SeedObligationReleased
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, sweep_obligations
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

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Answer the torrent, as qBittorrent's listing gives it.

        Args:
            hashes: The hashes asked.

        Returns:
            The torrent.
        """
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


def _sweep(store: ConcreteAcquireStore, client: _Client, at: int) -> list[Event]:
    """Run one sweep, and return the breaches and releases it said.

    Args:
        store: The store.
        client: The client.
        at: The pass's time.

    Returns:
        The events.
    """
    bus, said = EventBus(), []
    bus.subscribe(SeedObligationBreached, said.append)
    bus.subscribe(SeedObligationReleased, said.append)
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
    assert not report.client_error, "the pass read nothing, so it proves nothing"
    return said


def _breached_at(store: ConcreteAcquireStore) -> int | None:
    """When the obligation was stamped broken, ``None`` when it is not; it is never released here.

    Args:
        store: The store.

    Returns:
        The stamp.
    """
    (row,) = store.seed.list_unreleased()
    return row.breached_at


def _files_deleted(client: _Client) -> None:
    """Delete the file by hand; qBittorrent says so at its next look.

    Args:
        client: The client.
    """
    client.file.unlink()
    client.state = "missingFiles"


def test_files_deleted_by_hand_break_the_obligation_once_confirmed(
    store: ConcreteAcquireStore, client: _Client
) -> None:
    """Two readings the confirmation delay apart: broken, announced once, the row and the torrent left as they are."""
    assert _sweep(store, client, NOW) == []
    _files_deleted(client)

    assert _sweep(store, client, NOW + 3600) == []
    assert _breached_at(store) is None

    (said,) = _sweep(store, client, NOW + 3600 + CONFIRM_S)
    assert isinstance(said, SeedObligationBreached)
    assert (said.info_hash, said.source_tracker) == (HASH, "c411")
    assert _breached_at(store) == NOW + 3600 + CONFIRM_S

    assert _sweep(store, client, NOW + 90_000) == []


def test_an_unmounted_volume_is_not_a_deletion(
    store: ConcreteAcquireStore, client: _Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The download folder on a volume that is not mounted: nothing is known of the files, nothing is stamped."""
    _files_deleted(client)
    monkeypatch.setattr(obligations, "names_a_volume", lambda _path: True)
    monkeypatch.setattr(obligations, "is_mounted", lambda _path: False)

    for at in (NOW, NOW + CONFIRM_S, NOW + 90_000):
        assert _sweep(store, client, at) == []
    assert _breached_at(store) is None


def test_files_there_are_not_gone_whatever_the_client_says(store: ConcreteAcquireStore, client: _Client) -> None:
    """A disk back after a restart leaves ``missingFiles`` until the client looks again: the files are there."""
    client.state = "missingFiles"

    for at in (NOW, NOW + CONFIRM_S):
        assert _sweep(store, client, at) == []
    assert _breached_at(store) is None


def test_a_download_never_completed_owes_no_seeding(store: ConcreteAcquireStore, client: _Client) -> None:
    """Its files gone before it completed: no obligation is broken."""
    client.progress, client.seeding_time = 0.4, 0
    _files_deleted(client)

    for at in (NOW, NOW + CONFIRM_S):
        assert _sweep(store, client, at) == []
    assert _breached_at(store) is None


def test_an_obligation_already_met_is_not_broken(store: ConcreteAcquireStore, client: _Client) -> None:
    """Seeded past its floor, then its files deleted: it owes nothing."""
    client.seeding_time = FLOOR_S
    _files_deleted(client)

    for at in (NOW, NOW + CONFIRM_S):
        assert _sweep(store, client, at) == []
    assert _breached_at(store) is None


def test_files_put_back_make_the_obligation_run_again(store: ConcreteAcquireStore, client: _Client) -> None:
    """The torrent seeds again: the row is owed again, so nothing reads it as an obligation done."""
    _files_deleted(client)
    _sweep(store, client, NOW)
    _sweep(store, client, NOW + CONFIRM_S)
    assert _breached_at(store) is not None

    client.file.write_bytes(b"content")
    client.state = "stalledUP"
    _sweep(store, client, NOW + CONFIRM_S + 3600)

    assert _breached_at(store) is None


def test_a_reading_with_the_files_there_restarts_the_delay(store: ConcreteAcquireStore, client: _Client) -> None:
    """Gone, back, gone again: the delay runs from the second loss."""
    _files_deleted(client)
    _sweep(store, client, NOW)
    client.file.write_bytes(b"content")
    client.state = "stalledUP"
    _sweep(store, client, NOW + 600)
    _files_deleted(client)

    assert _sweep(store, client, NOW + CONFIRM_S) == []
    assert _breached_at(store) is None


def test_a_breach_of_another_cause_is_never_withdrawn(store: ConcreteAcquireStore, client: _Client) -> None:
    """A row a dispatch broke, its files then lost and put back: the breach and its date stay."""
    (row,) = store.seed.list_unreleased()
    assert row.id is not None
    store.seed.mark_breached(row.id, NOW - 60)
    _files_deleted(client)
    for at in (NOW, NOW + CONFIRM_S):
        assert _sweep(store, client, at) == []

    client.file.write_bytes(b"content")
    client.state = "stalledUP"
    _sweep(store, client, NOW + CONFIRM_S + 3600)

    assert _breached_at(store) == NOW - 60
