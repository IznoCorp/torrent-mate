"""A download holding a symbolic link is never moved nor copied into staging (row 841).

The move path renames the whole tree as it is: a link in it, dangling or not, would travel to staging
and then to the library, where its target may lie outside every root; the copy path follows a link to a
directory. One gate refuses both, before anything is copied or renamed, and says the link's kind. Every
tree here is real, under ``tmp_path``; the client is a mock and is asserted never to drop the torrent.
"""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.delete_permit import ObligationState
from personalscraper.ingest.ingest import IngestContext, ingest_one
from personalscraper.ingest.outcome import OutcomeKind
from personalscraper.reports.reasons import PROBLEM_CODES, StepReasonCode
from tests.ingest.test_ingest_one import _client, _config, _context, _torrent

_NAME = "Movie (2024)"


def _release(tmp_path: Path) -> Path:
    """Create a release folder in the client's download dir, with one video file.

    Args:
        tmp_path: Root of the test tree.

    Returns:
        The release folder.
    """
    source = tmp_path / "complete" / _NAME
    source.mkdir(parents=True)
    (source / "movie.mkv").write_bytes(b"\x00" * 64)
    return source


def _ctx(tmp_path: Path, source: Path, state: ObligationState, name: str = _NAME) -> tuple[IngestContext, MagicMock]:
    """Build an ingest context over a paused torrent whose obligation reads *state*.

    Args:
        tmp_path: Staging root.
        source: The torrent's content path.
        state: What the seed checker answers: ``FREE`` moves, anything else copies.
        name: The torrent's name.

    Returns:
        The context and its client.
    """
    client = _client({name: source})
    client.is_seeding.return_value = False
    checker = MagicMock()
    checker.obligation_state.return_value = state
    return replace(_context(tmp_path, _config(tmp_path), client), seed_checker=checker), client


def _assert_untouched(tmp_path: Path, source: Path, link: Path, client: MagicMock) -> None:
    """Assert the refused download is where it was, link included, and nothing reached staging.

    Args:
        tmp_path: Staging root.
        source: The download as the client names it.
        link: The link the download holds.
        client: The torrent client.
    """
    assert os.path.lexists(source)
    assert link.is_symlink()
    assert list((tmp_path / "097-TEMP").iterdir()) == []
    assert not list(tmp_path.rglob(".ingest_tmp_*"))
    assert not client.delete.called


def _reason_codes(ctx: IngestContext) -> list[StepReasonCode]:
    """Read the reason codes the ingest wrote.

    Args:
        ctx: The context the ingest ran in.

    Returns:
        The codes, in order.
    """
    return [reason.code for reason in ctx.tally.report.reasons]


def _link_to_file(tmp_path: Path) -> tuple[Path, Path]:
    """Build a release holding a link to one of its files.

    Args:
        tmp_path: Root of the test tree.

    Returns:
        The release and its link.
    """
    source = _release(tmp_path)
    link = source / "sample.mkv"
    link.symlink_to(source / "movie.mkv")
    return source, link


def _dangling_link(tmp_path: Path) -> tuple[Path, Path]:
    """Build a release holding a link to nothing, one directory down.

    Args:
        tmp_path: Root of the test tree.

    Returns:
        The release and its link.
    """
    source = _release(tmp_path)
    (source / "extras").mkdir()
    link = source / "extras" / "gone.nfo"
    link.symlink_to(source / "nowhere.nfo")
    return source, link


def _link_to_directory(tmp_path: Path) -> tuple[Path, Path]:
    """Build a release holding a link to a directory outside it.

    Args:
        tmp_path: Root of the test tree.

    Returns:
        The release and its link.
    """
    source = _release(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"x")
    link = source / "subs"
    link.symlink_to(outside, target_is_directory=True)
    return source, link


def _root_link(tmp_path: Path) -> tuple[Path, Path]:
    """Build a download that is itself a link to a real release kept elsewhere.

    Args:
        tmp_path: Root of the test tree.

    Returns:
        The download and its link, the same path.
    """
    target = tmp_path / "elsewhere" / _NAME
    target.mkdir(parents=True)
    (target / "movie.mkv").write_bytes(b"\x00" * 64)
    source = tmp_path / "complete" / _NAME
    source.parent.mkdir(parents=True)
    source.symlink_to(target, target_is_directory=True)
    return source, source


#: Each kind of link, with what the refusal says of it.
_LINKS = [
    pytest.param(_link_to_file, "file", id="file"),
    pytest.param(_link_to_directory, "directory", id="directory"),
    pytest.param(_dangling_link, "dangling", id="dangling"),
    pytest.param(_root_link, "root", id="root"),
]


@pytest.mark.parametrize(
    "state", [pytest.param(ObligationState.FREE, id="move"), pytest.param(ObligationState.OWED, id="copy")]
)
@pytest.mark.parametrize(("make_link", "kind"), _LINKS)
def test_a_download_holding_a_link_is_refused_before_any_copy_or_rename(
    tmp_path: Path, make_link: Callable[[Path], tuple[Path, Path]], kind: str, state: ObligationState
) -> None:
    """A FREE torrent moves and an owed one copies, but neither with a link: one refusal, nothing started.

    Before row 841 the move took every kind of link to staging; the copy failed, each kind its own way: a
    link to a file refused on the link, a link to a directory followed (files outside the download read)
    and refused on a file under it, a dangling link failed with no path.
    """
    source, link = make_link(tmp_path)
    ctx, client = _ctx(tmp_path, source, state)

    with (
        patch("personalscraper.ingest.ingest.shutil.copytree", wraps=shutil.copytree) as copytree,
        patch("personalscraper.ingest.ingest.os.rename", wraps=os.rename) as rename,
    ):
        outcome = ingest_one(_torrent(_NAME, "hash_link"), ctx)

    assert outcome.kind is OutcomeKind.FAILED
    assert _reason_codes(ctx) == [StepReasonCode.INGEST_SYMLINK_REFUSED]
    assert ctx.tally.report.reasons[0].params == {"name": _NAME, "path": str(link), "kind": kind}
    assert not copytree.called
    assert not rename.called
    assert StepReasonCode.INGEST_SYMLINK_REFUSED in PROBLEM_CODES
    assert not ctx.tracker.is_ingested("hash_link")
    _assert_untouched(tmp_path, source, link, client)


def test_a_tree_holding_a_link_is_refused_by_the_cross_volume_move(tmp_path: Path) -> None:
    """A rename refused across volumes copies instead: the same tree is refused before that copy too."""
    source, link = _link_to_file(tmp_path)
    ctx, client = _ctx(tmp_path, source, ObligationState.FREE)
    real_rename = os.rename

    def _cross_volume(src: str | Path, dst: str | Path) -> None:
        if Path(src) == source:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_rename(src, dst)

    with patch("personalscraper.ingest.ingest.os.rename", side_effect=_cross_volume):
        outcome = ingest_one(_torrent(_NAME, "hash_exdev"), ctx)

    assert outcome.kind is OutcomeKind.FAILED
    assert _reason_codes(ctx) == [StepReasonCode.INGEST_SYMLINK_REFUSED]
    _assert_untouched(tmp_path, source, link, client)


def test_a_tree_with_no_link_is_moved(tmp_path: Path) -> None:
    """No link anywhere: the FREE torrent moves as it always did, and leaves the client."""
    source = _release(tmp_path)
    (source / "extras").mkdir()
    (source / "extras" / "movie.nfo").write_bytes(b"<movie/>")
    ctx, client = _ctx(tmp_path, source, ObligationState.FREE)

    outcome = ingest_one(_torrent(_NAME, "hash_plain"), ctx)

    dest = tmp_path / "097-TEMP" / _NAME
    assert outcome.kind is OutcomeKind.TRANSFERRED
    assert outcome.action == "moved"
    assert (dest / "extras" / "movie.nfo").exists()
    assert not source.exists()
    assert _reason_codes(ctx) == [StepReasonCode.INGEST_MOVED]
    client.delete.assert_called_once_with("hash_plain", delete_files=False)


def test_a_single_file_download_is_moved(tmp_path: Path) -> None:
    """A download that is one plain file has no tree to walk: it moves as it always did."""
    source = tmp_path / "complete" / "movie.mkv"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00" * 64)
    ctx, _ = _ctx(tmp_path, source, ObligationState.FREE)

    outcome = ingest_one(_torrent(_NAME, "hash_file"), ctx)

    assert outcome.kind is OutcomeKind.TRANSFERRED
    assert (tmp_path / "097-TEMP" / "movie.mkv").read_bytes() == b"\x00" * 64
    assert not source.exists()


@pytest.fixture
def locked() -> Iterator[list[Path]]:
    """Collect the folders a test made unreadable and give them their mode back at the end."""
    folders: list[Path] = []
    yield folders
    for folder in folders:
        # A folder the move took away (before row 841) is no longer here to restore.
        with contextlib.suppress(FileNotFoundError):
            folder.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
@pytest.mark.parametrize("dry_run", [pytest.param(False, id="run"), pytest.param(True, id="preview")])
def test_a_directory_that_cannot_be_listed_fails_the_move_without_the_link_reason(
    tmp_path: Path, locked: list[Path], dry_run: bool
) -> None:
    """What a folder holds cannot be judged when it cannot be listed: the transfer fails, nothing moves.

    A preview reads the same failure as the run it previews.
    """
    source = _release(tmp_path)
    hidden = source / "hidden"
    hidden.mkdir()
    (hidden / "part.mkv").write_bytes(b"\x00" * 8)
    hidden.chmod(0)
    locked.append(hidden)
    ctx, client = _ctx(tmp_path, source, ObligationState.FREE)

    outcome = ingest_one(_torrent(_NAME, "hash_hidden"), replace(ctx, dry_run=dry_run))

    assert outcome.kind is OutcomeKind.FAILED
    assert _reason_codes(ctx) == [StepReasonCode.INGEST_TRANSFER_FAILED]
    assert (source / "movie.mkv").exists()
    assert hidden.exists()
    assert list((tmp_path / "097-TEMP").iterdir()) == []
    assert not client.delete.called


@pytest.mark.parametrize(
    "state", [pytest.param(ObligationState.FREE, id="move"), pytest.param(ObligationState.OWED, id="copy")]
)
def test_a_preview_refuses_the_link_the_real_run_refuses(tmp_path: Path, state: ObligationState) -> None:
    """A dry run says what the run would do: a download holding a link is refused there too, not announced."""
    source, link = _link_to_file(tmp_path)
    ctx, client = _ctx(tmp_path, source, state)

    outcome = ingest_one(_torrent(_NAME, "hash_preview"), replace(ctx, dry_run=True))

    assert outcome.kind is OutcomeKind.FAILED
    assert _reason_codes(ctx) == [StepReasonCode.INGEST_SYMLINK_REFUSED]
    assert ctx.tally.report.reasons[0].params == {"name": _NAME, "path": str(link), "kind": "file"}
    _assert_untouched(tmp_path, source, link, client)


def test_a_preview_of_a_tree_with_no_link_still_announces_its_transfer(tmp_path: Path) -> None:
    """The gate in a dry run refuses only a link: a clean download is still announced, nothing touched."""
    source = _release(tmp_path)
    ctx, client = _ctx(tmp_path, source, ObligationState.FREE)

    outcome = ingest_one(_torrent(_NAME, "hash_preview_clean"), replace(ctx, dry_run=True))

    assert outcome.kind is OutcomeKind.TRANSFERRED
    assert (source / "movie.mkv").exists()
    assert list((tmp_path / "097-TEMP").iterdir()) == []
    assert not client.delete.called
