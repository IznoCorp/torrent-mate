"""K5 P13 — ``DownloadRemoval.remove``: « Retirer de qBittorrent » (DESIGN § 2.6, E6).

Fake client, real acquire store over a tmp ``acquire.db``, a real event bus. The journal is
captured at the ``record_destruction`` seam: its own behaviour is tested with the journal.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import SeedObligationReleased, TorrentRemoved
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.errors import AppNotFound
from personalscraper.app.trackers import removal as removal_module
from personalscraper.app.trackers.removal import DownloadNotFound, DownloadRemoval, Removal
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.tags import SEED_PURE

_NOW = 1_800_000_000
_LIBRARY = Path("/Volumes/Library")
_DOWNLOADS = Path("/Volumes/Downloads")
_HASH_A = "a" * 40
_HASH_B = "b" * 40
_HASH_C = "c" * 40
_FLOOR_S = 259_200


class FakeClient:
    """A torrent client holding fixed entries and recording every ``delete``."""

    def __init__(self, items: list[TorrentItem]) -> None:
        """Store the entries the client holds.

        Args:
            items: The torrents the client holds.
        """
        self.items = list(items)
        self.deletes: list[tuple[str, bool]] = []

    def get_all_hashes(self) -> set[str]:
        """Return every hash the client holds."""
        return {item.hash for item in self.items}

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the held entries among *hashes*."""
        return [item for item in self.items if item.hash in hashes]

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Record the call and drop the entry."""
        self.deletes.append((hash, delete_files))
        self.items = [item for item in self.items if item.hash != hash]


def _item(
    info_hash: str, content_path: Path | None, *, tags: list[str] | None = None, save_path: str = ""
) -> TorrentItem:
    """Build a client entry.

    Args:
        info_hash: The entry's hash.
        content_path: Where its content sits.
        tags: The client tags.
        save_path: The entry's save directory.

    Returns:
        The torrent.
    """
    return TorrentItem(
        hash=info_hash,
        name=f"release-{info_hash[:4]}",
        size_bytes=1,
        progress=1.0,
        state="uploading",
        content_path=content_path,
        tags=tags or [],
        save_path=save_path,
    )


def _config() -> Config:
    """Build a Config with one library disk and the trackers ``c411`` and ``tr4ker``.

    Returns:
        A Config holding only what the removal reads.
    """
    return Config.model_construct(
        disks=[DiskConfig(id="disk_a", path=_LIBRARY, categories=["movies"])],
        tracker=TrackerConfig(
            providers={
                "c411": TrackerProviderConfig(
                    enabled=True, economy=TrackerEconomyConfig(target_ratio=1.0, min_seed_time=_FLOOR_S)
                ),
                "tr4ker": TrackerProviderConfig(enabled=True),
            }
        ),
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real lazy acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def journal(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Capture what the removal journals instead of writing a ``library.db``.

    Returns:
        The captured ``record_destruction`` calls, in order.
    """
    calls: list[dict[str, object]] = []

    def _capture(db_path: Path, *, op: str, path: Path | str, actor: str, **rest: object) -> None:
        calls.append({"db_path": db_path, "op": op, "path": str(path), "actor": actor, **rest})

    monkeypatch.setattr(removal_module, "record_destruction", _capture)
    return calls


@pytest.fixture
def events() -> tuple[EventBus, list[Event]]:
    """Return a bus and the list collecting every ``TorrentRemoved`` it carries."""
    bus = EventBus()
    seen: list[Event] = []
    bus.subscribe(TorrentRemoved, seen.append)
    return bus, seen


def _obligation(store: ConcreteAcquireStore, info_hash: str, tracker: str = "c411") -> int:
    """Insert an open obligation and return its id.

    Args:
        store: The acquire store.
        info_hash: The torrent's hash.
        tracker: The tracker that owes it.

    Returns:
        The row id.
    """
    return store.seed.add(
        SeedObligation(
            info_hash=info_hash, source_tracker=tracker, min_seed_time_s=_FLOOR_S, min_ratio=1.0, added_at=_NOW - 100
        )
    )


def _removal(client: FakeClient, store: ConcreteAcquireStore, bus: EventBus, tmp_path: Path) -> DownloadRemoval:
    """Build the service over the fakes.

    Args:
        client: The fake client.
        store: The acquire store.
        bus: The event bus.
        tmp_path: A scratch directory standing for the library index's folder.

    Returns:
        The service, its clock fixed.
    """
    return DownloadRemoval(_config(), client, store, bus, library_db=tmp_path / "library.db", clock=lambda: _NOW)


def _released(store: ConcreteAcquireStore, obligation_id: int) -> tuple[int | None, str | None, int | None]:
    """Read ``released_at``, ``released_by`` and ``breached_at`` of one obligation.

    Args:
        store: The acquire store.
        obligation_id: The row id.

    Returns:
        The three columns.
    """
    row = store.seed._conn.execute(  # noqa: SLF001 — the assertion reads the row itself
        "SELECT released_at, released_by, breached_at FROM seed_obligation WHERE id = ?", (obligation_id,)
    ).fetchone()
    return row[0], row[1], row[2]


def test_a_cross_seed_sibling_leaves_with_the_entry(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Every entry with the same ``content_path`` goes; an entry on other files stays."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient(
        [
            _item(_HASH_A, shared, tags=["c411"]),
            _item(_HASH_B, shared, tags=[SEED_PURE]),
            _item(_HASH_C, _DOWNLOADS / "Other.Release"),
        ]
    )
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert isinstance(result, Removal)
    assert sorted(result.removed) == [_HASH_A, _HASH_B]
    assert sorted(hash_ for hash_, _ in client.deletes) == [_HASH_A, _HASH_B]
    assert [item.hash for item in client.items] == [_HASH_C]


def test_the_shared_files_go_once_and_are_journaled_once(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """One delete carries the files, the asked entry's, last; the journal holds one row for the shared path."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient([_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=[SEED_PURE])])
    bus, _ = events

    _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_B, False), (_HASH_A, True)]
    assert len(journal) == 1
    assert journal[0]["op"] == "delete"
    assert journal[0]["path"] == str(shared)
    assert journal[0]["actor"] == "account:1"
    assert journal[0]["db_path"] == tmp_path / "library.db"


def test_delete_files_false_keeps_every_file(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Without ``deleteFiles`` no delete carries files, nothing is journaled, nothing is « kept » against the ask."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient([_item(_HASH_A, shared), _item(_HASH_B, shared)])
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert sorted(result.removed) == [_HASH_A, _HASH_B]
    assert {flag for _, flag in client.deletes} == {False}
    assert journal == []
    assert result.files_kept == ()


def test_a_sibling_under_a_library_root_keeps_its_files(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """O-14 A: an entry whose files sit on a library disk leaves with them kept, and the answer says so."""
    library_folder = _LIBRARY / "Movies" / "Film (2026)"
    client = FakeClient(
        [
            _item(_HASH_A, library_folder, tags=["c411"]),
            _item(_HASH_B, library_folder, tags=[SEED_PURE]),
            _item(_HASH_C, _DOWNLOADS / "Other.Release"),
        ]
    )
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert sorted(result.removed) == [_HASH_A, _HASH_B]
    assert sorted(result.files_kept) == [_HASH_A, _HASH_B]
    assert {flag for _, flag in client.deletes} == {False}
    assert journal == []


def test_the_guard_reads_the_save_path_and_ignores_the_case(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """A save directory on the library disk keeps the files; so does the same path in another letter case."""
    client = FakeClient(
        [
            _item(_HASH_A, _DOWNLOADS / "Elsewhere", save_path=str(_LIBRARY / "Movies")),
            _item(_HASH_B, Path("/volumes/LIBRARY/Movies/Film (2026)")),
        ]
    )
    bus, _ = events
    service = _removal(client, store, bus, tmp_path)

    first = service.remove(_HASH_A, True, "account:1")
    second = service.remove(_HASH_B, True, "account:1")

    assert first.files_kept == (_HASH_A,)
    assert second.files_kept == (_HASH_B,)
    assert {flag for _, flag in client.deletes} == {False}


def test_a_path_that_climbs_out_of_the_download_folder_into_the_library_is_kept(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """``..`` segments do not hide a library path from the guard."""
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / ".." / "Library" / "Movies" / "Film")])
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert result.files_kept == (_HASH_A,)
    assert client.deletes == [(_HASH_A, False)]


def test_an_entry_with_no_known_location_keeps_its_files(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Files that cannot be proved outside the library are not deleted."""
    client = FakeClient([_item(_HASH_A, None)])
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert result.removed == (_HASH_A,)
    assert result.files_kept == (_HASH_A,)
    assert client.deletes == [(_HASH_A, False)]


def test_each_running_obligation_is_released_removed_here_and_none_is_breached(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """The siblings' running obligations close ``removedHere`` at the gesture; ``released_on`` names their trackers."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient([_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=[SEED_PURE])])
    on_a = _obligation(store, _HASH_A, "c411")
    on_b = _obligation(store, _HASH_B, "tr4ker")
    elsewhere = _obligation(store, _HASH_C, "c411")
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert sorted(result.released_on) == ["c411", "tr4ker"]
    assert _released(store, on_a) == (_NOW, "removedHere", None)
    assert _released(store, on_b) == (_NOW, "removedHere", None)
    assert _released(store, elsewhere) == (None, None, None)


def test_an_already_released_obligation_is_untouched(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """The first release stands: its time and its reason stay, and its tracker is not in ``released_on``."""
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"])])
    earlier = _obligation(store, _HASH_A, "c411")
    store.seed.release(earlier, _NOW - 50, "goneFromClient")
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert result.released_on == ()
    assert _released(store, earlier) == (_NOW - 50, "goneFromClient", None)


def test_a_torrent_removed_event_is_emitted_for_each_entry(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """E6: one ``TorrentRemoved(removedHere)`` per entry that left, naming its tracker."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient([_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=[SEED_PURE])])
    bus, seen = events

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert sorted((e.info_hash, e.tracker, e.by) for e in seen if isinstance(e, TorrentRemoved)) == [
        (_HASH_A, "c411", "removedHere"),
        (_HASH_B, None, "removedHere"),
    ]


def test_an_unknown_hash_is_not_found_and_nothing_is_touched(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """A hash the client does not hold is a 404; no delete, no release, no event."""
    client = FakeClient([_item(_HASH_B, _DOWNLOADS / "Release")])
    pending = _obligation(store, _HASH_A)
    bus, seen = events

    with pytest.raises(DownloadNotFound) as raised:
        _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert isinstance(raised.value, AppNotFound)
    assert client.deletes == []
    assert _released(store, pending) == (None, None, None)
    assert seen == []


def test_the_hash_is_matched_in_lower_case(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """The client's hashes are lower-case: an upper-case ask finds its entry."""
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release")])
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A.upper(), False, "account:1")

    assert result.removed == (_HASH_A,)


def test_a_seed_obligation_released_event_is_emitted_for_each_obligation_released(
    store: ConcreteAcquireStore,
    journal: list[dict[str, object]],
    tmp_path: Path,
) -> None:
    """The release is told (``obligation.released``): one event per obligation released, once stored."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient([_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=[SEED_PURE])])
    _obligation(store, _HASH_A, "c411")
    _obligation(store, _HASH_B, "tr4ker")
    earlier = _obligation(store, _HASH_B, "c411")
    store.seed.release(earlier, _NOW - 50, "goneFromClient")
    bus = EventBus()
    seen: list[SeedObligationReleased] = []
    stored_at_emit: list[bool] = []

    def _on_released(event: SeedObligationReleased) -> None:
        seen.append(event)
        still_running = {(row.info_hash, row.source_tracker) for row in store.seed.list_unreleased()}
        stored_at_emit.append((event.info_hash, event.source_tracker) not in still_running)

    bus.subscribe(SeedObligationReleased, _on_released)

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert sorted((e.info_hash, e.source_tracker, e.released_by) for e in seen) == [
        (_HASH_A, "c411", "removedHere"),
        (_HASH_B, "tr4ker", "removedHere"),
    ]
    assert stored_at_emit == [True, True]
