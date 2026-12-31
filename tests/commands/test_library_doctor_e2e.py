"""E2E tests for ``personalscraper library-doctor`` — CLI-level harness.

Exercises all 10 health checks via CliRunner with a synthetic DB and
patched config.  The closure-of-loop test (BD-D regression guard) seeds
phantom paths, runs reconcile+repair via CLI, then asserts the doctor's
phantom_paths check transitions from WARN to OK.
"""

from __future__ import annotations

import sqlite3
import time
from unittest.mock import patch

import pytest

from personalscraper.indexer.merkle import DiskMountStatus
from tests.commands._e2e_helpers import (
    assert_ended_by_itself,
    assert_json_schema,
    assert_no_python_traceback,
    json_from_result,
    make_synthetic_db,
    make_test_config_with_db,
    run_cli,
    seed_disk,
    seed_phantom_path,
)

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"


@pytest.fixture
def _disk_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand the ``tmp_path`` disk in as mounted and verified (sentinel read).

    The path-missing detector behind ``phantom_paths`` and the repair drain read a disk
    only once ``verify_disk_mounted`` says its volume is there (X-1); a ``tmp_path``
    folder has no volume root of its own.
    """
    monkeypatch.setattr(
        "personalscraper.indexer.reconcile.verify_disk_mounted",
        lambda disk: DiskMountStatus.MOUNTED_AND_VERIFIED,
    )


# ── helpers ───────────────────────────────────────────────────────────────────


def _get_check(data: dict, name: str) -> dict | None:
    """Find a check by name in the doctor output."""
    for c in data.get("checks", []):
        if c.get("name") == name:
            return c
    return None


# ── 1. Smoke / happy path ─────────────────────────────────────────────────────


def test_doctor_clean_db_overall_ok(tmp_path, test_config) -> None:
    """Clean DB → all checks pass, exit 0, overall_status='ok'."""
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["--format", "json", "library-doctor"])

    assert result.exit_code == 0, result.output
    data = json_from_result(result, source_attr="stdout")
    assert data["overall_status"] in ("ok", "skip"), f"Unexpected overall_status on clean DB: {data}"

    # Verify every expected check is present and not FAIL.
    check_names = {c["name"] for c in data["checks"]}
    expected = {
        "integrity_check",
        "foreign_keys_pragma",
        "foreign_key_check",
        "schema_version_coherent",
        "no_stuck_scan_run",
        "repair_queue_backlog",
        "index_outbox_lag",
        "index_outbox_failed",
        "filings_unindexed",
        "merkle_drift",
        "canonical_provider_populated",
        "phantom_paths",
        "whole_videos",
        "acquire_quarantine",
        "videos_without_tracks",
    }
    for name in expected:
        assert name in check_names, f"Check '{name}' missing from doctor output"
        chk = _get_check(data, name)
        assert chk is not None
        assert chk["status"] != "fail", f"Check '{name}' FAIL on clean DB: {chk}"


def test_doctor_reads_every_video_only_when_asked(tmp_path, test_config) -> None:
    """``--read-videos`` reaches the check, which says without it that it did not read them all."""
    cfg = make_test_config_with_db(test_config, make_synthetic_db(tmp_path))
    said = []
    for asked in ([], ["--read-videos"]):
        with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
            result = run_cli(["--format", "json", "library-doctor", *asked])
        said.append(_get_check(json_from_result(result, source_attr="stdout"), "whole_videos")["message"])

    assert ["--read-videos" in message for message in said] == [True, False]


# ── 2. Realistic scenarios ────────────────────────────────────────────────────


def test_doctor_reports_canonical_provider_warn_below_threshold(tmp_path, test_config) -> None:
    """50% canonical_provider coverage + threshold=80% → WARN."""
    db_path = make_synthetic_db(tmp_path)
    # Seed 2 items: 1 with canonical_provider, 1 without → 50% coverage.
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    now = int(time.time())
    _cols = "kind, title, title_sort, category_id, date_created, date_modified, canonical_provider"
    conn.execute(
        f"INSERT INTO media_item({_cols}) VALUES ('movie', 'Movie A', 'Movie A', 'movies', ?, ?, 'tmdb')",
        (now, now),
    )
    conn.execute(
        f"INSERT INTO media_item({_cols}) VALUES ('movie', 'Movie B', 'Movie B', 'movies', ?, ?, NULL)",
        (now, now),
    )
    conn.commit()
    conn.close()
    cfg = make_test_config_with_db(test_config, db_path)

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(
            [
                "--format",
                "json",
                "library-doctor",
                "--canonical-threshold-pct",
                "80",
            ]
        )

    assert result.exit_code != 0, f"Expected non-zero exit for WARN, got {result.exit_code}: {result.output}"
    data = json_from_result(result, source_attr="stdout")
    assert data["overall_status"] == "warn", f"Expected overall_status='warn' for 50% < 80%, got {data}"
    chk = _get_check(data, "canonical_provider_populated")
    assert chk is not None, "canonical_provider_populated check missing"
    assert chk["status"] == "warn", f"Expected warn status, got {chk}"


def test_doctor_reports_repair_queue_backlog_above_threshold(tmp_path, test_config) -> None:
    """3 pending repair rows + threshold=1 → WARN."""
    db_path = make_synthetic_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    now = int(time.time())
    for i in range(3):
        conn.execute(
            "INSERT INTO repair_queue(scope, scope_id, reason, payload_json, enqueued_at, status)"
            " VALUES ('item', ?, 'test.backlog', '{}', ?, 'pending')",
            (i + 1, now),
        )
    conn.commit()
    conn.close()
    cfg = make_test_config_with_db(test_config, db_path)

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(
            [
                "--format",
                "json",
                "library-doctor",
                "--repair-queue-threshold",
                "1",
            ]
        )

    assert result.exit_code != 0, result.output
    data = json_from_result(result, source_attr="stdout")
    assert data["overall_status"] in ("warn", "fail"), f"Expected warn/fail for backlog, got {data}"
    chk = _get_check(data, "repair_queue_backlog")
    assert chk is not None
    assert chk["status"] == "warn", f"Expected warn for repair_queue_backlog at count=3 threshold=1, got {chk}"


# ── 3. Closure-of-loop (THE BD-D PATTERN) ─────────────────────────────────────


@pytest.mark.usefixtures("_disk_verified")
def test_doctor_after_phantom_paths_then_repair_closes_warning(tmp_path, test_config) -> None:
    """Seed phantom → doctor WARNs → reconcile+repair → doctor OK.

    This is the BD-D regression at the doctor level: phantom_paths check
    must transition from WARN back to OK after the repair drain actually
    removes the path row (closure-of-loop).
    """
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)

    # Seed a phantom path in the DB.
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    disk_id = seed_disk(conn, "DoctorDisk", tmp_path)
    seed_phantom_path(conn, disk_id, "phantom_dir", n_files=2)
    conn.close()

    # Step 1: doctor should WARN about phantom_paths.
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        r1 = run_cli(["--format", "json", "library-doctor"])
    assert r1.exit_code != 0, f"Expected non-zero exit when phantom paths present: {r1.output}"
    d1 = json_from_result(r1, source_attr="stdout")
    phantom1 = _get_check(d1, "phantom_paths")
    assert phantom1 is not None, "phantom_paths check missing"
    assert phantom1["status"] == "warn", f"Pre-condition: expected phantom_paths=warn, got {phantom1}"

    # Step 2: reconcile + enqueue the phantom paths.
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        r2 = run_cli(["--format", "json", "library-reconcile", "--enqueue-repairs"])
    assert r2.exit_code == 0, r2.output

    # Step 3: repair drain.
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        r3 = run_cli(["--format", "json", "library-repair"])
    assert r3.exit_code == 0, r3.output
    d3 = json_from_result(r3, source_attr="stdout")
    assert d3["pending_depth"] == 0, f"Repair queue not empty: {d3}"

    # Step 4: doctor must now be OK (phantom_paths check transitions to ok).
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        r4 = run_cli(["--format", "json", "library-doctor"])
    assert r4.exit_code == 0, f"CLOSURE-OF-LOOP BROKEN: doctor still non-zero after repair: {r4.output}"
    d4 = json_from_result(r4, source_attr="stdout")
    phantom4 = _get_check(d4, "phantom_paths")
    assert phantom4 is not None, "phantom_paths check missing after repair"
    assert phantom4["status"] == "ok", (
        f"CLOSURE-OF-LOOP BROKEN: phantom_paths still {phantom4['status']} after repair drain: {phantom4}"
    )
    assert d4["overall_status"] in ("ok", "skip"), (
        f"CLOSURE-OF-LOOP BROKEN: overall_status={d4['overall_status']} after repair: {d4}"
    )


@pytest.mark.real_mount_check
def test_doctor_names_a_disk_that_does_not_verify_and_never_reads_ok(tmp_path, test_config) -> None:
    """Row 797: a disk off its volume had its paths skipped, and the check read « no phantom path ».

    A ``tmp_path`` folder lies on the system volume, which the one mount rule refuses: it is
    a stale mount path left behind by a disk that dropped off. Its path row is real and
    present; nobody read it, so the check must say so by the disk's name.
    """
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    (tmp_path / "films").mkdir()
    conn = sqlite3.connect(str(db_path))
    disk_id = seed_disk(conn, "OffVolumeDisk", tmp_path)
    conn.execute("INSERT INTO path (disk_id, rel_path, dir_mtime_ns) VALUES (?, 'films', 0)", (disk_id,))
    conn.commit()
    conn.close()

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["--format", "json", "library-doctor"])

    phantom = _get_check(json_from_result(result, source_attr="stdout"), "phantom_paths")
    assert phantom is not None
    assert phantom["status"] == "warn", phantom
    assert "OffVolumeDisk" in phantom["message"], phantom


# ── 4. Idempotence ────────────────────────────────────────────────────────────


def test_doctor_idempotent(tmp_path, test_config) -> None:
    """Two consecutive doctor invocations return the same report."""
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        r1 = run_cli(["--format", "json", "library-doctor"])
        r2 = run_cli(["--format", "json", "library-doctor"])

    assert r1.exit_code == 0
    assert r2.exit_code == 0
    d1 = json_from_result(r1, source_attr="stdout")
    d2 = json_from_result(r2, source_attr="stdout")

    # Timestamps may differ between runs, but statuses should be identical.
    assert d1["overall_status"] == d2["overall_status"], (
        f"Overall status changed between runs: {d1['overall_status']} vs {d2['overall_status']}"
    )
    for c1, c2 in zip(d1["checks"], d2["checks"]):
        assert c1["name"] == c2["name"]
        assert c1["status"] == c2["status"], f"Check '{c1['name']}' changed: {c1['status']} → {c2['status']}"


# ── 3. Errors ──


def test_doctor_invalid_arg_exits_nonzero() -> None:
    """Unknown flag → non-zero exit, no Python traceback."""
    result = run_cli(["library-doctor", "--not-a-real-flag-xyz123"])
    assert result.exit_code != 0
    assert_no_python_traceback(result)


def test_doctor_db_path_none_exits_gracefully(test_config) -> None:
    """Unconfigured ``indexer.db_path`` → exit 1, friendly message, no traceback."""
    cfg = test_config.model_copy(update={"indexer": test_config.indexer.model_copy(update={"db_path": None})})
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-doctor"])
    assert result.exit_code != 0
    assert "not configured" in result.output.lower() or "db_path" in result.output.lower()
    assert_no_python_traceback(result)


def test_doctor_corrupt_db_exits_gracefully(tmp_path, test_config) -> None:
    """Corrupt (non-SQLite) DB file → graceful exit, no Python traceback."""
    db_path = tmp_path / "corrupt.db"
    db_path.write_text("this is not a sqlite database")
    cfg = make_test_config_with_db(test_config, db_path)
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-doctor"])
    assert result.exit_code != 0
    assert_ended_by_itself(result)


def test_doctor_names_the_quarantined_acquire_store(tmp_path, test_config) -> None:
    """A quarantine file beside the environment's acquire.db → the acquire_quarantine check FAILs (row 696)."""
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    acquire_db = cfg.acquire.db_path
    acquire_db.parent.mkdir(parents=True, exist_ok=True)
    (acquire_db.parent / f"{acquire_db.name}.corrupt-1700000000").write_bytes(b"x")
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["--format", "json", "library-doctor"])
    assert result.exit_code != 0
    check = _get_check(json_from_result(result, source_attr="stdout"), "acquire_quarantine")
    assert check is not None
    assert check["status"] == "fail"


# ── 6. Output ──


def test_doctor_json_schema_valid(tmp_path, test_config) -> None:
    """``--format json`` output matches expected schema."""
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["--format", "json", "library-doctor"])
    assert result.exit_code == 0
    data = assert_json_schema(result, required_keys=["overall_status", "checks", "elapsed_s"])
    assert isinstance(data["checks"], list)
    # 16 checks: the 11 core health checks (index_outbox_failed included) + the
    # proactive nfo_missing check (lib-fold Phase 5, DESIGN decision #3) + the
    # acquire store's quarantine (row 696) + the filings the library was not told of + the videos with no track read +
    # the videos that are not whole.
    assert len(data["checks"]) == 16


def test_doctor_error_exits_nonzero(test_config) -> None:
    """WARN/FAIL status → non-zero exit code."""
    cfg = test_config.model_copy(update={"indexer": test_config.indexer.model_copy(update={"db_path": None})})
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-doctor"])
    assert result.exit_code != 0


# ── 7. Events ──

# N/A: ``library-doctor`` is a read-only diagnostic command.  It opens the
# indexer database with a fresh EventBus (solely for the free-space guard's
# DiskFullWarning infrastructure event) and runs 10 SELECT-only health checks.
# No domain event is published.  Mutation-based commands like
# ``library-index`` and ``library-scan`` emit ``LibraryScanCompleted`` as
# verified in their respective Events sections.
