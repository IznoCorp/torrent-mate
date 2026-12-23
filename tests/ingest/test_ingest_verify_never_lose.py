"""A size that could not be read is unknown, and an unknown size never verifies a transfer (row 646, T-9).

``_verify_transfer`` is the copy's gate before its temporary folder is renamed into the ingest directory
for the sort to pick up. Every tree here is real, under ``tmp_path``; the unreadable folder is a real
``chmod 0``.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.ingest.ingest import _get_dir_size, _tree_mismatch, _verify_transfer, transfer_torrent

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")


@pytest.fixture
def locked() -> Iterator[list[Path]]:
    """Collect the folders a test made unreadable and give them their mode back at the end."""
    folders: list[Path] = []
    yield folders
    for folder in folders:
        folder.chmod(0o700)


def _tree(root: Path, *, readable: dict[str, int], unreadable: dict[str, int], locked: list[Path]) -> Path:
    """Build a release folder: files of given sizes, and a ``hidden/`` folder that cannot be listed.

    Args:
        root: The folder to create.
        readable: Files directly under it, name to size.
        unreadable: Files under ``hidden/``, name to size (the folder is then ``chmod 0``).
        locked: Collects ``hidden/`` so the test restores its mode.

    Returns:
        *root*.
    """
    root.mkdir(parents=True)
    for name, size in readable.items():
        (root / name).write_bytes(b"\x00" * size)
    if unreadable:
        hidden = root / "hidden"
        hidden.mkdir()
        for name, size in unreadable.items():
            (hidden / name).write_bytes(b"\x00" * size)
        hidden.chmod(0)
        locked.append(hidden)
    return root


def test_two_trees_with_an_unreadable_folder_each_do_not_verify(tmp_path: Path, locked: list[Path]) -> None:
    """Both sums skip their hidden folder and read 100: that is two unknowns, not a match."""
    src = _tree(tmp_path / "src", readable={"a.mkv": 100}, unreadable={"b.mkv": 50}, locked=locked)
    dst = _tree(tmp_path / "dst", readable={"a.mkv": 100}, unreadable={}, locked=locked)
    (dst / "hidden").mkdir()
    (dst / "hidden").chmod(0)
    locked.append(dst / "hidden")

    assert _verify_transfer(src, dst) is False


def test_a_source_entry_that_cannot_be_read_does_not_hide_a_missing_file(tmp_path: Path, locked: list[Path]) -> None:
    """The copy lacks the 50 bytes of ``hidden/b.mkv``; the source sum leaves them out too, so the sums agree."""
    src = _tree(tmp_path / "src", readable={"a.mkv": 150}, unreadable={"b.mkv": 50}, locked=locked)
    dst = _tree(tmp_path / "dst", readable={"a.mkv": 150}, unreadable={}, locked=locked)

    assert _verify_transfer(src, dst) is False


def test_a_source_file_whose_size_cannot_be_read_does_not_hide_a_missing_file(
    tmp_path: Path, locked: list[Path]
) -> None:
    """``names/`` lists its file but cannot stat it (read, no search): the copy lacks it, the sums still agree."""
    src = _tree(tmp_path / "src", readable={"a.mkv": 150}, unreadable={}, locked=locked)
    names = src / "names"
    names.mkdir()
    (names / "b.mkv").write_bytes(b"\x00" * 50)
    names.chmod(0o600)
    locked.append(names)
    dst = _tree(tmp_path / "dst", readable={"a.mkv": 150}, unreadable={}, locked=locked)
    (dst / "names").mkdir()

    assert _verify_transfer(src, dst) is False


def _unstattable_file(root: Path, locked: list[Path]) -> None:
    """Add ``names/b.mkv`` under *root*: the file is listed, but its size cannot be read (read, no search).

    Args:
        root: The release folder.
        locked: Collects ``names/`` so the test restores its mode.
    """
    names = root / "names"
    names.mkdir()
    (names / "b.mkv").write_bytes(b"\x00" * 50)
    names.chmod(0o600)
    locked.append(names)


def test_a_source_entry_whose_size_cannot_be_read_is_the_mismatch_named(tmp_path: Path, locked: list[Path]) -> None:
    """The per-entry stat that raises fails the comparison and the entry is named, not skipped as absent."""
    src = _tree(tmp_path / "src", readable={"a.mkv": 150}, unreadable={}, locked=locked)
    _unstattable_file(src, locked)
    dst = _tree(tmp_path / "dst", readable={"a.mkv": 150}, unreadable={}, locked=locked)

    assert _tree_mismatch(src, dst) == "names/b.mkv"


def test_a_destination_entry_whose_size_cannot_be_read_is_not_an_excused_extra(
    tmp_path: Path, locked: list[Path]
) -> None:
    """With ``allow_extra`` an extra file is excused; one whose size is unknown is not an extra, it is unread."""
    src = _tree(tmp_path / "src", readable={"a.mkv": 150}, unreadable={}, locked=locked)
    dst = _tree(tmp_path / "dst", readable={"a.mkv": 150}, unreadable={}, locked=locked)
    _unstattable_file(dst, locked)

    assert _tree_mismatch(src, dst, allow_extra=True) == "names/b.mkv"


def test_a_copy_with_an_unreadable_folder_does_not_verify_against_a_read_source(
    tmp_path: Path, locked: list[Path]
) -> None:
    """Every source entry is read; the copy's ``hidden/`` cannot be listed: its sum is unknown, not equal."""
    src = _tree(tmp_path / "src", readable={"a.mkv": 150}, unreadable={}, locked=locked)
    dst = _tree(tmp_path / "dst", readable={"a.mkv": 150}, unreadable={"b.mkv": 50}, locked=locked)

    assert _verify_transfer(src, dst) is False


def test_readable_trees_still_verify(tmp_path: Path, locked: list[Path]) -> None:
    """Nothing unread, equal sizes: verified, as before."""
    src = _tree(tmp_path / "src", readable={"a.mkv": 150}, unreadable={}, locked=locked)
    dst = _tree(tmp_path / "dst", readable={"a.mkv": 150}, unreadable={}, locked=locked)

    assert _verify_transfer(src, dst) is True


def test_the_space_estimate_still_counts_an_unreadable_folder_as_nothing(tmp_path: Path, locked: list[Path]) -> None:
    """``_get_dir_size`` stays an estimate for the free-space check: the unread folder adds nothing."""
    src = _tree(tmp_path / "src", readable={"a.mkv": 150}, unreadable={"b.mkv": 50}, locked=locked)

    assert _get_dir_size(src) == 150


def test_a_copy_of_a_tree_with_an_unreadable_folder_is_not_committed(tmp_path: Path, locked: list[Path]) -> None:
    """What follows in copy mode: the copy fails before any verification and nothing reaches the ingest dir.

    A move across volumes verifies its copy too, before it removes the source (see
    ``test_ingest_partial_dest.py``); a move on one volume is a rename and copies nothing.
    """
    src = _tree(tmp_path / "src" / "Release", readable={"a.mkv": 150}, unreadable={"b.mkv": 50}, locked=locked)
    ingest = tmp_path / "ingest"
    ingest.mkdir()

    done = transfer_torrent(src, ingest / "Release", copy=True)

    assert done is False
    assert not (ingest / "Release").exists()
    assert (src / "a.mkv").exists()
