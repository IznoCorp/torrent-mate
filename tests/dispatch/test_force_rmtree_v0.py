"""v0 never-lose, wave 3 (row 782): ``force_rmtree`` answers an OSError, never a crash, and every pass alike.

On origin/prod its error handler retried ``func(fpath)`` whatever ``func`` was. On a folder it cannot open
``func`` is ``os.open``: the retry raised ``TypeError``, which escapes every caller's ``except OSError``, after
the handler had unlocked the folder to 0700, so a second pass removed what the first could not see.

Each test builds a real tree under ``tmp_path``; the locked folders are real ``chmod`` modes.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.dispatch import _transfer


@pytest.fixture
def locked_tree(tmp_path: Path) -> Iterator[tuple[Path, Path]]:
    """A tree whose ``sub`` folder is at ``chmod 000`` and holds a merge landing, unlocked again at teardown.

    Args:
        tmp_path: pytest's temporary folder.

    Yields:
        The tree's root and its locked folder.
    """
    root = tmp_path / "Film (2025).old.tmp"
    sub = root / "sub"
    sub.mkdir(parents=True)
    (root / "a.nfo").write_text("x")
    (sub / ".merging-video.mkv").write_bytes(b"only copy")
    sub.chmod(0)
    yield root, sub
    if sub.exists():
        sub.chmod(0o755)


def test_a_folder_it_cannot_open_gives_an_oserror_naming_the_tree(locked_tree: tuple[Path, Path]) -> None:
    """A locked subfolder ends in the OSError the docstring promises; it is never unlocked nor emptied.

    On 2de40d3 the retry of ``os.open`` raised ``TypeError`` and left the folder at 0700.
    """
    root, sub = locked_tree

    with pytest.raises(OSError, match="force_rmtree incomplete for"):
        _transfer.force_rmtree(root)

    assert stat.S_IMODE(os.stat(sub).st_mode) == 0
    sub.chmod(0o755)
    assert (sub / ".merging-video.mkv").read_bytes() == b"only copy"


def test_a_tree_it_cannot_open_at_all_gives_an_oserror(tmp_path: Path) -> None:
    """A tree whose own root cannot be opened: the failed listing is its only error, and it is still raised.

    Recording nothing would answer as if the tree were gone.
    """
    root = tmp_path / "Film (2025).old.tmp"
    root.mkdir()
    (root / "video.mkv").write_bytes(b"video")
    root.chmod(0)
    try:
        with pytest.raises(OSError, match="force_rmtree incomplete for"):
            _transfer.force_rmtree(root)
    finally:
        root.chmod(0o755)

    assert (root / "video.mkv").read_bytes() == b"video"


def test_a_second_pass_gives_the_same_answer_as_the_first(locked_tree: tuple[Path, Path]) -> None:
    """Two passes over a locked subfolder: each an OSError, and what it holds stays (never « kept by a crash »).

    On 2de40d3 the first pass crashed after unlocking the folder, and the second removed the landing.
    """
    root, sub = locked_tree

    for _ in range(2):
        with pytest.raises(OSError, match="force_rmtree incomplete for"):
            _transfer.force_rmtree(root)

    sub.chmod(0o755)
    assert (sub / ".merging-video.mkv").read_bytes() == b"only copy"


def test_a_read_only_folder_it_can_list_goes_in_one_pass(tmp_path: Path) -> None:
    """A read-only (``r-x``) folder of the tree, which it lists, is removed whole in the first pass.

    One holds a file (an ``os.unlink`` retry), the other only an empty folder (an ``os.rmdir`` retry). On
    2de40d3 the first pass failed on them and left them at 0700, so only a second pass removed them.
    """
    root = tmp_path / "Show (2024)" / ".merge_backup"
    actors, extras = root / ".actors", root / "extras"
    actors.mkdir(parents=True)
    (actors / "actor.jpg").write_bytes(b"x")
    (extras / "empty").mkdir(parents=True)
    for folder in (actors, extras):
        folder.chmod(0o555)
    try:
        _transfer.force_rmtree(root)
    finally:
        for folder in (actors, extras):
            if folder.exists():
                folder.chmod(0o755)

    assert not root.exists()


def test_the_folder_holding_the_tree_keeps_its_mode(tmp_path: Path) -> None:
    """A failed removal of the tree's own root never unlocks the folder that holds it (a category folder)."""
    category = tmp_path / "Films"
    root = category / "Film (2025).old.tmp"
    sub = root / "sub"
    sub.mkdir(parents=True)
    sub.chmod(0)
    category.chmod(0o755)
    try:
        with pytest.raises(OSError, match="force_rmtree incomplete for"):
            _transfer.force_rmtree(root)
        assert stat.S_IMODE(os.stat(category).st_mode) == 0o755
    finally:
        sub.chmod(0o755)


def test_a_link_whose_removal_fails_never_has_its_target_unlocked(tmp_path: Path) -> None:
    """A link in a read-only folder is removed without changing the mode of the file it points at.

    ``os.chmod`` follows a link: the retry of a refused removal changed the TARGET's mode to 0700, a file
    outside the tree being removed (row 953).

    Args:
        tmp_path: pytest's temporary folder.
    """
    outside = tmp_path / "outside.mkv"
    outside.write_bytes(b"not in the tree")
    outside.chmod(0o644)
    root = tmp_path / "Film (2025).old.tmp"
    sub = root / "sub"
    sub.mkdir(parents=True)
    (sub / "link.mkv").symlink_to(outside)
    sub.chmod(0o555)

    _transfer.force_rmtree(root)

    assert not root.exists()
    assert outside.read_bytes() == b"not in the tree"
    assert stat.S_IMODE(outside.stat().st_mode) == 0o644
