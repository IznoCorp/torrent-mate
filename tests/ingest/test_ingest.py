"""Tests for ingest orchestration — run_ingest() entry point.

Covers the run_ingest orchestrator with mocked QBitClient, IngestTracker,
and filesystem operations. Tests the main dispatch paths: no torrents,
already ingested, copy (seeding), move (done), disk space check, verify
fail, dry run, and multiple torrents.
"""

import errno
import logging
import shutil
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._errors import TorrentAuthError, TorrentUnreachableError
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.delete_permit import ObligationState
from personalscraper.core.event_bus import EventBus
from personalscraper.ingest import ingest
from personalscraper.ingest.ingest import (
    _check_disk_space,
    _get_dir_size,
    _is_orphan_tracker_entry,
    _sweep_ingest_orphans,
    _verify_transfer,
    run_ingest,
    transfer_torrent,
)
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests.fixtures.config import CANONICAL_STAGING_DIRS


class TestIsOrphanTrackerEntry:
    """Regression tests for the ingest_dir carve-out in _is_orphan_tracker_entry.

    The function probes whether a tracker entry recorded by ingest is an
    orphan (its dest_path no longer exists).  The carve-out for paths inside
    ``ingest_dir`` exists because sort consumes ingest staging files into
    category dirs without rewriting tracker entries; without the carve-out
    the warning fires on every pipeline run after the first successful sort.
    """

    def test_no_dest_path_is_not_orphan(self) -> None:
        """Legacy entries without dest_path return False (no opinion)."""
        assert _is_orphan_tracker_entry({"hash": "abc"}) is False
        assert _is_orphan_tracker_entry({"hash": "abc", "dest_path": ""}) is False

    def test_existing_dest_path_is_not_orphan(self, tmp_path: Path) -> None:
        """Existing dest_path returns False regardless of ingest_dir."""
        existing = tmp_path / "movie"
        existing.mkdir()
        assert _is_orphan_tracker_entry({"dest_path": str(existing)}) is False

    def test_missing_outside_ingest_dir_is_orphan(self, tmp_path: Path) -> None:
        """A missing path outside ingest_dir is the real orphan signal."""
        missing = tmp_path / "category" / "movie"
        ingest_dir = tmp_path / "ingest_staging"
        ingest_dir.mkdir()
        # Without ingest_dir context: any missing path is orphan.
        assert _is_orphan_tracker_entry({"dest_path": str(missing)}) is True
        # With ingest_dir context: outside ingest_dir is still orphan.
        assert _is_orphan_tracker_entry({"dest_path": str(missing)}, ingest_dir) is True

    def test_missing_inside_ingest_dir_is_carved_out(self, tmp_path: Path) -> None:
        """A missing path inside ingest_dir is treated as 'sort consumed it'."""
        ingest_dir = tmp_path / "ingest_staging"
        ingest_dir.mkdir()
        consumed = ingest_dir / "freshly-sorted-movie"
        # consumed never created — sort moved it out of ingest_staging
        assert _is_orphan_tracker_entry({"dest_path": str(consumed)}, ingest_dir) is False


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


class TestGetDirSize:
    """Tests for _get_dir_size helper."""

    def test_file_size(self, tmp_path: Path) -> None:
        """Should return file size for a single file."""
        f = tmp_path / "test.mkv"
        f.write_bytes(b"\x00" * 2048)
        assert _get_dir_size(f) == 2048

    def test_dir_size(self, tmp_path: Path) -> None:
        """Should return total size of all files in directory."""
        (tmp_path / "a.mkv").write_bytes(b"\x00" * 1000)
        (tmp_path / "b.mkv").write_bytes(b"\x00" * 500)
        assert _get_dir_size(tmp_path) == 1500

    def test_empty_dir(self, tmp_path: Path) -> None:
        """Empty directory should return 0."""
        assert _get_dir_size(tmp_path) == 0


class TestVerifyTransfer:
    """Tests for _verify_transfer helper."""

    def test_matching_sizes(self, tmp_path: Path) -> None:
        """Should return True when sizes match."""
        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 1024)
        (dst / "file.mkv").write_bytes(b"\x00" * 1024)
        assert _verify_transfer(src, dst) is True

    def test_missing_dest(self, tmp_path: Path) -> None:
        """Should return False when dest doesn't exist."""
        src = tmp_path / "src"
        src.mkdir()
        assert _verify_transfer(src, tmp_path / "nonexistent") is False

    def test_size_mismatch(self, tmp_path: Path) -> None:
        """Should return False when sizes differ."""
        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 1024)
        (dst / "file.mkv").write_bytes(b"\x00" * 512)
        assert _verify_transfer(src, dst) is False


class TestSweepIngestOrphans:
    """Tests for the ingest ``_sweep_ingest_orphans`` adapter.

    The sweep LOGIC is pinned in tests/dispatch/test_crash_recovery.py
    (TestIngestDirSweep); these assert the ingest-step adapter's wiring.
    """

    def test_cleanup_orphan(self, tmp_path: Path) -> None:
        """Should remove .ingest_tmp_* directories."""
        orphan = tmp_path / ".ingest_tmp_Movie"
        orphan.mkdir()
        (orphan / "file.mkv").write_bytes(b"\x00" * 100)

        removed = _sweep_ingest_orphans(tmp_path, dry_run=False, recover_orphans=True)

        assert removed == 1
        assert not orphan.exists()

    def test_ignore_non_temp(self, tmp_path: Path) -> None:
        """Should not remove directories without the prefix."""
        normal = tmp_path / "Movie (2024)"
        normal.mkdir()

        removed = _sweep_ingest_orphans(tmp_path, dry_run=False, recover_orphans=True)

        assert removed == 0
        assert normal.exists()

    def test_recover_orphans_false_is_noop(self, tmp_path: Path) -> None:
        """The full-run path (recover_orphans=False) never sweeps — boot owns it."""
        orphan = tmp_path / ".ingest_tmp_Movie"
        orphan.mkdir()

        removed = _sweep_ingest_orphans(tmp_path, dry_run=False, recover_orphans=False)

        assert removed == 0
        assert orphan.exists()  # untouched — boot's sweep is the single owner


class TestCheckDiskSpace:
    """Tests for _check_disk_space helper."""

    def test_enough_space(self, tmp_path: Path) -> None:
        """Should return True when there is enough free space."""
        # tmp_path is on a real filesystem with plenty of space
        result = _check_disk_space(tmp_path, 1024, 0)
        assert result is True

    def test_insufficient_space(self, tmp_path: Path) -> None:
        """Should return False when min_free_gb is impossibly high."""
        result = _check_disk_space(tmp_path, 0, 999999)
        assert result is False


# ---------------------------------------------------------------------------
# transfer_torrent
# ---------------------------------------------------------------------------


class TestTransferTorrent:
    """Tests for transfer_torrent function."""

    def test_dry_run_no_transfer(self, tmp_path: Path) -> None:
        """Dry run should return True without moving/copying."""
        src = tmp_path / "src"
        src.mkdir()
        dest = tmp_path / "dest"

        result = transfer_torrent(src, dest, copy=True, dry_run=True)

        assert result is True
        assert src.exists()
        assert not dest.exists()

    def test_copy_directory(self, tmp_path: Path) -> None:
        """Copy should create dest and keep source."""
        src = tmp_path / "source"
        src.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 1024)
        dest = tmp_path / "dest"

        result = transfer_torrent(src, dest, copy=True)

        assert result is True
        assert src.exists()
        assert dest.exists()
        assert (dest / "file.mkv").exists()

    def test_move_directory(self, tmp_path: Path) -> None:
        """Move should create dest and remove source."""
        src = tmp_path / "source"
        src.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 1024)
        dest = tmp_path / "dest"

        result = transfer_torrent(src, dest, copy=False)

        assert result is True
        assert not src.exists()
        assert dest.exists()

    def test_copy_file(self, tmp_path: Path) -> None:
        """Copy should work for single files too."""
        src = tmp_path / "movie.mkv"
        src.write_bytes(b"\x00" * 2048)
        dest = tmp_path / "dest_movie.mkv"

        result = transfer_torrent(src, dest, copy=True)

        assert result is True
        assert src.exists()
        assert dest.exists()

    @staticmethod
    def _season(tmp_path: Path) -> Path:
        """Build a two-file season pack: one file at the root, one in a subfolder.

        Args:
            tmp_path: Root of the test tree.

        Returns:
            The season pack's directory.
        """
        src = tmp_path / "The Rookie S01"
        (src / "Extras").mkdir(parents=True)
        (src / "e01.mkv").write_bytes(b"\x01" * 1024)
        (src / "Extras" / "bonus.mkv").write_bytes(b"\x02" * 512)
        return src

    def test_copy_clones_each_file_on_the_same_volume(self, tmp_path: Path) -> None:
        """On the same APFS volume a seeding torrent is cloned file by file, not copied."""
        src = self._season(tmp_path)
        dest = tmp_path / "staging" / "The Rookie S01"
        cloned: list[str] = []

        def clone(s: Path, d: Path) -> None:
            cloned.append(Path(s).name)
            shutil.copy2(s, d)

        with (
            patch("personalscraper.ingest.ingest._clones_in_place", return_value=True),
            patch("personalscraper.ingest.ingest._clone_file", side_effect=clone),
        ):
            assert transfer_torrent(src, dest, copy=True) is True

        assert sorted(cloned) == ["bonus.mkv", "e01.mkv"]
        assert (dest / "e01.mkv").read_bytes() == b"\x01" * 1024
        assert (dest / "Extras" / "bonus.mkv").read_bytes() == b"\x02" * 512
        assert (src / "e01.mkv").exists()

    def test_copy_falls_back_to_a_real_copy_when_the_clone_fails(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A clone that fails still copies every file, and each fallback is logged with its reason."""
        src = self._season(tmp_path)
        dest = tmp_path / "staging" / "The Rookie S01"

        with (
            patch("personalscraper.ingest.ingest._clones_in_place", return_value=True),
            patch("personalscraper.ingest.ingest._clone_file", side_effect=OSError(errno.ENOTSUP, "no clone")),
            caplog.at_level(logging.WARNING, logger="ingest"),
        ):
            assert transfer_torrent(src, dest, copy=True) is True

        assert (dest / "e01.mkv").read_bytes() == b"\x01" * 1024
        assert (dest / "Extras" / "bonus.mkv").read_bytes() == b"\x02" * 512
        fallbacks = [
            r.msg for r in caplog.records if isinstance(r.msg, dict) and r.msg.get("event") == "clone_fallback"
        ]
        assert len(fallbacks) == 2
        assert all("no clone" in str(msg.get("reason")) for msg in fallbacks)

    def test_copy_across_volumes_never_clones(self, tmp_path: Path) -> None:
        """Source and staging on different volumes: a real copy, no clone attempted."""
        src = self._season(tmp_path)
        dest = tmp_path / "staging" / "The Rookie S01"

        with (
            patch("personalscraper.ingest.ingest._clones_in_place", return_value=False),
            patch("personalscraper.ingest.ingest._clone_file") as clone,
        ):
            assert transfer_torrent(src, dest, copy=True) is True

        clone.assert_not_called()
        assert (dest / "e01.mkv").read_bytes() == b"\x01" * 1024

    @pytest.mark.parametrize(("fs_type", "clones"), [("apfs", True), ("hfs", False), (None, False)])
    def test_only_an_apfs_volume_clones(self, tmp_path: Path, fs_type: str | None, clones: bool) -> None:
        """Same volume is not enough: only APFS clones, any other filesystem is charged and copied."""
        src = self._season(tmp_path)

        with (
            patch("personalscraper.ingest.ingest._CLONEFILE", object()),
            patch("personalscraper.ingest.ingest._fs_type", return_value=fs_type),
        ):
            assert ingest._clones_in_place(src, tmp_path) is clones

    @pytest.mark.skipif(sys.platform != "darwin", reason="statfs(2) is read on macOS only")
    def test_this_macs_tmp_path_reads_as_apfs(self, tmp_path: Path) -> None:
        """``statfs`` names the filesystem: this Mac's ``tmp_path`` is on APFS."""
        assert ingest._fs_type(tmp_path) == "apfs"

    @pytest.mark.skipif(sys.platform != "darwin", reason="clonefile(2) is macOS only")
    def test_copy_really_clones_on_apfs(self, tmp_path: Path) -> None:
        """On this Mac's APFS ``tmp_path`` the real ``clonefile`` runs and the clone matches."""
        src = self._season(tmp_path)
        dest = tmp_path / "staging" / "The Rookie S01"

        with (
            patch("personalscraper.ingest.ingest._clone_file", wraps=ingest._clone_file) as clone,
            patch("personalscraper.ingest.ingest.shutil.copy2", wraps=shutil.copy2) as fallback,
        ):
            assert transfer_torrent(src, dest, copy=True) is True

        assert clone.call_count == 2
        fallback.assert_not_called()  # every clone succeeded: no real copy was made
        assert (dest / "e01.mkv").read_bytes() == b"\x01" * 1024
        assert (dest / "Extras" / "bonus.mkv").read_bytes() == b"\x02" * 512


# ---------------------------------------------------------------------------
# run_ingest orchestration
# ---------------------------------------------------------------------------


def _make_torrent(name: str, torrent_hash: str) -> MagicMock:
    """Create a mock torrent object."""
    t = MagicMock()
    t.name = name
    t.hash = torrent_hash
    return t


def _make_config(tmp_path: Path) -> MagicMock:
    """Create a minimal config mock with staging_dirs and staging path.

    Args:
        tmp_path: Temporary directory used as the staging root.

    Returns:
        MagicMock with staging_dirs, paths, torrent, and ingest configured.
    """
    c = MagicMock()
    c.staging_dirs = CANONICAL_STAGING_DIRS
    c.paths.staging_dir = tmp_path
    c.paths.data_dir = tmp_path / "data"
    c.paths.data_dir.mkdir(parents=True, exist_ok=True)
    c.ingest.min_ratio = 0.0  # disable ratio guard — matches IngestConfig default
    c.ingest.force_copy = False  # a MagicMock attr would be truthy — pin the default
    c.thresholds.min_free_space_staging_gb = 0  # disable disk-space guard in tests
    c.torrent.active = True
    c.torrent.active_scope.return_value = None  # no client scope: the whole client, as before
    c.torrent.client_off.return_value = False  # a MagicMock would be truthy — the active client is asked for
    return c


class TestRunIngest:
    """Tests for run_ingest orchestrator."""

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_no_completed_torrents(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        """No completed torrents should return success_count=0."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        mock_client = MagicMock()
        mock_client.get_completed.return_value = []
        mock_client.get_all_hashes.return_value = set()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.success_count == 0
        assert report.error_count == 0

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_already_ingested_skip(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Already-ingested torrents should be skipped."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        mock_client = MagicMock()
        torrent = _make_torrent("Movie (2024)", "abc123")
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"abc123"}
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = True
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.skip_count == 1
        assert report.success_count == 0

    @patch("personalscraper.ingest.ingest.transfer_torrent", return_value=True)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_copy_seeding(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Seeding torrent should be copied (not moved)."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("SeedingMovie", "hash1")
        source = tmp_path / "complete" / "SeedingMovie"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hash1"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = True
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.success_count == 1
        mock_transfer.assert_called_once()
        call_kwargs = mock_transfer.call_args
        assert call_kwargs[1].get("copy") is True or call_kwargs[0][2] is True

    @patch("personalscraper.ingest.ingest.transfer_torrent", return_value=True)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_done_without_a_seed_checker_is_copied(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """A completed torrent not seeding, with no checker wired, is copied: nothing is known of its seed.

        Assertion reversed by the auditor's ruling A1, reading 2 (it asserted a move).
        """
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("DoneMovie", "hash2")
        source = tmp_path / "complete" / "DoneMovie"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hash2"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.success_count == 1
        mock_transfer.assert_called_once()
        call_kwargs = mock_transfer.call_args
        assert call_kwargs[1].get("copy") is True or call_kwargs[0][2] is True

    @patch("personalscraper.ingest.ingest.transfer_torrent", return_value=True)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_paused_with_active_obligation_is_copied(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """§7 HnR — a not-seeding torrent that still owes a seed is COPIED, not moved.

        Red-on-old: with no obligation check, a paused/stopped torrent was
        classified not-seeding → MOVED → its download-dir payload destroyed →
        the seed the tracker still expects is broken (a hit-and-run). The
        fail-safe now copies it.
        """
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("PausedOwing", "hashOwe")
        source = tmp_path / "complete" / "PausedOwing"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hashOwe"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = False  # paused / stopped
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        # The seed checker reports a live obligation for this hash.
        seed_checker = MagicMock()
        seed_checker.obligation_state.return_value = ObligationState.OWED

        report = run_ingest(
            settings,
            config=_make_config(tmp_path),
            event_bus=EventBus(),
            torrent_client=mock_client,
            seed_checker=seed_checker,
        )

        assert report.success_count == 1
        seed_checker.obligation_state.assert_called_once_with(torrent)
        assert mock_transfer.call_args[1].get("copy") is True
        # A copy must NOT remove the torrent from the client (it keeps seeding).
        mock_client.delete.assert_not_called()

    @patch("personalscraper.ingest.ingest.transfer_torrent", return_value=True)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_paused_origin_of_an_unanswered_publication_is_copied(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """K7 § 2.9 — a publication that may be online keeps its files, the origin paused or not."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("Published", "hashpub")
        source = tmp_path / "complete" / "Published"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hashpub"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = False  # paused / stopped
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        publications = store.publications
        assert publications.prepare("hashpub", "c411", title="Published", sheet_digest="d", asked_by="a", at=1.0)
        assert publications.claim_sending("hashpub", "c411", at=2.0)
        assert publications.unanswered("hashpub", "c411")

        try:
            report = run_ingest(
                settings,
                config=_make_config(tmp_path),
                event_bus=EventBus(),
                torrent_client=mock_client,
                seed_checker=DeleteAuthority(store, event_bus=EventBus()),
            )
        finally:
            store.close()

        assert report.success_count == 1
        assert mock_transfer.call_args[1].get("copy") is True
        mock_client.delete.assert_not_called()

    @patch("personalscraper.ingest.ingest.transfer_torrent", return_value=True)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_move_removes_torrent_from_client(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """A moved torrent (no obligation, not seeding) is removed from the client.

        Moving relocates the payload out of the download dir; leaving the
        torrent registered would turn it into a missingFiles/error entry
        (a dangling « en erreur » download). It must be removed, files kept
        (delete_files=False, they are now in staging).
        """
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("DoneNoOwe", "hashDone")
        source = tmp_path / "complete" / "DoneNoOwe"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hashDone"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        seed_checker = MagicMock()
        seed_checker.obligation_state.return_value = ObligationState.FREE

        report = run_ingest(
            settings,
            config=_make_config(tmp_path),
            event_bus=EventBus(),
            torrent_client=mock_client,
            seed_checker=seed_checker,
        )

        assert report.success_count == 1
        assert mock_transfer.call_args[1].get("copy") is False
        mock_client.delete.assert_called_once_with("hashDone", delete_files=False)

    @patch("personalscraper.ingest.ingest.transfer_torrent", return_value=True)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_force_copy_config_always_copies(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """``ingest.force_copy=True`` copies even a done, unobligated torrent."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("DoneForceCopy", "hashFC")
        source = tmp_path / "complete" / "DoneForceCopy"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hashFC"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        config = _make_config(tmp_path)
        config.ingest.force_copy = True

        report = run_ingest(settings, config=config, event_bus=EventBus(), torrent_client=mock_client)

        assert report.success_count == 1
        assert mock_transfer.call_args[1].get("copy") is True
        mock_client.delete.assert_not_called()

    @patch("personalscraper.ingest.ingest._check_disk_space", return_value=False)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_disk_space_fail(
        self,
        mock_tracker_cls: MagicMock,
        mock_space: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Insufficient disk space should skip the torrent."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        config = _make_config(tmp_path)
        config.thresholds.min_free_space_staging_gb = 999

        torrent = _make_torrent("BigMovie", "hash3")
        source = tmp_path / "complete" / "BigMovie"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hash3"}
        mock_client.get_content_path.return_value = source
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=config, event_bus=EventBus(), torrent_client=mock_client)

        assert report.skip_count == 1
        assert report.success_count == 0

    @patch("personalscraper.ingest.ingest.transfer_torrent", return_value=False)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_transfer_fail(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Transfer failure should increment error_count."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("FailMovie", "hash4")
        source = tmp_path / "complete" / "FailMovie"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hash4"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.error_count == 1
        assert report.success_count == 0

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_dry_run(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Dry run should not sweep ingest orphans or mark ingested."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("DryMovie", "hash5")
        source = tmp_path / "complete" / "DryMovie"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hash5"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(
            settings, dry_run=True, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client
        )

        assert report.success_count == 1
        mock_tracker.mark_ingested.assert_not_called()

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_step_report_counts(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        """StepReport should have correct name and initial counts."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        mock_client = MagicMock()
        mock_client.get_completed.return_value = []
        mock_client.get_all_hashes.return_value = set()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.name == "ingest"
        assert report.success_count == 0
        assert report.skip_count == 0
        assert report.error_count == 0

    @patch("personalscraper.ingest.ingest.transfer_torrent", return_value=True)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_multiple_torrents(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Multiple torrents: 1 seeding (copy) + 1 done (move) + 1 already ingested."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        t1 = _make_torrent("Seeding", "h1")
        t2 = _make_torrent("Done", "h2")
        t3 = _make_torrent("Already", "h3")

        src1 = tmp_path / "complete" / "Seeding"
        src2 = tmp_path / "complete" / "Done"
        for s in (src1, src2):
            s.mkdir(parents=True, exist_ok=True)
            (s / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [t1, t2, t3]
        mock_client.get_all_hashes.return_value = {"h1", "h2", "h3"}
        mock_client.get_content_path.side_effect = [src1, src2]
        mock_client.is_seeding.side_effect = [True, False]
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        # t3 is already ingested
        mock_tracker = MagicMock()
        mock_tracker.is_ingested.side_effect = [False, False, True]
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.success_count == 2
        assert report.skip_count == 1

    def test_no_torrent_client_returns_error(
        self,
        tmp_path: Path,
    ) -> None:
        """Passing ``torrent_client=None`` returns an error report (DESIGN D9).

        The torrent client is boot-wired into ``AppContext`` (DESIGN D3); when
        no client is configured the wired value is ``None`` and ``run_ingest``
        must surface a clear error instead of building one inline.
        """
        settings = MagicMock()

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=None)

        assert report.error_count == 1
        assert [r.code for r in report.reasons] == [StepReasonCode.INGEST_NO_TORRENT_CLIENT]
        assert report.details == []

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_content_path_missing(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Missing content path should increment skip_count (file likely already processed)."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("Ghost", "hash6")

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hash6"}
        mock_client.get_content_path.return_value = tmp_path / "nonexistent"
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.skip_count == 1
        # Escalated to error because ALL torrents had missing content
        assert report.error_count == 1
        assert StepReasonCode.INGEST_ALL_CONTENT_MISSING in [r.code for r in report.reasons]
        assert report.details == []

    @patch("personalscraper.ingest.ingest.transfer_torrent")
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_one_torrent_failure_does_not_block_others(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """OSError on one transfer should not prevent the others from completing."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        t1 = _make_torrent("Good1", "h1")
        t2 = _make_torrent("Bad", "h2")
        t3 = _make_torrent("Good2", "h3")

        for name in ("Good1", "Bad", "Good2"):
            src = tmp_path / "complete" / name
            src.mkdir(parents=True)
            (src / "file.mkv").write_bytes(b"\x00" * 100)

        src1 = tmp_path / "complete" / "Good1"
        src2 = tmp_path / "complete" / "Bad"
        src3 = tmp_path / "complete" / "Good2"

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [t1, t2, t3]
        mock_client.get_all_hashes.return_value = {"h1", "h2", "h3"}
        mock_client.get_content_path.side_effect = [src1, src2, src3]
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        # 2nd call raises OSError, 1st and 3rd succeed
        mock_transfer.side_effect = [True, OSError("Disk I/O error"), True]

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.success_count == 2
        assert report.error_count == 1
        assert StepReason(StepReasonCode.INGEST_ITEM_FAILED, {"name": "Bad", "errorClass": "OSError"}) in report.reasons
        assert report.details == []

    @patch("personalscraper.ingest.ingest.transfer_torrent")
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_consecutive_errors_abort_loop(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Two consecutive identical errors should abort the loop (systemic failure)."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        t1 = _make_torrent("Fail1", "h1")
        t2 = _make_torrent("Fail2", "h2")
        t3 = _make_torrent("NeverReached", "h3")

        for name in ("Fail1", "Fail2", "NeverReached"):
            src = tmp_path / "complete" / name
            src.mkdir(parents=True)
            (src / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [t1, t2, t3]
        mock_client.get_all_hashes.return_value = {"h1", "h2", "h3"}
        mock_client.get_content_path.side_effect = [
            tmp_path / "complete" / "Fail1",
            tmp_path / "complete" / "Fail2",
            tmp_path / "complete" / "NeverReached",
        ]
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        # Both transfers raise the same error type → triggers abort after 2nd
        mock_transfer.side_effect = [OSError("Disk dead"), OSError("Disk dead")]

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        # 2 errors, loop aborted before reaching torrent 3
        assert report.error_count == 2
        assert report.success_count == 0
        assert StepReasonCode.INGEST_ABORTED in [r.code for r in report.reasons]
        # Transfer was only called twice (3rd torrent never reached)
        assert mock_transfer.call_count == 2

    def test_forbidden_403_actionable_message(
        self,
        tmp_path: Path,
    ) -> None:
        """TorrentAuthError(403) should produce an IP-banned message, not generic unreachable.

        The client layer translates ``qbittorrentapi.Forbidden403Error`` into the
        family-neutral :class:`TorrentAuthError` (403) at the protocol boundary
        (``QBitClient.get_completed``); ingest sees only the neutral error.
        """
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        mock_client = MagicMock()
        mock_client.get_completed.side_effect = TorrentAuthError(
            provider="qbittorrent",
            http_status=403,
            message=(
                "qBittorrent get_completed auth blocked (IP banned): forbidden. "
                "Fix: unban IP in qBit > Preferences > Web UI > IP Banning, or wait for the ban to expire."
            ),
        )

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.error_count >= 1
        # The code says the client refused us; the client's text is not carried.
        assert report.reasons == [StepReason(StepReasonCode.INGEST_CLIENT_AUTH_REFUSED, {"status": 403})]
        assert report.details == []

    def test_login_failed_actionable_message(
        self,
        tmp_path: Path,
    ) -> None:
        """TorrentAuthError(401) should produce a message mentioning auth or login.

        The client layer translates ``qbittorrentapi.LoginFailed`` into the
        neutral :class:`TorrentAuthError` (401) at the protocol boundary.
        """
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        mock_client = MagicMock()
        mock_client.get_completed.side_effect = TorrentAuthError(
            provider="qbittorrent",
            http_status=401,
            message="qBittorrent get_completed login failed: bad creds. Fix: check QBIT_USERNAME/QBIT_PASSWORD in .env",
        )

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.error_count >= 1
        assert report.reasons == [StepReason(StepReasonCode.INGEST_CLIENT_AUTH_REFUSED, {"status": 401})]
        assert report.details == []

    def test_api_connection_error_actionable_message(
        self,
        tmp_path: Path,
    ) -> None:
        """TorrentUnreachableError should produce a message mentioning unreachable or running.

        The client layer translates ``qbittorrentapi.APIConnectionError`` into the
        neutral :class:`TorrentUnreachableError` at the protocol boundary.
        """
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        mock_client = MagicMock()
        mock_client.get_completed.side_effect = TorrentUnreachableError(
            provider="qbittorrent",
            http_status=0,
            message=(
                "qBittorrent get_completed unreachable: Connection refused. "
                "Fix: verify qBit is running and Web UI is enabled."
            ),
        )

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.error_count >= 1
        assert report.reasons == [StepReason(StepReasonCode.INGEST_CLIENT_UNREACHABLE)]
        assert report.details == []

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_dest_already_exists_skip(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        """If destination already exists in staging, skip and mark ingested."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        torrent = _make_torrent("Existing", "hash7")
        source = tmp_path / "complete" / "Existing"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        # Destination already exists in 097-TEMP/ (where ingest deposits)
        dest = tmp_path / "097-TEMP" / "Existing"
        dest.mkdir(parents=True)
        (dest / "file.mkv").write_bytes(b"\x00" * 100)  # a whole copy: only a verified one is already ingested

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hash7"}
        mock_client.get_content_path.return_value = source
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.skip_count == 1
        mock_tracker.mark_ingested.assert_called_once()

    def test_ingest_unexpected_error_logs_and_increments(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Unexpected exception in get_completed() emits ingest_unexpected_error and increments error_count.

        The catch-all ``except Exception`` handler in ``run_ingest`` must emit
        the ``ingest_unexpected_error`` event with ``error_type`` set to the
        exception class name and must increment ``report.error_count``.

        Args:
            tmp_path: Pytest temporary directory fixture.
            caplog: Pytest log capture fixture.
        """
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"

        mock_client = MagicMock()
        mock_client.get_completed.side_effect = RuntimeError("boom")

        with caplog.at_level(logging.ERROR, logger="ingest"):
            report = run_ingest(
                settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client
            )

        assert report.error_count >= 1

        # Verify the ingest_unexpected_error event was emitted with error_type
        matching = [
            r for r in caplog.records if isinstance(r.msg, dict) and r.msg.get("event") == "ingest_unexpected_error"
        ]
        assert matching, "ingest event 'ingest_unexpected_error' was not emitted"
        # ``LogRecord.msg`` is typed as ``str | object`` so explicit narrowing
        # is required before reading dict keys.
        msg = matching[0].msg
        assert isinstance(msg, dict)
        assert msg.get("error_type") == "RuntimeError", (
            f"expected error_type='RuntimeError', got {msg.get('error_type')!r}"
        )

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_orphan_tracker_entry_emits_warning(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Already-ingested torrent whose recorded dest_path no longer exists triggers an orphan warning.

        Covers the orphan-tracker safety net branch (lines 339-350) where the
        ingest loop surfaces a warning so the operator can re-ingest. The
        recorded dest_path is set OUTSIDE the ingest_dir so the carve-out
        does not silence it.
        """
        settings = MagicMock()
        torrent = _make_torrent("Lost Movie", "orphan_hash")

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"orphan_hash"}
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        # Tracker says the torrent was previously ingested with a dest_path
        # that no longer exists outside the ingest_dir → real orphan signal.
        missing_final = tmp_path / "Disk1" / "movies" / "Lost Movie (2024)"
        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = True
        mock_tracker.get_entry.return_value = {
            "name": "Lost Movie",
            "action": "moved",
            "date": "2026-01-01T00:00:00",
            "dest_path": str(missing_final),
        }
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.skip_count == 1
        assert [r.code for r in report.reasons] == [StepReasonCode.INGEST_ORPHAN_ENTRY]
        assert report.warnings == []

    @patch("personalscraper.ingest.ingest.transfer_torrent", return_value=True)
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_torrent_ratio_missing_emits_warning(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Torrent missing the ratio attribute logs a diagnostic warning.

        Covers lines 361-366: when ``getattr(torrent, "ratio", None)`` is
        None (e.g. unexpected provider response), the loop emits the
        ``ingest.torrent_ratio_missing`` event and treats the ratio as 0.0
        so the rest of the loop continues.
        """
        settings = MagicMock()

        # Construct a torrent without the .ratio attribute via spec
        class _NoRatio:
            def __init__(self) -> None:
                self.name = "NoRatio"
                self.hash = "nr_hash"

        torrent = _NoRatio()
        # Ensure getattr returns None (attribute really absent)
        assert getattr(torrent, "ratio", None) is None

        source = tmp_path / "complete" / "NoRatio"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"nr_hash"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        config = _make_config(tmp_path)
        # Default min_ratio == 0 so the loop continues past the ratio gate.
        with caplog.at_level(logging.WARNING, logger="ingest"):
            report = run_ingest(settings, config=config, event_bus=EventBus(), torrent_client=mock_client)

        assert report.success_count == 1
        events = [r.msg for r in caplog.records if isinstance(r.msg, dict)]
        assert any(e.get("event") == "ingest.torrent_ratio_missing" for e in events)

    @patch("personalscraper.ingest.ingest.transfer_torrent")
    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_ratio_below_threshold_skips(
        self,
        mock_tracker_cls: MagicMock,
        mock_transfer: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Torrent below configured min_ratio is skipped without transfer.

        Covers the ``ratio_below_threshold`` branch — even when content
        exists, the ingest loop must skip the item before reaching transfer.
        """
        settings = MagicMock()

        torrent = _make_torrent("LowRatio", "lr_hash")
        torrent.ratio = 0.1  # below threshold

        source = tmp_path / "complete" / "LowRatio"
        source.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 100)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"lr_hash"}
        mock_client.get_content_path.return_value = source
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        config = _make_config(tmp_path)
        config.ingest.min_ratio = 1.0  # require ratio >= 1.0

        report = run_ingest(settings, config=config, event_bus=EventBus(), torrent_client=mock_client)

        assert report.skip_count == 1
        assert report.success_count == 0
        mock_transfer.assert_not_called()

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_already_in_staging_marks_ingested(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Source missing but found in a staging dir → mark ingested with found_in_staging.

        Covers lines 395-402: when the source path is gone but a folder of
        the same name already lives in one of the staging dirs (likely
        ingested before tracker existed), the loop records it as
        ``"found_in_staging"`` and skips the transfer.
        """
        settings = MagicMock()
        torrent = _make_torrent("AlreadyStaged", "as_hash")

        # Place a copy in the movies staging dir (001-MOVIES per CANONICAL_STAGING_DIRS)
        movies_dir = tmp_path / "001-MOVIES"
        movies_dir.mkdir(parents=True)
        staged = movies_dir / "AlreadyStaged"
        staged.mkdir()

        # Source path doesn't exist on disk
        missing_source = tmp_path / "complete" / "AlreadyStaged"

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"as_hash"}
        mock_client.get_content_path.return_value = missing_source
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.skip_count == 1
        # Tracker recorded the staged dest path
        mock_tracker.mark_ingested.assert_called_once()
        kwargs = mock_tracker.mark_ingested.call_args.kwargs
        # action argument is positional 2 (hash, name, action) plus dest_path kwarg
        args = mock_tracker.mark_ingested.call_args.args
        assert args[2] == "found_in_staging"
        assert kwargs.get("dest_path") == str(staged)

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_no_torrent_client_default_emits_warning(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Omitting ``torrent_client`` (default ``None``) errors and warns (DESIGN D9).

        Previously the ``else`` branch lazily built a ``QBitClient`` when
        ``config.torrent.active`` was falsey. That inline fallback is removed:
        the boot-wiring (DESIGN D3) hands ``None`` for an unconfigured client,
        and ``run_ingest`` returns an error report after emitting the
        ``ingest_no_torrent_client`` warning so operators can fix the config.
        """
        settings = MagicMock()

        config = _make_config(tmp_path)
        config.torrent.active = False

        mock_tracker = MagicMock()
        mock_tracker_cls.return_value = mock_tracker

        with caplog.at_level(logging.WARNING, logger="ingest"):
            report = run_ingest(settings, config=config, event_bus=EventBus())

        assert report.error_count == 1
        assert [r.code for r in report.reasons] == [StepReasonCode.INGEST_NO_TORRENT_CLIENT]
        assert report.details == []
        events = [r.msg for r in caplog.records if isinstance(r.msg, dict)]
        assert any(e.get("event") == "ingest_no_torrent_client" for e in events)

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_logout_exception_is_swallowed(
        self,
        mock_tracker_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Exceptions raised by client.logout() must not bubble out of run_ingest.

        Covers lines 486-487: the finally block silently swallows any
        exception from logout() so a flaky disconnect cannot mask the
        actual ingest report.
        """
        settings = MagicMock()

        mock_client = MagicMock()
        mock_client.get_completed.return_value = []
        mock_client.get_all_hashes.return_value = set()
        # logout exists and raises — the finally block must swallow it.
        mock_client.logout.side_effect = RuntimeError("logout failed")

        mock_tracker = MagicMock()
        mock_tracker_cls.return_value = mock_tracker

        # Should NOT raise
        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.error_count == 0
        mock_client.logout.assert_called_once()


class TestHelperEdgeCases:
    """Additional helper-function edge-case tests covering scandir/stat failures."""

    def test_get_dir_size_unscannable_subdir_logged(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """An OSError on scandir is logged and the size walk continues.

        Covers lines 118-120: ``cannot_scan_dir`` is emitted with the path
        and error string when ``os.scandir`` raises (e.g. permission denied).
        """
        from unittest.mock import patch

        good = tmp_path / "good.mkv"
        good.write_bytes(b"\x00" * 100)

        # First scandir succeeds (yields the file), then any subsequent
        # call raises — but since we have only one dir it raises immediately.
        with patch("personalscraper.ingest.ingest.os.scandir", side_effect=OSError("denied")):
            with caplog.at_level(logging.WARNING, logger="ingest"):
                size = _get_dir_size(tmp_path)

        assert size == 0
        events = [r.msg for r in caplog.records if isinstance(r.msg, dict)]
        assert any(e.get("event") == "cannot_scan_dir" for e in events)

    # Ingest-orphan iterdir/rmtree OSError branches moved to the single-owner
    # sweep: tests/dispatch/test_crash_recovery.py::TestIngestDirSweep
    # (test_iterdir_oserror_caught) + TestMediaTreeSweep::test_rmtree_oserror_caught.

    def test_transfer_torrent_size_mismatch_cleans_temp(self, tmp_path: Path) -> None:
        """transfer_torrent rolls back the .ingest_tmp_ dir on size mismatch.

        Covers lines 227-232 (verify-fail rollback).
        """
        from unittest.mock import patch

        src = tmp_path / "src"
        src.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 1024)
        dest = tmp_path / "dest"

        # Force the verify step to report mismatch even though the bytes match.
        with patch("personalscraper.ingest.ingest._verify_transfer", return_value=False):
            ok = transfer_torrent(src, dest, copy=True)

        assert ok is False
        # Temp dir was cleaned up
        tmp = tmp_path / f".ingest_tmp_{dest.name}"
        assert not tmp.exists()

    def test_transfer_torrent_move_dest_missing_after_move(self, tmp_path: Path) -> None:
        """When the rename silently fails to land the dest, the helper reports failure.

        Covers lines 241-242: the post-move existence check returns False
        when the destination did not appear (rare network-FS edge case).
        """
        from unittest.mock import patch

        src = tmp_path / "src"
        src.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 100)
        dest = tmp_path / "dest"

        # Stub the rename so it neither copies nor renames anything.
        with patch("personalscraper.ingest.ingest.os.rename", lambda *a, **k: None):
            ok = transfer_torrent(src, dest, copy=False)

        assert ok is False

    def test_transfer_torrent_oserror_returns_false(self, tmp_path: Path) -> None:
        """OSError raised during copy returns False without bubbling.

        Covers lines 247-249 (the catch-all OSError handler).
        """
        from unittest.mock import patch

        src = tmp_path / "src"
        src.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 100)
        dest = tmp_path / "dest"

        with patch("personalscraper.ingest.ingest.shutil.copytree", side_effect=PermissionError("ro fs")):
            ok = transfer_torrent(src, dest, copy=True)

        assert ok is False
