"""A destination is ingested only on a completed, verified transfer (row 680).

A move across volumes is a copy then a delete. Before this row a copy that raised midway left its
partial folder at the ingest destination, and the next run took it as already ingested; a copy that
came out short removed the source all the same. Every tree here is real, under ``tmp_path``. The
volume boundary is played by ``other_volume``; a copy that fails is a
``shutil.copyfile`` that writes half of the second file then raises.
"""

from __future__ import annotations

import errno
import os
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.core.delete_permit import ObligationState
from personalscraper.ingest.ingest import STAGING_TMP_PREFIX, IngestContext, ingest_one, transfer_torrent
from personalscraper.ingest.outcome import OutcomeKind
from tests.ingest.test_ingest_one import _client, _config, _context, _torrent

NAME = "Partial (2024)"
SIZES = {"a.mkv": 64, "b.mkv": 64, "c.mkv": 64}


def _release(root: Path) -> Path:
    """Build a completed release of three files.

    Args:
        root: The folder to create.

    Returns:
        *root*.
    """
    root.mkdir(parents=True)
    for name, size in SIZES.items():
        (root / name).write_bytes(b"\x01" * size)
    return root


def _tree(root: Path) -> dict[str, int]:
    """Name every file under *root* with its size.

    Args:
        root: A folder.

    Returns:
        Relative path to size.
    """
    return {str(p.relative_to(root)): p.stat().st_size for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def other_volume(monkeypatch: pytest.MonkeyPatch) -> Callable[[Path], None]:
    """Make the ingest directory a different volume from the download directory.

    Both views of a volume boundary are played: ``_same_volume`` answers no, and a rename of the source
    fails with ``EXDEV`` as the kernel does (what ``shutil.move`` reacts to by copying then deleting).

    Args:
        monkeypatch: Pytest's patcher.

    Returns:
        A function taking the source path, to arm the boundary for it.
    """
    real_rename = os.rename

    def arm(source: Path) -> None:
        def rename(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
            if Path(src) == source:
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            real_rename(src, dst)

        monkeypatch.setattr(os, "rename", rename)
        monkeypatch.setattr("personalscraper.ingest.ingest._same_volume", lambda *_: False, raising=False)

    return arm


@pytest.fixture
def copy_breaks_midway(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every file copied from the second on come out half written, then raise.

    Args:
        monkeypatch: Pytest's patcher.
    """
    real_copyfile = shutil.copyfile
    calls = {"n": 0}

    def copyfile(src: str, dst: str, **kwargs: object) -> str:
        calls["n"] += 1
        if calls["n"] >= 2:
            Path(dst).write_bytes(Path(src).read_bytes()[:10])
            raise OSError(errno.EIO, "Input/output error")
        return real_copyfile(src, dst, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(shutil, "copyfile", copyfile)


@pytest.fixture
def copy_comes_out_short(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the second file copied lose its tail, with no error.

    Args:
        monkeypatch: Pytest's patcher.
    """
    real_copyfile = shutil.copyfile
    calls = {"n": 0}

    def copyfile(src: str, dst: str, **kwargs: object) -> str:
        calls["n"] += 1
        if calls["n"] == 2:
            Path(dst).write_bytes(Path(src).read_bytes()[:10])
            return dst
        return real_copyfile(src, dst, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(shutil, "copyfile", copyfile)


def _moving_context(tmp_path: Path) -> tuple[IngestContext, Path]:
    """Build an ingest context that moves (a paused torrent that owes nothing).

    Args:
        tmp_path: Root of the test tree.

    Returns:
        The context and the release's source folder.
    """
    source = _release(tmp_path / "complete" / NAME)
    client = _client({NAME: source})
    client.is_seeding.return_value = False
    checker = MagicMock()
    checker.obligation_state.return_value = ObligationState.FREE
    ctx = replace(_context(tmp_path, _config(tmp_path), client), seed_checker=checker)
    return ctx, source


def _left_over(ingest_dir: Path) -> list[str]:
    """List what the ingest directory holds.

    Args:
        ingest_dir: The ingest directory.

    Returns:
        Its entries' names.
    """
    return sorted(p.name for p in ingest_dir.iterdir())


class TestAMoveThatFailsMidway:
    """The first link of the chain: the move raises, then the next run."""

    def test_the_partial_destination_is_not_left_to_the_next_run(
        self, tmp_path: Path, other_volume: Callable[[Path], None], copy_breaks_midway: None
    ) -> None:
        """A failed move leaves the source whole and nothing at the destination."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)

        outcome = ingest_one(_torrent(NAME, "hash_partial"), ctx)

        assert outcome.kind is OutcomeKind.FAILED
        assert _tree(source) == SIZES
        assert _left_over(ctx.ingest_dir) == []
        assert not ctx.tracker.is_ingested("hash_partial")

    def test_the_next_run_does_not_take_a_partial_destination_as_ingested(
        self, tmp_path: Path, other_volume: Callable[[Path], None], copy_breaks_midway: None
    ) -> None:
        """The run after the failure retries the move rather than skipping it as already present."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        ingest_one(_torrent(NAME, "hash_partial"), ctx)

        second = ingest_one(_torrent(NAME, "hash_partial"), ctx)

        assert second.reason != "already_exists"
        assert second.kind is OutcomeKind.FAILED
        assert not ctx.tracker.is_ingested("hash_partial")

    def test_the_run_after_a_failure_that_has_cleared_completes_the_move(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Once the copy works again the whole release arrives, and only then the source goes."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        real_copyfile = shutil.copyfile
        monkeypatch.setattr(shutil, "copyfile", MagicMock(side_effect=OSError(errno.EIO, "boom")))
        assert ingest_one(_torrent(NAME, "hash_partial"), ctx).kind is OutcomeKind.FAILED
        monkeypatch.setattr(shutil, "copyfile", real_copyfile)

        outcome = ingest_one(_torrent(NAME, "hash_partial"), ctx)

        assert outcome.kind is OutcomeKind.TRANSFERRED
        assert _tree(ctx.ingest_dir / NAME) == SIZES
        assert not source.exists()
        assert _left_over(ctx.ingest_dir) == [NAME]


class TestACopyThatFailsMidway:
    """Copy mode leaves its temporary folder, and the next copy of the release fails on it."""

    def test_the_temporary_copy_is_removed_and_the_next_run_copies(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A copy that raises leaves nothing behind; the next run copies the release whole."""
        source = _release(tmp_path / "complete" / NAME)
        ctx = _context(tmp_path, _config(tmp_path), _client({NAME: source}))
        real_copyfile = shutil.copyfile
        calls = {"n": 0}

        def copyfile(src: str, dst: str, **kwargs: object) -> str:
            calls["n"] += 1
            if calls["n"] == 2:
                Path(dst).write_bytes(b"x")
                raise OSError(errno.EIO, "Input/output error")
            return real_copyfile(src, dst, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(shutil, "copyfile", copyfile)
        # shutil.copy2 is the copy function; the clone path is off so the patched copyfile is the one used.
        monkeypatch.setattr("personalscraper.ingest.ingest._clones_in_place", lambda *_: False)

        assert ingest_one(_torrent(NAME, "hash_copy"), ctx).kind is OutcomeKind.FAILED
        assert _left_over(ctx.ingest_dir) == []

        second = ingest_one(_torrent(NAME, "hash_copy"), ctx)

        assert second.kind is OutcomeKind.TRANSFERRED
        assert _tree(ctx.ingest_dir / NAME) == SIZES
        assert _tree(source) == SIZES


class TestAMoveAcrossVolumesVerifiesBeforeItRemovesTheSource:
    """What shutil.move did across volumes: copy, then rmtree, with nothing in between."""

    def test_a_short_copy_keeps_the_source_and_leaves_no_destination(
        self, tmp_path: Path, other_volume: Callable[[Path], None], copy_comes_out_short: None
    ) -> None:
        """A copy that raised nothing but lost bytes is refused: the source stays whole."""
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()
        source = _release(tmp_path / "complete" / NAME)
        other_volume(source)

        ok = transfer_torrent(source, dest_dir / NAME, copy=False)

        assert ok is False
        assert _tree(source) == SIZES
        assert _left_over(dest_dir) == []

    def test_a_verified_copy_arrives_whole_and_the_source_goes(
        self, tmp_path: Path, other_volume: Callable[[Path], None]
    ) -> None:
        """The happy cross-volume move: the destination whole, the source removed, no temporary left."""
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()
        source = _release(tmp_path / "complete" / NAME)
        other_volume(source)

        assert transfer_torrent(source, dest_dir / NAME, copy=False) is True

        assert _tree(dest_dir / NAME) == SIZES
        assert not source.exists()
        assert _left_over(dest_dir) == [NAME]

    def test_a_source_that_cannot_be_removed_keeps_the_verified_destination(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The destination was verified whole: a source left behind is a leftover, not a failure."""
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()
        source = _release(tmp_path / "complete" / NAME)
        other_volume(source)
        monkeypatch.setattr(shutil, "rmtree", MagicMock(side_effect=OSError(errno.EACCES, "denied")))

        assert transfer_torrent(source, dest_dir / NAME, copy=False) is True

        assert _tree(dest_dir / NAME) == SIZES


class TestADestinationAlreadyThere:
    """What each of ``os.rename`` and ``shutil.move`` did on a taken place: now a refusal."""

    @pytest.mark.parametrize("copy", [False, True])
    def test_an_existing_folder_is_neither_nested_into_nor_replaced(self, tmp_path: Path, copy: bool) -> None:
        """shutil.move nested the source into it, os.rename replaced an empty one: both are refused."""
        dest_dir = tmp_path / "097-TEMP"
        taken = dest_dir / NAME
        taken.mkdir(parents=True)
        source = _release(tmp_path / "complete" / NAME)

        assert transfer_torrent(source, taken, copy=copy) is False

        assert _tree(source) == SIZES
        assert _tree(taken) == {}
        assert list(taken.iterdir()) == []
        assert _left_over(dest_dir) == [NAME]

    def test_an_existing_file_is_not_replaced(self, tmp_path: Path) -> None:
        """A single-file release onto a file that is there: os.rename replaced it silently."""
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()
        taken = dest_dir / "one.mkv"
        taken.write_bytes(b"theirs")
        source = tmp_path / "complete" / "one.mkv"
        source.parent.mkdir()
        source.write_bytes(b"mine")

        assert transfer_torrent(source, taken, copy=True) is False

        assert taken.read_bytes() == b"theirs"
        assert source.read_bytes() == b"mine"
        assert not (dest_dir / f"{STAGING_TMP_PREFIX}one.mkv").exists()
