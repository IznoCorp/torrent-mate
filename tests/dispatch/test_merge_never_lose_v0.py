"""v0 never-lose (row 645), ported to develop: the conflict purge keeps a file whose markers disagree.

Production's tests of the same names (``origin/prod:tests/dispatch/test_merge_never_lose_v0.py``):

- table row 52 of row 927: a reversed or equal episode span leaves the coverage unknown, so the merge purge
  never moves the library file aside;
- wave 3, row 933 (C8, C9): a staged show holding a merge landing, or that cannot be listed whole, is not
  merged, and a verified merge never removes a backup holding a landing or that cannot be listed whole.

Each test builds a real tree under ``tmp_path`` and runs the real purge or merge.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.dispatch import _tv
from personalscraper.dispatch._item import _covered_episodes
from personalscraper.naming_patterns import merge_landings_in


def _tree(root: Path, files: dict[str, bytes]) -> Path:
    """Create *root* with *files* (relative path → content).

    Args:
        root: The folder to create.
        files: The files to write under it.

    Returns:
        *root*.
    """
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


@pytest.mark.parametrize(
    ("staged", "library_name"),
    [
        (["S01E10 - New.mkv"], "S01E10-05 - Old.mkv"),
        (["S01E10 - New.mkv"], "S01E10-E05 - Old.mkv"),
        (["S01E05 - New.mkv"], "S01E05-05 - Old.mkv"),
    ],
    ids=["reversed-span", "reversed-e-span", "equal-span"],
)
def test_the_purge_keeps_a_file_whose_markers_disagree(tmp_path: Path, staged: list[str], library_name: str) -> None:
    """A reversed or equal span leaves the coverage unknown: the library file stays.

    On origin/develop the span was dropped and the file read as its first episode alone, which the staged
    show covers: it went to the merge backup.
    """
    source = _tree(tmp_path / "staging" / "Show (2024)", {f"Saison 01/{name}": b"new" for name in staged})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {f"Saison 01/{library_name}": b"old"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (dest / "Saison 01" / library_name).read_bytes() == b"old"
    assert not backup.exists()


@pytest.mark.parametrize("name", ["S01E10-05 - Old.mkv", "S01E10-E05 - Old.mkv", "S01E05-05 - Old.mkv"])
def test_a_reversed_or_equal_span_reads_unknown_but_its_marker_stays_readable(name: str) -> None:
    """The coverage is unknown (``None``); read on its marker alone, the first episode stays (never ``None``)."""
    assert _covered_episodes(name) is None
    assert _covered_episodes(name, marked_only=True) == ((1, int(name[4:6])),)


def _landing_on_both_sides(tmp_path: Path) -> tuple[Path, Path]:
    """The reviewer's probe: a landing of the same relative path in the staged show and in the library show.

    Args:
        tmp_path: pytest's temporary folder.

    Returns:
        The staged show folder and the library show folder.
    """
    source = _tree(
        tmp_path / "staging" / "Show (2024)",
        {"Saison 01/.merging-S01E01 - Pilot.mkv": b"staged landing", "Saison 01/S01E02 - New.mkv": b"new e02"},
    )
    dest = _tree(
        tmp_path / "disk" / "Show (2024)",
        {"Saison 01/S01E01 - Pilot.mkv": b"e01", "Saison 01/.merging-S01E01 - Pilot.mkv": b"disk landing, only copy"},
    )
    return source, dest


@pytest.mark.skipif(shutil.which("rsync") is None, reason="rsync not available")
def test_a_merge_never_overwrites_a_library_landing(tmp_path: Path) -> None:
    """A staged show holding a landing is not merged: the library landing keeps its content.

    On 2de40d3 the merge ran, rsync's ``--backup`` moved the library landing into ``.merge_backup`` under the
    staged one, and the cleanup removed the backup: the only copy was gone.
    """
    source, dest = _landing_on_both_sides(tmp_path)

    assert _tv.merge(source, dest) is False

    assert (dest / "Saison 01" / ".merging-S01E01 - Pilot.mkv").read_bytes() == b"disk landing, only copy"
    assert (source / "Saison 01" / "S01E02 - New.mkv").read_bytes() == b"new e02"
    assert not (dest / ".merge_backup").exists()


@pytest.mark.skipif(shutil.which("rsync") is None, reason="rsync not available")
def test_a_merge_refuses_a_staged_show_it_cannot_list_whole(tmp_path: Path) -> None:
    """A staged show with a folder at ``chmod 000`` is not merged: what that folder holds is unknown.

    On 2de40d3 the merge went on: rsync filed the readable part into the library, then failed on the locked
    folder, and the show was left half merged.
    """
    source = _tree(
        tmp_path / "staging" / "Show (2024)",
        {"Saison 01/S01E02 - New.mkv": b"new e02", "Saison 01/extras/bonus.mkv": b"bonus"},
    )
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 01/S01E01 - Pilot.mkv": b"e01"})
    locked = source / "Saison 01" / "extras"
    locked.chmod(0)
    try:
        assert _tv.merge(source, dest) is False
    finally:
        locked.chmod(0o755)

    assert not (dest / "Saison 01" / "S01E02 - New.mkv").exists()
    assert (source / "Saison 01" / "S01E02 - New.mkv").read_bytes() == b"new e02"


def test_dispatch_skips_a_staged_show_holding_a_landing_and_says_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Dispatch: the merge is skipped with its true reason, the landing named, whatever the identity says."""
    source, dest = _landing_on_both_sides(tmp_path)

    with patch.object(_tv, "merge_identity_conflict", return_value=None), caplog.at_level(logging.WARNING):
        reason = _tv._merge_guard(source, dest)

    landing = source / "Saison 01" / ".merging-S01E01 - Pilot.mkv"
    assert reason == f"Not merged: {source} holds a merge landing, to check by hand: {landing}"
    assert any(
        isinstance(r.msg, dict) and r.msg.get("event") == "dispatch.merge_staged_landing" for r in caplog.records
    )


def test_dispatch_skips_a_staged_show_it_cannot_list_whole_and_says_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Dispatch: an unlistable staged show is skipped as unknown, never told as holding a landing."""
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E02 - New.mkv": b"new e02"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 01/S01E01 - Pilot.mkv": b"e01"})
    locked = source / "Saison 01"
    locked.chmod(0)
    try:
        with patch.object(_tv, "merge_identity_conflict", return_value=None), caplog.at_level(logging.WARNING):
            reason = _tv._merge_guard(source, dest)
    finally:
        locked.chmod(0o755)

    assert reason == f"Not merged: {source} cannot be listed whole, what it holds is unknown"
    assert any(
        isinstance(r.msg, dict) and r.msg.get("event") == "dispatch.merge_staged_unlisted" for r in caplog.records
    )


@pytest.mark.skipif(shutil.which("rsync") is None, reason="rsync not available")
def test_a_merge_never_removes_a_backup_holding_a_landing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The belt: should a landing reach ``.merge_backup``, the merge keeps the backup and says it.

    The staged-tree refusal is lifted to let rsync move the library landing into the backup.
    """
    source, dest = _landing_on_both_sides(tmp_path)

    with patch.object(_tv, "_staged_tree_refusal", return_value=None, create=True), caplog.at_level(logging.WARNING):
        assert _tv.merge(source, dest) is True

    kept = dest / ".merge_backup" / "Saison 01" / ".merging-S01E01 - Pilot.mkv"
    assert kept.read_bytes() == b"disk landing, only copy"
    assert any(
        isinstance(r.msg, dict) and r.msg.get("event") == "dispatch.merge_backup_landing_kept" for r in caplog.records
    )


@pytest.mark.skipif(shutil.which("rsync") is None, reason="rsync not available")
def test_a_merge_never_removes_a_backup_it_cannot_list_whole(tmp_path: Path) -> None:
    """The belt: a backup whose listing fails is kept like one holding a landing (never « nothing found »)."""
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E01 - Pilot.mkv": b"new e01, another size"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 01/S01E01 - Pilot.mkv": b"old e01"})

    def backup_unlisted(directory: Path) -> list[Path] | None:
        return None if directory.name == ".merge_backup" else merge_landings_in(directory)

    with patch.object(_tv, "merge_landings_in", side_effect=backup_unlisted, create=True):
        assert _tv.merge(source, dest) is True

    assert (dest / ".merge_backup" / "Saison 01" / "S01E01 - Pilot.mkv").read_bytes() == b"old e01"


@pytest.mark.skipif(shutil.which("rsync") is None, reason="rsync not available")
def test_a_verified_merge_keeps_the_backup_it_cannot_read(tmp_path: Path) -> None:
    """A read of the backup that fails after the verify keeps the backup and the new files: no restore.

    On the head 76ab867 of torrent-mate#1492 the backup's ``exists()`` sat inside the handler that restores: an
    ``EIO`` there copied the old episodes back over a verified, announced merge, which answered ``False``.
    """
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E01 - Pilot.mkv": b"new e01, another size"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 01/S01E01 - Pilot.mkv": b"old e01"})
    backup = dest / ".merge_backup"
    verified: list[bool] = []
    real_exists = Path.exists

    def unreadable_after_verify(path: Path, *args: object, **kwargs: object) -> bool:
        if verified and path == backup:
            verified.clear()  # once: the read after the verify fails, any later one answers
            raise OSError(5, "Input/output error", str(path))
        return real_exists(path, *args, **kwargs)

    with (
        patch.object(_tv, "announce_filed", side_effect=lambda: verified.append(True)),
        patch.object(Path, "exists", unreadable_after_verify),
    ):
        assert _tv.merge(source, dest) is True

    assert (dest / "Saison 01" / "S01E01 - Pilot.mkv").read_bytes() == b"new e01, another size"
    assert (backup / "Saison 01" / "S01E01 - Pilot.mkv").read_bytes() == b"old e01"
