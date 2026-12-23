"""Tests for the dispatch orchestrator.

Tests dispatch logic with mocked rsync, disk statuses, and index.
Covers movie replace, TV show merge, new item placement, dry-run,
and insufficient space handling.

V15 P6.3: Dispatcher now accepts Config as first argument. Category IDs
are V15 IDs (e.g. "movies", "tv_shows") rather than V14 labels ("films").
DiskConfig uses ``id`` field (Pydantic) rather than ``name`` (dataclass).

# ---------------------------------------------------------------------------
# Tests removed — moved to integration tier (phase 2-3)
# ---------------------------------------------------------------------------
# The following tests were deleted because their primary invariants are
# now covered end-to-end by the integration suite:
#
#   test_dispatch_movie_replace_existing
#       → tests/integration/test_dispatch_replace.py
#         (test_dispatch_replaces_existing_movie)
#
#   test_dispatch_tvshow_merge_existing
#       → tests/integration/test_dispatch_merge.py
#         (test_dispatch_merges_tvshow_new_episodes)
#
#   test_dispatch_movie_new_best_disk
#   test_dispatch_tvshow_new
#       → tests/integration/test_dispatch_new.py
#         (test_dispatch_picks_disk_with_most_space)
#
#   test_process_tvshow_type
#       → covered by test_process_verified_items (process routing) and
#         tests/integration/test_dispatch_new.py
#
#   test_dispatch_no_category_skip
#       → duplicate of test_skip_no_category in TestProcess
# ---------------------------------------------------------------------------
"""

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf.models.disks import DiskConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch import _transfer
from personalscraper.dispatch._types import ExistingCopyUnknown
from personalscraper.dispatch.crash_recovery import dispatch_tmp_dir, replace_tmp_dirs
from personalscraper.dispatch.disk_scanner import DiskStatus
from personalscraper.dispatch.dispatcher import Dispatcher
from personalscraper.dispatch.media_index import MediaIndex
from personalscraper.verify.verifier import VerifyResult
from tests._provider_ids import same_identity, seed_entry, write_id_nfo


@pytest.fixture(autouse=True)
def _rsync_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make shutil.which report rsync as available for every test by default.

    Tests that need rsync to be absent (e.g. test_init_without_rsync) override
    this via their own @patch("shutil.which", return_value=None) decorator,
    which takes precedence over this autouse monkeypatch.
    """
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/rsync" if name == "rsync" else None)


@pytest.fixture
def mock_settings() -> MagicMock:
    """Create mock Settings for dispatcher tests."""
    s = MagicMock()
    return s


# ---------------------------------------------------------------------------
# Dispatcher initialization
# ---------------------------------------------------------------------------


class TestDispatcherInit:
    """Tests for Dispatcher initialization."""

    def test_init_with_rsync(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """Should initialize when rsync is available."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())
        assert d is not None

    @patch("shutil.which", return_value=None)
    def test_init_without_rsync(
        self, mock_which: MagicMock, test_config, mock_settings: MagicMock, tmp_path: Path
    ) -> None:
        """Should raise DispatchError when rsync is missing."""
        from personalscraper.dispatch._types import DispatchError

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        with pytest.raises(DispatchError, match="rsync"):
            Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())


# ---------------------------------------------------------------------------
# Movie dispatch
# ---------------------------------------------------------------------------


class TestDispatchMovie:
    """Tests for dispatch_movie."""

    @pytest.mark.usefixtures("config_disks_present")
    def test_new_movie_dry_run(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Dry run should report action without moving."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, dry_run=True, event_bus=EventBus())

        movie_dir = tmp_path / "Matrix (1999)"
        movie_dir.mkdir()
        (movie_dir / "Matrix.mkv").write_bytes(b"\x00" * 1024)

        with patch(
            "personalscraper.dispatch._item.get_disk_status",
        ) as mock_status:
            from personalscraper.dispatch.disk_scanner import DiskStatus

            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["movies"]),
                free_space_gb=500,
                is_mounted=True,
            )

            result = d.dispatch_movie(movie_dir, "movies")

        assert result.action == "moved"
        assert movie_dir.exists()  # Not moved in dry run

    @pytest.mark.usefixtures("config_disks_present")
    def test_no_space_skips(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Should skip when no disk has enough space."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        movie_dir = tmp_path / "Movie (2024)"
        movie_dir.mkdir()

        with patch(
            "personalscraper.dispatch._item.get_disk_status",
        ) as mock_status:
            from personalscraper.dispatch.disk_scanner import DiskStatus

            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["movies"]),
                free_space_gb=0.5,  # Not enough
                is_mounted=True,
            )

            result = d.dispatch_movie(movie_dir, "movies")

        assert result.action == "skipped"
        assert "space" in (result.reason or "").lower()


# ---------------------------------------------------------------------------
# TV show dispatch
# ---------------------------------------------------------------------------


class TestDispatchTvshow:
    """Tests for dispatch_tvshow."""

    @pytest.mark.usefixtures("config_disks_present")
    def test_new_tvshow_dry_run(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Dry run for new show should report action."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, dry_run=True, event_bus=EventBus())

        show_dir = tmp_path / "Fallout (2024)"
        show_dir.mkdir()

        with patch(
            "personalscraper.dispatch._item.get_disk_status",
        ) as mock_status:
            from personalscraper.dispatch.disk_scanner import DiskStatus

            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["tv_shows"]),
                free_space_gb=500,
                is_mounted=True,
            )

            result = d.dispatch_tvshow(show_dir, "tv_shows")

        assert result.action == "moved"


# ---------------------------------------------------------------------------
# Process verified items
# ---------------------------------------------------------------------------


class TestProcess:
    """Tests for process() method."""

    @pytest.mark.usefixtures("config_disks_present")
    def test_process_verified_items(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Should dispatch each verified item."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, dry_run=True, event_bus=EventBus())

        movie_dir = tmp_path / "Movie (2024)"
        movie_dir.mkdir()

        verified = [
            VerifyResult(
                media_path=movie_dir,
                media_type="movie",
                category="movies",
                status="valid",
            ),
        ]

        with patch(
            "personalscraper.dispatch._item.get_disk_status",
        ) as mock_status:
            from personalscraper.dispatch.disk_scanner import DiskStatus

            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["movies"]),
                free_space_gb=500,
                is_mounted=True,
            )

            results = d.process(verified=verified)

        assert len(results) == 1
        assert results[0].action in ("moved", "replaced")

    def test_skip_no_category(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Should skip items without a category."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, dry_run=True, event_bus=EventBus())

        verified = [
            VerifyResult(
                media_path=tmp_path,
                media_type="movie",
                category=None,
                status="blocked",
            ),
        ]

        results = d.process(verified=verified)
        assert len(results) == 1
        assert results[0].action == "skipped"

    def test_process_empty_verified(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Should return empty results for empty verified list."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        results = d.process(verified=[])
        assert results == []


# ---------------------------------------------------------------------------
# Verify transfer
# ---------------------------------------------------------------------------


class TestVerifyTransfer:
    """Tests for _verify_transfer."""

    def test_matching_files(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Should return True when all files match."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        content = b"\x00" * 1024
        (src / "file.mkv").write_bytes(content)
        (dst / "file.mkv").write_bytes(content)

        assert d._verify_transfer(src, dst) is True

    def test_missing_file_fails(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Should return False when dest file is missing."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 1024)

        assert d._verify_transfer(src, dst) is False

    def test_size_mismatch_fails(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Should return False when file sizes differ."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 1024)
        (dst / "file.mkv").write_bytes(b"\x00" * 512)

        assert d._verify_transfer(src, dst) is False

    @pytest.mark.parametrize("side", ["source", "dest"])
    def test_stat_failure_fails_the_verification(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
        side: str,
    ) -> None:
        """A file whose size cannot be read on either side fails the verification.

        Regression (row 591, P2): ``verify_stat_failed`` was logged and the loop went on, so a
        transfer nobody could measure was reported verified and the caller deleted the source.
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        content = b"\x00" * 1024
        (src / "file.mkv").write_bytes(content)
        (dst / "file.mkv").write_bytes(content)
        unreadable = (src if side == "source" else dst) / "file.mkv"
        real_stat = Path.stat
        calls: list[Path] = []

        def failing_stat(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
            # The first stat of the file is is_file()/exists(); the size read is the second.
            if self == unreadable:
                calls.append(self)
                if len(calls) > 1:
                    raise OSError(5, "Input/output error", str(self))
            return real_stat(self, *args, **kwargs)

        with patch.object(Path, "stat", failing_stat):
            assert d._verify_transfer(src, dst) is False
        assert len(calls) == 2

    def test_unreadable_source_entry_fails_the_verification(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """A source entry whose type cannot be read (EACCES) fails the verification.

        Regression (row 594): every OSError of the source's ``is_file()`` was skipped as a
        broken symlink, so an unreadable file was never compared and the caller deleted it.
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        (src / "file.mkv").write_bytes(b"\x00" * 1024)
        unreadable = src / "file.mkv"
        real_stat = Path.stat

        def denied_stat(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
            if self == unreadable:
                raise PermissionError(13, "Permission denied", str(self))
            return real_stat(self, *args, **kwargs)

        with patch.object(Path, "stat", denied_stat):
            assert d._verify_transfer(src, dst) is False


# ---------------------------------------------------------------------------
# Replace operation (_replace)
# ---------------------------------------------------------------------------


class TestReplace:
    """Tests for _replace crash-safe replace logic."""

    def test_replace_keeps_source_and_library_copy_when_the_copy_is_unverified(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """A replace whose new copy does not match the source keeps the source and the film on disk.

        Regression (row 594): the replace swapped the new copy in and deleted the source on
        rsync's exit 0 alone, with no ``verify_transfer`` (unlike the new-item move and the merge).
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "disk" / "movies" / "Movie (2024)"
        source.mkdir()
        dest.mkdir(parents=True)
        (source / "new.mkv").write_bytes(b"\x00" * 1024)
        (dest / "old.mkv").write_bytes(b"\x00" * 512)

        def truncating_rsync(src: Path, dst: Path, delete: bool = False, **_kwargs: object) -> bool:
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "new.mkv").write_bytes(b"\x00" * 100)
            return True

        with patch("personalscraper.dispatch._transfer.rsync", side_effect=truncating_rsync):
            result = d._replace(source, dest)

        assert result is False
        assert (source / "new.mkv").stat().st_size == 1024
        assert sorted(p.name for p in dest.iterdir()) == ["old.mkv"]
        assert not any(p.exists() for p in replace_tmp_dirs(dest))

    def test_replace_leftover_of_a_same_named_film_in_another_category_stays_apart(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """A crash leftover of ``movies/X`` never reaches ``movies_animation/X`` on the same disk.

        Regression (row 134, review 1): the replace's hidden names held only the
        media name, so two same-named films of two categories on one disk shared
        them; a replace rsynced on top of the other film's partial copy and
        swapped its files in.
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        disk = tmp_path / "disk"
        live = disk / "movies" / "X (2024)"
        animated = disk / "movies_animation" / "X (2024)"
        animated.mkdir(parents=True)
        (animated / "old.mkv").write_bytes(b"\x00" * 512)
        leftover_new, leftover_old = replace_tmp_dirs(live)
        leftover_new.mkdir(parents=True)
        (leftover_new / "foreign.mkv").write_bytes(b"\x00" * 64)
        leftover_old.mkdir()
        (leftover_old / "only-copy.mkv").write_bytes(b"\x00" * 64)
        source = tmp_path / "source"
        source.mkdir()
        (source / "new.mkv").write_bytes(b"\x00" * 1024)

        def fake_rsync(src: Path, dst: Path, delete: bool = False, **_kwargs: object) -> bool:
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "new.mkv").write_bytes(b"\x00" * 1024)
            return True

        with patch("personalscraper.dispatch._transfer.rsync", side_effect=fake_rsync):
            result = d._replace(source, animated)

        assert result is True
        assert sorted(p.name for p in animated.iterdir()) == ["new.mkv"]
        assert (leftover_new / "foreign.mkv").exists()
        assert (leftover_old / "only-copy.mkv").exists()

    def test_replace_stages_outside_the_library_section(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """The new copy and the old copy of a replace sit hidden, outside the category folder.

        Regression (row 134, the sibling of row 131): the replace staged
        ``<category>/<name>.new.tmp`` and parked the original as
        ``<category>/<name>.old.tmp``, inside the folder a Plex section scans,
        where its folder watcher indexes them as films. Neither may sit under the
        category folder nor carry a visible name.
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        category = tmp_path / "disk" / "movies"
        dest = category / "Movie (2024)"
        source.mkdir()
        dest.mkdir(parents=True)
        (source / "new.mkv").write_bytes(b"\x00" * 1024)
        (dest / "old.mkv").write_bytes(b"\x00" * 512)
        staged: list[Path] = []
        renamed: list[tuple[Path, Path]] = []
        real_rename = os.rename

        def fake_rsync(src: Path, dst: Path, delete: bool = False, **_kwargs: object) -> bool:
            staged.append(dst)
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "new.mkv").write_bytes(b"\x00" * 1024)
            return True

        def spy_rename(src, dst):
            renamed.append((Path(src), Path(dst)))
            return real_rename(src, dst)

        with patch("personalscraper.dispatch._transfer.rsync", side_effect=fake_rsync):
            with patch("personalscraper.dispatch._movie.os.rename", side_effect=spy_rename):
                result = d._replace(source, dest)

        assert result is True
        parked = [dst for src, dst in renamed if src == dest]
        assert len(staged) == 1 and len(parked) == 1
        for stage in (staged[0], parked[0]):
            assert category not in stage.parents, f"{stage} sits inside the scanned category folder"
            assert stage.name.startswith("."), f"{stage} is not a hidden name"
            assert stage.parent == category.parent, "the stage must stay on the destination's volume"
            assert not stage.exists()
        assert (dest / "new.mkv").exists()
        assert not (dest / "old.mkv").exists()

    def test_replace_rsync_failure_cleanup(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Rsync failure should clean tmp_new and return False."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "disk" / "movies" / "dest"
        source.mkdir()
        dest.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 1024)

        with patch("personalscraper.dispatch._transfer.rsync", return_value=False):
            result = d._replace(source, dest)

        assert result is False
        # tmp_new should have been cleaned up (or never created)
        tmp_new, _ = replace_tmp_dirs(dest)
        assert not tmp_new.exists()

    def test_replace_atomic_swap_failure_restore(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """If atomic swap fails, original should be restored from tmp_old."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "disk" / "movies" / "dest"
        source.mkdir()
        dest.mkdir(parents=True)
        (dest / "original.mkv").write_bytes(b"\x00" * 512)

        def fake_rsync(src: Path, dst: Path, delete: bool = False, **_kwargs: object) -> bool:
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "new.mkv").write_bytes(b"\x00" * 1024)
            return True

        # Make second os.rename fail (tmp_new → dest)
        original_rename = os.rename
        call_count = 0

        def failing_rename(src, dst):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise OSError("Simulated rename failure")
            return original_rename(src, dst)

        with patch("personalscraper.dispatch._transfer.rsync", side_effect=fake_rsync):
            with patch("personalscraper.dispatch._movie.os.rename", side_effect=failing_rename):
                result = d._replace(source, dest)

        assert result is False

    def test_replace_success(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Successful replace: rsync → swap → cleanup old + source."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "disk" / "movies" / "dest"
        source.mkdir()
        dest.mkdir(parents=True)
        (source / "file.mkv").write_bytes(b"\x00" * 1024)
        (dest / "old.mkv").write_bytes(b"\x00" * 512)

        def fake_rsync(src: Path, dst: Path, delete: bool = False, **_kwargs: object) -> bool:
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "file.mkv").write_bytes(b"\x00" * 1024)
            return True

        with patch("personalscraper.dispatch._transfer.rsync", side_effect=fake_rsync):
            result = d._replace(source, dest)

        assert result is True
        assert dest.exists()
        assert (dest / "file.mkv").exists()
        # Source should be cleaned up
        assert not source.exists()


# ---------------------------------------------------------------------------
# Merge operation (_merge)
# ---------------------------------------------------------------------------


class TestMerge:
    """Tests for _merge TV show merge logic."""

    def test_merge_rsync_failure(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Rsync failure should return False."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "dest"
        source.mkdir()
        dest.mkdir()

        with patch("personalscraper.dispatch._transfer.rsync_merge", return_value=False):
            result = d._merge(source, dest)

        assert result is False

    def test_merge_verify_failure(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Verification failure after rsync should return False."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "dest"
        source.mkdir()
        dest.mkdir()
        (source / "S01E01.mkv").write_bytes(b"\x00" * 1024)

        with (
            patch("personalscraper.dispatch._transfer.rsync_merge", return_value=True),
            patch("personalscraper.dispatch._transfer.verify_transfer", return_value=False),
        ):
            result = d._merge(source, dest)

        assert result is False

    def test_merge_success(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Successful merge: rsync + verify → source removed."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "dest"
        source.mkdir()
        dest.mkdir()
        (source / "S01E01.mkv").write_bytes(b"\x00" * 1024)

        with (
            patch("personalscraper.dispatch._transfer.rsync_merge", return_value=True),
            patch("personalscraper.dispatch._transfer.verify_transfer", return_value=True),
        ):
            result = d._merge(source, dest)

        assert result is True
        assert not source.exists()

    def test_merge_os_error(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """OSError during merge should return False."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "dest"
        source.mkdir()
        dest.mkdir()

        with patch("personalscraper.dispatch._transfer.rsync_merge", side_effect=OSError("disk error")):
            result = d._merge(source, dest)

        assert result is False


# ---------------------------------------------------------------------------
# Move new operation (_move_new)
# ---------------------------------------------------------------------------


class TestMoveNew:
    """Tests for _move_new placement logic."""

    def test_move_new_success(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Successful move: rsync to tmp → rename → verify → source removed."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "dest" / "movies" / "Movie (2024)"
        source.mkdir()
        (source / "file.mkv").write_bytes(b"\x00" * 1024)

        # Mock rsync to create the tmp dir (staging→commit pattern)
        tmp_dir = dispatch_tmp_dir(dest)

        def mock_rsync(src, dst, **kwargs):
            dst.mkdir(parents=True, exist_ok=True)
            return True

        with patch.object(d, "_rsync", side_effect=mock_rsync), patch.object(d, "_verify_transfer", return_value=True):
            result = d._move_new(source, dest)

        assert result is True
        assert not source.exists()
        assert dest.exists()
        assert not tmp_dir.exists()

    def test_move_new_rsync_failure(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Rsync failure should return False, dest should not exist."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "dest" / "movies" / "Movie (2024)"
        source.mkdir()

        with patch.object(d, "_rsync", return_value=False):
            result = d._move_new(source, dest)

        assert result is False
        assert not dest.exists()

    def test_move_new_verify_failure(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Verification failure should return False."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "dest" / "movies" / "Movie (2024)"
        source.mkdir()

        def mock_rsync(src, dst, **kwargs):
            dst.mkdir(parents=True, exist_ok=True)
            return True

        with patch.object(d, "_rsync", side_effect=mock_rsync), patch.object(d, "_verify_transfer", return_value=False):
            result = d._move_new(source, dest)

        assert result is False

    @pytest.mark.parametrize("failure", ["rename_refused", "rsync_raises", "verify_raises", "source_cleanup_fails"])
    def test_move_new_failure_never_deletes_what_it_did_not_create(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
        failure: str,
    ) -> None:
        """An OSError in ``_move_new`` removes only the stage, and dest only while it is an unverified copy.

        Regression (row 591, P1): every OSError removed ``tmp_dir`` AND ``dest``. A library folder the
        disk scan missed (``dispatcher_disk_iterdir_failed``) makes ``os.rename(tmp_dir, dest)`` raise
        because dest exists, and the handler deleted that library folder; an rsync raising did the same;
        a source cleanup failing after a verified copy deleted the copy while the source was half gone.
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        source.mkdir()
        (source / "file.mkv").write_bytes(b"\x00" * 1024)
        dest = tmp_path / "disk" / "movies" / "Movie (2024)"
        tmp_dir = dispatch_tmp_dir(dest)
        library_existing = failure in ("rename_refused", "rsync_raises")
        if library_existing:
            dest.mkdir(parents=True)
            (dest / "library.mkv").write_bytes(b"\x01" * 2048)

        def mock_rsync(src, dst, **kwargs):
            if failure == "rsync_raises":
                raise OSError(5, "Input/output error")
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "file.mkv").write_bytes(b"\x00" * 1024)
            return True

        verify = MagicMock(return_value=True)
        if failure == "verify_raises":
            verify.side_effect = OSError(5, "Input/output error")
        real_rmtree = _transfer.force_rmtree

        def rmtree(path: Path) -> None:
            if failure == "source_cleanup_fails" and path == source:
                (source / "file.mkv").unlink()
                raise OSError("force_rmtree incomplete")
            real_rmtree(path)

        with (
            patch.object(d, "_rsync", side_effect=mock_rsync),
            patch.object(d, "_verify_transfer", verify),
            patch.object(_transfer, "force_rmtree", side_effect=rmtree),
        ):
            result = d._move_new(source, dest)

        assert not tmp_dir.exists()
        if library_existing:
            assert result is False
            assert sorted(p.name for p in dest.iterdir()) == ["library.mkv"]
            assert (dest / "library.mkv").read_bytes() == b"\x01" * 2048
            assert (source / "file.mkv").exists()
        elif failure == "verify_raises":
            assert result is False
            assert not dest.exists()
            assert (source / "file.mkv").exists()
        else:
            assert result is True
            assert (dest / "file.mkv").stat().st_size == 1024

    def test_move_new_orphan_tmp_cleaned(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """An existing .tmp_dispatch_* stage is resumed, then renamed to dest: no stage remains."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "dest" / "movies" / "Movie (2024)"
        source.mkdir()
        (source / "file.mkv").write_bytes(b"\x00" * 1024)

        # Create orphan tmp dir
        tmp_dir = dispatch_tmp_dir(dest)
        tmp_dir.mkdir(parents=True)
        (tmp_dir / "partial.mkv").write_bytes(b"\x00" * 512)

        def mock_rsync(src, dst, **kwargs):
            dst.mkdir(parents=True, exist_ok=True)
            return True

        with patch.object(d, "_rsync", side_effect=mock_rsync), patch.object(d, "_verify_transfer", return_value=True):
            result = d._move_new(source, dest)

        assert result is True
        assert not tmp_dir.exists()

    def test_move_new_resumes_an_interrupted_copy_instead_of_deleting_it(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """A stage left by an interrupted copy is handed to rsync as it stands, never deleted.

        Regression (row 408): tm-design-follow restarted the dev supervisor mid-dispatch, the
        requeued tunnel found its stage, logged ``orphan_tmp_found`` and removed it, so a 151 GB
        rsync restarted from zero. rsync already resumes (``--inplace --partial``); the stage must
        reach it intact, with ``--delete`` so a file the source no longer holds does not linger.
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        dest = tmp_path / "dest" / "movies" / "Movie (2024)"
        source.mkdir()
        (source / "file.mkv").write_bytes(b"\x00" * 1024)
        tmp_dir = dispatch_tmp_dir(dest)
        tmp_dir.mkdir(parents=True)
        (tmp_dir / "file.mkv").write_bytes(b"\x00" * 512)
        seen: dict[str, object] = {}

        def mock_rsync(src, dst, **kwargs):
            seen["partial"] = (dst / "file.mkv").exists()
            seen["delete"] = kwargs.get("delete")
            (dst / "file.mkv").write_bytes(b"\x00" * 1024)
            return True

        with patch.object(d, "_rsync", side_effect=mock_rsync), patch.object(d, "_verify_transfer", return_value=True):
            result = d._move_new(source, dest)

        assert result is True
        assert seen == {"partial": True, "delete": True}
        assert (dest / "file.mkv").stat().st_size == 1024

    @pytest.mark.skipif(shutil.which("rsync") is None, reason="needs the rsync binary")
    def test_move_new_resume_keeps_the_bytes_already_copied_with_the_ntfs_flags(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """A resumed stage sends only what is missing, under the NTFS flag set the disks use.

        Regression (row 408, review 1): ``--no-times`` leaves the stage's mtimes at write time, so
        rsync's size-and-mtime check never matched and every complete file was sent again whole,
        a half-written one from byte 0. A real rsync runs over a stage holding a complete file,
        the head of another, a file longer than its source and one the source no longer has.
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        source.mkdir()
        sizes = {"full.bin": 40_000, "half.bin": 60_000, "none.bin": 10_000, "short.bin": 20_000}
        payload = {name: os.urandom(size) for name, size in sizes.items()}
        for name, data in payload.items():
            (source / name).write_bytes(data)
        dest = tmp_path / "dest" / "movies" / "Movie (2024)"
        stage = dispatch_tmp_dir(dest)
        stage.mkdir(parents=True)
        (stage / "full.bin").write_bytes(payload["full.bin"])
        (stage / "half.bin").write_bytes(payload["half.bin"][:25_000])
        (stage / "short.bin").write_bytes(os.urandom(30_000))
        (stage / "extra.txt").write_text("not in the source")
        long_ago = 1_000_000_000 * 10**9
        os.utime(stage / "full.bin", ns=(long_ago, long_ago))
        sent: list[int] = []
        real_run = subprocess.run

        def run_with_stats(cmd, **kwargs):
            proc = real_run([*cmd[:-2], "--stats", *cmd[-2:]], **kwargs)
            match = re.search(r"Literal data: ([\d.,\s\u202f]+) bytes", proc.stdout)
            sent.append(int("".join(ch for ch in match.group(1) if ch.isdigit())))
            return proc

        with (
            patch("personalscraper.dispatch._transfer.subprocess.run", side_effect=run_with_stats),
            patch.object(d, "_verify_transfer", return_value=True),
        ):
            result = d._move_new(source, dest)

        assert result is True
        assert sorted(p.name for p in dest.iterdir()) == sorted(payload)
        assert all((dest / name).read_bytes() == data for name, data in payload.items())
        assert (dest / "full.bin").stat().st_mtime_ns == long_ago
        # Only the missing end of half.bin, none.bin whole, and short.bin whole (its stage copy was longer).
        assert sent == [(60_000 - 25_000) + 10_000 + 20_000]

    def test_move_new_leftover_of_a_same_named_item_in_another_category_survives(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Dispatching ``movies_animation/X`` leaves the stage of ``movies/X`` alone.

        Regression (row 134, review 1): the stage name held only the media name,
        so a new item cleared, as its own orphan, the stage of a same-named item
        of another category on the same disk.
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        disk = tmp_path / "disk"
        other = dispatch_tmp_dir(disk / "movies" / "X (2024)")
        other.mkdir(parents=True)
        (other / "partial.mkv").write_bytes(b"\x00" * 64)
        dest = disk / "movies_animation" / "X (2024)"
        source = tmp_path / "source"
        source.mkdir()
        (source / "file.mkv").write_bytes(b"\x00" * 1024)

        def mock_rsync(src, dst, **kwargs):
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "file.mkv").write_bytes(b"\x00" * 1024)
            return True

        with patch.object(d, "_rsync", side_effect=mock_rsync), patch.object(d, "_verify_transfer", return_value=True):
            result = d._move_new(source, dest)

        assert result is True
        assert sorted(p.name for p in dest.iterdir()) == ["file.mkv"]
        assert (other / "partial.mkv").exists()

    def test_move_new_stages_outside_the_library_section(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """The staging folder is hidden and sits outside the category folder.

        Regression (row 131): the stage used to be ``<category>/_tmp_dispatch_<name>``,
        inside the folder a Plex section scans; Plex's folder watcher indexed it
        while rsync wrote, and kept a dead « Tmp Dispatch <title> » item after
        the rename. The stage must be neither under the category folder nor a
        visible name.
        """
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        source = tmp_path / "source"
        category = tmp_path / "disk" / "movies"
        dest = category / "Movie (2024)"
        source.mkdir()
        (source / "file.mkv").write_bytes(b"\x00" * 1024)
        staged: list[Path] = []

        def mock_rsync(src, dst, **kwargs):
            staged.append(dst)
            dst.mkdir(parents=True, exist_ok=True)
            return True

        with patch.object(d, "_rsync", side_effect=mock_rsync), patch.object(d, "_verify_transfer", return_value=True):
            result = d._move_new(source, dest)

        assert result is True
        assert len(staged) == 1
        stage = staged[0]
        assert category not in stage.parents, f"stage {stage} sits inside the scanned category folder"
        assert stage.name.startswith("."), f"stage {stage} is not a hidden name"
        assert stage.parent == category.parent, "stage must stay on the same volume as the destination"
        assert not stage.exists()
        assert dest.exists()


# ---------------------------------------------------------------------------
# Rsync wrapper
# ---------------------------------------------------------------------------


class TestRsync:
    """Tests for _rsync subprocess wrapper."""

    def test_rsync_success(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Successful rsync returns True."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()

        with patch("personalscraper.dispatch._transfer.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            result = d._rsync(src, dst)

        assert result is True
        mock_run.assert_called_once()

    def test_rsync_failure_returns_false(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Failed rsync (non-zero returncode) returns False."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()

        with patch("personalscraper.dispatch._transfer.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=23, stderr="partial transfer")
            result = d._rsync(src, dst)

        assert result is False

    def test_rsync_timeout(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Timeout should return False."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()

        with patch("personalscraper.dispatch._transfer.subprocess.run") as mock_run:
            mock_run.side_effect = subprocess.TimeoutExpired(cmd="rsync", timeout=3600)
            result = d._rsync(src, dst)

        assert result is False

    def test_rsync_delete_flag(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """delete=True should include --delete flag."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()

        with patch("personalscraper.dispatch._transfer.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            d._rsync(src, dst, delete=True)

        cmd = mock_run.call_args[0][0]
        assert "--delete" in cmd

    def test_rsync_excludes_ds_store(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Rsync command should exclude .DS_Store and ._* files (Bug #1)."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()

        with patch("personalscraper.dispatch._transfer.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            d._rsync(src, dst)

        cmd = mock_run.call_args[0][0]
        assert "--exclude=.DS_Store" in cmd
        assert "--exclude=._*" in cmd

    def test_rsync_merge_excludes_ds_store(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Rsync merge command should also exclude .DS_Store and ._* files (Bug #1)."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        backup = dst / ".merge_backup"

        with patch("personalscraper.dispatch._transfer.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            d._rsync_merge(src, dst, backup)

        cmd = mock_run.call_args[0][0]
        assert "--exclude=.DS_Store" in cmd
        assert "--exclude=._*" in cmd


# ---------------------------------------------------------------------------
# Dispatch dry-run guard
# ---------------------------------------------------------------------------


class TestDispatchDryRun:
    """Tests for dry-run behaviour in dispatch methods."""

    def test_dispatch_dry_run_no_transfer(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Dry run should not call rsync or modify filesystem."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, dry_run=True, event_bus=EventBus())

        movie_dir = tmp_path / "DryRunMovie (2024)"
        movie_dir.mkdir()
        (movie_dir / "file.mkv").write_bytes(b"\x00" * 1024)

        with (
            patch(
                "personalscraper.dispatch._item.get_disk_status",
            ) as mock_status,
            patch.object(d, "_rsync") as mock_rsync,
        ):
            from personalscraper.dispatch.disk_scanner import DiskStatus

            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["movies"]),
                free_space_gb=500,
                is_mounted=True,
            )

            d.dispatch_movie(movie_dir, "movies")

        mock_rsync.assert_not_called()
        assert movie_dir.exists()


# ---------------------------------------------------------------------------
# Orphan cleanup
# ---------------------------------------------------------------------------


# Orphan-temp cleanup moved to the single-owner sweep
# (personalscraper/dispatch/crash_recovery.py). Coverage for _tmp_dispatch_*
# and .merge_backup/ removal now lives in tests/dispatch/test_crash_recovery.py
# (TestMediaTreeSweep).


# ---------------------------------------------------------------------------
# Merge backup restore
# ---------------------------------------------------------------------------


class TestRestoreMergeBackup:
    """Tests for Dispatcher._restore_merge_backup."""

    def test_restores_all_files(self, tmp_path: Path) -> None:
        """All backup files are restored to their original locations."""
        dest = tmp_path / "Show (2024)"
        dest.mkdir()
        # Existing file that was overwritten
        (dest / "S01E01.mkv").write_bytes(b"new")

        # Backup contains the original
        backup = dest / ".merge_backup"
        backup.mkdir()
        (backup / "S01E01.mkv").write_bytes(b"original")

        restored = Dispatcher._restore_merge_backup(dest, backup)

        assert restored == 1
        assert (dest / "S01E01.mkv").read_bytes() == b"original"
        assert not backup.exists()  # Cleaned after successful restore

    def test_continues_on_per_file_error(self, tmp_path: Path) -> None:
        """Per-file error does not abort remaining restores.

        THE ERROR IS RAISED, never left to a permission bit (B-035): a target
        chmod'ed 0o000 is written all the same by root — the Linux container
        that ran this — so nothing failed, the backup was removed, and the hold
        read « no backup » over a restore that had worked. The copy of that one
        file raises instead, through a ``shutil`` private to the transfer module
        (patching the shared one would refuse every other caller's copy too).
        """
        from personalscraper.dispatch import _transfer

        dest = tmp_path / "Show (2024)"
        dest.mkdir()

        backup = dest / ".merge_backup"
        backup.mkdir()
        (backup / "good.mkv").write_bytes(b"good-data")
        # Create a subdirectory backup
        (backup / "Saison 01").mkdir()
        (backup / "Saison 01" / "ep.mkv").write_bytes(b"ep-data")
        refused = dest / "Saison 01" / "ep.mkv"
        real_shutil = _transfer.shutil

        class _RefusingShutil:
            def __getattr__(self, name: str) -> Any:
                return getattr(real_shutil, name)

            def copy2(self, source: Path, target: Path) -> Any:
                if Path(target) == refused:
                    raise PermissionError(13, "Permission denied", str(target))
                return real_shutil.copy2(source, target)

        with patch.object(_transfer, "shutil", _RefusingShutil()):
            restored = Dispatcher._restore_merge_backup(dest, backup)

        # At least the good file should be restored
        assert (dest / "good.mkv").read_bytes() == b"good-data"
        assert restored == 1
        # Backup NOT removed because some files failed
        assert backup.exists()

    def test_empty_backup_dir(self, tmp_path: Path) -> None:
        """Empty backup dir returns 0 and is cleaned up."""
        dest = tmp_path / "Show"
        dest.mkdir()
        backup = dest / ".merge_backup"
        backup.mkdir()

        restored = Dispatcher._restore_merge_backup(dest, backup)

        assert restored == 0
        assert not backup.exists()

    def test_nonexistent_backup_dir(self, tmp_path: Path) -> None:
        """Nonexistent backup dir returns 0 immediately."""
        dest = tmp_path / "Show"
        dest.mkdir()
        backup = dest / ".merge_backup"

        restored = Dispatcher._restore_merge_backup(dest, backup)
        assert restored == 0


# ---------------------------------------------------------------------------
# NTFS pre-scan
# ---------------------------------------------------------------------------


class TestNtfsPreScan:
    """Tests for NTFS-illegal filename pre-scan before rsync."""

    def test_item_with_colon_skipped(self, tmp_path: Path) -> None:
        """Dispatch should skip items with NTFS-illegal filenames."""
        from personalscraper.dispatch._transfer import has_ntfs_illegal_names

        movie_dir = tmp_path / "Movie (2025)"
        movie_dir.mkdir()
        (movie_dir / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie_dir / "Movie : Subtitle-poster.jpg").write_bytes(b"bad")

        result = has_ntfs_illegal_names(movie_dir)

        assert result is True

    def test_clean_item_passes(self, tmp_path: Path) -> None:
        """Items with clean filenames should pass the pre-scan."""
        from personalscraper.dispatch._transfer import has_ntfs_illegal_names

        movie_dir = tmp_path / "Movie (2025)"
        movie_dir.mkdir()
        (movie_dir / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie_dir / "Movie-poster.jpg").write_bytes(b"ok")

        result = has_ntfs_illegal_names(movie_dir)

        assert result is False


# ---------------------------------------------------------------------------
# NTFS-illegal dispatch-level checks (covers _movie.py:42-46, _tv.py:42-45)
# ---------------------------------------------------------------------------


class TestNtfsIllegalAtDispatch:
    """Dispatch-level NTFS-illegal pre-scan — the branch inside dispatch_movie / dispatch_tvshow."""

    @pytest.mark.usefixtures("config_disks_present")
    def test_movie_with_ntfs_illegal_name_skipped_at_dispatch(
        self, test_config, mock_settings: MagicMock, tmp_path: Path
    ) -> None:
        """dispatch_movie skips a colon name when the resolved dest is NTFS-restricted.

        AC-05: the illegal-name gate now runs AFTER the destination disk is
        chosen and uses the resolved capability's regex. Pinning the resolved
        capability to NTFS (regex present) makes the skip deterministic
        regardless of the host's real filesystem under ``tmp_path``.
        """
        from personalscraper.dispatch._movie import dispatch_movie
        from personalscraper.dispatch.disk_scanner import DiskStatus
        from personalscraper.indexer._fs_capability import NTFS_MACFUSE

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())
        # Pin the dest capability to NTFS so the colon name is rejected.
        d._disk_capabilities["drive_a"] = NTFS_MACFUSE

        movie_dir = tmp_path / "Bad Movie"
        movie_dir.mkdir()
        # NTFS check scans file NAMES, not directory names — colon in filename triggers it.
        (movie_dir / "file : illegal.mkv").write_bytes(b"\x00" * 1024)

        # Disk must resolve (free space) so dispatch reaches the post-resolution
        # gate; the resolved (NTFS) capability then drives the skip.
        with patch("personalscraper.dispatch._item.get_disk_status") as mock_status:
            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["movies"]),
                free_space_gb=500.0,
                is_mounted=True,
            )
            result = dispatch_movie(d, movie_dir, "movies")
        assert result.action == "skipped"
        assert "NTFS" in (result.reason or "")

    @pytest.mark.usefixtures("config_disks_present")
    def test_tvshow_with_ntfs_illegal_name_skipped_at_dispatch(
        self, test_config, mock_settings: MagicMock, tmp_path: Path
    ) -> None:
        """dispatch_tvshow skips a colon name when the resolved dest is NTFS-restricted.

        AC-05 mirror of the movie case: the gate runs after dest resolution and
        the dest capability is pinned to NTFS (regex present), so the colon
        filename is still skipped deterministically.
        """
        from personalscraper.dispatch._tv import dispatch_tvshow
        from personalscraper.dispatch.disk_scanner import DiskStatus
        from personalscraper.indexer._fs_capability import NTFS_MACFUSE

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())
        # Pin the dest capability to NTFS so the colon name is rejected.
        d._disk_capabilities["drive_a"] = NTFS_MACFUSE

        show_dir = tmp_path / "Bad Show"
        show_dir.mkdir()
        # NTFS check scans file NAMES — colon in filename triggers it.
        (show_dir / "S01E01 : bad.mkv").write_bytes(b"\x00" * 1024)

        with patch("personalscraper.dispatch._item.get_disk_status") as mock_status:
            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["tv_shows"]),
                free_space_gb=500.0,
                is_mounted=True,
            )
            result = dispatch_tvshow(d, show_dir, "tv_shows")
        assert result.action == "skipped"
        assert "NTFS" in (result.reason or "")


# ---------------------------------------------------------------------------
# Dispatch-level branch coverage (disk-full, dry-run replace/merge, no-disk)
# ---------------------------------------------------------------------------


class TestDispatchExistingItemBranches:
    """Branches for existing-item replace/merge: disk-full, dry-run, no-disk.

    All paths use tmp_path exclusively — no real disks are touched.
    """

    def test_movie_replace_disk_full_skips(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """When an existing movie is found but the target disk is full, skip."""
        from personalscraper.dispatch._movie import dispatch_movie
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        # Create the destination on disk so _resolve_existing_on_filesystem
        # validates it as truly existing.
        dest_dir = tmp_path / "drive_a" / "Films" / "Movie (2024)"
        dest_dir.mkdir(parents=True)
        (dest_dir / "Movie.mkv").write_bytes(b"old")

        seed_entry(
            idx,
            IndexEntry(
                name="Movie (2024)",
                disk="drive_a",
                category="movies",
                path=str(dest_dir),
                media_type="movie",
            ),
        )

        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        movie_dir = tmp_path / "Movie (2024)"
        movie_dir.mkdir()
        (movie_dir / "Movie.mkv").write_bytes(b"\x00" * 1024)

        with patch("personalscraper.dispatch._item.get_disk_status") as mock_status:
            from personalscraper.dispatch.disk_scanner import DiskStatus

            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["movies"]),
                free_space_gb=0.1,  # Way below threshold
                is_mounted=True,
            )

            result = dispatch_movie(d, movie_dir, "movies")

        assert result.action == "skipped"
        assert "full" in (result.reason or "").lower()

    def test_movie_replace_dry_run_skips_transfer(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """When an existing movie is found and dry_run=True, report replaced without transfer."""
        from personalscraper.dispatch._movie import dispatch_movie
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        dest_dir = tmp_path / "drive_a" / "Films" / "Movie (2024)"
        dest_dir.mkdir(parents=True)
        (dest_dir / "Movie.mkv").write_bytes(b"old")

        seed_entry(
            idx,
            IndexEntry(
                name="Movie (2024)",
                disk="drive_a",
                category="movies",
                path=str(dest_dir),
                media_type="movie",
            ),
        )

        d = Dispatcher(test_config, mock_settings, idx, dry_run=True, event_bus=EventBus())

        movie_dir = tmp_path / "Movie (2024)"
        movie_dir.mkdir()
        (movie_dir / "Movie.mkv").write_bytes(b"\x00" * 1024)
        same_identity("movie", movie_dir, dest_dir)

        with patch("personalscraper.dispatch._item.get_disk_status") as mock_status:
            from personalscraper.dispatch.disk_scanner import DiskStatus

            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["movies"]),
                free_space_gb=500.0,
                is_mounted=True,
            )

            result = dispatch_movie(d, movie_dir, "movies")

        assert result.action == "replaced"
        assert "DRY RUN" in (result.reason or "")

    def test_tvshow_merge_disk_full_skips(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """When an existing TV show is found but the target disk is full, skip."""
        from personalscraper.dispatch._tv import dispatch_tvshow
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        dest_dir = tmp_path / "drive_a" / "Series" / "Show (2024)"
        dest_dir.mkdir(parents=True)
        (dest_dir / "S01E01.mkv").write_bytes(b"old")

        seed_entry(
            idx,
            IndexEntry(
                name="Show (2024)",
                disk="drive_a",
                category="tv_shows",
                path=str(dest_dir),
                media_type="tvshow",
            ),
        )

        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        show_dir = tmp_path / "Show (2024)"
        show_dir.mkdir()
        (show_dir / "S01E01.mkv").write_bytes(b"\x00" * 1024)

        with patch("personalscraper.dispatch._item.get_disk_status") as mock_status:
            from personalscraper.dispatch.disk_scanner import DiskStatus

            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["tv_shows"]),
                free_space_gb=0.1,
                is_mounted=True,
            )

            result = dispatch_tvshow(d, show_dir, "tv_shows")

        assert result.action == "skipped"
        assert "full" in (result.reason or "").lower()

    def test_tvshow_merge_dry_run_skips_transfer(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """When an existing TV show is found and dry_run=True, report merged without transfer."""
        from personalscraper.dispatch._tv import dispatch_tvshow
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        dest_dir = tmp_path / "drive_a" / "Series" / "Show (2024)"
        dest_dir.mkdir(parents=True)
        (dest_dir / "S01E01.mkv").write_bytes(b"old")

        seed_entry(
            idx,
            IndexEntry(
                name="Show (2024)",
                disk="drive_a",
                category="tv_shows",
                path=str(dest_dir),
                media_type="tvshow",
            ),
        )

        d = Dispatcher(test_config, mock_settings, idx, dry_run=True, event_bus=EventBus())

        show_dir = tmp_path / "Show (2024)"
        show_dir.mkdir()
        (show_dir / "S01E01.mkv").write_bytes(b"\x00" * 1024)
        same_identity("show", show_dir, dest_dir)

        with patch("personalscraper.dispatch._item.get_disk_status") as mock_status:
            from personalscraper.dispatch.disk_scanner import DiskStatus

            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["tv_shows"]),
                free_space_gb=500.0,
                is_mounted=True,
            )

            result = dispatch_tvshow(d, show_dir, "tv_shows")

        assert result.action == "merged"
        assert "DRY RUN" in (result.reason or "")

    @pytest.mark.usefixtures("config_disks_present")
    def test_tvshow_no_disk_available_skips(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """When no disk accepts the category or has enough space, skip new TV show."""
        from personalscraper.dispatch._tv import dispatch_tvshow

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        show_dir = tmp_path / "Show (2024)"
        show_dir.mkdir()
        (show_dir / "S01E01.mkv").write_bytes(b"\x00" * 1024)

        with patch("personalscraper.dispatch._item.get_disk_status") as mock_status:
            from personalscraper.dispatch.disk_scanner import DiskStatus

            # Disk has zero free space → pick_disk_for returns None.
            mock_status.return_value = DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["movies"]),
                free_space_gb=0.0,
                is_mounted=False,
            )

            result = dispatch_tvshow(d, show_dir, "tv_shows")

        assert result.action == "skipped"
        assert "space" in (result.reason or "").lower()


# ---------------------------------------------------------------------------
# Episode-conflict purge (SxxExx-keyed merge dedup)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Outbox publish paths (covers _movie.py:103-145, _tv.py:98-144)
# ---------------------------------------------------------------------------


class TestDispatchOutboxPublish:
    """Outbox publish during dispatch_movie / dispatch_tvshow — safe mocks only."""

    def test_movie_replace_publishes_outbox_event(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """A successful movie replace publishes a move event to the outbox."""
        from personalscraper.dispatch._movie import dispatch_movie
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        dest_dir = tmp_path / "drive_a" / "Films" / "Movie (2024)"
        dest_dir.mkdir(parents=True)
        (dest_dir / "Movie.mkv").write_bytes(b"old")

        seed_entry(
            idx,
            IndexEntry(
                name="Movie (2024)",
                disk="drive_a",
                category="movies",
                path=str(dest_dir),
                media_type="movie",
            ),
        )

        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        movie_dir = tmp_path / "Movie (2024)"
        movie_dir.mkdir()
        (movie_dir / "Movie.mkv").write_bytes(b"\x00" * 1024)
        same_identity("movie", movie_dir, dest_dir)

        from personalscraper.dispatch.disk_scanner import DiskStatus as _DiskStatus

        with (
            patch("personalscraper.dispatch._item.get_disk_status") as mock_status,
            patch("personalscraper.dispatch._item.disk_id_for_path") as mock_disk_id,
            patch("personalscraper.dispatch._item.publish_event") as mock_publish,
            patch("personalscraper.dispatch._movie.replace", return_value=True),
            patch("personalscraper.dispatch._movie._transfer.dir_stats", return_value=(1024, 1000000000)),
        ):
            mock_status.return_value = _DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["movies"]),
                free_space_gb=500.0,
                is_mounted=True,
            )
            mock_disk_id.return_value = ("drive_a", "Films/Movie (2024)")

            result = dispatch_movie(d, movie_dir, "movies")

        assert result.action == "replaced"
        mock_publish.assert_called_once()

    def test_tvshow_merge_publishes_outbox_event(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """A successful TV show merge publishes a move event to the outbox."""
        from personalscraper.dispatch._tv import dispatch_tvshow
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        dest_dir = tmp_path / "drive_a" / "Series" / "Show (2024)"
        dest_dir.mkdir(parents=True)
        (dest_dir / "S01E01.mkv").write_bytes(b"old")

        seed_entry(
            idx,
            IndexEntry(
                name="Show (2024)",
                disk="drive_a",
                category="tv_shows",
                path=str(dest_dir),
                media_type="tvshow",
            ),
        )

        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        show_dir = tmp_path / "Show (2024)"
        show_dir.mkdir()
        (show_dir / "S01E01.mkv").write_bytes(b"\x00" * 1024)
        same_identity("show", show_dir, dest_dir)

        from personalscraper.dispatch.disk_scanner import DiskStatus as _DiskStatus

        with (
            patch("personalscraper.dispatch._item.get_disk_status") as mock_status,
            patch("personalscraper.dispatch._item.disk_id_for_path") as mock_disk_id,
            patch("personalscraper.dispatch._item.publish_event") as mock_publish,
            patch("personalscraper.dispatch._tv._transfer.rsync_merge", return_value=True),
            patch("personalscraper.dispatch._tv._transfer.verify_transfer", return_value=True),
            patch("personalscraper.dispatch._tv._transfer.dir_stats", return_value=(1024, 1000000000)),
        ):
            mock_status.return_value = _DiskStatus(
                config=DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=["tv_shows"]),
                free_space_gb=500.0,
                is_mounted=True,
            )
            mock_disk_id.return_value = ("drive_a", "Series/Show (2024)")

            result = dispatch_tvshow(d, show_dir, "tv_shows")

        assert result.action == "merged"
        mock_publish.assert_called_once()


# Non-directory-item skip coverage moved to the single-owner sweep:
# tests/dispatch/test_crash_recovery.py::TestMediaTreeSweep::test_non_dir_items_skipped.


class TestPurgeEpisodeConflicts:
    """Tests for ``_purge_episode_conflicts``.

    The unique key for a TV episode file is the (season, episode) tuple
    parsed from the filename, NOT the full filename. A re-scrape that
    swaps the title segment (English original ↔ French localised) must
    NOT leave both copies on disk. The pre-rsync purge moves any dest
    file whose key matches a source file under a different filename
    into the merge backup directory.
    """

    @staticmethod
    def _purge(source: Path, dest: Path, backup_dir: Path) -> None:
        """Invoke the module-level function directly — no Dispatcher state required."""
        from personalscraper.dispatch._tv import purge_episode_conflicts

        purge_episode_conflicts(source, dest, backup_dir)

    def test_renamed_episode_purged_to_backup(self, tmp_path: Path) -> None:
        """Same SxxExx, different filename → dest copy goes to backup."""
        src = tmp_path / "src" / "Show (2021)" / "Saison 04"
        dst = tmp_path / "dst" / "Show (2021)" / "Saison 04"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "S04E06 - YOU LOOK HORRIBLE.mkv").write_bytes(b"new")
        (src / "S04E06 - YOU LOOK HORRIBLE.nfo").write_bytes(b"new")
        (dst / "S04E06 - T'AS UNE SALE GUEULE.mkv").write_bytes(b"old_fr")
        (dst / "S04E06 - T'AS UNE SALE GUEULE.nfo").write_bytes(b"old_fr")
        backup = dst.parent / ".merge_backup"

        self._purge(src.parent, dst.parent, backup)

        assert not (dst / "S04E06 - T'AS UNE SALE GUEULE.mkv").exists()
        assert not (dst / "S04E06 - T'AS UNE SALE GUEULE.nfo").exists()
        backed = list(backup.rglob("S04E06*"))
        assert len(backed) == 2, f"Expected mkv+nfo in backup, got: {backed}"

    def test_same_filename_left_alone(self, tmp_path: Path) -> None:
        """Same SxxExx AND same filename → leave for rsync to overwrite."""
        src = tmp_path / "src" / "Show (2021)" / "Saison 04"
        dst = tmp_path / "dst" / "Show (2021)" / "Saison 04"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "S04E06 - SAME TITLE.mkv").write_bytes(b"new")
        (dst / "S04E06 - SAME TITLE.mkv").write_bytes(b"old")
        backup = dst.parent / ".merge_backup"

        self._purge(src.parent, dst.parent, backup)

        # File still on dst; rsync handles the overwrite normally.
        assert (dst / "S04E06 - SAME TITLE.mkv").exists()
        assert not backup.exists() or not list(backup.rglob("*.mkv"))

    def test_unrelated_episode_left_alone(self, tmp_path: Path) -> None:
        """Dest episode with no source counterpart must NOT be purged."""
        src = tmp_path / "src" / "Show (2021)" / "Saison 04"
        dst = tmp_path / "dst" / "Show (2021)" / "Saison 04"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "S04E08 - NEW.mkv").write_bytes(b"new")
        (dst / "S04E07 - EXISTING.mkv").write_bytes(b"keep_me")
        backup = dst.parent / ".merge_backup"

        self._purge(src.parent, dst.parent, backup)

        # E07 is unrelated to source's E08 — must stay put.
        assert (dst / "S04E07 - EXISTING.mkv").exists()

    def test_no_dest_dir_is_noop(self, tmp_path: Path) -> None:
        """Missing dest directory → noop, no exception."""
        src = tmp_path / "src" / "Show (2021)" / "Saison 04"
        src.mkdir(parents=True)
        (src / "S04E01 - TITLE.mkv").write_bytes(b"new")

        # Should not raise.
        self._purge(src.parent, tmp_path / "nope", tmp_path / "backup")

    def test_files_without_se_pattern_ignored(self, tmp_path: Path) -> None:
        """Files that do not parse as SxxExx are not considered for purge."""
        src = tmp_path / "src" / "Show (2021)" / "Saison 04"
        dst = tmp_path / "dst" / "Show (2021)" / "Saison 04"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "trailer.mkv").write_bytes(b"new")
        (dst / "fanart.jpg").write_bytes(b"keep")
        backup = dst.parent / ".merge_backup"

        self._purge(src.parent, dst.parent, backup)

        assert (dst / "fanart.jpg").exists()

    def test_multi_episode_library_file_kept_when_staged_covers_one(self, tmp_path: Path) -> None:
        """A library ``S01E01E02`` is kept when the staged show brings only ``S01E01`` (row 645, R2).

        The purge keyed a library file by its first episode only: the double episode went to the
        backup, then was destroyed with it, and ``S01E02`` was in no copy.
        """
        src = tmp_path / "src" / "Show (2021)" / "Saison 01"
        dst = tmp_path / "dst" / "Show (2021)" / "Saison 01"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "S01E01 - Pilot.mkv").write_bytes(b"new")
        (dst / "S01E01E02 - Pilot.mkv").write_bytes(b"double")
        (src.parent / "Saison 02").mkdir()
        (src.parent / "Saison 02" / "S02E01 - First.mkv").write_bytes(b"new")
        (dst.parent / "Saison 02").mkdir()
        (dst.parent / "Saison 02" / "S02E01-E10 - Pack.mkv").write_bytes(b"pack")
        backup = dst.parent / ".merge_backup"

        self._purge(src.parent, dst.parent, backup)

        assert (dst / "S01E01E02 - Pilot.mkv").read_bytes() == b"double"
        assert (dst.parent / "Saison 02" / "S02E01-E10 - Pack.mkv").read_bytes() == b"pack"

    def test_multi_episode_library_file_purged_when_staged_covers_all(self, tmp_path: Path) -> None:
        """A library ``S01E01E02`` goes aside when the staged files cover both of its episodes."""
        src = tmp_path / "src" / "Show (2021)" / "Saison 01"
        dst = tmp_path / "dst" / "Show (2021)" / "Saison 01"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "S01E01 - Pilot.mkv").write_bytes(b"new1")
        (src / "S01E02 - Second.mkv").write_bytes(b"new2")
        (dst / "S01E01E02 - Pilot.mkv").write_bytes(b"double")
        backup = dst.parent / ".merge_backup"

        self._purge(src.parent, dst.parent, backup)

        assert not (dst / "S01E01E02 - Pilot.mkv").exists()
        assert (backup / "Saison 01" / "S01E01E02 - Pilot.mkv").read_bytes() == b"double"


class TestMergeNeverLoses:
    """The TV merge never destroys the only copy of a library file (row 645)."""

    @staticmethod
    def _copying_rsync(source: Path, dest: Path, backup_dir: Path, **_kwargs: object) -> bool:
        """Stand in for ``rsync_merge``: copy the staged tree over the library one."""
        shutil.copytree(source, dest, dirs_exist_ok=True)
        return True

    @staticmethod
    def _show(root: Path, files: dict[str, bytes]) -> Path:
        """Create a show folder holding *files* (relative path to bytes)."""
        show = root / "Show (2021)"
        for rel, data in files.items():
            (show / rel).parent.mkdir(parents=True, exist_ok=True)
            (show / rel).write_bytes(data)
        return show

    def test_merge_refuses_to_start_over_an_existing_backup(self, tmp_path: Path) -> None:
        """A ``.merge_backup`` left by an earlier merge may hold the only copy: the merge refuses (1a)."""
        from personalscraper.dispatch._tv import merge

        src = self._show(tmp_path / "staging", {"Saison 01/S01E02.mkv": b"new"})
        dest = self._show(
            tmp_path / "disk",
            {"Saison 01/S01E03.mkv": b"lib", ".merge_backup/Saison 01/S01E01.mkv": b"only copy"},
        )

        with patch.object(_transfer, "rsync_merge", side_effect=self._copying_rsync):
            assert merge(src, dest) is False

        assert (dest / ".merge_backup" / "Saison 01" / "S01E01.mkv").read_bytes() == b"only copy"
        assert (src / "Saison 01" / "S01E02.mkv").exists()

    def test_merge_whose_cleanup_fails_is_not_reported_failed(self, tmp_path: Path) -> None:
        """A merge that filed and verified its episodes, then could not remove the staged copy, succeeded (1b)."""
        from personalscraper.dispatch._tv import merge

        src = self._show(tmp_path / "staging", {"Saison 01/S01E02.mkv": b"new"})
        dest = self._show(tmp_path / "disk", {"Saison 01/S01E01.mkv": b"lib"})

        with (
            patch.object(_transfer, "rsync_merge", side_effect=self._copying_rsync),
            patch.object(_transfer, "force_rmtree", side_effect=OSError("busy")),
        ):
            assert merge(src, dest) is True

        assert (dest / "Saison 01" / "S01E02.mkv").read_bytes() == b"new"
        assert (dest / "Saison 01" / "S01E01.mkv").read_bytes() == b"lib"


# ---------------------------------------------------------------------------
# _resolve_existing_on_filesystem branches
# ---------------------------------------------------------------------------


class TestResolveExistingOnFilesystem:
    """Tests for Dispatcher._resolve_existing_on_filesystem.

    All paths use tmp_path + in-memory MediaIndex — no real disks.
    """

    def test_entry_exists_and_path_valid_returns_entry(
        self, test_config, mock_settings: MagicMock, tmp_path: Path
    ) -> None:
        """When the index entry's path still exists on disk, return it unchanged."""
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        dest = write_id_nfo(tmp_path / "disk" / "Films" / "Movie (2024)")

        seed_entry(
            idx,
            IndexEntry(
                name="Movie (2024)",
                disk="disk",
                category="movies",
                path=str(dest),
                media_type="movie",
            ),
        )
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())

        result = d._resolve_existing_on_filesystem("Movie (2024)", "movie")
        assert result is not None
        # Title is canonicalized at storage (tech-debt 8.12 _upsert_media_item
        # strips " (YYYY)" suffix to dedup rows): "Movie (2024)" → "Movie".
        # The on-disk dispatch_path attribute preserves the full original folder name.
        assert result.name == "Movie"
        assert result.disk == "disk"

    def test_entry_stale_path_moved_to_another_disk(
        self, test_config, mock_settings: MagicMock, tmp_path: Path
    ) -> None:
        """Index points to a stale path, but name found on another disk → log drift."""
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        # Index points to old location that no longer exists.
        seed_entry(
            idx,
            IndexEntry(
                name="Movie (2024)",
                disk="disk_a",
                category="movies",
                path=str(tmp_path / "disk_a" / "Films" / "Movie (2024)"),
                media_type="movie",
            ),
        )

        # Item actually lives on disk_b.
        real_dest = tmp_path / "disk_b" / "medias" / "Films" / "Movie (2024)"
        real_dest.mkdir(parents=True)

        disk_b = DiskConfig(id="disk_b", path=tmp_path / "disk_b" / "medias", categories=["movies"])
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())
        d._disk_configs = [disk_b]

        result = d._resolve_existing_on_filesystem("Movie (2024)", "movie")
        assert result is not None
        assert result.disk == "disk_b"

    def test_entry_not_found_anywhere_returns_none(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """Index entry is stale and name not found on any disk → return None."""
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        seed_entry(
            idx,
            IndexEntry(
                name="Movie (2024)",
                disk="disk_a",
                category="movies",
                path=str(tmp_path / "disk_a" / "Films" / "Movie (2024)"),
                media_type="movie",
            ),
        )

        disk_a = DiskConfig(id="disk_a", path=tmp_path / "disk_a" / "medias", categories=["movies"])
        disk_a.path.mkdir(parents=True)  # disk exists but has no matching folder
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())
        d._disk_configs = [disk_a]

        result = d._resolve_existing_on_filesystem("Movie (2024)", "movie")
        assert result is None

    def test_no_index_entry_name_found_on_disk(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """No index entry, but name found on a disk → returns synthetic entry."""
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())

        dest = tmp_path / "disk" / "medias" / "Films" / "Movie (2024)"
        dest.mkdir(parents=True)

        disk = DiskConfig(id="disk", path=tmp_path / "disk" / "medias", categories=["movies"])
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())
        d._disk_configs = [disk]

        result = d._resolve_existing_on_filesystem("Movie (2024)", "movie")
        assert result is not None
        assert result.name == "Movie (2024)"
        assert result.disk == "disk"

    def test_disk_path_does_not_exist_is_unknown(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """A disk whose mount path is absent may hold the medium: the answer is unknown, never new (row 659)."""
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        seed_entry(
            idx,
            IndexEntry(
                name="Movie (2024)",
                disk="disk_a",
                category="movies",
                path=str(tmp_path / "disk_a" / "Films" / "Movie (2024)"),
                media_type="movie",
            ),
        )

        # Create a disk cfg pointing to nonexistent path.
        disk = DiskConfig(id="disk", path=tmp_path / "nonexistent", categories=["movies"])
        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())
        d._disk_configs = [disk]

        with pytest.raises(ExistingCopyUnknown) as raised:
            d._resolve_existing_on_filesystem("Movie (2024)", "movie")
        assert raised.value.disks == ["disk"]

    def test_disk_iterdir_oserror_is_unknown(self, test_config, mock_settings: MagicMock, tmp_path: Path) -> None:
        """A disk whose listing raises may hold the medium: the answer is unknown, never new (row 659)."""
        from personalscraper.dispatch.media_index import IndexEntry

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        seed_entry(
            idx,
            IndexEntry(
                name="Movie (2024)",
                disk="disk_a",
                category="movies",
                path=str(tmp_path / "disk_a" / "Films" / "Movie (2024)"),
                media_type="movie",
            ),
        )

        disk = DiskConfig(id="disk", path=tmp_path / "disk", categories=["movies"])
        disk.path.mkdir()

        d = Dispatcher(test_config, mock_settings, idx, event_bus=EventBus())
        d._disk_configs = [disk]

        with (
            patch.object(Path, "iterdir", side_effect=OSError("io error")),
            pytest.raises(ExistingCopyUnknown) as raised,
        ):
            d._resolve_existing_on_filesystem("Movie (2024)", "movie")

        assert raised.value.disks == ["disk"]


class TestUnreadableDiskIsUnknown:
    """A disk that cannot be read is not a disk without the medium (row 659, K-5)."""

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder of mode 000")
    def test_show_on_an_unreadable_disk_waits_instead_of_filing_on_another(
        self, test_config, mock_settings: MagicMock, tmp_path: Path
    ) -> None:
        """The show lives on a disk whose listing raises: it is not filed again elsewhere, it waits with a reason."""
        disk_a = DiskConfig(id="disk_a", path=tmp_path / "disk_a", categories=["tv_shows"])
        disk_b = DiskConfig(id="disk_b", path=tmp_path / "disk_b", categories=["tv_shows"])
        folder = test_config.category("tv_shows").folder_name
        in_place = write_id_nfo(disk_a.path / folder / "Silo (2023)", "show")
        (in_place / "Season 01").mkdir()
        (in_place / "Season 01" / "Silo S01E01.mkv").write_bytes(b"in place")
        disk_b.path.mkdir()
        config = test_config.model_copy(
            update={
                "disks": [disk_a, disk_b],
                "thresholds": test_config.thresholds.model_copy(
                    update={"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0.0}
                ),
            }
        )
        source = write_id_nfo(tmp_path / "staging" / "Silo (2023)", "show")
        (source / "Season 01").mkdir()
        (source / "Season 01" / "Silo S01E02.mkv").write_bytes(b"new")
        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(config, mock_settings, idx, event_bus=EventBus())

        def status(cfg: DiskConfig) -> DiskStatus:
            # disk_b has the most room: the one a medium read as new would go to.
            return DiskStatus(config=cfg, free_space_gb=500 if cfg.id == "disk_b" else 100, is_mounted=True)

        disk_a.path.chmod(0)
        try:
            with patch("personalscraper.dispatch._item.get_disk_status", side_effect=status):
                result = d.dispatch_tvshow(source, "tv_shows")
        finally:
            disk_a.path.chmod(0o700)

        assert result.action == "skipped"
        assert not (disk_b.path / folder / "Silo (2023)").exists()
        assert (source / "Season 01" / "Silo S01E02.mkv").read_bytes() == b"new"
        assert (in_place / "Season 01" / "Silo S01E01.mkv").read_bytes() == b"in place"
        assert result.step_reason is not None
        assert result.step_reason.code.value == "step.dispatch.existing_copy_unknown"
        assert result.step_reason.params["disk"] == "disk_a"

    def test_copy_found_on_a_readable_disk_is_known_whatever_the_unreadable_one(
        self, test_config, mock_settings: MagicMock, tmp_path: Path
    ) -> None:
        """A copy on a readable disk is a known answer: the unreadable disk before it changes nothing."""
        unmounted = DiskConfig(id="disk_a", path=tmp_path / "disk_a", categories=["tv_shows"])
        readable = DiskConfig(id="disk_b", path=tmp_path / "disk_b", categories=["tv_shows"])
        in_place = tmp_path / "disk_b" / "cat_tv_shows" / "Silo (2023)"
        in_place.mkdir(parents=True)
        d = Dispatcher(
            test_config, mock_settings, MediaIndex(tmp_path / "index.db", event_bus=EventBus()), event_bus=EventBus()
        )
        d._disk_configs = [unmounted, readable]

        result = d._resolve_existing_on_filesystem("Silo (2023)", "tvshow")

        assert result is not None
        assert result.disk == "disk_b"
        assert result.path == str(in_place)


# ---------------------------------------------------------------------------
# Orphan-temp dry-run + OSError branches moved to the single-owner sweep:
# tests/dispatch/test_crash_recovery.py (TestMediaTreeSweep dry-run/OSError tests).
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Phase 8 Task 5: Dispatcher resolve_capability E2E. Symmetric to the scanner
# override coverage (tests/indexer/test_scan_fs_aware.py): a Dispatcher built
# with a DiskConfig.fs_type='apfs' must resolve that disk's capability via
# dispatcher._resolve_disk_capability -> resolve_capability(str(disk.path),
# 'apfs') and feed the RESOLVED (APFS, no --no-perms) flags into the real rsync
# argv. Proves the override threads end-to-end through the transfer layer.
# ---------------------------------------------------------------------------


@pytest.mark.multifs
class TestDispatcherResolvesCapabilityForRsyncArgv:
    """The dispatcher resolves DiskConfig.fs_type and feeds it to the rsync argv."""

    def test_apfs_override_builds_apfs_rsync_argv(
        self,
        test_config,
        mock_settings: MagicMock,
        tmp_path: Path,
    ) -> None:
        """A DiskConfig.fs_type='apfs' disk transfers with APFS (no --no-perms) flags.

        Constructs a real :class:`Dispatcher` whose ``drive_a`` carries an
        explicit ``fs_type='apfs'`` override, then drives ``_move_new`` with the
        capability the dispatcher resolved for that disk. The real
        ``_transfer.rsync`` runs (only ``subprocess.run`` is mocked), so the
        captured argv is the one the dispatcher would actually execute.

        Asserting the argv equals the APFS prefix (NTFS-only flags absent) proves
        ``dispatcher._resolve_disk_capability`` →
        ``resolve_capability(str(disk.path), 'apfs')`` returned APFS and that the
        capability flows all the way into rsync — the dispatch-side mirror of the
        scanner's per-disk override resolution.
        """
        # Override ``drive_a`` to APFS (the others keep auto-detect).
        apfs_disk = DiskConfig(
            id="drive_a",
            path=tmp_path / "drive_a",
            categories=list(test_config.disks[0].categories),
            fs_type="apfs",
        )
        cfg = test_config.model_copy(update={"disks": [apfs_disk, *test_config.disks[1:]]})

        idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        d = Dispatcher(cfg, mock_settings, idx, event_bus=EventBus())

        # The dispatcher resolved drive_a's capability at construction time.
        cap = d._disk_capabilities["drive_a"]
        assert cap.fs_type == "apfs", "explicit fs_type='apfs' must resolve to the APFS capability"
        assert "--no-perms" not in cap.rsync_flags, "APFS must not suppress Unix perms"

        source = tmp_path / "source"
        source.mkdir()
        (source / "file.mkv").write_bytes(b"\x00" * 1024)
        dest = (tmp_path / "drive_a") / "cat_movies" / "Movie (2024)"

        def _fake_run(cmd, *_args, **_kwargs):
            # Materialise the staging target so the staging->commit rename in
            # _move_new succeeds, then report rsync success.
            cmd[-1]  # final argv element is the dest dir
            Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
            return MagicMock(returncode=0, stderr="")

        with (
            patch("personalscraper.dispatch._transfer.subprocess.run", side_effect=_fake_run) as mock_run,
            patch.object(d, "_verify_transfer", return_value=True),
        ):
            ok = d._move_new(source, dest, capability=cap)

        assert ok is True
        called_cmd = mock_run.call_args[0][0]
        assert called_cmd[0] == "rsync"
        # APFS argv: the NTFS-only flags must be absent, the FS-agnostic core present.
        assert "--no-perms" not in called_cmd
        assert "--no-owner" not in called_cmd
        assert "--no-group" not in called_cmd
        assert "--no-times" not in called_cmd
        assert "--omit-dir-times" not in called_cmd
        assert "--exclude=.DS_Store" not in called_cmd
        assert "--exclude=._*" not in called_cmd
        assert called_cmd[1:4] == ["-a", "--inplace", "--partial"]
