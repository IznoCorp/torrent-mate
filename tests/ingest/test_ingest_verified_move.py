"""Regression tests: an ingest transfer removes its source only after a verified copy.

The loss paths: ``shutil.move`` across volumes copies then removes the source with no check, so a
short copy loses the missing bytes; a copy that raises leaves a partial destination, which the next
run took as already ingested (``dest.exists()``) and never transferred again; a total-size check
lets a short file pass when another file is longer; a rename onto a taken place replaces it.
"""

import errno
import inspect
import os
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.ingest.ingest import _verify_transfer, run_ingest, transfer_torrent
from tests.ingest.test_ingest import _make_config, _make_torrent

_REAL_RENAME = os.rename
_REAL_COPYFILE = shutil.copyfile


def _release(root: Path) -> Path:
    """Build a two-file release folder.

    Args:
        root: Parent directory.

    Returns:
        The release folder.
    """
    src = root / "complete" / "Release"
    src.mkdir(parents=True)
    (src / "a.mkv").write_bytes(b"a" * 4096)
    (src / "b.srt").write_bytes(b"b" * 512)
    return src


def _rename_across_volumes(source: Path, code: int = errno.EXDEV):
    """Return an ``os.rename`` that refuses to move *source* only, by default with ``EXDEV``.

    Args:
        source: The path whose rename is refused; every other rename goes through.
        code: The errno of the refusal (``EXDEV`` is a volume boundary).

    Returns:
        A replacement for ``os.rename``.
    """

    def rename(src: object, dst: object, *args: object, **kwargs: object) -> None:
        if Path(str(src)) == source:
            raise OSError(code, os.strerror(code))
        _REAL_RENAME(src, dst, *args, **kwargs)

    return rename


def _short_copyfile(src: str, dst: str, *args: object, **kwargs: object) -> str:
    """Copy a file and then lose its last byte, like a copy cut short."""
    out = _REAL_COPYFILE(src, dst, *args, **kwargs)
    if os.fspath(src).endswith("a.mkv"):
        with open(dst, "r+b") as handle:
            handle.truncate(os.path.getsize(dst) - 1)
    return out


def _raising_copyfile(src: str, dst: str, *args: object, **kwargs: object) -> str:
    """Copy every file but the subtitle, which raises like a disk error mid-copy."""
    if os.fspath(src).endswith("b.srt"):
        raise OSError(errno.EIO, "Input/output error")
    return _REAL_COPYFILE(src, dst, *args, **kwargs)


class TestMoveAcrossVolumes:
    """A move that crosses volumes removes the source only after the copy verifies."""

    def test_a_short_copy_keeps_the_source(self, tmp_path: Path) -> None:
        """A copy one byte short is refused: the source stays whole and nothing is left at dest."""
        src = _release(tmp_path)
        dest = tmp_path / "ingest" / "Release"
        dest.parent.mkdir()
        with (
            patch("os.rename", _rename_across_volumes(src)),
            patch("shutil.copyfile", _short_copyfile),
        ):
            ok = transfer_torrent(src, dest, copy=False)

        assert ok is False
        assert (src / "a.mkv").stat().st_size == 4096
        assert (src / "b.srt").stat().st_size == 512
        assert not dest.exists()

    def test_a_copy_that_raises_keeps_the_source_and_leaves_no_partial_dest(self, tmp_path: Path) -> None:
        """A copy that raises leaves the source whole and no partial destination behind."""
        src = _release(tmp_path)
        dest = tmp_path / "ingest" / "Release"
        dest.parent.mkdir()
        with (
            patch("os.rename", _rename_across_volumes(src)),
            patch("shutil.copyfile", _raising_copyfile),
        ):
            ok = transfer_torrent(src, dest, copy=False)

        assert ok is False
        assert sorted(p.name for p in src.iterdir()) == ["a.mkv", "b.srt"]
        assert not dest.exists()
        assert list(dest.parent.iterdir()) == []

    def test_a_verified_copy_lands_and_the_source_goes(self, tmp_path: Path) -> None:
        """A whole copy is renamed into place, then the source is removed."""
        src = _release(tmp_path)
        dest = tmp_path / "ingest" / "Release"
        dest.parent.mkdir()
        with patch("os.rename", _rename_across_volumes(src)):
            ok = transfer_torrent(src, dest, copy=False)

        assert ok is True
        assert not src.exists()
        assert (dest / "a.mkv").stat().st_size == 4096
        assert (dest / "b.srt").stat().st_size == 512

    def test_a_source_that_cannot_be_removed_after_a_verified_copy_is_still_a_success(self, tmp_path: Path) -> None:
        """The destination is whole; a source removal that fails only leaves a duplicate."""
        src = _release(tmp_path)
        dest = tmp_path / "ingest" / "Release"
        dest.parent.mkdir()
        with (
            patch("os.rename", _rename_across_volumes(src)),
            patch("personalscraper.ingest.ingest.shutil.rmtree", side_effect=OSError(errno.EACCES, "denied")),
        ):
            ok = transfer_torrent(src, dest, copy=False)

        assert ok is True
        assert src.exists()
        assert (dest / "a.mkv").stat().st_size == 4096

    def test_another_rename_refusal_touches_nothing(self, tmp_path: Path) -> None:
        """A rename refused for a reason other than a volume boundary copies nothing and removes nothing."""
        src = _release(tmp_path)
        dest = tmp_path / "ingest" / "Release"
        dest.parent.mkdir()
        with patch("os.rename", _rename_across_volumes(src, errno.EACCES)):
            ok = transfer_torrent(src, dest, copy=False)

        assert ok is False
        assert sorted(p.name for p in src.iterdir()) == ["a.mkv", "b.srt"]
        assert list(dest.parent.iterdir()) == []


class TestSingleFileMoveAcrossVolumes:
    """A single-file release follows the same rule as a folder."""

    def test_a_short_single_file_copy_keeps_the_source_and_leaves_no_temporary(self, tmp_path: Path) -> None:
        """The short temporary file is removed and the source file stays whole."""
        src = tmp_path / "complete" / "a.mkv"
        src.parent.mkdir()
        src.write_bytes(b"a" * 4096)
        dest = tmp_path / "ingest" / "a.mkv"
        dest.parent.mkdir()
        with (
            patch("os.rename", _rename_across_volumes(src)),
            patch("shutil.copyfile", _short_copyfile),
        ):
            ok = transfer_torrent(src, dest, copy=False)

        assert ok is False
        assert src.stat().st_size == 4096
        assert list(dest.parent.iterdir()) == []

    def test_a_verified_single_file_copy_lands_and_the_source_goes(self, tmp_path: Path) -> None:
        """A whole single-file copy is renamed into place, then the source file is removed."""
        src = tmp_path / "complete" / "a.mkv"
        src.parent.mkdir()
        src.write_bytes(b"a" * 4096)
        dest = tmp_path / "ingest" / "a.mkv"
        dest.parent.mkdir()
        with patch("os.rename", _rename_across_volumes(src)):
            ok = transfer_torrent(src, dest, copy=False)

        assert ok is True
        assert not src.exists()
        assert dest.stat().st_size == 4096


class TestTakenDestination:
    """A transfer never replaces what is already at its destination."""

    @pytest.mark.parametrize("copy", [False, True])
    def test_a_file_at_dest_is_neither_replaced_nor_the_source_moved(self, tmp_path: Path, copy: bool) -> None:
        """A single-file release whose destination name is taken leaves both files as they were."""
        src = tmp_path / "complete" / "movie.mkv"
        src.parent.mkdir()
        src.write_bytes(b"new" * 100)
        dest = tmp_path / "ingest" / "movie.mkv"
        dest.parent.mkdir()
        dest.write_bytes(b"old")

        ok = transfer_torrent(src, dest, copy=copy)

        assert ok is False
        assert dest.read_bytes() == b"old"
        assert src.read_bytes() == b"new" * 100


class TestVerifyFileByFile:
    """The verification compares the trees file by file, not their totals."""

    def test_a_short_file_offset_by_a_longer_one_does_not_verify(self, tmp_path: Path) -> None:
        """Same total size, but one file short: refused."""
        src = tmp_path / "src"
        src.mkdir()
        (src / "a.mkv").write_bytes(b"x" * 100)
        (src / "b.mkv").write_bytes(b"x" * 100)
        dst = tmp_path / "dst"
        dst.mkdir()
        (dst / "a.mkv").write_bytes(b"x" * 99)
        (dst / "b.mkv").write_bytes(b"x" * 101)

        assert _verify_transfer(src, dst) is False

    def test_an_extra_empty_file_does_not_verify(self, tmp_path: Path) -> None:
        """Same total size, but another file count: refused."""
        src = tmp_path / "src"
        src.mkdir()
        (src / "a.mkv").write_bytes(b"x" * 100)
        dst = tmp_path / "dst"
        dst.mkdir()
        (dst / "a.mkv").write_bytes(b"x" * 100)
        (dst / "stray.part").write_bytes(b"")

        assert _verify_transfer(src, dst) is False

    def test_an_unreadable_entry_never_verifies(self, tmp_path: Path) -> None:
        """A source folder that cannot be listed has an unknown content: refused, never counted as empty."""
        src = tmp_path / "src"
        (src / "Season 01").mkdir(parents=True)
        (src / "Season 01" / "e01.mkv").write_bytes(b"x" * 100)
        dst = tmp_path / "dst"
        dst.mkdir()
        (src / "Season 01").chmod(0)
        try:
            assert _verify_transfer(src, dst) is False
        finally:
            (src / "Season 01").chmod(0o755)


class TestPartialDestinationNotDone:
    """The next run never takes a partial destination as already ingested."""

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_a_partial_dest_is_a_collision_not_marked_ingested(
        self, mock_tracker_cls: MagicMock, tmp_path: Path
    ) -> None:
        """A destination missing a file of the source fails the torrent; nothing is marked or removed."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"
        torrent = _make_torrent("Release", "hash-partial")
        src = _release(tmp_path)
        dest = tmp_path / "097-TEMP" / "Release"
        dest.mkdir(parents=True)
        (dest / "a.mkv").write_bytes(b"a" * 4096)  # b.srt never arrived

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hash-partial"}
        mock_client.get_content_path.return_value = src
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.error_count == 1
        assert report.skip_count == 0
        mock_tracker.mark_ingested.assert_not_called()
        mock_client.delete.assert_not_called()
        assert sorted(p.name for p in src.iterdir()) == ["a.mkv", "b.srt"]
        assert sorted(p.name for p in dest.iterdir()) == ["a.mkv"]

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_an_empty_dest_is_a_collision_not_skipped_as_done(
        self, mock_tracker_cls: MagicMock, tmp_path: Path
    ) -> None:
        """An empty destination folder while the source holds files is reported as a collision, not done."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"
        torrent = _make_torrent("Release", "hash-empty")
        src = _release(tmp_path)
        dest = tmp_path / "097-TEMP" / "Release"
        dest.mkdir(parents=True)

        mock_client = MagicMock()
        mock_client.get_completed.return_value = [torrent]
        mock_client.get_all_hashes.return_value = {"hash-empty"}
        mock_client.get_content_path.return_value = src
        mock_client.is_seeding.return_value = False
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=mock_client)

        assert report.error_count == 1
        assert report.skip_count == 0
        assert report.details == ["Release: destination exists and does not match the source"]
        mock_tracker.mark_ingested.assert_not_called()
        mock_client.delete.assert_not_called()
        assert sorted(p.name for p in src.iterdir()) == ["a.mkv", "b.srt"]
        assert dest.is_dir()


def _ingest_client(torrents: list[MagicMock], sources: dict[str, Path], *, seeding: bool) -> MagicMock:
    """A torrent client mock listing *torrents*, each resolved to its source.

    Args:
        torrents: The completed torrents.
        sources: Torrent hash to its content path.
        seeding: What ``is_seeding`` answers.

    Returns:
        The client mock, usable as a context manager.
    """
    client = MagicMock()
    client.get_completed.return_value = torrents
    client.get_all_hashes.return_value = set(sources)
    client.get_content_path.side_effect = lambda torrent: sources[torrent.hash]
    client.is_seeding.return_value = seeding
    client.__enter__ = MagicMock(return_value=client)
    client.__exit__ = MagicMock(return_value=False)
    return client


class TestAuditorNotesOnFileSizes:
    """What an unreadable single file and a symlink inside a release do to the ingest step (wave 2, auditor)."""

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_a_stat_error_on_a_single_file_source_fails_that_torrent_only(
        self, mock_tracker_cls: MagicMock, tmp_path: Path
    ) -> None:
        """The stat of _file_sizes raises outside its try: the torrent is kept, counted and named; the next one runs."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"
        complete = tmp_path / "complete"
        complete.mkdir()
        unreadable = complete / "Single.mkv"
        unreadable.write_bytes(b"s" * 64)
        (tmp_path / "097-TEMP").mkdir()
        (tmp_path / "097-TEMP" / "Single.mkv").write_bytes(b"s" * 64)  # the dest-exists branch verifies
        healthy = complete / "Other.mkv"
        healthy.write_bytes(b"o" * 64)
        client = _ingest_client(
            [_make_torrent("Single.mkv", "hash-stat"), _make_torrent("Other.mkv", "hash-ok")],
            {"hash-stat": unreadable, "hash-ok": healthy},
            seeding=True,
        )
        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker
        real_stat = Path.stat

        def stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
            frame = inspect.currentframe()
            caller = frame.f_back if frame is not None else None
            if self == unreadable and caller is not None and caller.f_code.co_name == "_file_sizes":
                raise PermissionError(errno.EACCES, "Permission denied", str(self))
            return real_stat(self, *args, **kwargs)  # type: ignore[arg-type]

        with patch.object(Path, "stat", stat):
            report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=client)

        assert (report.error_count, report.success_count) == (1, 1)
        assert any(d.startswith("Single.mkv: PermissionError") for d in report.details)
        assert unreadable.read_bytes() == b"s" * 64
        assert [c.args[0] for c in mock_tracker.mark_ingested.call_args_list] == ["hash-ok"]
        client.delete.assert_not_called()

    @patch("personalscraper.ingest.ingest.IngestTracker")
    def test_a_symlink_inside_a_release_is_a_refusal_that_is_said(
        self, mock_tracker_cls: MagicMock, tmp_path: Path
    ) -> None:
        """A symlink in a release is copied as a file the listing skips: the copy never verifies, and it is said."""
        settings = MagicMock()
        settings.ingest_dir = tmp_path / "097-TEMP"
        (tmp_path / "097-TEMP").mkdir()
        src = _release(tmp_path)
        outside = tmp_path / "outside.nfo"
        outside.write_bytes(b"n" * 32)
        (src / "link.nfo").symlink_to(outside)
        client = _ingest_client([_make_torrent("Release", "hash-link")], {"hash-link": src}, seeding=True)
        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(settings, config=_make_config(tmp_path), event_bus=EventBus(), torrent_client=client)

        assert report.error_count == 1
        assert report.details == ["Release: transfer failed"]
        mock_tracker.mark_ingested.assert_not_called()
        assert sorted(p.name for p in src.iterdir()) == ["a.mkv", "b.srt", "link.nfo"]
        assert (src / "link.nfo").is_symlink()
        assert list((tmp_path / "097-TEMP").iterdir()) == []
