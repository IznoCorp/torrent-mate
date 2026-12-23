"""E2E tests for ``personalscraper library-clean`` — CLI-level harness.

Validates dry-run-by-default invariant: the default invocation must NEVER
delete anything from the filesystem.  ``--apply`` is disabled until v1 (rows 697,
662): it refuses whatever its scope.  Covers the dry-run listing, the refusal and
the mutual exclusion of --apply/--dry-run.
"""

from __future__ import annotations

import re
from unittest.mock import patch

import pytest

from tests.commands._e2e_helpers import (
    assert_no_python_traceback,
    make_synthetic_db,
    make_test_config_with_db,
    run_cli,
)

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"


def _ansi_clean(output: str) -> str:
    """Strip Rich ANSI escape codes for plain-text assertions."""
    return re.sub(r"\x1b\[[0-9;]*m", "", output)


def _setup_movie_with_actors(tmp_path, test_config):
    """Create drive_a/cat_movies/TestMovie/.actors/dummy.txt and return the actors path."""
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)

    drive_a = tmp_path / "drive_a"
    movie_dir = drive_a / "cat_movies" / "TestMovie (2020)"
    actors_dir = movie_dir / ".actors"
    actors_dir.mkdir(parents=True)
    (actors_dir / "dummy.txt").write_text("actor thumb content")
    (movie_dir / "test.mkv").write_bytes(b"fake video content")

    return cfg, actors_dir, db_path


# ── 1. Smoke ─────────────────────────────────────────────────────────────────────


def test_clean_help_exits_zero(test_config) -> None:
    """``library-clean --help`` exits 0."""
    result = run_cli(["library-clean", "--help"])
    assert result.exit_code == 0, result.output
    assert "library-clean" in result.output


# ── 2. Empty storage ────────────────────────────────────────────────────────────


def test_clean_empty_storage_zero_actions(tmp_path, test_config) -> None:
    """No media directories exist → zero deletions reported."""
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)

    # Drive directories exist but category subdirs do not.
    (tmp_path / "drive_a").mkdir(exist_ok=True)
    (tmp_path / "drive_b").mkdir(exist_ok=True)
    (tmp_path / "drive_c").mkdir(exist_ok=True)

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-clean"])

    assert result.exit_code == 0, result.output
    clean = _ansi_clean(result.output)
    assert "Would delete 0 items" in clean, f"Expected 0 items deleted, got: {clean}"


# ── 3. Dry-run safety (CRITICAL) ────────────────────────────────────────────────


def test_clean_dry_run_no_writes_actors_dir(tmp_path, test_config) -> None:
    """Default invocation (no ``--apply``) MUST NOT delete the .actors/ directory."""
    cfg, actors_dir, _ = _setup_movie_with_actors(tmp_path, test_config)

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-clean"])

    assert result.exit_code == 0, result.output
    clean = _ansi_clean(result.output)
    assert "DRY-RUN" in clean, f"Expected DRY-RUN marker, got: {clean}"
    assert "Would delete" in clean, f"Expected 'Would delete', got: {clean}"

    # The .actors/ dir MUST still exist.
    assert actors_dir.exists(), f"DRY-RUN leaked deletion: {actors_dir} no longer exists"
    assert (actors_dir / "dummy.txt").exists(), "DRY-RUN leaked deletion of file inside .actors/"


# ── 7. Mutual exclusion ─────────────────────────────────────────────────────────


def test_clean_apply_mutually_exclusive_with_dry_run(tmp_path, test_config) -> None:
    """Passing both ``--apply`` and ``--dry-run`` exits non-zero."""
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-clean", "--apply", "--dry-run"])

    assert result.exit_code != 0, f"Expected non-zero exit, got {result.exit_code}: {result.output}"
    assert "mutually exclusive" in result.output.lower(), result.output


# ── 3. Errors ──


def test_clean_invalid_arg_exits_nonzero() -> None:
    """Unknown flag → non-zero exit, no Python traceback."""
    result = run_cli(["library-clean", "--not-a-real-flag-xyz123"])
    assert result.exit_code != 0
    assert_no_python_traceback(result)


def test_clean_db_path_none_handled_gracefully(test_config) -> None:
    """Unconfigured ``indexer.db_path`` → clean does not validate at startup.

    ``clean_library`` walks config.disks and only accesses ``db_path`` when it
    actually deletes something (to publish an outbox event).  With no media
    directories on the test disks, it never reaches that code path, so exit 0
    is correct — no crash, no traceback.
    """
    cfg = test_config.model_copy(update={"indexer": test_config.indexer.model_copy(update={"db_path": None})})
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-clean"])
    # Clean does not open the DB at startup — exit 0 is OK when nothing to clean.
    assert_no_python_traceback(result)


def test_clean_corrupt_db_handled_gracefully(tmp_path, test_config) -> None:
    """Corrupt DB → clean does not open it at startup, no traceback."""
    db_path = tmp_path / "corrupt.db"
    db_path.write_text("this is not a sqlite database")
    cfg = make_test_config_with_db(test_config, db_path)
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-clean"])
    # Clean does not open the DB at startup — exit 0 is OK.
    assert_no_python_traceback(result)


# ── 6. Output ──


def test_clean_text_output_well_formed(tmp_path, test_config) -> None:
    """Default invocation produces readable text with dry-run marker and counts."""
    cfg, _, _ = _setup_movie_with_actors(tmp_path, test_config)
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-clean"])
    assert result.exit_code == 0, result.output
    clean = _ansi_clean(result.output)
    assert "DRY-RUN" in clean, f"DRY-RUN marker missing: {clean}"
    assert "Would delete" in clean, f"delete count missing: {clean}"
    assert "Cleaning library" in clean, f"header missing: {clean}"


def test_clean_error_exits_nonzero() -> None:
    """Invalid flag → non-zero exit code."""
    result = run_cli(["library-clean", "--not-a-real-flag-xyz123"])
    assert result.exit_code != 0


# ── 7. Events ──

# N/A: ``library-clean`` does not publish domain events — it operates
# exclusively on the filesystem (pathlib / shutil) and never opens the
# indexer DB with an EventBus.  Since ``--apply`` is disabled until v1
# (rows 697, 662) no run of the command reaches a deletion at all.


# ── 9. Closure-of-loop ──

# N/A: ``library-clean`` is a filesystem-only operation (actors dirs, empty dirs,
# junk files).  It does not touch the indexer DB — no ``open_db`` call, no BDD
# reads or writes.  Closure-of-loop is a BDD ↔ FS coherence pattern; with no
# BDD interaction there is no loop to close.  The dry-run safety test already
# proves the command observes and respects the filesystem state.


# ── 10. C2 regression — clean_library errors propagate ──


def test_clean_library_error_propagates_not_swallowed_by_fail_open(tmp_path, test_config) -> None:
    """C2: ``clean_library`` exceptions must propagate, not be swallowed by the fail-open handler.

    The ``cleaned`` flag flips ``True`` just before ``_run_and_report`` is called.
    If ``clean_library`` raises inside ``_run_and_report``, the outer ``except``
    must re-raise — NOT fall through to the fail-open ``AllowAllPermit`` path.
    This proves ``clean_library``'s own errors are not caught by the authority
    fail-open handler (DESIGN §9).

    Pre-fix behaviour: the exception was swallowed → exit 0, misleading the
    operator into thinking cleanup succeeded when it actually crashed.
    """
    cfg, _, _ = _setup_movie_with_actors(tmp_path, test_config)

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        with patch(
            "personalscraper.maintenance.disk_cleaner.clean_library",
            side_effect=RuntimeError("boom"),
        ):
            result = run_cli(["library-clean"])

    assert result.exit_code != 0, f"Expected non-zero exit (error propagation), got {result.exit_code}: {result.output}"
    assert isinstance(result.exception, RuntimeError), (
        f"Expected RuntimeError in result.exception, got {type(result.exception).__name__}: {result.exception}"
    )
    assert "boom" in str(result.exception), f"Expected 'boom' in exception message, got: {result.exception}"


# ── v0 never-lose, wave 3 (rows 697, 662) ──────────────────────────────────────


@pytest.mark.parametrize(
    "scope",
    [[], ["--only", "actors"], ["--only", "orphans"], ["--disk", "drive_a"], ["--only", "junk", "--disk", "drive_a"]],
    ids=["apply-alone", "only-actors", "only-orphans", "disk", "only-and-disk"],
)
def test_clean_apply_refuses_and_deletes_nothing(tmp_path, test_config, scope: list[str]) -> None:
    """``library-clean --apply`` is disabled until v1, whatever its scope: one plain message, exit 1, nothing deleted.

    On origin/prod it deleted the .actors/ folder (and, with ``--only orphans``, whole release folders it
    could not recognise). The deletion rules themselves stay pinned at ``clean_library`` level
    (``tests/maintenance/test_disk_cleaner.py``).
    """
    cfg, actors_dir, _ = _setup_movie_with_actors(tmp_path, test_config)

    with (
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
        patch("personalscraper.maintenance.disk_cleaner.clean_library") as clean_library,
    ):
        result = run_cli(["library-clean", "--apply", *scope])

    assert result.exit_code == 1, result.output
    assert "disabled until v1" in _ansi_clean(result.output), result.output
    clean_library.assert_not_called()
    assert (actors_dir / "dummy.txt").is_file()
    assert (actors_dir.parent / "test.mkv").is_file()


def test_clean_dry_run_still_lists_once_apply_is_disabled(tmp_path, test_config) -> None:
    """``--dry-run`` stays: it lists what it would remove and deletes nothing."""
    cfg, actors_dir, _ = _setup_movie_with_actors(tmp_path, test_config)

    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-clean", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "Would delete 1 items" in _ansi_clean(result.output), result.output
    assert actors_dir.is_dir()
