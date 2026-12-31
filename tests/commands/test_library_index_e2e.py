"""E2E tests for ``personalscraper library-index`` — CLI-level harness.

Covers full-mode, quick-mode short-circuit, bulk-change protection,
and the BD-D #2 regression guard (soft_delete_subtree merkle refresh).
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from unittest.mock import patch

from tests.commands._e2e_helpers import (
    assert_ended_by_itself,
    assert_json_schema,
    assert_no_python_traceback,
    capture_event_bus,
    json_from_result,
    make_synthetic_db,
    make_test_config_with_db,
    run_cli,
    seed_disk,
)

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_PATCH_GUARD = "personalscraper.indexer.scanner.guard_disk_mounted"

# ── helpers ───────────────────────────────────────────────────────────────────


def _create_disk_with_files(mount: Path, n_files: int = 3) -> None:
    """Create *mount* directory and *n_files* .mkv test files under it."""
    mount.mkdir(parents=True, exist_ok=True)
    for i in range(n_files):
        f = mount / f"test_{i:03d}.mkv"
        f.write_bytes(b"X" * 131072)  # 128 KiB — enough for oshash


def _pre_seed_disk(db_path: Path, label: str, mount: Path) -> int:
    """Seed a disk row and return its id, so bootstrap is not triggered."""
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    disk_id = seed_disk(conn, label, mount)
    conn.close()
    return disk_id


def _run_index(args: list[str], config, db_path):
    """Run ``library-index`` with config + guard patched, return CliRunner Result."""
    cfg = make_test_config_with_db(config, db_path)
    with (
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
        patch(_PATCH_GUARD, return_value=None),
    ):
        return run_cli(["library-index", *args])


def _full_scan(db_path: Path, config) -> None:
    """Run library-index --mode full to populate the DB from scratch.

    Precondition: a disk row must already exist in the DB for the mount
    path that contains the test files.  Call ``_pre_seed_disk`` first.
    """
    result = _run_index(["--mode", "full"], config, db_path)
    assert result.exit_code == 0, f"full scan failed: {result.output}"


# ── 1. Smoke / dry-run ───────────────────────────────────────────────────────


def test_index_help_exits_zero() -> None:
    """``library-index --help`` exits 0."""
    result = run_cli(["library-index", "--help"])
    assert result.exit_code == 0


def test_index_dry_run_no_writes(tmp_path, test_config) -> None:
    """Dry-run does not persist any rows."""
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=3)
    _pre_seed_disk(db_path, "drive_a", mount)

    result = _run_index(["--mode", "full", "--dry-run"], test_config, db_path)
    assert result.exit_code == 0, result.output

    # Verify no rows were persisted after dry-run.
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    path_count = conn.execute("SELECT COUNT(*) FROM path").fetchone()[0]
    mf_count = conn.execute("SELECT COUNT(*) FROM media_file").fetchone()[0]
    conn.close()
    assert path_count == 0, f"Expected 0 path rows after dry-run, got {path_count}"
    assert mf_count == 0, f"Expected 0 media_file rows after dry-run, got {mf_count}"


# ── 2. Full mode ─────────────────────────────────────────────────────────────


def test_index_full_mode_creates_disk_and_paths(tmp_path, test_config) -> None:
    """Full scan on a synthetic FS populates disk, path, and media_file rows."""
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=3)
    disk_id = _pre_seed_disk(db_path, "drive_a", mount)

    result = _run_index(["--mode", "full"], test_config, db_path)
    assert result.exit_code == 0, result.output

    data = json_from_result(result)
    assert data["files_walked"] == 3
    assert data["dirs_walked"] >= 1
    assert data["status"] == "ok"

    # Verify DB state.
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    path_count = conn.execute("SELECT COUNT(*) FROM path").fetchone()[0]
    assert path_count >= 1, "Expected at least 1 path row"
    mf_count = conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0]
    assert mf_count == 3, f"Expected 3 media_file rows, got {mf_count}"
    row = conn.execute("SELECT merkle_root FROM disk WHERE id = ?", (disk_id,)).fetchone()
    assert row is not None
    assert row[0] is not None, "merkle_root should be populated after first full scan"
    conn.close()


# ── 3. Quick mode ────────────────────────────────────────────────────────────


def test_index_quick_mode_short_circuits_on_clean_merkle(tmp_path, test_config) -> None:
    """Quick mode on a clean DB (merkle match) short-circuits without walking."""
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=3)
    _pre_seed_disk(db_path, "drive_a", mount)
    _full_scan(db_path, test_config)

    result = _run_index(["--mode", "quick"], test_config, db_path)
    assert result.exit_code == 0, result.output

    data = json_from_result(result)
    assert data["files_walked"] == 0, f"Quick mode should short-circuit (0 files walked), got {data}"
    assert data["disks_skipped"] >= 1, f"Expected >=1 disk skipped (merkle hit), got {data}"


def test_index_quick_bulk_change_protection_fires_without_confirm(tmp_path, test_config) -> None:
    """Quick mode raises when stored merkle ≠ computed AND FS delta > 50%."""
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=3)
    _pre_seed_disk(db_path, "drive_a", mount)
    _full_scan(db_path, test_config)

    # Corrupt: modify stored sizes in DB AND set a bogus merkle_root so
    # quick mode detects a merkle miss, then the bulk-change check compares
    # DB fingerprints (modified sizes) against filesystem fingerprints
    # (real sizes) and finds a > 50% delta.
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("UPDATE media_file SET size_bytes = size_bytes + 999999 WHERE filename = 'test_000.mkv'")
    conn.execute("UPDATE media_file SET size_bytes = size_bytes + 999999 WHERE filename = 'test_001.mkv'")
    # Every sampled file differs: on a disk this small, a share alone no longer freezes the walk (row 804).
    conn.execute("UPDATE media_file SET size_bytes = size_bytes + 999999 WHERE filename = 'test_002.mkv'")
    conn.execute("UPDATE disk SET merkle_root = '0000000000000000'")
    conn.commit()
    conn.close()

    result = _run_index(["--mode", "quick"], test_config, db_path)
    assert result.exit_code != 0, (
        f"Expected non-zero exit (bulk-change detected), got {result.exit_code}: {result.output}"
    )
    assert "bulk restore" in result.output.lower(), f"Expected 'bulk restore' message: {result.output}"


def test_index_quick_bulk_change_passes_with_confirm(tmp_path, test_config) -> None:
    """--confirm-bulk-change bypasses the freeze guard, even on high delta."""
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=3)
    _pre_seed_disk(db_path, "drive_a", mount)
    _full_scan(db_path, test_config)

    # Same corruption as above.
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("UPDATE media_file SET size_bytes = size_bytes + 999999 WHERE filename = 'test_000.mkv'")
    conn.execute("UPDATE media_file SET size_bytes = size_bytes + 999999 WHERE filename = 'test_001.mkv'")
    conn.execute("UPDATE disk SET merkle_root = '0000000000000000'")
    conn.commit()
    conn.close()

    result = _run_index(["--mode", "quick", "--confirm-bulk-change"], test_config, db_path)
    assert result.exit_code == 0, result.output

    data = json_from_result(result)
    assert data["files_walked"] > 0, f"With confirm-bulk-change, quick mode should walk files: {data}"


def test_index_counts_an_oshash_collision_in_its_summary_and_enqueues_nothing(tmp_path, test_config) -> None:
    """Finding 3: an incremental walk's collision was an untreated repair row, failed uncounted.

    A copy of an indexed file in a new folder has the same content hash while the originals
    are still there: the queue's gate keeps the collision out, the summary counts it.
    """
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    mount.mkdir()
    for n in range(3):
        # Distinct contents: one content hash per file, so only the copy collides.
        (mount / f"test_{n:03d}.mkv").write_bytes(os.urandom(131072))
    _pre_seed_disk(db_path, "drive_a", mount)
    _full_scan(db_path, test_config)
    (mount / "copy").mkdir()
    (mount / "copy" / "copy.mkv").write_bytes((mount / "test_000.mkv").read_bytes())
    # The root gate compares the index with itself; stand in the index write that makes it miss.
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE disk SET merkle_root = 'stale-root'")
    conn.commit()
    conn.close()

    result = _run_index(["--mode", "incremental"], test_config, db_path)

    assert result.exit_code == 0, result.output
    assert json_from_result(result)["oshash_collisions"] == 1
    # The summary always carries the folders the item stage left without an item (none on this mode).
    assert json_from_result(result)["folders_without_identity"] == {}
    conn = sqlite3.connect(str(db_path))
    assert conn.execute("SELECT COUNT(*) FROM repair_queue").fetchone()[0] == 0
    conn.close()


def test_index_freezes_a_disk_whose_only_file_was_renamed_and_names_the_counts(tmp_path, test_config) -> None:
    """Finding 7: a sampled file gone counts as changed, with no bound on a small disk.

    The only indexed file of a disk renamed: the one file asked is gone, a 100% delta,
    and the disk freezes (exit 3). The message names gone, changed and of how many.
    """
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=1)
    _pre_seed_disk(db_path, "drive_a", mount)
    _full_scan(db_path, test_config)
    (mount / "test_000.mkv").rename(mount / "renamed.mkv")
    # The root gate compares the index with itself; stand in the index write that makes it miss.
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE disk SET merkle_root = 'stale-root'")
    conn.commit()
    conn.close()

    result = _run_index(["--mode", "incremental"], test_config, db_path)

    assert result.exit_code == 3, result.output
    assert "100% files changed: 1 gone, 0 changed, 0 unreadable, of 1" in result.output


# ── 4. BD-D #2 regression guard ──────────────────────────────────────────────


def test_index_post_soft_delete_subtree_no_bulk_change(tmp_path, test_config) -> None:
    """BD-D #2: after soft_delete_subtree, quick mode must NOT trip bulk-change.

    Regression for 2026-05-23 incident where soft_delete_subtree forgot to
    refresh disk.merkle_root, causing library-index --mode quick to fail with
    bulk-change-detected on every run (82-93% delta). Fix landed in commit
    00599f8 — the cascade now calls _refresh_disk_merkle.
    """
    from personalscraper.indexer.repair import soft_delete_subtree  # noqa: PLC0415

    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=3)
    _pre_seed_disk(db_path, "drive_a", mount)
    _full_scan(db_path, test_config)

    # Get a path_id to soft-delete.
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    path_row = conn.execute(
        """
        SELECT p.id, p.disk_id FROM path p
        JOIN disk d ON d.id = p.disk_id
        WHERE d.mount_path = ?
        LIMIT 1
        """,
        (str(mount),),
    ).fetchone()
    assert path_row is not None, "Expected at least one path row after full scan"
    path_id = path_row[0]
    disk_id = path_row[1]

    n_soft = soft_delete_subtree(conn, path_id)
    conn.commit()
    assert n_soft >= 1, f"soft_delete_subtree should have tombstoned files, got {n_soft}"

    # Verify merkle was refreshed (not None, not bogus).
    stored_merkle = conn.execute("SELECT merkle_root FROM disk WHERE id = ?", (disk_id,)).fetchone()[0]
    assert stored_merkle is not None, "merkle_root should be refreshed after soft_delete_subtree"
    conn.close()

    # Quick mode must NOT trigger bulk-change.
    result = _run_index(["--mode", "quick"], test_config, db_path)
    assert result.exit_code == 0, (
        f"BD-D #2 REGRESSION: quick mode failed after soft_delete_subtree: "
        f"exit_code={result.exit_code}, output={result.output}"
    )
    data = json_from_result(result)
    assert data["files_walked"] == 0, (
        f"BD-D #2: expected quick mode short-circuit (merkle hit) after "
        f"soft_delete_subtree, but files_walked={data['files_walked']}. "
        f"Data: {data}"
    )


# ── 5. Errors ──


def test_index_invalid_arg_exits_nonzero() -> None:
    """Unknown flag → non-zero exit, no Python traceback."""
    result = run_cli(["library-index", "--not-a-real-flag-xyz123"])
    assert result.exit_code != 0
    assert_no_python_traceback(result)


def test_index_corrupt_db_exits_gracefully(tmp_path, test_config) -> None:
    """Corrupt (non-SQLite) DB file → graceful exit, no traceback."""
    db_path = tmp_path / "corrupt.db"
    db_path.write_text("this is not a sqlite database")
    cfg = make_test_config_with_db(test_config, db_path)
    with (
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
        patch(_PATCH_GUARD, return_value=None),
    ):
        result = run_cli(["library-index", "--mode", "full"])
    assert result.exit_code != 0
    assert_ended_by_itself(result)


def test_index_bogus_mode_exits_gracefully(tmp_path, test_config) -> None:
    """Invalid ``--mode`` value → friendly error, no traceback."""
    db_path = make_synthetic_db(tmp_path)
    result = _run_index(["--mode", "bogus"], test_config, db_path)
    assert result.exit_code != 0
    assert_no_python_traceback(result)


# ── 6. Output ──


def test_index_json_schema_valid(tmp_path, test_config) -> None:
    """Output is parseable JSON with expected schema."""
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=2)
    _pre_seed_disk(db_path, "drive_a", mount)

    result = _run_index(["--mode", "full"], test_config, db_path)
    assert result.exit_code == 0
    assert_json_schema(
        result,
        required_keys=["mode", "files_walked", "dirs_walked", "status", "dry_run"],
    )


def test_index_error_exits_nonzero(tmp_path, test_config) -> None:
    """Bogus mode → non-zero exit code."""
    db_path = make_synthetic_db(tmp_path)
    result = _run_index(["--mode", "bogus"], test_config, db_path)
    assert result.exit_code != 0


def test_a_trial_over_two_disks_ends_well_and_writes_nothing(tmp_path, test_config) -> None:
    """Every disk is walked, past the walk's own checkpoints, and the index is byte for byte as it was."""
    db_path = make_synthetic_db(tmp_path)
    for name in ("drive_a", "drive_b"):
        _create_disk_with_files(tmp_path / name, n_files=120)
        _pre_seed_disk(db_path, name, tmp_path / name)

    def rows() -> list[str]:
        """Everything the index holds."""
        conn = sqlite3.connect(str(db_path))
        try:
            return list(conn.iterdump())
        finally:
            conn.close()

    before = rows()
    result = _run_index(["--mode", "full", "--dry-run"], test_config, db_path)

    assert result.exit_code == 0, result.output
    assert json_from_result(result)["files_walked"] == 240
    assert rows() == before


def _drifted(db_path: Path) -> list[int]:
    """The disks whose index no longer agrees with its fingerprint, as the diagnosis reads them."""
    from personalscraper.indexer.reconcile import detect_merkle_drift

    conn = sqlite3.connect(str(db_path))
    try:
        return detect_merkle_drift(conn)
    finally:
        conn.close()


def test_a_full_index_clears_the_drift_the_diagnosis_tells_to_index_for(tmp_path, test_config) -> None:
    """A file retired after its three passes changed the index: the pass that retired it says so and is agreed with."""
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=3)
    _pre_seed_disk(db_path, "drive_a", mount)
    _full_scan(db_path, test_config)
    (mount / "test_001.mkv").unlink()

    for _ in range(3):
        _full_scan(db_path, test_config)

    assert _drifted(db_path) == []

    # A drift left by anything else goes at the next full index too, as the diagnosis says it does.
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE disk SET merkle_root = '0000000000000000'")
    conn.commit()
    conn.close()
    assert _drifted(db_path) != []
    _full_scan(db_path, test_config)
    assert _drifted(db_path) == []


def test_a_pass_that_reads_files_in_detail_keeps_an_agreed_fingerprint_and_hides_no_drift(
    tmp_path, test_config
) -> None:
    """What the enrichment itself writes is no drift; a drift that stood before it is still there after."""
    from personalscraper.indexer.repair import _refresh_disk_merkle

    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=3)
    _pre_seed_disk(db_path, "drive_a", mount)
    _full_scan(db_path, test_config)

    # A file the walk found and could not hash stands out of the fingerprint until this pass hashes it.
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE media_file SET oshash = NULL, enriched_at = NULL WHERE filename = 'test_001.mkv'")
    _refresh_disk_merkle(conn, 1)
    conn.commit()
    conn.close()
    assert _drifted(db_path) == []
    assert _run_index(["--mode", "enrich"], test_config, db_path).exit_code == 0
    assert _drifted(db_path) == []

    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE disk SET merkle_root = '0000000000000000'")
    conn.commit()
    conn.close()
    assert _run_index(["--mode", "enrich"], test_config, db_path).exit_code == 0
    assert _drifted(db_path) != []


def test_a_trial_names_the_files_already_missed(tmp_path, test_config) -> None:
    """A trial counts no miss, and says those the earlier passes counted: never « 0 » over a file being waited for."""
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=3)
    _pre_seed_disk(db_path, "drive_a", mount)
    _full_scan(db_path, test_config)
    (mount / "test_001.mkv").unlink()
    _full_scan(db_path, test_config)

    for args in (["--mode", "full", "--dry-run"], ["--mode", "quick"]):
        missed = json_from_result(_run_index(args, test_config, db_path))["files_not_found"]
        assert missed == {"count": 1, "first": [{"title": "test_001.mkv", "passes_left": 2}]}, args


# ── 7. Events ──


def test_index_emits_library_scan_completed(tmp_path, test_config, monkeypatch) -> None:
    """Indexer scanner emits ``LibraryScanCompleted`` on the EventBus."""
    db_path = make_synthetic_db(tmp_path)
    mount = tmp_path / "drive_a"
    _create_disk_with_files(mount, n_files=2)
    _pre_seed_disk(db_path, "drive_a", mount)

    captured = capture_event_bus(monkeypatch)

    result = _run_index(["--mode", "full"], test_config, db_path)
    assert result.exit_code == 0, result.output

    assert len(captured) >= 1, f"Expected at least 1 event, got {len(captured)}"
    event_types = {type(e).__name__ for e in captured}
    assert "LibraryScanCompleted" in event_types, f"LibraryScanCompleted not emitted. Captured: {event_types}"


# ── 8. Idempotence ──

# N/A: indexer idempotence is a scanner-level property tested by the unit suite
# (tests/indexer/scanner/).  The ``--mode full`` walk rebuilds the path +
# media_file tables from the filesystem; re-running on the same FS produces
# the same rows modulo timestamps.  The BD-D #2 regression guard
# (test_index_post_soft_delete_subtree_no_bulk_change) already verifies that
# the merkle root stays consistent across runs — the idempotence contract is
# satisfied at that level.


# ── 9. Closure-of-loop ──

# N/A: BDD ↔ FS closure-of-loop for the indexer (path/media_file rows matching
# what's on disk) requires a full round-trip: scan → reconcile → repair →
# re-scan.  That round-trip is tested by the reconcile + repair harnesses
# (test_reconcile_path_missing_enqueue_then_repair_closes_loop +
# test_repair_drains_path_missing_then_loop_closed).  The library-index
# command is the producer side of that loop; closure is tested on the consumer
# side.
