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

from personalscraper.conf.sandbox_guard import SandboxGuardError
from personalscraper.core.delete_permit import ObligationState
from personalscraper.ingest.ingest import (
    STAGING_TMP_PREFIX,
    IngestContext,
    _tree_mismatch,
    _verify_transfer,
    ingest_one,
    transfer_torrent,
)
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
def rename_fails(monkeypatch: pytest.MonkeyPatch) -> Callable[[Path, int], None]:
    """Make the rename of a given path fail with a given errno, as the kernel does.

    Args:
        monkeypatch: Pytest's patcher.

    Returns:
        A function taking the source path and the errno its rename then raises.
    """
    real_rename = os.rename

    def arm(source: Path, code: int) -> None:
        def rename(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
            if Path(src) == source:
                raise OSError(code, os.strerror(code))
            real_rename(src, dst)

        monkeypatch.setattr(os, "rename", rename)

    return arm


@pytest.fixture
def other_volume(rename_fails: Callable[[Path, int], None]) -> Callable[[Path], None]:
    """Make the ingest directory another volume: the rename of the source fails with ``EXDEV``.

    Args:
        rename_fails: The rename-refusing fixture.

    Returns:
        A function taking the source path, to arm the boundary for it.
    """
    return lambda source: rename_fails(source, errno.EXDEV)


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


def _reasons(ctx: IngestContext) -> list[tuple[str, dict[str, object]]]:
    """Read the reasons of the run's report as the operator's catalogue keys them.

    Args:
        ctx: The ingest context whose tally was filled.

    Returns:
        ``(code value, params)`` of each reason, in order.
    """
    return [(r.code.value, dict(r.params)) for r in ctx.tally.report.reasons]


def _refuse_removal_of(monkeypatch: pytest.MonkeyPatch, source: Path) -> None:
    """Make the removal of *source* (a folder or a file) fail, and no other.

    Args:
        monkeypatch: Pytest's patcher.
        source: The path whose removal is refused.
    """
    real_rmtree = shutil.rmtree
    real_unlink = Path.unlink

    def rmtree(path: str | os.PathLike[str], *args: object, **kwargs: object) -> None:
        if Path(path) == source:
            raise OSError(errno.EACCES, "denied")
        real_rmtree(path, *args, **kwargs)  # type: ignore[arg-type]

    def unlink(self: Path, *args: object, **kwargs: object) -> None:
        if self == source:
            raise OSError(errno.EACCES, "denied")
        real_unlink(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    monkeypatch.setattr(Path, "unlink", unlink)


class TestASourceLeftAfterAVerifiedMove:
    """A verified destination whose source could not be removed: nothing is orphaned in silence."""

    def test_the_torrent_stays_in_the_client_and_the_left_path_is_in_the_report(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The destination is kept as the move's result, the torrent is not removed, the path is said."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        _refuse_removal_of(monkeypatch, source)

        outcome = ingest_one(_torrent(NAME, "hash_left"), ctx)

        assert outcome.kind is OutcomeKind.TRANSFERRED
        assert _tree(ctx.ingest_dir / NAME) == SIZES
        assert _tree(source) == SIZES
        assert cast_client(ctx).delete.called is False
        assert ("step.ingest.source_left", {"name": NAME, "path": str(source)}) in _reasons(ctx)
        assert ctx.tracker.get_entry("hash_left")["action"] == "moved_source_left"  # type: ignore[index]

    def test_the_next_ingest_never_takes_the_left_source_for_a_new_arrival(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Run again after the sort consumed the destination: no second copy is staged, the path is said again."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        # The refusal is armed for the first move only: the second ingest removes nothing because the
        # destination no longer covers the source (the cover check), not because the removal is refused.
        with monkeypatch.context() as refusing:
            _refuse_removal_of(refusing, source)
            ingest_one(_torrent(NAME, "hash_left"), ctx)
        shutil.rmtree(ctx.ingest_dir / NAME)  # what the sort does with it
        ctx.tally.report.reasons.clear()

        second = ingest_one(_torrent(NAME, "hash_left"), ctx)

        assert second.kind is OutcomeKind.SKIPPED
        assert _left_over(ctx.ingest_dir) == []
        assert _tree(source) == SIZES
        assert cast_client(ctx).delete.called is False
        assert ("step.ingest.source_left", {"name": NAME, "path": str(source)}) in _reasons(ctx)

    def test_the_next_ingest_retries_the_removal_alone_when_the_destination_still_covers_it(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The destination still holds every file of the source: the source goes, then the torrent."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        with monkeypatch.context() as refusing:
            _refuse_removal_of(refusing, source)
            ingest_one(_torrent(NAME, "hash_left"), ctx)
        ctx.tally.report.reasons.clear()

        ingest_one(_torrent(NAME, "hash_left"), ctx)

        assert not source.exists()
        assert _tree(ctx.ingest_dir / NAME) == SIZES
        assert cast_client(ctx).delete.call_count == 1
        assert ctx.tracker.get_entry("hash_left")["action"] == "moved"  # type: ignore[index]
        assert not [code for code, _ in _reasons(ctx) if code == "step.ingest.source_left"]

    def test_a_left_source_outside_the_sandbox_is_kept_and_said(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The retry's path is read again from the shared client: outside the sandbox's roots it is never removed."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        with monkeypatch.context() as refusing:
            _refuse_removal_of(refusing, source)
            ingest_one(_torrent(NAME, "hash_left"), ctx)
        ctx.tally.report.reasons.clear()

        def refuse(_config: object, *paths: Path) -> None:
            raise SandboxGuardError(f"{paths[0]} is outside the sandbox")

        monkeypatch.setattr("personalscraper.ingest.ingest.assert_all_within_sandbox", refuse)
        ingest_one(_torrent(NAME, "hash_left"), ctx)

        assert _tree(source) == SIZES
        assert cast_client(ctx).delete.called is False
        assert ("step.ingest.source_left", {"name": NAME, "path": str(source)}) in _reasons(ctx)

    def test_a_destination_that_no_longer_covers_the_source_removes_nothing(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A destination short of one source file is no proof: the source is kept, the path said."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        with monkeypatch.context() as refusing:
            _refuse_removal_of(refusing, source)
            ingest_one(_torrent(NAME, "hash_left"), ctx)
        (ctx.ingest_dir / NAME / "c.mkv").unlink()
        ctx.tally.report.reasons.clear()

        ingest_one(_torrent(NAME, "hash_left"), ctx)

        assert _tree(source) == SIZES
        assert cast_client(ctx).delete.called is False
        assert ("step.ingest.source_left", {"name": NAME, "path": str(source)}) in _reasons(ctx)

    def test_a_single_file_release_left_behind_is_said_too(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The file branch of the removal: a file that cannot be unlinked is the same case."""
        source = tmp_path / "complete" / "One (2024).mkv"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"\x02" * 80)
        client = _client({"One (2024).mkv": source})
        client.is_seeding.return_value = False
        checker = MagicMock()
        checker.obligation_state.return_value = ObligationState.FREE
        ctx = replace(_context(tmp_path, _config(tmp_path), client), seed_checker=checker)
        other_volume(source)
        _refuse_removal_of(monkeypatch, source)

        ingest_one(_torrent("One (2024).mkv", "hash_file"), ctx)

        assert (ctx.ingest_dir / "One (2024).mkv").read_bytes() == b"\x02" * 80
        assert source.exists()
        assert client.delete.called is False
        assert ("step.ingest.source_left", {"name": "One (2024).mkv", "path": str(source)}) in _reasons(ctx)


def cast_client(ctx: IngestContext) -> MagicMock:
    """Read the context's client as the mock it is.

    Args:
        ctx: The ingest context.

    Returns:
        Its client.
    """
    assert isinstance(ctx.client, MagicMock)
    return ctx.client


class TestASingleFileReleaseAcrossVolumes:
    """The unlink branch of the cross-volume move."""

    def test_the_destination_arrives_whole_and_the_source_goes(
        self, tmp_path: Path, other_volume: Callable[[Path], None]
    ) -> None:
        """A verified copy of one file, then its source unlinked."""
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()
        source = tmp_path / "complete" / "One (2024).mkv"
        source.parent.mkdir()
        source.write_bytes(b"\x03" * 70)
        other_volume(source)

        assert transfer_torrent(source, dest_dir / "One (2024).mkv", copy=False) is True

        assert (dest_dir / "One (2024).mkv").read_bytes() == b"\x03" * 70
        assert not source.exists()
        assert _left_over(dest_dir) == ["One (2024).mkv"]


class TestARenameThatRaises:
    """R1: a rename is the only same-volume move, and a rename that raises never falls back to a bare copy."""

    def test_an_exdev_rename_ends_on_the_verified_path(
        self, tmp_path: Path, rename_fails: Callable[[Path, int], None], copy_comes_out_short: None
    ) -> None:
        """EXDEV from a same-volume rename is a cross-volume move: a short copy is refused, the source whole."""
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()
        source = _release(tmp_path / "complete" / NAME)
        rename_fails(source, errno.EXDEV)

        assert transfer_torrent(source, dest_dir / NAME, copy=False) is False

        assert _tree(source) == SIZES
        assert _left_over(dest_dir) == []

    def test_an_exdev_rename_with_a_good_copy_completes(
        self, tmp_path: Path, rename_fails: Callable[[Path, int], None]
    ) -> None:
        """The same rename, a copy that holds: the destination whole, the source gone."""
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()
        source = _release(tmp_path / "complete" / NAME)
        rename_fails(source, errno.EXDEV)

        assert transfer_torrent(source, dest_dir / NAME, copy=False) is True

        assert _tree(dest_dir / NAME) == SIZES
        assert not source.exists()

    def test_any_other_refusal_touches_nothing_and_copies_nothing(
        self, tmp_path: Path, rename_fails: Callable[[Path, int], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """EACCES: shutil.move fell back to an unverified copytree into the final name. Now it fails typed."""
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()
        source = _release(tmp_path / "complete" / NAME)
        rename_fails(source, errno.EACCES)

        def copytree(*args: object, **kwargs: object) -> None:
            raise AssertionError("a refused rename must not become a copy")

        monkeypatch.setattr(shutil, "copytree", copytree)

        assert transfer_torrent(source, dest_dir / NAME, copy=False) is False

        assert _tree(source) == SIZES
        assert _left_over(dest_dir) == []

    def test_a_missing_source_touches_nothing(self, tmp_path: Path) -> None:
        """The source is gone: the transfer is a refusal and nothing appears at the destination."""
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()

        assert transfer_torrent(tmp_path / "complete" / "Gone", dest_dir / "Gone", copy=False) is False

        assert _left_over(dest_dir) == []


class TestADestinationInPlaceWhenTheSourceIsStillThere:
    """R2: an existing destination is already ingested only when it verifies against the source."""

    def test_a_partial_destination_left_by_the_old_code_is_a_collision(self, tmp_path: Path) -> None:
        """A partial folder at the destination and the whole source: not already_exists, nothing removed."""
        ctx, source = _moving_context(tmp_path)
        partial = ctx.ingest_dir / NAME
        partial.mkdir()
        (partial / "a.mkv").write_bytes(b"\x01" * 64)

        outcome = ingest_one(_torrent(NAME, "hash_old_partial"), ctx)

        assert outcome.kind is OutcomeKind.FAILED
        assert outcome.reason == "dest_collision"
        assert not ctx.tracker.is_ingested("hash_old_partial")
        assert _tree(partial) == {"a.mkv": 64}
        assert _tree(source) == SIZES
        assert cast_client(ctx).delete.called is False
        [(code, params)] = [r for r in _reasons(ctx) if r[0] == "step.ingest.dest_collision"]
        assert params["name"] == NAME
        assert params["source"] == str(source)
        assert params["path"] == "b.mkv"

    def test_a_destination_that_verifies_is_still_already_exists(self, tmp_path: Path) -> None:
        """A whole copy in place is the case the skip is for."""
        ctx, source = _moving_context(tmp_path)
        shutil.copytree(source, ctx.ingest_dir / NAME)

        outcome = ingest_one(_torrent(NAME, "hash_whole"), ctx)

        assert outcome.kind is OutcomeKind.SKIPPED
        assert outcome.reason == "already_exists"
        assert ctx.tracker.is_ingested("hash_whole")

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
    def test_an_unreadable_entry_in_the_destination_is_a_collision_that_names_it(self, tmp_path: Path) -> None:
        """An entry that cannot be read is never a number to compare: the reason names its path."""
        ctx, source = _moving_context(tmp_path)
        shutil.copytree(source, ctx.ingest_dir / NAME)
        hidden = ctx.ingest_dir / NAME / "hidden"
        hidden.mkdir()
        hidden.chmod(0)
        try:
            outcome = ingest_one(_torrent(NAME, "hash_hidden"), ctx)
        finally:
            hidden.chmod(0o700)

        assert outcome.kind is OutcomeKind.FAILED
        assert _tree(source) == SIZES
        [(code, params)] = [r for r in _reasons(ctx) if r[0] == "step.ingest.dest_collision"]
        assert params["path"] == "hidden"


class TestTheVerificationComparesEachPath:
    """R3: a path-by-path comparison, and an unread entry on either side fails it."""

    def test_one_file_short_under_an_equal_total_does_not_verify(self, tmp_path: Path) -> None:
        """Total bytes alone said yes: 64+64+64 against 100+28+64."""
        source = _release(tmp_path / "src")
        dest = tmp_path / "dst"
        dest.mkdir()
        for name, size in {"a.mkv": 100, "b.mkv": 28, "c.mkv": 64}.items():
            (dest / name).write_bytes(b"\x01" * size)

        assert _verify_transfer(source, dest) is False

    def test_a_missing_file_made_up_by_an_extra_one_does_not_verify(self, tmp_path: Path) -> None:
        """Same total, a different set of names."""
        source = _release(tmp_path / "src")
        dest = tmp_path / "dst"
        dest.mkdir()
        for name in ("a.mkv", "b.mkv"):
            (dest / name).write_bytes(b"\x01" * 64)
        (dest / "extra.mkv").write_bytes(b"\x01" * 64)

        assert _verify_transfer(source, dest) is False

    def test_a_copy_that_holds_every_path_verifies(self, tmp_path: Path) -> None:
        """The positive case."""
        source = _release(tmp_path / "src")
        shutil.copytree(source, tmp_path / "dst")

        assert _verify_transfer(source, tmp_path / "dst") is True


class TestALeftSourceIsGoneOnlyOnAPositiveReading:
    """Row 722 P1: a source whose reading fails is not gone; its torrent stays and the path is said."""

    @pytest.mark.parametrize("reading", ["lstat_refused", "volume_root_absent"])
    def test_an_unreadable_left_source_keeps_the_torrent(
        self,
        tmp_path: Path,
        other_volume: Callable[[Path], None],
        monkeypatch: pytest.MonkeyPatch,
        reading: str,
    ) -> None:
        """``lexists`` answered False on any lstat error: the torrent left the client, its files orphaned."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        with monkeypatch.context() as refusing:
            _refuse_removal_of(refusing, source)
            ingest_one(_torrent(NAME, "hash_left"), ctx)
        ctx.tally.report.reasons.clear()
        if reading == "lstat_refused":
            real_lstat = os.lstat

            def lstat(path: str | os.PathLike[str], *args: object, **kwargs: object) -> os.stat_result:
                if Path(path) == source:
                    raise PermissionError(errno.EACCES, "Permission denied")
                return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

            monkeypatch.setattr(os, "lstat", lstat)
        else:
            shutil.rmtree(source.parent)  # the download volume, unmounted

        ingest_one(_torrent(NAME, "hash_left"), ctx)

        assert cast_client(ctx).delete.called is False
        assert ctx.tracker.get_entry("hash_left")["action"] == "moved_source_left"  # type: ignore[index]
        assert ("step.ingest.source_left", {"name": NAME, "path": str(source)}) in _reasons(ctx)


class TestATreeIsNeverRemovedAgainstItself:
    """Row 722 P2: a content path that is the recorded destination is never removed as its source."""

    def test_a_content_path_relocated_onto_the_destination_is_kept(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The torrent was relocated by hand into the ingest dir: the tree covered itself and was removed."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        with monkeypatch.context() as refusing:
            _refuse_removal_of(refusing, source)
            ingest_one(_torrent(NAME, "hash_left"), ctx)
        ctx.tally.report.reasons.clear()
        dest = ctx.ingest_dir / NAME
        cast_client(ctx).get_content_path.side_effect = lambda _torrent: dest

        ingest_one(_torrent(NAME, "hash_left"), ctx)

        assert _tree(dest) == SIZES
        assert cast_client(ctx).delete.called is False
        assert ("step.ingest.source_left", {"name": NAME, "path": str(dest)}) in _reasons(ctx)

    @pytest.mark.parametrize(
        ("left", "right", "overlap"),
        [("a", "a", True), ("a", "a/b", True), ("a/b", "a", True), ("a", "b", False)],
    )
    def test_the_same_tree_or_one_inside_the_other_overlaps(
        self, tmp_path: Path, left: str, right: str, overlap: bool
    ) -> None:
        """Same file, or one path inside the other: never a source to remove against that destination."""
        from personalscraper.ingest.ingest import _overlaps  # noqa: PLC0415 — the guard row 722 adds

        (tmp_path / "a" / "b").mkdir(parents=True)
        (tmp_path / "b").mkdir()

        assert _overlaps(tmp_path / left, tmp_path / right) is overlap


class TestATransferRefusalNamesItsPath:
    """Row 722 (b), R3 on the transfer side: a refused transfer says where, in the report."""

    def test_a_copy_that_does_not_verify_names_the_file(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It was ``transfer_failed`` with the name only; the path was in a log line."""
        ctx, source = _moving_context(tmp_path)
        other_volume(source)
        real_copyfile = shutil.copyfile

        def copyfile(src: str, dst: str, **kwargs: object) -> str:
            real_copyfile(src, dst, **kwargs)  # type: ignore[arg-type]
            if Path(src).name == "b.mkv":
                Path(dst).write_bytes(b"\x01" * 10)
            return dst

        monkeypatch.setattr(shutil, "copyfile", copyfile)

        outcome = ingest_one(_torrent(NAME, "hash_refused"), ctx)

        assert outcome.kind is OutcomeKind.FAILED
        assert _tree(source) == SIZES
        assert ("step.ingest.transfer_refused", {"name": NAME, "path": str(source / "b.mkv")}) in _reasons(ctx)

    def test_a_taken_destination_names_itself(self, tmp_path: Path) -> None:
        """The other refusal: the place is taken, and the refusal names that place."""
        taken = tmp_path / "097-TEMP" / NAME
        taken.mkdir(parents=True)
        source = _release(tmp_path / "complete" / NAME)
        refused: list[Path] = []

        assert transfer_torrent(source, taken, copy=True, refused=refused) is False

        assert refused == [taken]


def _leave_a_source(
    tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
) -> tuple[IngestContext, Path]:
    """Run the first ingest of a move whose source cannot be removed: the verified destination stays.

    Args:
        tmp_path: Root of the test tree.
        other_volume: The volume-boundary fixture.
        monkeypatch: Pytest's patcher; the removal refusal is armed only for this first ingest.

    Returns:
        The context (tracker entry ``moved_source_left``, reasons cleared) and the left source.
    """
    ctx, source = _moving_context(tmp_path)
    other_volume(source)
    with monkeypatch.context() as refusing:
        _refuse_removal_of(refusing, source)
        ingest_one(_torrent(NAME, "hash_left"), ctx)
    ctx.tally.report.reasons.clear()
    return ctx, source


class TestADestinationHoldingMoreThanTheSourceCoversIt:
    """``allow_extra``: what the sort added to the destination does not stop the left source's removal."""

    def test_the_source_goes_and_the_torrent_with_it(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The destination holds every source file plus one more: it covers the source, which is removed."""
        ctx, source = _leave_a_source(tmp_path, other_volume, monkeypatch)
        (ctx.ingest_dir / NAME / "poster.jpg").write_bytes(b"\x05" * 12)

        ingest_one(_torrent(NAME, "hash_left"), ctx)

        assert not source.exists()
        assert _tree(ctx.ingest_dir / NAME) == {**SIZES, "poster.jpg": 12}
        assert cast_client(ctx).delete.call_count == 1
        assert ctx.tracker.get_entry("hash_left")["action"] == "moved"  # type: ignore[index]
        assert not [code for code, _ in _reasons(ctx) if code == "step.ingest.source_left"]

    def test_an_extra_path_is_excused_a_missing_or_short_one_is_not(self, tmp_path: Path) -> None:
        """``_tree_mismatch``: with ``allow_extra`` only a path the source lacks is excused."""
        source = _release(tmp_path / "src")
        dest = tmp_path / "dst"
        shutil.copytree(source, dest)
        (dest / "extra.mkv").write_bytes(b"\x01" * 5)

        assert _tree_mismatch(source, dest, allow_extra=True) is None
        assert _tree_mismatch(source, dest) == "extra.mkv"

        (dest / "c.mkv").write_bytes(b"\x01" * 10)
        assert _tree_mismatch(source, dest, allow_extra=True) == "c.mkv"

        (dest / "c.mkv").unlink()
        assert _tree_mismatch(source, dest, allow_extra=True) == "c.mkv"


class TestARetriedRemovalRefusedAgain:
    """The retry reaches the removal, the removal fails again: nothing changes and the path is said again."""

    def test_the_torrent_is_kept_and_the_path_is_said_again(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Destination intact, removal still refused: the removal was tried, the source stays, the entry too."""
        ctx, source = _leave_a_source(tmp_path, other_volume, monkeypatch)
        _refuse_removal_of(monkeypatch, source)
        refused_removals: list[str] = []
        refusing_rmtree = shutil.rmtree

        def rmtree(path: str | os.PathLike[str], *args: object, **kwargs: object) -> None:
            refused_removals.append(str(path))
            refusing_rmtree(path, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(shutil, "rmtree", rmtree)

        ingest_one(_torrent(NAME, "hash_left"), ctx)

        assert refused_removals == [str(source)]
        assert _tree(source) == SIZES
        assert _tree(ctx.ingest_dir / NAME) == SIZES
        assert cast_client(ctx).delete.called is False
        assert ctx.tracker.get_entry("hash_left")["action"] == "moved_source_left"  # type: ignore[index]
        assert ("step.ingest.source_left", {"name": NAME, "path": str(source)}) in _reasons(ctx)


class TestALeftSourceInADryRun:
    """A dry run reads the left source and says it; it removes nothing and marks nothing."""

    def test_a_source_still_there_is_not_removed(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The removal would succeed and the destination covers the source: a dry run leaves both alone."""
        ctx, source = _leave_a_source(tmp_path, other_volume, monkeypatch)

        ingest_one(_torrent(NAME, "hash_left"), replace(ctx, dry_run=True))

        assert _tree(source) == SIZES
        assert _tree(ctx.ingest_dir / NAME) == SIZES
        assert cast_client(ctx).delete.called is False
        assert ctx.tracker.get_entry("hash_left")["action"] == "moved_source_left"  # type: ignore[index]
        assert ("step.ingest.source_left", {"name": NAME, "path": str(source)}) in _reasons(ctx)

    def test_a_source_already_gone_removes_no_torrent_and_marks_nothing(
        self, tmp_path: Path, other_volume: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The source went by another hand: a dry run does not remove the torrent nor rewrite the entry."""
        ctx, source = _leave_a_source(tmp_path, other_volume, monkeypatch)
        shutil.rmtree(source)

        ingest_one(_torrent(NAME, "hash_left"), replace(ctx, dry_run=True))

        assert cast_client(ctx).delete.called is False
        assert ctx.tracker.get_entry("hash_left")["action"] == "moved_source_left"  # type: ignore[index]


class TestTheFinalRenameOfTheTemporaryCopyFails:
    """``copy_verified``: the verified copy cannot be renamed into place."""

    @pytest.mark.parametrize("copy", [True, False], ids=["copy", "move_across_volumes"])
    def test_the_temporary_copy_is_discarded_and_the_source_stays_whole(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copy: bool
    ) -> None:
        """Nothing is at the destination, no ``.ingest_tmp_`` folder is left, the source is whole."""
        source = _release(tmp_path / "complete" / NAME)
        dest_dir = tmp_path / "097-TEMP"
        dest_dir.mkdir()
        tmp_copy = dest_dir / f"{STAGING_TMP_PREFIX}{NAME}"
        real_rename = os.rename

        def rename(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
            if Path(src) == source:
                raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
            if Path(src) == tmp_copy:
                raise OSError(errno.EIO, os.strerror(errno.EIO))
            real_rename(src, dst)

        monkeypatch.setattr(os, "rename", rename)
        # The clone path is off, so the copy is a real one on every platform.
        monkeypatch.setattr("personalscraper.ingest.ingest._clones_in_place", lambda *_: False)

        assert transfer_torrent(source, dest_dir / NAME, copy=copy) is False

        assert _tree(source) == SIZES
        assert _left_over(dest_dir) == []
