"""K5 P13 — ``DownloadRemoval.remove``: « Retirer de qBittorrent » (DESIGN § 2.6, E6).

Fake client, real acquire store over a tmp ``acquire.db``, a real event bus, and a real migrated
``app.db`` whose ``destructive_op`` rows are read back. The guard cases run on a real tree under
``tmp_path`` (symlinks, sibling disk names, accented names).
"""

from __future__ import annotations

import sqlite3
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.acquire.domain import SeedObligation, WantedItem
from personalscraper.acquire.events import SeedObligationBreached, SeedObligationReleased, TorrentRemoved
from personalscraper.acquire.obligations import DEFAULT_CONFIRM_ABSENT_AFTER_S
from personalscraper.acquire.reconcile import ABSENT_SINCE, reconcile_wanted
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.errors import AppNotFound
from personalscraper.app.trackers.removal import DownloadNotFound, DownloadRemoval, Removal
from personalscraper.conf import sandbox_guard
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import (
    TorrentScope,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.core.app_store import APP_MIGRATIONS_DIR
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import apply_migrations
from personalscraper.core.tags import SEED_PURE
from personalscraper.indexer.destructive_journal import (
    INTENT_PREFIX,
    UNKNOWN_PREFIX,
    AppDestructionJournal,
    list_recent,
)
from tests._follows import follow_of
from tests.fixtures.torrent_scope import SCOPED_TORRENT_CONFIG, UNSCOPED_TORRENT_CONFIG
from tests.fixtures.torrent_scope import torrent as scoped_torrent

_NOW = 1_800_000_000
_LIBRARY = Path("/Volumes/Library")
_DOWNLOADS = Path("/Volumes/Downloads")
_HASH_A = "a" * 40
_HASH_B = "b" * 40
_HASH_C = "c" * 40
_FLOOR_S = 259_200

#: The files a cross-seed lists the same as its origin: siblings are entries listing these under one path.
_SAME_FILES: dict[str, list[str]] = {hash_: ["Release/e01.mkv"] for hash_ in ("a" * 40, "b" * 40, "c" * 40)}

#: Reads the rows the removal journaled in the real ``app.db``, newest first.
type Journal = Callable[[], list[dict[str, object]]]


class FakeClient:
    """A torrent client holding fixed entries, listing their files, and recording every ``delete``."""

    def __init__(self, items: list[TorrentItem], files: dict[str, list[str]] | None = None) -> None:
        """Store the entries the client holds.

        Args:
            items: The torrents the client holds.
            files: Each hash's files, as ``torrents/files`` lists them; a hash it does not hold lists none.
        """
        self.items = list(items)
        self.files = files or {}
        self.deletes: list[tuple[str, bool]] = []

    def list_files(self, info_hash: str) -> list[tuple[str, int]]:
        """Return the entry's files, each one byte; refuse an entry with none, as an unknown hash is."""
        if info_hash not in self.files:
            raise LookupError(info_hash)
        return [(name, 1) for name in self.files[info_hash]]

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


def _config(disks: list[Path] | None = None) -> Config:
    """Build a Config with library disks and the trackers ``c411`` and ``draupnirr``.

    Args:
        disks: The library disks' paths; ``None`` is the one disk ``/Volumes/Library``.

    Returns:
        A Config holding only what the removal reads.
    """
    paths = [_LIBRARY] if disks is None else disks
    return Config.model_construct(
        disks=[DiskConfig(id=f"disk_{n}", path=path, categories=["movies"]) for n, path in enumerate(paths)],
        tracker=TrackerConfig(
            providers={
                "c411": TrackerProviderConfig(
                    enabled=True, economy=TrackerEconomyConfig(target_ratio=1.0, min_seed_time=_FLOOR_S)
                ),
                "draupnirr": TrackerProviderConfig(enabled=True),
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
def journal(tmp_path: Path) -> Journal:
    """Create a migrated ``app.db`` where ``_removal`` expects it, and read its destructive journal.

    Args:
        tmp_path: The test's scratch directory.

    Returns:
        A reader of the ``destructive_op`` rows, newest first.
    """
    db_path = tmp_path / "app.db"
    conn = sqlite3.connect(str(db_path))
    apply_migrations(conn, APP_MIGRATIONS_DIR)
    conn.close()
    return lambda: list_recent(db_path)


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


def _removal(
    client: FakeClient, store: ConcreteAcquireStore, bus: EventBus, tmp_path: Path, disks: list[Path] | None = None
) -> DownloadRemoval:
    """Build the service over the fakes.

    Args:
        client: The fake client.
        store: The acquire store.
        bus: The event bus.
        tmp_path: A scratch directory standing for the library index's folder.
        disks: The library disks' paths; ``None`` is the one disk ``/Volumes/Library``.

    Returns:
        The service, its clock fixed.
    """
    return DownloadRemoval(
        _config(disks), client, store, bus, journal=AppDestructionJournal(tmp_path / "app.db"), clock=lambda: _NOW
    )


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
    journal: Journal,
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
        ],
        files=_SAME_FILES,
    )
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert isinstance(result, Removal)
    assert sorted(result.removed) == [_HASH_A, _HASH_B]
    assert sorted(hash_ for hash_, _ in client.deletes) == [_HASH_A, _HASH_B]
    assert [item.hash for item in client.items] == [_HASH_C]


def test_the_shared_files_go_once_and_are_journaled_once(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """One delete carries the files, the asked entry's, last; the journal holds one row for the shared path."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient(
        [_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=[SEED_PURE])], files=_SAME_FILES
    )
    bus, _ = events

    _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_B, False), (_HASH_A, True)]
    # The act's own row, once; the intent written before the call is its own row.
    rows = [row for row in journal() if not str(row["detail"]).startswith(INTENT_PREFIX)]
    assert [(row["op"], row["path"], row["actor"]) for row in rows] == [("delete", str(shared), "account:1")]


def test_delete_files_false_keeps_every_file(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Without ``deleteFiles`` no delete carries files, nothing is journaled, nothing is « kept » against the ask."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient([_item(_HASH_A, shared), _item(_HASH_B, shared)], files=_SAME_FILES)
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert sorted(result.removed) == [_HASH_A, _HASH_B]
    assert {flag for _, flag in client.deletes} == {False}
    assert journal() == []
    assert result.files_kept == ()


def test_a_sibling_under_a_library_root_keeps_its_files(
    store: ConcreteAcquireStore,
    journal: Journal,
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
        ],
        files=_SAME_FILES,
    )
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert sorted(result.removed) == [_HASH_A, _HASH_B]
    assert sorted(result.files_kept) == [_HASH_A, _HASH_B]
    assert {flag for _, flag in client.deletes} == {False}
    assert journal() == []


def test_the_guard_reads_the_save_path_and_ignores_the_case(
    store: ConcreteAcquireStore,
    journal: Journal,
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
    journal: Journal,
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
    journal: Journal,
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


def test_each_running_obligation_is_released_removed_here_and_only_the_owed_one_is_breached(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """The siblings' running obligations close ``removedHere`` at the gesture; ``released_on`` names their trackers.

    The one known owed (``c411`` declares its rules) is stamped broken; ``draupnirr`` declares none, so its row
    is unknown and stays unstamped.
    """
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient(
        [_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=[SEED_PURE])], files=_SAME_FILES
    )
    on_a = _obligation(store, _HASH_A, "c411")
    on_b = _obligation(store, _HASH_B, "draupnirr")
    elsewhere = _obligation(store, _HASH_C, "c411")
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert sorted(result.released_on) == ["c411", "draupnirr"]
    assert _released(store, on_a) == (_NOW, "removedHere", _NOW)
    assert _released(store, on_b) == (_NOW, "removedHere", None)
    assert _released(store, elsewhere) == (None, None, None)


def test_a_removal_names_the_tracker_whose_stamp_a_stricter_rule_today_refuses(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Row 960: the removal answer judges the row under today's economy, so a looser stamp still ran.

    The row was written at ratio 0.0 and stamped met by ratio; the config's economy asks 1.0 today and the
    torrent stands at 0.36. Judged under the written rule alone it would read met and ``released_on`` would
    stay empty, which is what the removal reads when the service passes no economies.
    """
    obligation_id = store.seed.add(
        SeedObligation(
            info_hash=_HASH_A, source_tracker="c411", min_seed_time_s=_FLOOR_S, min_ratio=0.0, added_at=_NOW - 100
        )
    )
    store.seed.record_observed(obligation_id, 0.36, 3600, _NOW - 10)
    store.seed.mark_satisfied(obligation_id, _NOW - 10, "ratio")
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"])])
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert result.released_on == ("c411",)
    assert _released(store, obligation_id)[1] == "removedHere"


def test_an_already_released_obligation_is_untouched(
    store: ConcreteAcquireStore,
    journal: Journal,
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
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """E6: one ``TorrentRemoved(removedHere)`` per entry that left, naming its tracker."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient(
        [_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=[SEED_PURE])], files=_SAME_FILES
    )
    bus, seen = events

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert sorted((e.info_hash, e.tracker, e.by) for e in seen if isinstance(e, TorrentRemoved)) == [
        (_HASH_A, "c411", "removedHere"),
        (_HASH_B, None, "removedHere"),
    ]


def test_only_a_download_removed_short_of_its_end_is_read_as_gone(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """The removal is said at once of one that ran; the watcher's proof is not waited for. A complete one says none."""
    running = replace(_item(_HASH_A, _DOWNLOADS / "Running"), progress=0.4)
    client = FakeClient([running, _item(_HASH_B, _DOWNLOADS / "Complete")])
    bus, _ = events
    removal = _removal(client, store, bus, tmp_path)

    removal.remove(_HASH_A, False, "account:1")
    removal.remove(_HASH_B, False, "account:1")

    gone = store.download_readings.get(_HASH_A)
    assert gone is not None and (gone.progress, gone.removed_at) == (0.4, _NOW)
    assert store.download_readings.get(_HASH_B) is None
    assert list(store.watch.get_marks(ABSENT_SINCE)) == [_HASH_A]


def test_an_unknown_hash_is_not_found_and_nothing_is_touched(
    store: ConcreteAcquireStore,
    journal: Journal,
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
    journal: Journal,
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
    journal: Journal,
    tmp_path: Path,
) -> None:
    """The release is told (``obligation.released``): one event per obligation released, once stored."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient(
        [_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=[SEED_PURE])], files=_SAME_FILES
    )
    _obligation(store, _HASH_A, "c411")
    _obligation(store, _HASH_B, "draupnirr")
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
        (_HASH_B, "draupnirr", "removedHere"),
    ]
    assert stored_at_emit == [True, True]


# -- The guard on a real tree (symlinks, sibling disk names, ancestors, accents) ------------------------------


def _tree(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Make a staging folder and two library disks whose names share a prefix.

    Args:
        tmp_path: The test's scratch directory.

    Returns:
        The staging folder, the disk ``Disk1`` and the disk ``Disk10``, each created.
    """
    staging, disk1, disk10 = tmp_path / "lib" / "staging", tmp_path / "lib" / "Disk1", tmp_path / "lib" / "Disk10"
    for folder in (staging, disk1 / "Movies" / "Film (2026)", disk10 / "Movies" / "Other (2026)"):
        folder.mkdir(parents=True)
    return staging, disk1, disk10


def _remove_with_files(
    content_path: Path,
    disks: list[Path],
    store: ConcreteAcquireStore,
    tmp_path: Path,
    *,
    save_path: str = "",
) -> tuple[Removal, FakeClient]:
    """Remove one entry at *content_path* with its files, over a guard on *disks*.

    Args:
        content_path: Where the entry's content sits.
        disks: The library disks' paths.
        store: The acquire store.
        tmp_path: The test's scratch directory.
        save_path: The entry's save directory.

    Returns:
        The removal's answer and the fake client, to read its deletes.
    """
    client = FakeClient([_item(_HASH_A, content_path, save_path=save_path)])
    return _removal(client, store, EventBus(), tmp_path, disks).remove(_HASH_A, True, "account:1"), client


def test_a_symlink_into_a_library_disk_keeps_the_files(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """A staging link that points at library media is the library: ``resolve()`` sees through it."""
    staging, disk1, _ = _tree(tmp_path)
    link = staging / "Film (2026)"
    link.symlink_to(disk1 / "Movies" / "Film (2026)", target_is_directory=True)

    result, client = _remove_with_files(link, [disk1], store, tmp_path)

    assert result.files_kept == (_HASH_A,)
    assert client.deletes == [(_HASH_A, False)]
    assert journal() == []


def test_a_disk_whose_name_starts_like_another_is_not_the_library(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """With ``Disk1`` configured, a path on ``Disk10`` is outside it (a bare prefix test would keep it)."""
    _, disk1, disk10 = _tree(tmp_path)

    result, client = _remove_with_files(disk10 / "Movies" / "Other (2026)", [disk1], store, tmp_path)

    assert result.files_kept == ()
    assert client.deletes == [(_HASH_A, True)]


def test_a_path_that_contains_a_library_disk_keeps_the_files(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """Deleting a folder that holds a library disk deletes the library: the ancestor is guarded too."""
    _, disk1, _ = _tree(tmp_path)

    result, client = _remove_with_files(disk1.parent, [disk1], store, tmp_path)

    assert result.files_kept == (_HASH_A,)
    assert client.deletes == [(_HASH_A, False)]
    assert journal() == []


def test_a_decomposed_name_matches_a_composed_disk_path(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """MacOS and NTFS reach one folder as a composed (NFC) or a decomposed (NFD) name: both are the library."""
    composed = unicodedata.normalize("NFC", "Cafe\u0301")
    decomposed = unicodedata.normalize("NFD", "Cafe\u0301")
    assert composed != decomposed
    disk = tmp_path / composed
    (disk / "Film").mkdir(parents=True)

    result, client = _remove_with_files(tmp_path / decomposed / "Film", [disk], store, tmp_path)

    assert result.files_kept == (_HASH_A,)
    assert client.deletes == [(_HASH_A, False)]


@pytest.mark.parametrize("asked_is_inside", [True, False], ids=["asked-inside", "sibling-inside"])
def test_siblings_of_one_path_are_kept_together_when_any_of_them_is_under_the_library(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path, asked_is_inside: bool
) -> None:
    """One entry's save directory is on the library, its sibling's is not: the shared files are the library's.

    Both directions: the entry on the library may be the asked one or its sibling.
    """
    staging, disk1, _ = _tree(tmp_path)
    shared = staging / "Film (2026)"
    inside, outside = str(disk1 / "Movies"), str(staging)
    client = FakeClient(
        [
            _item(_HASH_A, shared, save_path=inside if asked_is_inside else outside),
            _item(_HASH_B, shared, save_path=outside if asked_is_inside else inside),
        ],
        files=_SAME_FILES,
    )

    result = _removal(client, store, EventBus(), tmp_path, [disk1]).remove(_HASH_A, True, "account:1")

    assert sorted(result.files_kept) == [_HASH_A, _HASH_B]
    assert {flag for _, flag in client.deletes} == {False}
    assert journal() == []


def test_no_configured_disk_keeps_every_file(store: ConcreteAcquireStore, journal: Journal, tmp_path: Path) -> None:
    """An empty disk list leaves nothing to prove « outside the library »: the guard fails closed."""
    staging, _, _ = _tree(tmp_path)

    result, client = _remove_with_files(staging / "Release", [], store, tmp_path)

    assert result.removed == (_HASH_A,)
    assert result.files_kept == (_HASH_A,)
    assert client.deletes == [(_HASH_A, False)]
    assert journal() == []


def test_a_disk_with_no_usable_path_keeps_every_file(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """A blank or relative disk path would resolve against the working directory: the guard fails closed."""
    staging, disk1, _ = _tree(tmp_path)

    for bad in (Path(""), Path("Disk1")):
        result, client = _remove_with_files(staging / "Release", [disk1, bad], store, tmp_path)
        assert result.files_kept == (_HASH_A,)
        assert client.deletes == [(_HASH_A, False)]


def test_files_outside_the_library_are_deleted_and_journaled(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """The counterpart of the guard cases: a release folder in staging goes with its files, once, journaled."""
    staging, disk1, _ = _tree(tmp_path)
    release = staging / "Release.2026.1080p"

    result, client = _remove_with_files(release, [disk1], store, tmp_path)

    assert result.files_kept == ()
    assert client.deletes == [(_HASH_A, True)]
    acts = [row for row in journal() if not str(row["detail"]).startswith(INTENT_PREFIX)]
    assert [(row["op"], row["path"]) for row in acts] == [("delete", str(release))]


class _OwnsNothing:
    """Ownership stub: the library owns no medium."""

    def owns(self, media_ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Say the library owns nothing."""
        return False


def test_a_removal_is_not_announced_again_as_gone_from_the_client_by_the_next_pass(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """The removal leaves the wanted row on its hash: the pass that then sees it gone must say nothing more."""
    wanted_id = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=403245),
            kind="episode",
            status="pending",
            enqueued_at=1_750_000_000,
            season=3,
            episode=1,
            followed_id=follow_of(store, MediaRef(tvdb_id=403245), "episode"),
        )
    )
    store.wanted.mark_grabbed(wanted_id, _HASH_A)
    _obligation(store, _HASH_A, "c411")
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"])])
    bus, seen = events

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")
    # The pass that confirms it gone: an earlier one read it absent past the delay (row 705, one reading is no removal).
    store.watch.set_marks("absent_since:", {_HASH_A: time.time() - DEFAULT_CONFIRM_ABSENT_AFTER_S - 60})
    reconcile_wanted(store, _OwnsNothing(), client_items={}, event_bus=bus)

    assert [(e.info_hash, e.by) for e in seen if isinstance(e, TorrentRemoved)] == [(_HASH_A, "removedHere")]
    row = store.wanted.get(wanted_id)
    assert row is not None and row.grabbed_hash is None


def _scoped_removal(client: FakeClient, store: ConcreteAcquireStore, bus: EventBus, tmp_path: Path) -> DownloadRemoval:
    """Build the service of an instance scoped to the ``tm-preprod`` category of a shared client.

    Args:
        client: The fake shared client.
        store: The acquire store.
        bus: The event bus.
        tmp_path: A scratch directory standing for the library index's folder.

    Returns:
        The service, its clock fixed.
    """
    config = _config().model_copy(update={"torrent": SCOPED_TORRENT_CONFIG})
    return DownloadRemoval(
        config, client, store, bus, journal=AppDestructionJournal(tmp_path / "app.db"), clock=lambda: _NOW
    )


def test_an_entry_of_another_instance_is_not_found_and_not_touched(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Under a scope the entry another instance holds is none of ours: 404, nothing deleted."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient([replace(scoped_torrent(_HASH_A, None), content_path=shared)])
    bus, seen = events

    with pytest.raises(DownloadNotFound):
        _scoped_removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == []
    assert seen == []


def test_an_entry_of_our_category_without_our_tag_is_not_found_and_not_touched(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """A torrent filed under our category by hand, without our instance tag, is none of ours: 404, nothing deleted."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient([replace(scoped_torrent(_HASH_A, "tm-preprod", tags=["c411"]), content_path=shared)])
    bus, seen = events

    with pytest.raises(DownloadNotFound):
        _scoped_removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == []
    assert seen == []


def test_files_another_instance_holds_stay_and_its_entry_with_them(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Our entry leaves; the other instance's entry on the same files stays, and so do the files."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient(
        [
            replace(scoped_torrent(_HASH_A, "tm-preprod"), content_path=shared),
            replace(scoped_torrent(_HASH_B, None), content_path=shared),
        ]
    )
    bus, _ = events

    result = _scoped_removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_A, False)]
    assert result.removed == (_HASH_A,)
    assert result.files_kept == (_HASH_A,)
    assert journal() == []


# -- Correction round 1 of torrent-mate#1042 ------------------------------------------------------------------


class ListingClient(FakeClient):
    """A fake client that also lists each entry's files, as qBittorrent's ``torrents/files`` does."""

    def __init__(self, items: list[TorrentItem], files: dict[str, list[str]]) -> None:
        """Hold the entries and their files.

        Args:
            items: The torrents the client holds.
            files: Each hash's files, relative to its save path.
        """
        super().__init__(items)
        self.files = files

    def list_files(self, info_hash: str) -> list[tuple[str, int]]:
        """Return the entry's files, each one byte."""
        return [(name, 1) for name in self.files[info_hash]]


class FailingClient(FakeClient):
    """A fake client whose ``delete`` of one hash fails as an unreachable client does."""

    def __init__(self, items: list[TorrentItem], failing: str, files: dict[str, list[str]] | None = None) -> None:
        """Hold the entries and the hash whose delete fails.

        Args:
            items: The torrents the client holds.
            failing: The hash whose delete raises.
            files: Each hash's files.
        """
        super().__init__(items, files)
        self.failing = failing

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Fail on the failing hash, else record the call."""
        if hash == self.failing:
            raise ConnectionError("the client stopped answering")
        super().delete(hash, delete_files=delete_files)


@pytest.mark.parametrize(
    "foreign",
    [
        _DOWNLOADS / "Release.2026.1080p" / "E01.mkv",
        _DOWNLOADS,
        Path(str(_DOWNLOADS / "Release.2026.1080p").lower()),
    ],
    ids=["nested-inside", "parent", "letter-case"],
)
def test_files_another_instance_holds_under_any_spelling_or_nesting_stay(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
    foreign: Path,
) -> None:
    """Review 1042 r1 finding 1: another instance's entry inside, above or case-equal to our files keeps them."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient(
        [
            replace(scoped_torrent(_HASH_A, "tm-preprod"), content_path=shared),
            replace(scoped_torrent(_HASH_B, None), content_path=foreign),
        ]
    )
    bus, _ = events

    result = _scoped_removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_A, False)]
    assert result.files_kept == (_HASH_A,)
    assert result.files_kept_because == ("shared",)
    assert journal() == []


def test_unrelated_rootless_torrents_of_one_save_folder_are_no_siblings(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 r1 finding 2: a rootless entry's content path is its save folder; B shares it, not A's files."""
    folder = _DOWNLOADS / "Packs"
    client = FakeClient(
        [
            _item(_HASH_A, folder, tags=["c411"], save_path=str(folder)),
            _item(_HASH_B, folder, tags=["draupnirr"], save_path=str(folder)),
        ]
    )
    obligation_b = _obligation(store, _HASH_B, "draupnirr")
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert result.removed == (_HASH_A,)
    assert [item.hash for item in client.items] == [_HASH_B]
    assert _released(store, obligation_b) == (None, None, None)
    # The fake lists no files: nothing proves A's files are not B's, so they stay.
    assert client.deletes == [(_HASH_A, False)]
    assert result.files_kept_because == ("shared",)


@pytest.mark.parametrize(
    ("files_b", "deleted"), [(["b1.mkv"], True), (["a1.mkv", "b1.mkv"], False)], ids=["disjoint", "overlapping"]
)
def test_a_rootless_entry_keeps_its_files_only_when_another_lists_one_of_them(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
    files_b: list[str],
    deleted: bool,
) -> None:
    """Review 1042 r1 finding 2: the file lists decide, when the client serves them."""
    folder = _DOWNLOADS / "Packs"
    client = ListingClient(
        [_item(_HASH_A, folder, save_path=str(folder)), _item(_HASH_B, folder, save_path=str(folder))],
        files={_HASH_A: ["a1.mkv", "a2.mkv"], _HASH_B: files_b},
    )
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_A, deleted)]
    assert result.files_kept == (() if deleted else (_HASH_A,))


@pytest.mark.parametrize("ended", ["satisfied", "breached"])
def test_an_obligation_already_met_or_broken_is_released_but_not_named(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
    ended: str,
) -> None:
    """Review 1042 r1 finding 6: ``releasedOn`` names only an obligation still running."""
    obligation_id = _obligation(store, _HASH_A, "c411")
    if ended == "satisfied":
        store.seed.mark_satisfied(obligation_id, _NOW - 10)
    else:
        store.seed.mark_breached(obligation_id, _NOW - 10)
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"])])
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert result.released_on == ()
    assert _released(store, obligation_id)[1] == "removedHere"


def test_a_failing_release_still_announces_the_removal(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review 1042 r1 finding 7: the entry has left; a store fault after it neither hides it nor fails the answer."""
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"])])
    bus, seen = events

    def broken() -> list[SeedObligation]:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.seed, "list_unreleased", broken)

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert result.removed == (_HASH_A,)
    assert [(e.info_hash, e.by) for e in seen if isinstance(e, TorrentRemoved)] == [(_HASH_A, "removedHere")]


def test_a_client_failure_after_a_sibling_left_answers_what_left(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 r1 finding 7: the sibling that left is answered, the asked entry absent from ``removed``."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    _obligation(store, _HASH_B, "draupnirr")
    client = FailingClient(
        [_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=["draupnirr"])], _HASH_A, files=_SAME_FILES
    )
    bus, seen = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert result.removed == (_HASH_B,)
    assert result.released_on == ("draupnirr",)
    assert [e.info_hash for e in seen if isinstance(e, TorrentRemoved)] == [_HASH_B]


def test_a_client_failure_before_anything_left_is_raised(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 r1 finding 7: nothing left, so the client's failure is the answer."""
    client = FailingClient([_item(_HASH_A, _DOWNLOADS / "Release")], _HASH_A)
    bus, _ = events

    with pytest.raises(ConnectionError):
        _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")


def _sandbox_removal(
    client: FakeClient, store: ConcreteAcquireStore, bus: EventBus, tmp_path: Path, downloads: Path
) -> DownloadRemoval:
    """Build the service of preprod, scoped to ``tm-preprod`` with *downloads* as its download root.

    Args:
        client: The fake shared client.
        store: The acquire store.
        bus: The event bus.
        tmp_path: The test's scratch directory: its ``preprod`` folder is the library disk.
        downloads: The scope's download root.

    Returns:
        The service, its clock fixed.
    """
    torrent = SCOPED_TORRENT_CONFIG.model_copy(
        update={
            "clients": {
                "qbit": SCOPED_TORRENT_CONFIG.clients["qbit"].model_copy(
                    update={"scope": replace_scope_root(downloads)}
                )
            }
        }
    )
    config = _config([tmp_path / "preprod" / "disk"]).model_copy(
        update={"torrent": torrent, "paths": _paths(tmp_path / "preprod" / "staging")}
    )
    return DownloadRemoval(
        config, client, store, bus, journal=AppDestructionJournal(tmp_path / "app.db"), clock=lambda: _NOW
    )


def replace_scope_root(downloads: Path) -> TorrentScope:
    """Return the shared scope with *downloads* as its download root.

    Args:
        downloads: The download root.

    Returns:
        The scope.
    """
    return SCOPED_TORRENT_CONFIG.clients["qbit"].scope.model_copy(update={"download_root": downloads})  # type: ignore[union-attr]


def _paths(staging: Path) -> PathConfig:
    """Return a paths section whose staging folder is *staging*.

    Args:
        staging: The staging folder.

    Returns:
        The section.
    """
    return PathConfig.model_construct(staging_dir=staging)


@pytest.mark.parametrize("inside", [True, False], ids=["under-its-root", "outside-its-roots"])
def test_a_sandbox_deletes_only_files_under_its_own_marked_roots(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inside: bool,
) -> None:
    """Review 1042 r1 finding 8: in preprod, files outside its marked roots stay, and the answer says why."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    downloads = tmp_path / "preprod" / "downloads"
    downloads.mkdir(parents=True)
    (downloads / ".tm-preprod-root").touch()
    content = (downloads if inside else tmp_path / "prod" / "downloads") / "Release.2026.1080p"
    content.mkdir(parents=True)
    client = FakeClient([replace(scoped_torrent(_HASH_A, "tm-preprod"), content_path=content)])
    bus, _ = events

    result = _sandbox_removal(client, store, bus, tmp_path, downloads).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_A, inside)]
    assert result.files_kept_because == (() if inside else ("outsideSandbox",))


def _unscoped_removal(
    client: FakeClient, store: ConcreteAcquireStore, bus: EventBus, tmp_path: Path
) -> DownloadRemoval:
    """Build the service of prod, unscoped, sharing the client with the ``tm-preprod`` sandbox.

    Args:
        client: The fake shared client.
        store: The acquire store.
        bus: The event bus.
        tmp_path: A scratch directory standing for the library index's folder.

    Returns:
        The service, its clock fixed.
    """
    entry = UNSCOPED_TORRENT_CONFIG.clients["qbit"].model_copy(update={"sandbox_categories": ("tm-preprod",)})
    torrent = UNSCOPED_TORRENT_CONFIG.model_copy(update={"clients": {"qbit": entry}})
    config = _config().model_copy(update={"torrent": torrent})
    return DownloadRemoval(
        config, client, store, bus, journal=AppDestructionJournal(tmp_path / "app.db"), clock=lambda: _NOW
    )


def test_prod_does_not_find_a_sandbox_entry(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 r1 finding 10: an unscoped instance leaves a sandbox's entry alone — 404, nothing deleted."""
    client = FakeClient([replace(scoped_torrent(_HASH_A, "tm-preprod"), content_path=_DOWNLOADS / "Release")])
    bus, _ = events

    with pytest.raises(DownloadNotFound):
        _unscoped_removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == []


def test_prod_keeps_the_files_a_sandbox_entry_also_holds(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 r1 finding 10: prod's entry leaves; the sandbox's entry on the same files keeps them."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient(
        [
            replace(scoped_torrent(_HASH_A, None), content_path=shared),
            replace(scoped_torrent(_HASH_B, "tm-preprod"), content_path=shared),
        ]
    )
    bus, _ = events

    result = _unscoped_removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_A, False)]
    assert result.files_kept == (_HASH_A,)


def test_every_reason_files_were_kept_for_is_said(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 r1 finding 3: library files another instance also holds are kept for both reasons, each once."""
    filed = _LIBRARY / "Movies" / "Film (2026)"
    client = FakeClient(
        [
            replace(scoped_torrent(_HASH_A, "tm-preprod"), content_path=filed),
            replace(scoped_torrent(_HASH_B, None), content_path=filed),
        ]
    )
    bus, _ = events

    result = _scoped_removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_A, False)]
    assert result.files_kept_because == ("library", "shared")


def test_nothing_kept_says_no_reason(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 r1 finding 3: files that went, or deletion not asked, carry no reason."""
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release"), _item(_HASH_B, _LIBRARY / "Film")])
    bus, _ = events
    removal = _removal(client, store, bus, tmp_path)

    assert removal.remove(_HASH_A, True, "account:1").files_kept_because == ()
    assert removal.remove(_HASH_B, False, "account:1").files_kept_because == ()


# -- Correction round 2 of torrent-mate#1042 ------------------------------------------------------------------

_TEMP = Path("/Volumes/SSD/incomplete")


def test_downloading_rootless_torrents_of_the_temp_folder_are_no_siblings(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 c1 finding 1: while downloading, a rootless torrent's content path is the temp folder.

    Two unrelated torrents share it; with no file list to prove they are the same files, the asked one
    leaves alone: B stays, B's obligation is untouched, nothing of B is journaled.
    """
    client = FakeClient(
        [
            _item(_HASH_A, _TEMP, tags=["c411"], save_path=str(_DOWNLOADS / "Packs")),
            _item(_HASH_B, _TEMP, tags=["draupnirr"], save_path=str(_DOWNLOADS / "Other")),
        ]
    )
    obligation_b = _obligation(store, _HASH_B, "draupnirr")
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert result.removed == (_HASH_A,)
    assert [item.hash for item in client.items] == [_HASH_B]
    assert _released(store, obligation_b) == (None, None, None)
    assert journal() == []


@pytest.mark.parametrize(
    ("files_b", "sibling"), [(["Show/e01.mkv"], True), (["Other/x.mkv"], False)], ids=["same-files", "other-files"]
)
def test_a_sibling_is_an_entry_listing_the_same_files_under_the_same_path(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
    files_b: list[str],
    sibling: bool,
) -> None:
    """Review 1042 c1 finding 1: the same content path is not enough, the client's file lists decide."""
    shared = _DOWNLOADS / "Show"
    client = ListingClient(
        [_item(_HASH_A, shared, save_path=str(_DOWNLOADS)), _item(_HASH_B, shared, save_path=str(_DOWNLOADS))],
        files={_HASH_A: ["Show/e01.mkv"], _HASH_B: files_b},
    )
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert sorted(result.removed) == sorted([_HASH_A, _HASH_B] if sibling else [_HASH_A])


def test_a_rootless_entry_in_the_asked_root_folder_is_no_sibling(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 c1 finding 2: asked rooted at /dl/X; a rootless entry saved in /dl/X lists alike, stays."""
    folder = _DOWNLOADS / "X"
    client = ListingClient(
        [_item(_HASH_A, folder, save_path=str(_DOWNLOADS)), _item(_HASH_B, folder, save_path=str(folder))],
        files={_HASH_A: ["X/a.mkv"], _HASH_B: ["X/a.mkv"]},
    )
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert result.removed == (_HASH_A,)


def test_a_rootless_asked_entry_takes_no_rooted_sibling(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """Review 1042 c1 finding 2: asked rootless in /dl/X; a rooted entry whose root is /dl/X lists alike, stays."""
    folder = _DOWNLOADS / "X"
    client = ListingClient(
        [_item(_HASH_A, folder, save_path=str(folder)), _item(_HASH_B, folder, save_path=str(_DOWNLOADS))],
        files={_HASH_A: ["X/a.mkv"], _HASH_B: ["X/a.mkv"]},
    )
    bus, _ = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert result.removed == (_HASH_A,)


def test_a_sandbox_never_deletes_its_own_root(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review 1042 c1 finding 3: an entry whose location is the marked download root itself keeps its files."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    downloads = tmp_path / "preprod" / "downloads"
    downloads.mkdir(parents=True)
    (downloads / ".tm-preprod-root").touch()
    client = FakeClient([replace(scoped_torrent(_HASH_A, "tm-preprod"), content_path=downloads)])
    bus, _ = events

    result = _sandbox_removal(client, store, bus, tmp_path, downloads).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_A, False)]
    assert result.files_kept_because == ("outsideSandbox",)


# -- K6 P5: an entry that leaves with its origin stops its cross-seed pair ------------------------


def _active_pair(store: ConcreteAcquireStore, origin: str, entry: str, tracker: str) -> None:
    """Write an active pair of *origin* whose cross-seed is *entry*."""
    store.cross_seed_pairs.write_outcome(origin, tracker, state="active", at=_NOW - 50, via="search", entry_hash=entry)


def test_a_pair_whose_entry_left_is_stopped_removed_and_not_excluded(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """The origin leaves with its cross-seed: that pair stops ``removed``; a pair whose entry stays runs on."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = FakeClient(
        [_item(_HASH_A, shared, tags=["c411"]), _item(_HASH_B, shared, tags=[SEED_PURE])], files=_SAME_FILES
    )
    _active_pair(store, _HASH_A, _HASH_B, "draupnirr")
    _active_pair(store, _HASH_A, _HASH_C, "v3x")
    bus, _ = events

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    left = store.cross_seed_pairs.get(_HASH_A, "draupnirr")
    stayed = store.cross_seed_pairs.get(_HASH_A, "v3x")
    assert left is not None and stayed is not None
    assert (left.state, left.stop_cause, left.stopped_at, left.entry_hash) == ("stopped", "removed", _NOW, None)
    assert not store.cross_seed_pairs.is_excluded(_HASH_A, "draupnirr", (f"hash:{_HASH_A}",))
    assert (stayed.state, stayed.entry_hash) == ("active", _HASH_C)


def test_a_pair_store_fault_does_not_undo_the_removal(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The entry has left: a pair table that fails is logged, the obligation is released and the event sent."""

    def _locked(entry_hash: str) -> list[object]:
        raise sqlite3.OperationalError("database is locked")

    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release.2026.1080p")])
    oid = _obligation(store, _HASH_A)
    monkeypatch.setattr(store.cross_seed_pairs, "by_entry", _locked)
    bus, seen = events

    result = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert result.removed == (_HASH_A,)
    assert _released(store, oid)[1] == "removedHere"
    assert len(seen) == 1


# -- A removal says what it breaks, reads the whole client, and writes its intent first ------------------------


def test_a_removal_over_an_owed_obligation_stamps_it_broken_and_says_so(
    store: ConcreteAcquireStore,
    journal: Journal,
    tmp_path: Path,
) -> None:
    """The torrent leaves while it still owes its seeding: the row is broken, and the breach is announced."""
    owed = _obligation(store, _HASH_A, "c411")
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"])])
    bus = EventBus()
    breached: list[SeedObligationBreached] = []
    bus.subscribe(SeedObligationBreached, breached.append)
    released: list[SeedObligationReleased] = []
    bus.subscribe(SeedObligationReleased, released.append)

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert [event.breached for event in released] == [True]
    assert _released(store, owed) == (_NOW, "removedHere", _NOW)
    assert [(event.info_hash, event.source_tracker, event.cause) for event in breached] == [
        (_HASH_A, "c411", "removedHere")
    ]


def test_a_removal_over_an_obligation_whose_rules_are_not_written_stamps_nothing(
    store: ConcreteAcquireStore,
    journal: Journal,
    tmp_path: Path,
) -> None:
    """Unknown stays unknown: nothing says what ``draupnirr`` is owed, so nothing says it was broken."""
    unknown = _obligation(store, _HASH_A, "draupnirr")
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release", tags=["draupnirr"])])
    bus = EventBus()
    breached: list[SeedObligationBreached] = []
    bus.subscribe(SeedObligationBreached, breached.append)

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert _released(store, unknown) == (_NOW, "removedHere", None)
    assert breached == []


def test_a_removal_over_a_met_obligation_stamps_nothing(
    store: ConcreteAcquireStore,
    journal: Journal,
    tmp_path: Path,
) -> None:
    """A met obligation owed nothing: its removal breaks nothing."""
    met = _obligation(store, _HASH_A, "c411")
    store.seed.mark_satisfied(met, _NOW - 10, "seedTime")
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"])])
    bus = EventBus()
    breached: list[SeedObligationBreached] = []
    bus.subscribe(SeedObligationBreached, breached.append)

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert _released(store, met) == (_NOW, "removedHere", None)
    assert breached == []


def _breaches(bus: EventBus) -> list[SeedObligationBreached]:
    """Collect every breach *bus* carries.

    Args:
        bus: The event bus.

    Returns:
        The list the breaches land in.
    """
    breached: list[SeedObligationBreached] = []
    bus.subscribe(SeedObligationBreached, breached.append)
    return breached


def test_a_removal_of_a_torrent_that_never_completed_stamps_nothing(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """A download given up before its end owes no seeding: no tracker counts it, so nothing is broken."""
    owed = _obligation(store, _HASH_A, "c411")
    downloading = replace(_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"]), progress=0.4, state="downloading")
    bus = EventBus()
    breached = _breaches(bus)

    _removal(FakeClient([downloading]), store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert _released(store, owed) == (_NOW, "removedHere", None)
    assert breached == []


@pytest.mark.parametrize(
    ("seeding_time_s", "ratio", "broken"),
    [(_FLOOR_S, 0.0, False), (60, 1.2, False), (60, 0.2, True)],
    ids=["seeded_its_time", "reached_its_ratio", "neither"],
)
def test_a_removal_judges_the_obligation_on_the_figures_the_client_gives(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path, seeding_time_s: int, ratio: float, broken: bool
) -> None:
    """The sweep has not stamped the row yet: the torrent's own seed time and ratio say whether it still owed."""
    row = _obligation(store, _HASH_A, "c411")
    seeded = replace(_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"]), seeding_time_s=seeding_time_s, ratio=ratio)
    bus = EventBus()
    breached = _breaches(bus)

    _removal(FakeClient([seeded]), store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert _released(store, row) == (_NOW, "removedHere", _NOW if broken else None)
    assert len(breached) == (1 if broken else 0)


def test_a_removal_over_an_obligation_met_under_its_written_rule_stamps_nothing_once_the_rule_is_tightened(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """Stamped met under an hour's floor; the tracker asks 72 h today: the row stays met, nothing is broken."""
    met = store.seed.add(
        SeedObligation(
            info_hash=_HASH_A, source_tracker="c411", min_seed_time_s=3600, min_ratio=1.0, added_at=_NOW - 7200
        )
    )
    store.seed.mark_satisfied(met, _NOW - 10, "seedTime")
    seeded = replace(_item(_HASH_A, _DOWNLOADS / "Release", tags=["c411"]), seeding_time_s=3700)
    bus = EventBus()
    breached = _breaches(bus)

    _removal(FakeClient([seeded]), store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert _released(store, met) == (_NOW, "removedHere", None)
    assert breached == []


class ScopedListingClient(FakeClient):
    """A shared client built scoped, as the real one is: its plain listings keep to its own category.

    The other instances' entries are reached only through the ``_whole`` twins (``QBitClient``'s), so a
    guard that reads the plain listing where it means the whole client is caught.
    """

    def get_all_hashes(self) -> set[str]:
        """Return this instance's hashes alone."""
        return {item.hash for item in self.items if item.category == "tm-preprod"}

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return this instance's entries among *hashes*."""
        return [item for item in self.items if item.hash in hashes and item.category == "tm-preprod"]

    def get_all_hashes_whole(self) -> set[str]:
        """Return every hash of the client, whoever's."""
        return {item.hash for item in self.items}

    def get_by_hashes_whole(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the entries among *hashes*, whoever's."""
        return [item for item in self.items if item.hash in hashes]


def test_files_another_instance_holds_stay_though_the_scoped_client_does_not_list_its_entry(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """« Another entry holds these files » is read on the whole client, not on the instance's own listing."""
    shared = _DOWNLOADS / "Release.2026.1080p"
    client = ScopedListingClient(
        [
            replace(scoped_torrent(_HASH_A, "tm-preprod"), content_path=shared),
            replace(scoped_torrent(_HASH_B, None), content_path=shared),
        ]
    )
    bus, _ = events

    result = _scoped_removal(client, store, bus, tmp_path).remove(_HASH_A, True, "account:1")

    assert client.deletes == [(_HASH_A, False)]
    assert result.files_kept == (_HASH_A,)
    assert result.files_kept_because == ("shared",)


class JournalReadingClient(FakeClient):
    """A fake client that reads the destructive journal at the moment it is asked to delete files."""

    def __init__(self, items: list[TorrentItem], read: Journal, *, failing: bool = False) -> None:
        """Hold the entries and the journal's reader.

        Args:
            items: The torrents the client holds.
            read: Reads the journal's rows.
            failing: Whether the delete raises, as a client that stopped answering does.
        """
        super().__init__(items)
        self._read = read
        self._failing = failing
        self.journal_at_delete: list[str | None] = []

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Note what the journal holds, then delete or fail."""
        if delete_files:
            self.journal_at_delete = [str(row["detail"]) for row in self._read()]
        if self._failing:
            raise ConnectionError("the client stopped answering")
        super().delete(hash, delete_files=delete_files)


def test_the_intent_row_precedes_the_delete_of_the_files(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """A stop during the client's delete must leave a trace: the intent is in the journal before the call."""
    release = _DOWNLOADS / "Release.2026.1080p"
    client = JournalReadingClient([_item(_HASH_A, release, tags=["c411"])], journal)

    _removal(client, store, EventBus(), tmp_path).remove(_HASH_A, True, "account:1")

    assert len(client.journal_at_delete) == 1 and client.journal_at_delete[0].startswith(INTENT_PREFIX)
    closing = [str(row["detail"]) for row in journal() if not str(row["detail"]).startswith(INTENT_PREFIX)]
    assert len(closing) == 1 and not closing[0].startswith(UNKNOWN_PREFIX)


def test_a_delete_of_the_files_that_raised_closes_its_intent_unknown(
    store: ConcreteAcquireStore, journal: Journal, tmp_path: Path
) -> None:
    """The client may have acted before it raised: the journal says the outcome is not known."""
    release = _DOWNLOADS / "Release.2026.1080p"
    client = JournalReadingClient([_item(_HASH_A, release, tags=["c411"])], journal, failing=True)

    with pytest.raises(ConnectionError):
        _removal(client, store, EventBus(), tmp_path).remove(_HASH_A, True, "account:1")

    details = sorted(str(row["detail"]) for row in journal())
    assert [detail.split(": ", 1)[0] for detail in details] == ["intent", "unknown"]


def _replacing_film(store: ConcreteAcquireStore, info_hash: str) -> int:
    """A film follow under a replacement (row 1012), its want holding *info_hash*.

    Args:
        store: The acquire store.
        info_hash: The replacement's torrent.

    Returns:
        The follow's id.
    """
    ref = MediaRef(tmdb_id=603)
    followed_id = follow_of(store, ref, "movie")
    store.follow.set_replace_owned(followed_id)
    wanted_id = store.wanted.add(
        WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=1, followed_id=followed_id)
    )
    assert store.wanted.mark_grabbed(wanted_id, info_hash)
    return followed_id


def test_removing_the_torrent_of_a_replacement_ends_it(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """END 3 (row 1012): the replacement's torrent removed, its follow's flag is lowered."""
    followed_id = _replacing_film(store, _HASH_A)
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release.2026.1080p", tags=["c411"])], files=_SAME_FILES)
    bus, _ = events

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    follow = store.follow.get(followed_id)
    assert follow is not None and follow.replace_owned is False


def test_removing_the_old_copys_torrent_leaves_the_replacement(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """The copy in place was acquired by the same follow: removing ITS torrent ends no replacement.

    The follow's closed want still holds the old torrent's hash; the replacement runs on the open want.
    """
    ref = MediaRef(tmdb_id=603)
    followed_id = follow_of(store, ref, "movie")
    first = store.wanted.add(
        WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=1, followed_id=followed_id)
    )
    assert store.wanted.mark_grabbed(first, _HASH_A)
    assert store.wanted.mark_done(first)
    store.follow.set_replace_owned(followed_id)
    store.wanted.add(WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=2, followed_id=followed_id))
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release.2026.1080p", tags=["c411"])], files=_SAME_FILES)
    bus, _ = events

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    follow = store.follow.get(followed_id)
    assert follow is not None and follow.replace_owned is True


def test_removing_another_torrent_leaves_the_replacement(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
) -> None:
    """A torrent the replacement does not hold leaves its flag raised."""
    followed_id = _replacing_film(store, _HASH_B)
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Other.Release", tags=["c411"])], files=_SAME_FILES)
    bus, _ = events

    _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    follow = store.follow.get(followed_id)
    assert follow is not None and follow.replace_owned is True


def test_a_replacement_end_that_fails_leaves_the_removal_done(
    store: ConcreteAcquireStore,
    journal: Journal,
    events: tuple[EventBus, list[Event]],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The flag cannot be lowered (store error): the removal stands and answers, the failure is logged."""
    followed_id = _replacing_film(store, _HASH_A)
    client = FakeClient([_item(_HASH_A, _DOWNLOADS / "Release.2026.1080p", tags=["c411"])], files=_SAME_FILES)
    bus, _ = events

    with patch.object(type(store.follow), "end_replacements_of", side_effect=sqlite3.OperationalError("locked")):
        removal = _removal(client, store, bus, tmp_path).remove(_HASH_A, False, "account:1")

    assert removal.removed == (_HASH_A.lower(),)
    assert "app.trackers.removal.replacement_end_failed" in caplog.text
    follow = store.follow.get(followed_id)
    assert follow is not None and follow.replace_owned is True
