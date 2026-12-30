"""Unit tests for the single-owner crash-recovery orphan sweep (P2.4).

Exercises :func:`personalscraper.dispatch.crash_recovery.sweep_orphans` across
every root kind (media-tree, ingest-dir, lockout-file), both dry-run policies,
and the OSError guard branches. Safe: ``tmp_path`` only, no network.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import shutil
import time
import unicodedata
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.dispatch_marks import KEPT_DIR, MERGE_TMP_PREFIX
from personalscraper.dispatch._transfer import force_rmtree, restore_merge_backup
from personalscraper.dispatch.crash_recovery import (
    ARTIFACT_TABLE,
    DISPATCH_TMP_PREFIX,
    INGEST_TMP_PREFIX,
    LEGACY_DISPATCH_TMP_PREFIX,
    LEGACY_REPLACE_BACKUP_SUFFIX,
    LOCKOUT_STALE_AGE_S,
    MERGE_BACKUP_NAME,
    REPLACE_NEW_PREFIX,
    REPLACE_OLD_PREFIX,
    DryRunPolicy,
    RootKind,
    SweepRoot,
    _stage_name,
    stage_medium_name,
    sweep_orphans,
)


def _media_tree_root(path: Path, dry_run: DryRunPolicy = DryRunPolicy.SKIP) -> SweepRoot:
    """Build a MEDIA_TREE sweep root for *path*."""
    return SweepRoot(path, RootKind.MEDIA_TREE, dry_run)


class TestArtifactTable:
    """The declarative table is the single home for every marker."""

    def test_markers_present_in_table(self) -> None:
        """All recognised marker prefixes appear in the artifact table."""
        markers = {a.marker for a in ARTIFACT_TABLE}
        assert DISPATCH_TMP_PREFIX in markers
        assert LEGACY_DISPATCH_TMP_PREFIX in markers
        assert INGEST_TMP_PREFIX in markers
        assert MERGE_BACKUP_NAME in markers


class TestMediaTreeSweep:
    """MEDIA_TREE roots: storage disks and the staging root."""

    def test_cleans_tmp_dispatch(self, tmp_path: Path) -> None:
        """Legacy ``_tmp_dispatch_*`` media dirs (stage before row 131) are removed."""
        orphan = tmp_path / "movies" / f"{LEGACY_DISPATCH_TMP_PREFIX}Movie (2024)"
        orphan.mkdir(parents=True)
        (orphan / "partial.mkv").write_bytes(b"\x00" * 64)

        cleaned = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)

        assert cleaned == 1
        assert not orphan.exists()

    def test_cleans_dispatch_stage_beside_categories(self, tmp_path: Path) -> None:
        """A ``.tmp_dispatch_*`` stage beside the category folders is removed whole."""
        orphan = tmp_path / f"{DISPATCH_TMP_PREFIX}Movie (2024)"
        (orphan / "Saison 01").mkdir(parents=True)
        (orphan / "Saison 01" / "partial.mkv").write_bytes(b"\x00" * 64)
        keeper = tmp_path / "movies" / "Real Movie (2024)"
        keeper.mkdir(parents=True)

        cleaned = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)

        assert cleaned == 1
        assert not orphan.exists()
        assert keeper.exists()

    def test_what_a_correction_keeps_apart_is_no_orphan(self, tmp_path: Path) -> None:
        """Named as a film parked by an older version, or holding a backup's name: a person's files stay."""
        kept = tmp_path / KEPT_DIR
        parked = kept / f"0123456789ab-Movie (2024){LEGACY_REPLACE_BACKUP_SUFFIX}"
        backup = kept / "ba9876543210-Show (2024)" / MERGE_BACKUP_NAME
        for folder in (parked, backup):
            folder.mkdir(parents=True)
            (folder / "poster.jpg").write_bytes(b"mine")

        assert sweep_orphans([_media_tree_root(tmp_path)], dry_run=False) == 0

        assert (parked / "poster.jpg").exists() and (backup / "poster.jpg").exists()

    @pytest.mark.parametrize("prefix", [DISPATCH_TMP_PREFIX, MERGE_TMP_PREFIX])
    def test_keeps_the_stage_of_a_medium_still_in_staging(self, tmp_path: Path, prefix: str) -> None:
        """With ``resumable_from``, a stage named after a staged medium survives, however its disk spells it.

        Any other goes.

        Regression (row 408, review 1): the sweep deleted the half copy a requeued tunnel resumes.
        """
        disk = tmp_path / "disk"
        resumable = disk / unicodedata.normalize("NFD", _stage_name(prefix, disk / "movies" / "Am\u00e9lie (2001)"))
        gone = disk / _stage_name(prefix, disk / "movies" / "Gone (2020)")
        for stage in (resumable, gone):
            stage.mkdir(parents=True)
            (stage / "partial.mkv").write_bytes(b"\x00" * 64)
        staging = tmp_path / "staging"
        (staging / "movies" / "Am\u00e9lie (2001)").mkdir(parents=True)

        cleaned = sweep_orphans([_media_tree_root(disk)], dry_run=False, resumable_from=staging)

        assert cleaned == 1
        assert (resumable / "partial.mkv").exists()
        assert not gone.exists()

    def test_what_a_cut_commit_holds_is_left_to_its_record(self, tmp_path: Path) -> None:
        """A stage, a backup and a parked film a record names stay: it could not be settled this time."""
        show, film = tmp_path / "shows" / "Show (2024)", tmp_path / "movies" / "Film (2020)"
        stage = tmp_path / _stage_name(MERGE_TMP_PREFIX, show)
        parked = tmp_path / _stage_name(REPLACE_OLD_PREFIX, film)
        backup = show / MERGE_BACKUP_NAME
        film.parent.mkdir()
        for folder in (stage, parked, backup):
            folder.mkdir(parents=True)
            (folder / "video.mkv").write_bytes(b"whole")

        held = frozenset(map(str, (show, stage, parked)))
        with (
            patch("personalscraper.dispatch.crash_recovery.settle_cut_filings"),
            patch("personalscraper.dispatch.crash_recovery.held_by_commits", return_value=held),
        ):
            config = MagicMock()
            config.paths.data_dir = tmp_path / "data"
            assert sweep_orphans([_media_tree_root(tmp_path)], dry_run=False, config=config) == 0

        assert all((folder / "video.mkv").exists() for folder in (stage, parked, backup))

    def test_a_parked_film_goes_back_to_its_empty_place_alone(self, tmp_path: Path) -> None:
        """No record names it: it is the library's film when its place is empty, and stays parked beside another."""
        gone, there = tmp_path / "movies" / "Gone (2020)", tmp_path / "movies" / "There (2021)"
        there.mkdir(parents=True)
        for film in (gone, there):
            parked = tmp_path / _stage_name(REPLACE_OLD_PREFIX, film)
            parked.mkdir()
            (parked / "film.mkv").write_bytes(b"older")

        assert sweep_orphans([_media_tree_root(tmp_path)], dry_run=False) == 1

        assert (gone / "film.mkv").read_bytes() == b"older"
        assert list(there.iterdir()) == []
        assert (tmp_path / _stage_name(REPLACE_OLD_PREFIX, there) / "film.mkv").exists()

    def test_without_resumable_from_every_stage_goes(self, tmp_path: Path) -> None:
        """No ``resumable_from``: a stage is swept whatever sits in staging (the historical sweep)."""
        disk = tmp_path / "disk"
        stage = disk / _stage_name(DISPATCH_TMP_PREFIX, disk / "movies" / "Movie (2024)")
        stage.mkdir(parents=True)
        (tmp_path / "staging" / "movies" / "Movie (2024)").mkdir(parents=True)

        assert sweep_orphans([_media_tree_root(disk)], dry_run=False) == 1
        assert not stage.exists()

    def test_dispatch_stage_dry_run_report_counts_but_keeps(self, tmp_path: Path) -> None:
        """REPORT policy in dry-run counts a ``.tmp_dispatch_*`` stage without deleting it."""
        orphan = tmp_path / f"{DISPATCH_TMP_PREFIX}Test"
        orphan.mkdir(parents=True)

        cleaned = sweep_orphans([_media_tree_root(tmp_path, DryRunPolicy.REPORT)], dry_run=True)

        assert cleaned == 1
        assert orphan.exists()

    def test_cleans_merge_backup(self, tmp_path: Path) -> None:
        """``.merge_backup/`` subdirs inside media dirs are removed."""
        media = tmp_path / "tv_shows" / "Show (2024)"
        backup = media / MERGE_BACKUP_NAME
        backup.mkdir(parents=True)
        (backup / "old.mkv").write_bytes(b"\x00" * 32)

        cleaned = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)

        assert cleaned == 1
        assert not backup.exists()
        assert media.exists()  # the media dir itself is preserved

    def test_keeps_merge_backup_and_hands_it_back(self, tmp_path: Path) -> None:
        """A ``.merge_backup/`` may hold the only copy of an episode: kept, never counted cleaned, handed back.

        Row 645: develop gives a backed-up file back when its place is free; one whose place is taken stays,
        and the caller receives the backup's path to say it.
        """
        media = tmp_path / "tv_shows" / "Show (2024)"
        backup = media / MERGE_BACKUP_NAME
        backup.mkdir(parents=True)
        (backup / "old.mkv").write_bytes(b"\x00" * 32)
        (media / "old.mkv").write_bytes(b"its place is taken")
        left: list[Path] = []

        cleaned = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False, left=left)

        assert cleaned == 0
        assert (backup / "old.mkv").exists()
        assert left == [backup]

    def test_the_backups_left_are_counted_in_one_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """One ``merge_backups_left`` warning counts every backup the sweep left and names each path."""
        backups = [tmp_path / "tv_shows" / name / MERGE_BACKUP_NAME for name in ("A (2024)", "B (2024)")]
        for backup in backups:
            backup.mkdir(parents=True)
            (backup / "old.mkv").write_bytes(b"old")
            (backup.parent / "old.mkv").write_bytes(b"its place is taken")

        with caplog.at_level(logging.WARNING):
            sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)

        events = [
            r.msg for r in caplog.records if isinstance(r.msg, dict) and r.msg.get("event") == "merge_backups_left"
        ]
        assert len(events) == 1
        assert events[0]["count"] == 2
        assert sorted(events[0]["paths"]) == sorted(str(b) for b in backups)

    @pytest.mark.skipif(os.geteuid() == 0, reason="root removes a folder from a read-only parent")
    def test_a_backup_whose_folder_rmdir_refuses_is_handed_back(self, tmp_path: Path) -> None:
        """Every file given back, but a folder ``rmdir`` refuses: the backup is left AND handed back to be said.

        The second leaving exit of ``_recover_merge_backup`` (review c1 of torrent-mate#1475, finding 3): ``sub`` is
        listable but read-only, so ``inner`` cannot be removed from it.
        """
        media = tmp_path / "tv_shows" / "Show (2024)"
        backup = media / MERGE_BACKUP_NAME
        (backup / "Saison 01").mkdir(parents=True)
        (backup / "Saison 01" / "S01E01.mkv").write_bytes(b"old")
        sub = backup / "sub"
        (sub / "inner").mkdir(parents=True)
        sub.chmod(0o500)
        left: list[Path] = []
        try:
            cleaned = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False, left=left)
        finally:
            sub.chmod(0o700)

        assert cleaned == 0
        assert (media / "Saison 01" / "S01E01.mkv").read_bytes() == b"old"
        assert (sub / "inner").is_dir()
        assert left == [backup]

    def test_safety_never_touches_non_marker_dirs(self, tmp_path: Path) -> None:
        """A normal media dir with no marker is left completely untouched."""
        keeper = tmp_path / "movies" / "Real Movie (2024)"
        keeper.mkdir(parents=True)
        (keeper / "Real Movie.mkv").write_bytes(b"\x00" * 128)

        cleaned = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)

        assert cleaned == 0
        assert keeper.exists()
        assert (keeper / "Real Movie.mkv").exists()

    def test_non_dir_items_skipped(self, tmp_path: Path) -> None:
        """Files (not directories) inside a category dir are skipped."""
        category = tmp_path / "movies"
        category.mkdir(parents=True)
        (category / "loose.txt").write_text("not a dir")

        cleaned = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)
        assert cleaned == 0

    def test_missing_root_is_noop(self, tmp_path: Path) -> None:
        """A non-existent root path yields zero cleaned, no error."""
        cleaned = sweep_orphans([_media_tree_root(tmp_path / "nope")], dry_run=False)
        assert cleaned == 0

    def test_iterdir_oserror_caught(self, tmp_path: Path) -> None:
        """OSError while listing the root is caught and yields zero."""
        (tmp_path / "movies").mkdir()
        with patch.object(Path, "iterdir", side_effect=OSError("io")):
            cleaned = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)
        assert cleaned == 0

    def test_rmtree_oserror_caught(self, tmp_path: Path) -> None:
        """OSError during removal is caught — orphan survives, no raise."""
        orphan = tmp_path / "movies" / f"{LEGACY_DISPATCH_TMP_PREFIX}Broken"
        orphan.mkdir(parents=True)
        with patch.object(shutil, "rmtree", side_effect=OSError("busy")):
            cleaned = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)
        assert cleaned == 0
        assert orphan.exists()

    def test_dry_run_report_counts_but_keeps(self, tmp_path: Path) -> None:
        """REPORT policy in dry-run counts the orphan but does not delete it."""
        orphan = tmp_path / "movies" / f"{LEGACY_DISPATCH_TMP_PREFIX}Test"
        orphan.mkdir(parents=True)
        backup_media = tmp_path / "movies" / "Some Movie (2024)"
        (backup_media / MERGE_BACKUP_NAME).mkdir(parents=True)

        cleaned = sweep_orphans(
            [_media_tree_root(tmp_path, DryRunPolicy.REPORT)],
            dry_run=True,
        )

        assert cleaned == 2  # both reported
        assert orphan.exists()
        assert (backup_media / MERGE_BACKUP_NAME).exists()

    def test_dry_run_skip_does_nothing(self, tmp_path: Path) -> None:
        """SKIP policy in dry-run neither counts nor deletes."""
        orphan = tmp_path / "movies" / f"{LEGACY_DISPATCH_TMP_PREFIX}Test"
        orphan.mkdir(parents=True)

        cleaned = sweep_orphans(
            [_media_tree_root(tmp_path, DryRunPolicy.SKIP)],
            dry_run=True,
        )

        assert cleaned == 0
        assert orphan.exists()


class TestIngestDirSweep:
    """INGEST_DIR roots: the ingest staging directory."""

    def test_cleans_ingest_tmp(self, tmp_path: Path) -> None:
        """``.ingest_tmp_*`` dirs are removed."""
        orphan = tmp_path / f"{INGEST_TMP_PREFIX}Movie"
        orphan.mkdir()
        (orphan / "file.mkv").write_bytes(b"\x00" * 16)

        cleaned = sweep_orphans([SweepRoot(tmp_path, RootKind.INGEST_DIR)], dry_run=False)

        assert cleaned == 1
        assert not orphan.exists()

    def test_ignores_non_prefix(self, tmp_path: Path) -> None:
        """Dirs without the ingest prefix are preserved."""
        keeper = tmp_path / "Movie (2024)"
        keeper.mkdir()

        cleaned = sweep_orphans([SweepRoot(tmp_path, RootKind.INGEST_DIR)], dry_run=False)

        assert cleaned == 0
        assert keeper.exists()

    def test_missing_root_is_noop(self, tmp_path: Path) -> None:
        """A non-existent ingest dir yields zero."""
        cleaned = sweep_orphans([SweepRoot(tmp_path / "gone", RootKind.INGEST_DIR)], dry_run=False)
        assert cleaned == 0

    def test_iterdir_oserror_caught(self, tmp_path: Path) -> None:
        """OSError while listing the ingest dir is caught."""
        with patch.object(Path, "iterdir", side_effect=OSError("io")):
            cleaned = sweep_orphans([SweepRoot(tmp_path, RootKind.INGEST_DIR)], dry_run=False)
        assert cleaned == 0


class TestLockoutFileSweep:
    """LOCKOUT_FILE roots: the stale qBit auth-lockout file."""

    def _lockout(self, tmp_path: Path, age_s: float) -> Path:
        """Create a lockout file with the given age in seconds."""
        lockout = tmp_path / "qbit_auth_lockout"
        lockout.write_text("login_failed")
        old = time.time() - age_s
        import os

        os.utime(lockout, (old, old))
        return lockout

    def test_expired_removed(self, tmp_path: Path) -> None:
        """A lockout older than the threshold is unlinked."""
        lockout = self._lockout(tmp_path, LOCKOUT_STALE_AGE_S + 100)

        cleaned = sweep_orphans([SweepRoot(lockout, RootKind.LOCKOUT_FILE)], dry_run=False)

        assert cleaned == 1
        assert not lockout.exists()

    def test_recent_kept(self, tmp_path: Path) -> None:
        """A recent lockout (younger than threshold) is preserved."""
        lockout = self._lockout(tmp_path, 10)

        cleaned = sweep_orphans([SweepRoot(lockout, RootKind.LOCKOUT_FILE)], dry_run=False)

        assert cleaned == 0
        assert lockout.exists()

    def test_missing_is_noop(self, tmp_path: Path) -> None:
        """A non-existent lockout path yields zero."""
        cleaned = sweep_orphans([SweepRoot(tmp_path / "none", RootKind.LOCKOUT_FILE)], dry_run=False)
        assert cleaned == 0

    def test_unlink_oserror_caught(self, tmp_path: Path) -> None:
        """OSError during unlink is caught — lockout survives, no raise."""
        lockout = self._lockout(tmp_path, LOCKOUT_STALE_AGE_S + 100)
        with patch.object(Path, "unlink", side_effect=OSError("read-only")):
            cleaned = sweep_orphans([SweepRoot(lockout, RootKind.LOCKOUT_FILE)], dry_run=False)
        assert cleaned == 0
        assert lockout.exists()

    def test_dry_run_report_counts_but_keeps(self, tmp_path: Path) -> None:
        """REPORT policy in dry-run counts the stale lockout without deleting."""
        lockout = self._lockout(tmp_path, LOCKOUT_STALE_AGE_S + 100)
        cleaned = sweep_orphans(
            [SweepRoot(lockout, RootKind.LOCKOUT_FILE, DryRunPolicy.REPORT)],
            dry_run=True,
        )
        assert cleaned == 1
        assert lockout.exists()

    def test_dry_run_skip_does_nothing(self, tmp_path: Path) -> None:
        """SKIP policy in dry-run neither counts nor deletes."""
        lockout = self._lockout(tmp_path, LOCKOUT_STALE_AGE_S + 100)
        cleaned = sweep_orphans(
            [SweepRoot(lockout, RootKind.LOCKOUT_FILE, DryRunPolicy.SKIP)],
            dry_run=True,
        )
        assert cleaned == 0
        assert lockout.exists()


class TestMultipleRoots:
    """A single sweep call aggregates across disjoint roots."""

    def test_aggregates_count(self, tmp_path: Path) -> None:
        """Cleaned counts sum across a media tree, an ingest dir, and a lockout."""
        disk = tmp_path / "disk"
        (disk / f"{DISPATCH_TMP_PREFIX}A").mkdir(parents=True)

        ingest = tmp_path / "ingest"
        (ingest / f"{INGEST_TMP_PREFIX}B").mkdir(parents=True)

        lockout = tmp_path / "lock"
        lockout.write_text("x")
        old = time.time() - (LOCKOUT_STALE_AGE_S + 100)
        import os

        os.utime(lockout, (old, old))

        cleaned = sweep_orphans(
            [
                SweepRoot(disk, RootKind.MEDIA_TREE),
                SweepRoot(ingest, RootKind.INGEST_DIR),
                SweepRoot(lockout, RootKind.LOCKOUT_FILE),
            ],
            dry_run=False,
        )

        assert cleaned == 3


class TestStageMediumName:
    """An entry is named back by the medium it was made for (row 411)."""

    @pytest.mark.parametrize("prefix", [DISPATCH_TMP_PREFIX, REPLACE_NEW_PREFIX, REPLACE_OLD_PREFIX, MERGE_TMP_PREFIX])
    @pytest.mark.parametrize(
        ("category", "name"),
        [("movies", "Heat (1995)"), ("tv_shows_animation", "Over_the_Garden_Wall"), ("films", "2001 A Space Odyssey")],
    )
    def test_a_stage_beside_the_categories_reads_back_its_medium(self, prefix: str, category: str, name: str) -> None:
        """The stage's name, made by ``_stage_name``, gives back the media name without its category."""
        entry = _stage_name(prefix, Path("/disk") / category / name)

        assert stage_medium_name(entry, prefix) == name

    @pytest.mark.parametrize(
        ("entry", "prefix", "name"),
        [
            ("_tmp_dispatch_Big Chicken (2026)", LEGACY_DISPATCH_TMP_PREFIX, "Big Chicken (2026)"),
            (".ingest_tmp_Silo", INGEST_TMP_PREFIX, "Silo"),
            (".ingest_tmp_12_Monkeys", INGEST_TMP_PREFIX, "12_Monkeys"),
        ],
    )
    def test_an_entry_inside_a_category_drops_only_its_marker(self, entry: str, prefix: str, name: str) -> None:
        """A legacy stage and an ingest copy carry no category: only the marker goes."""
        assert stage_medium_name(entry, prefix) == name


class _RecordingJournal:
    """A destruction port that records each row and whether its path existed when it was written."""

    def __init__(self) -> None:
        """Start with no row."""
        self.rows: list[tuple[str, str, str | None, bool]] = []

    def record(
        self,
        *,
        op: str,
        path: Path | str,
        actor: str,
        detail: str | None = None,
        run_uid: str | None = None,
    ) -> None:
        """Keep ``(op, path, detail, path existed)``.

        Args:
            op: The operation kind.
            path: The path acted on.
            actor: What acted.
            detail: The row's sentence.
            run_uid: The run, unused.
        """
        self.rows.append((op, str(path), detail, Path(path).exists()))

    def reachable(self) -> bool:
        """Answer always.

        Returns:
            True.
        """
        return True


def _rmtree_that_always_works(path: Path) -> None:
    """Remove a tree whatever its modes: a removal that never fails.

    Args:
        path: The tree.
    """
    for folder, dirs, _files in os.walk(path):
        for name in dirs:
            os.chmod(os.path.join(folder, name), 0o700)
    os.chmod(path, 0o700)
    for folder, dirs, _files in os.walk(path):
        for name in dirs:
            os.chmod(os.path.join(folder, name), 0o700)
    shutil.rmtree(path)


class TestMergeBackupNeverLost:
    """A ``.merge_backup`` may hold the only copy of a library episode: the sweep never deletes it (row 645, 1a)."""

    def test_backup_episode_restored_into_its_free_place(self, tmp_path: Path) -> None:
        """An episode the purge moved aside before a crash goes back into the library."""
        media = tmp_path / "tv_shows" / "Show (2024)"
        parked = media / MERGE_BACKUP_NAME / "Saison 01" / "S01E01 - Old.mkv"
        parked.parent.mkdir(parents=True)
        parked.write_bytes(b"only copy")

        sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)

        assert (media / "Saison 01" / "S01E01 - Old.mkv").read_bytes() == b"only copy"
        assert not (media / MERGE_BACKUP_NAME).exists()

    def test_backup_kept_when_its_place_is_taken(self, tmp_path: Path) -> None:
        """A backed-up file whose place holds another file is left in the backup, never deleted."""
        media = tmp_path / "tv_shows" / "Show (2024)"
        (media / "Saison 01").mkdir(parents=True)
        (media / "Saison 01" / "S01E01.mkv").write_bytes(b"new")
        parked = media / MERGE_BACKUP_NAME / "Saison 01" / "S01E01.mkv"
        parked.parent.mkdir(parents=True)
        parked.write_bytes(b"old")

        sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)

        assert parked.read_bytes() == b"old"
        assert (media / "Saison 01" / "S01E01.mkv").read_bytes() == b"new"

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder of mode 000")
    def test_backup_behind_an_unreadable_folder_is_left_and_reported(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A backup folder the sweep cannot list is not proven empty: left, reported, never removed (finding 2).

        The removal is made to succeed whatever it is handed, so nothing rests on it failing.
        """
        media = tmp_path / "tv_shows" / "Show (2024)"
        hidden = media / MERGE_BACKUP_NAME / "Saison 01"
        hidden.mkdir(parents=True)
        (hidden / "S01E01.mkv").write_bytes(b"only copy")
        monkeypatch.setattr("personalscraper.dispatch.crash_recovery.force_rmtree", _rmtree_that_always_works)
        monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", _rmtree_that_always_works)
        hidden.chmod(0)
        try:
            with caplog.at_level(logging.ERROR):
                swept = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False)
        finally:
            hidden.chmod(0o700)

        assert swept == 0
        assert (hidden / "S01E01.mkv").read_bytes() == b"only copy"
        assert "merge_backup_left" in [
            dict(record.msg).get("event") for record in caplog.records if isinstance(record.msg, dict)
        ]

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder of mode 000")
    def test_restore_after_a_failed_merge_keeps_a_backup_it_cannot_list(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed merge's restore leaves a backup holding a folder it cannot read (finding 2)."""
        dest = tmp_path / "Show (2024)"
        backup = dest / MERGE_BACKUP_NAME
        hidden = backup / "Saison 01"
        hidden.mkdir(parents=True)
        (hidden / "S01E01.mkv").write_bytes(b"only copy")
        monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", _rmtree_that_always_works)
        hidden.chmod(0)
        try:
            restore_merge_backup(dest, backup)
        finally:
            hidden.chmod(0o700)

        assert (hidden / "S01E01.mkv").read_bytes() == b"only copy"

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder of mode 000")
    def test_a_tree_holding_an_unreadable_folder_raises_os_error_only(self, tmp_path: Path) -> None:
        """``force_rmtree`` over a folder it cannot list ends in an OSError, never a TypeError (finding 2)."""
        tree = tmp_path / f"{DISPATCH_TMP_PREFIX}Movie (2024)"
        hidden = tree / "sub"
        hidden.mkdir(parents=True)
        (hidden / "f.mkv").write_bytes(b"x")
        hidden.chmod(0)
        try:
            with contextlib.suppress(OSError):
                force_rmtree(tree)
        finally:
            if hidden.exists():
                hidden.chmod(0o700)

    def test_a_partly_taken_backup_gives_back_the_free_file_and_keeps_the_other(self, tmp_path: Path) -> None:
        """One place free, one taken: the free file goes back with a move row, the other stays (finding 9)."""
        media = tmp_path / "tv_shows" / "Show (2024)"
        (media / "Saison 01").mkdir(parents=True)
        (media / "Saison 01" / "S01E02.mkv").write_bytes(b"new e2")
        backup = media / MERGE_BACKUP_NAME / "Saison 01"
        backup.mkdir(parents=True)
        (backup / "S01E01.mkv").write_bytes(b"old e1")
        (backup / "S01E02.mkv").write_bytes(b"old e2")
        journal = _RecordingJournal()

        swept = sweep_orphans([_media_tree_root(tmp_path)], dry_run=False, destruction=journal)

        assert swept == 0
        assert (media / "Saison 01" / "S01E01.mkv").read_bytes() == b"old e1"
        assert (media / "Saison 01" / "S01E02.mkv").read_bytes() == b"new e2"
        assert (backup / "S01E02.mkv").read_bytes() == b"old e2"
        parked = backup / "S01E01.mkv"
        assert [(op, path, detail) for op, path, detail, _existed in journal.rows] == [
            ("move", str(parked), f"{parked} -> {media / 'Saison 01' / 'S01E01.mkv'}")
        ]

    def test_sweep_journals_its_removal_before_and_after(self, tmp_path: Path) -> None:
        """A swept stage has an intent row written while it still exists, then a closing row (1b)."""
        orphan = tmp_path / f"{DISPATCH_TMP_PREFIX}Movie (2024)"
        orphan.mkdir(parents=True)
        journal = _RecordingJournal()

        sweep_orphans([_media_tree_root(tmp_path)], dry_run=False, destruction=journal)

        assert not orphan.exists()
        assert [(op, path, existed) for op, path, _detail, existed in journal.rows] == [
            ("delete", str(orphan), True),
            ("delete", str(orphan), False),
        ]
        assert journal.rows[0][2] is not None and journal.rows[0][2].startswith("intent: ")


class TestCaseRenameCutHalfWay:
    """A medium's folder killed between the two halves of a case-only rename: named back, never removed."""

    def test_it_takes_its_name_back(self, tmp_path: Path) -> None:
        """The medium is found again under the name its records hold."""
        left = tmp_path / "films" / "Flow (2024).case-rename-tmp-1"
        left.mkdir(parents=True)
        (left / "Flow.mkv").write_bytes(b"x")

        assert sweep_orphans([_media_tree_root(tmp_path)], dry_run=False) == 1

        assert (tmp_path / "films" / "Flow (2024)" / "Flow.mkv").read_bytes() == b"x"
        assert not left.exists()

    def test_it_stays_when_its_place_is_taken(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """Two folders for one name: both stay, and the line is an error."""
        left = tmp_path / "films" / "Flow (2024).case-rename-tmp"
        left.mkdir(parents=True)
        (tmp_path / "films" / "Flow (2024)").mkdir()

        assert sweep_orphans([_media_tree_root(tmp_path)], dry_run=False) == 0

        assert left.is_dir()
        assert any(record.levelname == "ERROR" for record in caplog.records)

    def test_a_disk_answering_errors_is_said_and_the_next_one_is_swept(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """One sick disk neither stops the sweep nor hides itself."""
        sick, healthy = tmp_path / "sick", tmp_path / "healthy"
        (sick / "films" / "Dune (2021)").mkdir(parents=True)
        (healthy / "films" / "Flow (2024).case-rename-tmp").mkdir(parents=True)
        is_dir = Path.is_dir

        def _answers(self: Path, **kwargs: bool) -> bool:
            if self.is_relative_to(sick):
                raise OSError(errno.EIO, "Input/output error", str(self))
            return is_dir(self, **kwargs)

        monkeypatch.setattr(Path, "is_dir", _answers)

        assert sweep_orphans([_media_tree_root(sick), _media_tree_root(healthy)], dry_run=False) == 1

        assert (healthy / "films" / "Flow (2024)").exists()
        said = [r for r in caplog.records if "orphan_sweep_root_unread" in r.getMessage()]
        assert [r.levelname for r in said] == ["ERROR"] and str(sick) in said[0].getMessage()
