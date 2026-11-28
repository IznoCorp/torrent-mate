"""Tests for the tracker's file lock — two writers on one ``ingested_torrents.json``.

K4b P5a: a tunnel ingests one torrent while another tunnel (or the batch) ingests
its own, each holding its own :class:`IngestTracker` over the same file. Each write
re-reads the file under a lock beside it, so a second writer never drops the first
writer's entry.
"""

import fcntl
import json
import threading
from pathlib import Path

from personalscraper.ingest.tracker import IngestTracker


def test_two_trackers_on_one_file_keep_both_entries(tmp_path: Path) -> None:
    """Two trackers loaded before either writes each mark a hash: both entries land."""
    path = tmp_path / "ingested_torrents.json"
    first = IngestTracker(path)
    second = IngestTracker(path)

    first.mark_ingested("hash_a", "Movie A", "copied")
    second.mark_ingested("hash_b", "Movie B", "moved")

    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {"hash_a", "hash_b"}
    assert IngestTracker(path).is_ingested("hash_a")


def test_cleanup_keeps_an_entry_another_writer_added(tmp_path: Path) -> None:
    """A cleanup removes only its own stale hashes, never a hash another writer added since."""
    path = tmp_path / "ingested_torrents.json"
    first = IngestTracker(path)
    first.mark_ingested("stale", "Gone", "copied")
    second = IngestTracker(path)

    first.mark_ingested("fresh", "New", "copied")
    removed = second.cleanup(active_hashes={"fresh"})

    assert removed == 1
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {"fresh"}


def test_a_write_takes_the_lock_beside_the_file(tmp_path: Path) -> None:
    """The lock lives beside the tracker file, named after it."""
    path = tmp_path / "ingested_torrents.json"
    IngestTracker(path).mark_ingested("hash_a", "Movie A", "copied")

    assert (tmp_path / "ingested_torrents.json.lock").exists()


def test_a_write_waits_for_the_lock_another_writer_holds(tmp_path: Path) -> None:
    """A write blocks while another process holds the lock, then re-reads what that writer wrote."""
    path = tmp_path / "ingested_torrents.json"
    tracker = IngestTracker(path)
    with (tmp_path / "ingested_torrents.json.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        writer = threading.Thread(target=tracker.mark_ingested, args=("hash_b", "Movie B", "moved"))
        writer.start()
        writer.join(timeout=0.5)
        blocked = writer.is_alive()
        # The other writer lands its entry while it still holds the lock.
        path.write_text(json.dumps({"hash_a": {"name": "Movie A", "action": "copied", "date": "d"}}), encoding="utf-8")
        fcntl.flock(held, fcntl.LOCK_UN)
    writer.join(timeout=5)

    assert blocked
    assert not writer.is_alive()
    assert set(json.loads(path.read_text(encoding="utf-8"))) == {"hash_a", "hash_b"}
