"""Tests for DeleteAuthority.record_dispatch + mark_breach (real torrent API).

These tests mock the REAL ``TorrentItem`` shape (``.hash`` / ``.name`` /
``.size_bytes`` / ``.tags``) and the REAL client surface
(``get_completed()`` + ``is_seeding(item)`` as a CLIENT method taking the
item) — NOT the fictional ``total_size`` / ``info_hash`` / ``item.is_seeding()``
of the original plan draft. The point is that the implementation matches
production: a vacuous mock that codes against fields the real API lacks would
pass ``make check`` while hiding a real bug (repo memory:
"dispatched algo/API code ships vacuous tests").

Covers DESIGN §7.2 (HIT / MISS with miss-reason no-live-torrent | not-seeding |
name+size-ambiguous | tracker-unresolved; write-before-move; lock-free
fail-soft) and §7.3 (mark_breach on unmet at dispatch).
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority, build_delete_authority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import SeedObligationRecorded
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests._follows import follow_of
from tests.fixtures.torrent_scope import SCOPE

# A representative per-tracker economy: c411, 72h min seed, ratio floor 1.0.
_C411_ECONOMY = TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=259200)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real lazy acquire store on a temp acquire.db, closed afterwards.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        A :class:`ConcreteAcquireStore` (opens on first sub-store access).
    """
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    s = build_acquire_store(cfg)
    try:
        yield s
    finally:
        s.close()


def _torrent_item(
    *,
    name: str,
    size_bytes: int,
    tags: list[str] | None = None,
    info_hash: str = "deadbeefcafebabe",
) -> SimpleNamespace:
    """Build a TorrentItem-shaped object using the REAL field names.

    Mirrors ``personalscraper.api.torrent._base.TorrentItem``: the info hash is
    ``.hash`` (NOT ``.info_hash``), the total size is ``.size_bytes`` (NOT
    ``.total_size``), and there is NO ``.is_seeding()`` method on the item — the
    client exposes ``is_seeding(item)`` instead.

    Args:
        name: Torrent display name (the basename to correlate on).
        size_bytes: Total size in bytes.
        tags: Tag labels (source-tracker convention).
        info_hash: The info hash exposed as ``.hash``.

    Returns:
        A SimpleNamespace carrying exactly the fields record_dispatch reads.
    """
    return SimpleNamespace(
        hash=info_hash,
        name=name,
        size_bytes=size_bytes,
        tags=tags if tags is not None else [],
    )


def _client(items: list[SimpleNamespace], *, is_seeding: bool = True) -> MagicMock:
    """Build a torrent-client mock with the REAL method surface.

    ``get_completed()`` returns the items; ``is_seeding(item)`` is a CLIENT
    method (takes the item, returns a bool) — matching
    :class:`TorrentStateInspector`.

    Args:
        items: The completed torrents returned by ``get_completed()``.
        is_seeding: The bool every ``is_seeding(item)`` call returns.

    Returns:
        A configured :class:`MagicMock`.
    """
    client = MagicMock()
    client.get_completed.return_value = items
    client.is_seeding.return_value = is_seeding
    return client


def _read_rows(db_path: Path) -> list[sqlite3.Row]:
    """Read all seed_obligation rows directly via a raw connection.

    The acquire store opens lazily on first sub-store access: in the MISS /
    no-op cases nothing ever touches ``store.seed``, so neither ``acquire.db``
    nor the ``seed_obligation`` table exists yet. A missing DB file or missing
    table is therefore equivalent to "zero rows" — exactly the assertion the
    MISS tests want.

    Args:
        db_path: Path to acquire.db.

    Returns:
        The full row list (possibly empty).
    """
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT info_hash, source_tracker, dispatched_path, min_seed_time_s, min_ratio FROM seed_obligation"
        ).fetchall()
    except sqlite3.OperationalError:
        # Table not created yet (store never opened) → no rows.
        return []
    finally:
        conn.close()


# ═══════════════════════════════════════════════════════════════════════════
# HIT
# ═══════════════════════════════════════════════════════════════════════════


def test_record_dispatch_hit_writes_obligation(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """HIT: basename+size match, seeding, tag matches a configured tracker.

    The obligation row carries info_hash=item.hash, dispatched_path=dest, and
    the economy's min_seed_time / min_ratio. The HIT is logged.
    """
    staging = tmp_path / "staging" / "MyShow.S01E01.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 2048)
    dest = tmp_path / "library" / "MyShow.S01E01.mkv"

    item = _torrent_item(
        name="MyShow.S01E01.mkv",
        size_bytes=2048,
        tags=["c411"],
        info_hash="abc123def456",
    )
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    rows = _read_rows(tmp_path / "acquire.db")
    assert len(rows) == 1
    row = rows[0]
    assert row["info_hash"] == "abc123def456"
    assert row["dispatched_path"] == str(dest)
    assert row["source_tracker"] == "c411"
    assert row["min_seed_time_s"] == 259200
    assert row["min_ratio"] == 1.0
    assert "acquire.record_dispatch.hit" in caplog.text


def test_record_dispatch_stamps_dispatch_run_uid(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """F3: record_dispatch stamps the dispatching pipeline run's uid."""
    from uuid import uuid4

    from personalscraper.core.event_bus import current_pipeline_run_uid
    from personalscraper.core.identity import MediaRef

    staging = tmp_path / "staging" / "MyShow.S01E01.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 2048)
    dest = tmp_path / "library" / "MyShow.S01E01.mkv"

    # Seed a tracked provenance row whose current_path is the staging source.
    store.provenance.upsert_grab(
        "abc123def456", followed_id=None, media_ref=MediaRef(tvdb_id=1), kind="episode", grabbed_at=1
    )
    store.provenance.set_ingest("abc123def456", ingest_path=str(staging), ingested_at=2)

    item = _torrent_item(name="MyShow.S01E01.mkv", size_bytes=2048, tags=["c411"], info_hash="abc123def456")
    client = _client([item], is_seeding=True)
    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())

    run_uid = uuid4().hex
    token = current_pipeline_run_uid.set(run_uid)  # as Pipeline.run() binds it
    try:
        auth.record_dispatch(staging_source=staging, dispatched_dest=dest)
    finally:
        current_pipeline_run_uid.reset(token)

    row = store.provenance.by_hash("abc123def456")
    assert row is not None
    assert row.status == "dispatched"
    assert row.dispatch_run_uid == run_uid


def test_record_dispatch_hit_calls_is_seeding_with_item(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The seeding check goes through the CLIENT method ``is_seeding(item)``.

    Proves the implementation uses the real ``TorrentStateInspector`` surface
    (client method taking the item) rather than a non-existent item method.
    """
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    item = _torrent_item(name="Film.mkv", size_bytes=512, tags=["c411"])
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    client.is_seeding.assert_called_once_with(item)


# ═══════════════════════════════════════════════════════════════════════════
# MISS family
# ═══════════════════════════════════════════════════════════════════════════


def test_record_dispatch_miss_not_seeding(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """MISS: matching torrent but client.is_seeding(item) is False → no row, reason not-seeding."""
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    item = _torrent_item(name="Film.mkv", size_bytes=512, tags=["c411"])
    client = _client([item], is_seeding=False)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []
    assert "acquire.record_dispatch.miss" in caplog.text
    assert "not-seeding" in caplog.text


def test_record_dispatch_miss_no_match(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """MISS: no completed torrent matches basename+size → no row, reason no-live-torrent."""
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    # Different name AND different size.
    other = _torrent_item(name="OtherFilm.mkv", size_bytes=999, tags=["c411"])
    client = _client([other], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []
    assert "no-live-torrent" in caplog.text


def test_record_dispatch_miss_size_mismatch(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """MISS: same basename but different size_bytes → no row (size disambiguates)."""
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    item = _torrent_item(name="Film.mkv", size_bytes=4096, tags=["c411"])  # wrong size
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []


def test_record_dispatch_miss_ambiguous(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """MISS: two completed torrents share basename+size → no guess, reason name+size-ambiguous."""
    staging = tmp_path / "staging" / "Dup.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 1000)
    dest = tmp_path / "library" / "Dup.mkv"

    a = _torrent_item(name="Dup.mkv", size_bytes=1000, tags=["c411"], info_hash="aaaa")
    b = _torrent_item(name="Dup.mkv", size_bytes=1000, tags=["c411"], info_hash="bbbb")
    client = _client([a, b], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []
    assert "name+size-ambiguous" in caplog.text


def test_record_dispatch_miss_tracker_unresolved(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """MISS: a matching seeding torrent but no tag maps to a configured economy.

    This is the honest TODAY case: manually-added torrents carry no source
    tag, so the tracker is unresolved and no obligation is written (no global
    default is invented).
    """
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    # Tags present but none of them is a configured economy tracker.
    item = _torrent_item(name="Film.mkv", size_bytes=512, tags=["manual", "hd"])
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []
    assert "tracker-unresolved" in caplog.text


def test_record_dispatch_miss_no_economy_configured(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """MISS: economy map empty/None → every tag is unresolvable, reason tracker-unresolved."""
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    item = _torrent_item(name="Film.mkv", size_bytes=512, tags=["c411"])
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy=None, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []
    assert "tracker-unresolved" in caplog.text


# ═══════════════════════════════════════════════════════════════════════════
# Fail-soft / no-op
# ═══════════════════════════════════════════════════════════════════════════


def test_record_dispatch_fail_soft_on_client_error(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """get_completed() raises → record_dispatch swallows it (no raise, no row)."""
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    client = MagicMock()
    client.get_completed.side_effect = RuntimeError("client unreachable")

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    # Must NOT raise.
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []


def test_record_dispatch_no_client_is_noop(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """No torrent client → record_dispatch is a silent no-op (no row, no get_completed)."""
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    auth = DeleteAuthority(store=store, torrent_client=None, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []


def test_record_dispatch_no_store_is_noop(tmp_path: Path) -> None:
    """No store → record_dispatch is a silent no-op and never touches the client."""
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    client = _client([_torrent_item(name="Film.mkv", size_bytes=512, tags=["c411"])])
    auth = DeleteAuthority(store=None, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    client.get_completed.assert_not_called()


def test_record_dispatch_stat_error_on_missing_file(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """staging_source missing → no row (size cannot be computed; handled gracefully)."""
    staging = tmp_path / "staging" / "ghost.mkv"  # never created
    dest = tmp_path / "library" / "ghost.mkv"

    item = _torrent_item(name="ghost.mkv", size_bytes=512, tags=["c411"])
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []


# ═══════════════════════════════════════════════════════════════════════════
# mark_breach (DESIGN §7.3)
# ═══════════════════════════════════════════════════════════════════════════


def test_mark_breach_stamps_descendant_obligation(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """mark_breach(D) stamps breached_at on an active obligation under D/x.mkv."""
    dest_dir = tmp_path / "D"
    child = dest_dir / "x.mkv"
    ob = SeedObligation(
        info_hash="breach1",
        source_tracker="c411",
        min_seed_time_s=999999,
        min_ratio=1.0,
        added_at=int(time.time()),
        dispatched_path=str(child),
    )
    store.seed.add(ob)

    # The client answers and lists the torrent seeding from the folder the filing destroys.
    client = MagicMock()
    client.get_by_hashes.return_value = [SimpleNamespace(hash="breach1", content_path=child, error_code=None)]
    auth = build_delete_authority(store=store, torrent_client=client, event_bus=EventBus())
    auth.mark_breach(dest_dir)

    found = store.seed.find_by_dispatched_path(child)
    assert found is not None
    assert found.breached_at is not None


def test_mark_breach_no_store_is_noop(tmp_path: Path) -> None:
    """mark_breach on a no-store authority is a silent no-op (never raises)."""
    auth = build_delete_authority(store=None, event_bus=EventBus())
    auth.mark_breach(tmp_path / "D")


def test_mark_breach_fail_soft_on_store_error(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """mark_breach swallows store write errors (fail-soft)."""
    auth = build_delete_authority(store=store, event_bus=EventBus())
    from unittest.mock import patch

    with patch.object(store.seed, "mark_breached_rows_under", side_effect=RuntimeError("db locked")):
        # Must NOT raise.
        auth.mark_breach(tmp_path / "D")


# ═══════════════════════════════════════════════════════════════════════════
# C1 — directory staging source: recursive content size (regression)
# ═══════════════════════════════════════════════════════════════════════════


def _build_dir_tree(root: Path, *, files: dict[str, int]) -> int:
    """Materialise a directory tree under *root* and return its total file bytes.

    Args:
        root: Directory to create (with parents).
        files: Map of relative POSIX path → byte length to write.

    Returns:
        The sum of all file byte lengths written.
    """
    total = 0
    for rel, nbytes in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * nbytes)
        total += nbytes
    return total


def test_record_dispatch_hit_directory_recursive_size(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """C1: a DIRECTORY staging source matches on its RECURSIVE content size.

    ``dispatch_movie`` / ``dispatch_tvshow`` pass a directory whose bare inode
    size (~KB) would never equal a multi-GB torrent's ``size_bytes``. The fix
    sums every contained file so the verbatim-folder torrent matches → one
    obligation row written (info_hash=item.hash, dispatched_path=dest).
    """
    staging_dir = tmp_path / "staging" / "MyShow.S01"
    total = _build_dir_tree(
        staging_dir,
        files={
            "MyShow.S01E01.mkv": 1500,
            "MyShow.S01E02.mkv": 2500,
            "Subs/eng.srt": 48,
        },
    )
    # The bare directory inode size must NOT equal the recursive total — proves
    # the test would fail under the old `staging_source.stat().st_size` code.
    assert staging_dir.stat().st_size != total
    dest = tmp_path / "library" / "MyShow.S01"

    item = _torrent_item(
        name="MyShow.S01",  # item.name == dir.name
        size_bytes=total,  # item.size_bytes == recursive total
        tags=["c411"],
        info_hash="dir9001",
    )
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging_dir, dispatched_dest=dest)

    rows = _read_rows(tmp_path / "acquire.db")
    assert len(rows) == 1
    row = rows[0]
    assert row["info_hash"] == "dir9001"
    assert row["dispatched_path"] == str(dest)
    assert row["source_tracker"] == "c411"
    assert "acquire.record_dispatch.hit" in caplog.text


def test_record_dispatch_directory_size_mismatch_miss(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """C1: a directory whose recursive total != item.size_bytes → MISS, no row.

    Honest fail-open MISS (e.g. processed/renamed media diverging from the
    torrent's reported size) — no obligation is invented.
    """
    staging_dir = tmp_path / "staging" / "MyShow.S02"
    total = _build_dir_tree(staging_dir, files={"a.mkv": 1000, "b.mkv": 2000})
    dest = tmp_path / "library" / "MyShow.S02"

    item = _torrent_item(name="MyShow.S02", size_bytes=total + 5000, tags=["c411"])  # wrong total
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging_dir, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []
    assert "no-live-torrent" in caplog.text


# ═══════════════════════════════════════════════════════════════════════════
# F3 — correlation window fail-soft (regression)
# ═══════════════════════════════════════════════════════════════════════════


def test_record_dispatch_fail_soft_on_is_seeding_error(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """F3: client.is_seeding(item) raising → no raise, no row, miss logged.

    ``is_seeding`` is a live client call that can raise on a flaky connection.
    It runs inside the correlation window AFTER get_completed()/stat(); without
    the widened guard it would propagate into the dispatch FS path (write-
    before-move → aborts the move). The whole window must be fail-soft.
    """
    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    item = _torrent_item(name="Film.mkv", size_bytes=512, tags=["c411"])
    client = MagicMock()
    client.get_completed.return_value = [item]
    client.is_seeding.side_effect = RuntimeError("connection reset")

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    # Must NOT raise.
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []
    assert "acquire.record_dispatch.miss" in caplog.text
    assert "unexpected-error" in caplog.text


# ═══════════════════════════════════════════════════════════════════════════
# Store-write fail-soft (test-analyzer gap)
# ═══════════════════════════════════════════════════════════════════════════


def test_record_dispatch_fail_soft_on_store_write_error(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """HIT inputs but store.seed.add raises → no raise, no row, write_failed logged."""
    from unittest.mock import patch

    staging = tmp_path / "staging" / "Film.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 512)
    dest = tmp_path / "library" / "Film.mkv"

    item = _torrent_item(name="Film.mkv", size_bytes=512, tags=["c411"])
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())

    with patch.object(store.seed, "add", side_effect=RuntimeError("db locked")):
        # Must NOT raise.
        auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert _read_rows(tmp_path / "acquire.db") == []
    assert "acquire.record_dispatch.write_failed" in caplog.text


# ═══════════════════════════════════════════════════════════════════════════
# ACQUIRE-02 — record_dispatch no longer touches wanted rows / follows
# The §5 wanted closure + D2-A film retirement moved to the post-dispatch
# reconcile subscriber: tests/subscribers/test_post_dispatch_reconcile.py.
# ═══════════════════════════════════════════════════════════════════════════


def test_record_dispatch_never_closes_wanted_row(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """record_dispatch persists the obligation but NEVER closes the wanted row.

    The §5 wanted closure moved to the post-dispatch reconcile subscriber
    (ACQUIRE-02); the delete-permit recorder is now obligation-only, so a
    grabbed row it correlates to stays ``grabbed`` — the subscriber's ownership
    pass closes it after the enrich scan.
    """
    from personalscraper.acquire.domain import WantedItem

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
    store.wanted.mark_grabbed(wanted_id, "ABC123DEF456")

    staging = tmp_path / "staging" / "Silo.S03E01.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 2048)
    dest = tmp_path / "library" / "Silo.S03E01.mkv"

    item = _torrent_item(name="Silo.S03E01.mkv", size_bytes=2048, tags=["c411"], info_hash="abc123def456")
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    events = auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert events == []  # the recorder announces nothing itself
    row = store.wanted.get(wanted_id)
    assert row is not None
    assert row.status == "grabbed"  # untouched — the subscriber closes it, not the recorder


def test_record_dispatch_no_correlation_leaves_wanted_untouched(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """No torrent matches the dispatch → the grabbed row stays (ownership sweep's job)."""
    from personalscraper.acquire.domain import WantedItem

    wanted_id = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=403245),
            kind="episode",
            status="pending",
            enqueued_at=1_750_000_000,
            season=3,
            episode=2,
            followed_id=follow_of(store, MediaRef(tvdb_id=403245), "episode"),
        )
    )
    store.wanted.mark_grabbed(wanted_id, "feedface")

    staging = tmp_path / "staging" / "Silo.S03E02.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 4096)
    dest = tmp_path / "library" / "Silo.S03E02.mkv"

    client = _client([], is_seeding=True)
    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    row = store.wanted.get(wanted_id)
    assert row is not None
    assert row.status == "grabbed"


# ═══════════════════════════════════════════════════════════════════════════
# Grab-time obligation backfill (2026-07-15)
# ═══════════════════════════════════════════════════════════════════════════


def test_record_dispatch_hit_backfills_grab_time_obligation(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A HIT on a hash that already has a grab-time obligation UPDATES its path.

    The grab-time writer records (hash, tracker, floors) with a NULL
    dispatched_path; the dispatch correlation must attach the destination
    instead of inserting a duplicate row.
    """
    import time as _time

    from personalscraper.acquire.domain import SeedObligation

    store.seed.add(
        SeedObligation(
            info_hash="abc123def456",
            source_tracker="c411",
            min_seed_time_s=259200,
            min_ratio=1.0,
            added_at=int(_time.time()),
            dispatched_path=None,
        )
    )

    staging = tmp_path / "staging" / "MyShow.S01E01.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 2048)
    dest = tmp_path / "library" / "MyShow.S01E01.mkv"
    item = _torrent_item(name="MyShow.S01E01.mkv", size_bytes=2048, tags=["c411"], info_hash="abc123def456")
    client = _client([item], is_seeding=True)

    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=EventBus())
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    rows = store._conn.execute("SELECT info_hash, dispatched_path FROM seed_obligation").fetchall()
    assert len(rows) == 1, f"the correlation must backfill, not duplicate — got {len(rows)} rows"
    assert rows[0][1] == str(dest), "dispatched_path must be attached to the grab-time row"


def test_record_dispatch_updates_provenance(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """record_dispatch records the dispatch destination on the provenance row (#30 / F0).

    Advisory + acquire-internal: even with no torrent client (so the seed-obligation
    correlation no-ops), the provenance journey record is still completed — it needs
    only the store.
    """
    staging = tmp_path / "001-MOVIES" / "Inception (2010)"
    store.provenance.upsert_grab("hh", followed_id=None, media_ref=MediaRef(tmdb_id=27205), kind="movie", grabbed_at=1)
    store.provenance.set_ingest("hh", ingest_path=str(staging), ingested_at=2)

    auth = DeleteAuthority(store=store, torrent_client=None, economy={}, event_bus=EventBus())
    dest = Path("/Volumes/Disk/films/Inception (2010)")
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    row = store.provenance.by_hash("hh")
    assert row is not None and row.status == "dispatched"
    assert row.dispatch_path == str(dest)


# ═══════════════════════════════════════════════════════════════════════════
# Client scope — the correlation looks only at the instance's own category
# ═══════════════════════════════════════════════════════════════════════════


def _correlate_over_shared_client(store: ConcreteAcquireStore, tmp_path: Path, *, scoped: bool) -> int:
    """Dispatch a folder whose only live match is the other instance's torrent.

    Args:
        store: The acquire store.
        tmp_path: Pytest temp directory.
        scoped: Whether the authority is built under the instance scope.

    Returns:
        How many obligations ``record_dispatch`` wrote.
    """
    source = tmp_path / "Movie.2024.1080p-GRP"
    source.mkdir()
    (source / "movie.mkv").write_bytes(b"x" * 100)
    foreign = _torrent_item(name=source.name, size_bytes=100, tags=["c411"])
    foreign.category = None
    authority = build_delete_authority(
        store=store,
        torrent_client=_client([foreign]),
        economy={"c411": _C411_ECONOMY},
        scope=SCOPE if scoped else None,
        event_bus=EventBus(),
    )
    authority.record_dispatch(staging_source=source, dispatched_dest=tmp_path / "dest")
    return len(_read_rows(tmp_path / "acquire.db"))


def test_record_dispatch_under_scope_ignores_the_other_instances_torrent(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Under a scope a uncategorised torrent never becomes a seed obligation."""
    assert _correlate_over_shared_client(store, tmp_path, scoped=True) == 0


def test_record_dispatch_without_scope_correlates_any_torrent(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Characterisation: no scope, the same torrent is correlated and recorded as today."""
    assert _correlate_over_shared_client(store, tmp_path, scoped=False) == 1


# ═══════════════════════════════════════════════════════════════════════════
# An obligation created is announced
# ═══════════════════════════════════════════════════════════════════════════


def _recorded(bus: EventBus) -> list[SeedObligationRecorded]:
    """Collect what *bus* says of obligations recorded.

    Args:
        bus: The bus listened to.

    Returns:
        The list the events land in.
    """
    said: list[SeedObligationRecorded] = []
    bus.subscribe(SeedObligationRecorded, said.append)
    return said


def test_record_dispatch_announces_the_obligation_it_creates_and_not_the_one_it_backfills(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """One ``SeedObligationRecorded`` for the row inserted; a second pass only fills its path."""
    staging = tmp_path / "staging" / "MyShow.S01E01.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 2048)
    dest = tmp_path / "library" / "MyShow.S01E01.mkv"
    item = _torrent_item(name="MyShow.S01E01.mkv", size_bytes=2048, tags=["c411"], info_hash="abc123def456")
    bus = EventBus()
    said = _recorded(bus)
    auth = DeleteAuthority(store=store, torrent_client=_client([item]), economy={"c411": _C411_ECONOMY}, event_bus=bus)

    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert [(one.info_hash, one.source_tracker, one.min_seed_time_s, one.dispatched_path) for one in said] == [
        ("abc123def456", "c411", 259200, str(dest))
    ]


def test_record_grab_obligation_announces_it_once(store: ConcreteAcquireStore) -> None:
    """The recovered grab's obligation is announced; one already recorded is not."""
    item = _torrent_item(name="MyShow.S01E01.mkv", size_bytes=2048, tags=["c411"], info_hash="abc123def456")
    client = _client([item])
    client.get_by_hashes.return_value = [item]
    bus = EventBus()
    said = _recorded(bus)
    auth = DeleteAuthority(store=store, torrent_client=client, economy={"c411": _C411_ECONOMY}, event_bus=bus)

    auth.record_grab_obligation("abc123def456")
    auth.record_grab_obligation("abc123def456")

    assert [(one.info_hash, one.source_tracker, one.min_seed_time_s, one.dispatched_path) for one in said] == [
        ("abc123def456", "c411", 259200, None)
    ]


def test_record_dispatch_announces_a_path_it_writes_on_a_standing_obligation(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The grab-time row gains its path: one ``SeedObligationRecorded``; the same path again says nothing."""
    store.seed.add(
        SeedObligation(
            info_hash="abc123def456",
            source_tracker="c411",
            min_seed_time_s=259200,
            min_ratio=1.0,
            added_at=1,
            dispatched_path=None,
        )
    )
    staging = tmp_path / "staging" / "MyShow.S01E01.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 2048)
    dest = tmp_path / "library" / "MyShow.S01E01.mkv"
    item = _torrent_item(name="MyShow.S01E01.mkv", size_bytes=2048, tags=["c411"], info_hash="abc123def456")
    bus = EventBus()
    said = _recorded(bus)
    auth = DeleteAuthority(store=store, torrent_client=_client([item]), economy={"c411": _C411_ECONOMY}, event_bus=bus)

    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)
    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert [(one.info_hash, one.source_tracker, one.min_seed_time_s, one.dispatched_path) for one in said] == [
        ("abc123def456", "c411", 259200, str(dest))
    ]


def test_record_dispatch_backfills_the_path_of_every_hash_the_staging_folder_holds(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """A processed show folder no torrent matches by name+size still gives its seasons' obligations a path.

    Row 412: the 8 The Rookie seasons were merged into one staged show folder, whose name and size
    are no torrent's, so the name+size correlation missed and every grab-time obligation kept a NULL
    ``dispatched_path`` — the library delete then found nothing owed. The provenance spine knows which
    hashes the folder holds; each of their standing obligations gets the filed folder as its path.
    """
    staging = tmp_path / "staging" / "002-TVSHOWS" / "The Show (2018)"
    staging.mkdir(parents=True)
    (staging / "Saison 01").mkdir()
    (staging / "Saison 01" / "The.Show.S01E01.mkv").write_bytes(b"x" * 64)
    dest = tmp_path / "library" / "The Show (2018)"
    hashes = ["aaaa1111", "bbbb2222"]
    for index, info_hash in enumerate(hashes):
        store.seed.add(
            SeedObligation(
                info_hash=info_hash,
                source_tracker="c411",
                min_seed_time_s=259200,
                min_ratio=1.0,
                added_at=1,
                dispatched_path=None,
            )
        )
        store.provenance.upsert_grab(
            info_hash, followed_id=None, media_ref=MediaRef(tvdb_id=1), kind="season", grabbed_at=1
        )
        store.provenance.set_ingest(info_hash, ingest_path=str(staging), ingested_at=2 + index)
    # The seasons' torrents carry the release names, not the merged folder's: no name+size match.
    releases = [
        _torrent_item(name=f"The.Show.S0{n}.MULTi.1080p", size_bytes=10_000 + n, tags=["c411"], info_hash=h)
        for n, h in enumerate(hashes, start=1)
    ]
    auth = DeleteAuthority(
        store=store, torrent_client=_client(releases), economy={"c411": _C411_ECONOMY}, event_bus=EventBus()
    )

    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    rows = {row["info_hash"]: row["dispatched_path"] for row in _read_rows(tmp_path / "acquire.db")}
    assert rows == {"aaaa1111": str(dest), "bbbb2222": str(dest)}


def test_record_dispatch_snapshots_the_trackers_rule(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Row 832: the dispatch-time row records the rule its tracker's economy says: seed time only here."""
    staging = tmp_path / "staging" / "MyShow.S01E02.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 2048)
    item = _torrent_item(name="MyShow.S01E02.mkv", size_bytes=2048, tags=["c411"], info_hash="abc123def457")
    economy = TrackerEconomyConfig(target_ratio=2.0, min_seed_time=259200, seed_time_only=True)
    auth = DeleteAuthority(store=store, torrent_client=_client([item]), economy={"c411": economy}, event_bus=EventBus())

    auth.record_dispatch(staging_source=staging, dispatched_dest=tmp_path / "library" / "MyShow.S01E02.mkv")

    assert [row.seed_rule for row in store.seed.list_unreleased()] == ["time_only"]


@pytest.mark.parametrize("min_ratio", [0.0, 0.7])
def test_record_dispatch_snapshots_the_trackers_own_min_ratio(
    store: ConcreteAcquireStore, tmp_path: Path, min_ratio: float
) -> None:
    """Red a, the snapshot half (round 1, finding 3): the dispatch-time row carries ``economy.min_ratio``.

    The model's default is 1.0: a writer reading it, or a constant, would store 1.0.
    """
    staging = tmp_path / "staging" / "MyShow.S01E03.mkv"
    staging.parent.mkdir()
    staging.write_bytes(b"x" * 2048)
    item = _torrent_item(name="MyShow.S01E03.mkv", size_bytes=2048, tags=["c411"], info_hash="abc123def458")
    economy = TrackerEconomyConfig(target_ratio=2.0, min_seed_time=259200, min_ratio=min_ratio)
    auth = DeleteAuthority(store=store, torrent_client=_client([item]), economy={"c411": economy}, event_bus=EventBus())

    auth.record_dispatch(staging_source=staging, dispatched_dest=tmp_path / "library" / "MyShow.S01E03.mkv")

    assert [row.min_ratio for row in store.seed.list_unreleased()] == [min_ratio]
