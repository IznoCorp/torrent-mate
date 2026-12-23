"""A download holding a symbolic link is never moved into staging (row 841).

The move path renames the whole tree as it is: a link in it, dangling or not, would travel to staging
and then to the library, where its target may lie outside every root. The copy path already refuses
such a tree (its listing follows no link, so the copy does not verify). Every tree here is real, under
``tmp_path``; the client is a mock and is asserted never to drop the torrent.
"""

from __future__ import annotations

import contextlib
import errno
import os
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.delete_permit import ObligationState
from personalscraper.ingest.ingest import IngestContext, ingest_one
from personalscraper.ingest.outcome import OutcomeKind
from personalscraper.reports.reasons import StepReasonCode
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


def _link_to_file(source: Path) -> Path:
    """Add a link to a file of the tree.

    Args:
        source: The release folder.

    Returns:
        The link.
    """
    link = source / "sample.mkv"
    link.symlink_to(source / "movie.mkv")
    return link


def _dangling_link(source: Path) -> Path:
    """Add a link to nothing, one directory down.

    Args:
        source: The release folder.

    Returns:
        The link.
    """
    (source / "extras").mkdir()
    link = source / "extras" / "gone.nfo"
    link.symlink_to(source / "nowhere.nfo")
    return link


def _link_to_directory(source: Path) -> Path:
    """Add a link to a directory outside the tree.

    Args:
        source: The release folder.

    Returns:
        The link.
    """
    outside = source.parent.parent / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"x")
    link = source / "subs"
    link.symlink_to(outside, target_is_directory=True)
    return link


@pytest.mark.parametrize("make_link", [_link_to_file, _dangling_link, _link_to_directory])
def test_a_tree_holding_a_link_is_refused_by_the_move(tmp_path: Path, make_link: Callable[[Path], Path]) -> None:
    """A FREE torrent moves, but not a tree with a link in it: refused, its own reason, nothing touched."""
    source = _release(tmp_path)
    link = make_link(source)
    ctx, client = _ctx(tmp_path, source, ObligationState.FREE)

    outcome = ingest_one(_torrent(_NAME, "hash_link"), ctx)

    assert outcome.kind is OutcomeKind.FAILED
    assert _reason_codes(ctx) == [StepReasonCode.INGEST_SYMLINK_REFUSED]
    assert ctx.tally.report.reasons[0].params == {"name": _NAME, "path": str(link)}
    assert not ctx.tracker.is_ingested("hash_link")
    _assert_untouched(tmp_path, source, link, client)


def test_a_download_that_is_itself_a_link_is_refused_by_the_move(tmp_path: Path) -> None:
    """The item the client names is a link to a real release: refused, the link is the path named."""
    target = _release(tmp_path)
    source = tmp_path / "complete" / "Linked (2024)"
    source.symlink_to(target, target_is_directory=True)
    ctx, client = _ctx(tmp_path, source, ObligationState.FREE, name="Linked (2024)")

    outcome = ingest_one(_torrent("Linked (2024)", "hash_item"), ctx)

    assert outcome.kind is OutcomeKind.FAILED
    assert _reason_codes(ctx) == [StepReasonCode.INGEST_SYMLINK_REFUSED]
    assert ctx.tally.report.reasons[0].params == {"name": "Linked (2024)", "path": str(source)}
    assert (target / "movie.mkv").exists()
    _assert_untouched(tmp_path, source, source, client)


def test_a_tree_holding_a_link_is_refused_by_the_cross_volume_move(tmp_path: Path) -> None:
    """A rename refused across volumes copies instead: the same tree is refused before that copy too."""
    source = _release(tmp_path)
    link = _link_to_file(source)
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


@pytest.mark.parametrize(
    ("make_link", "code", "named"),
    [
        # The copy keeps the link as a link, which its listing does not read as a file: not verified.
        (_link_to_file, StepReasonCode.INGEST_TRANSFER_REFUSED, "sample.mkv"),
        # The copy follows the link: the folder's files are not in the source's listing, not verified.
        (_link_to_directory, StepReasonCode.INGEST_TRANSFER_REFUSED, "subs/secret.txt"),
        # The copy cannot read what the link points to: it fails, its temporary folder discarded.
        (_dangling_link, StepReasonCode.INGEST_TRANSFER_FAILED, None),
    ],
)
def test_a_tree_holding_a_link_is_refused_by_the_copy(
    tmp_path: Path, make_link: Callable[[Path], Path], code: StepReasonCode, named: str | None
) -> None:
    """An obligation still owed copies: the copy fails on a tree with a link, as before row 841.

    Its reason is the copy's own (refused on the path it did not verify, or failed), and nothing of the
    copy is left in staging.
    """
    source = _release(tmp_path)
    link = make_link(source)
    ctx, client = _ctx(tmp_path, source, ObligationState.OWED)

    outcome = ingest_one(_torrent(_NAME, "hash_copy"), ctx)

    assert outcome.kind is OutcomeKind.FAILED
    assert _reason_codes(ctx) == [code]
    expected = {"name": _NAME} if named is None else {"name": _NAME, "path": str(source / named)}
    assert ctx.tally.report.reasons[0].params == expected
    assert not ctx.tracker.is_ingested("hash_copy")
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
def test_a_directory_that_cannot_be_listed_fails_the_move_without_the_link_reason(
    tmp_path: Path, locked: list[Path]
) -> None:
    """What a folder holds cannot be judged when it cannot be listed: the transfer fails, nothing moves."""
    source = _release(tmp_path)
    hidden = source / "hidden"
    hidden.mkdir()
    (hidden / "part.mkv").write_bytes(b"\x00" * 8)
    hidden.chmod(0)
    locked.append(hidden)
    ctx, client = _ctx(tmp_path, source, ObligationState.FREE)

    outcome = ingest_one(_torrent(_NAME, "hash_hidden"), ctx)

    assert outcome.kind is OutcomeKind.FAILED
    assert _reason_codes(ctx) == [StepReasonCode.INGEST_TRANSFER_FAILED]
    assert (source / "movie.mkv").exists()
    assert hidden.exists()
    assert list((tmp_path / "097-TEMP").iterdir()) == []
    assert not client.delete.called
