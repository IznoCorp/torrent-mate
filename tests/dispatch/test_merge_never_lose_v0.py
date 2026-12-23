"""v0 never-lose, wave 3 (row 645): a TV merge never loses a library episode through its backup or its purge.

Each test builds a real tree under ``tmp_path`` and runs the real merge primitives:

- a ``.merge_backup`` an earlier merge left is never removed by the orphan sweep, and a merge refuses to start
  over one (its own cleanup would delete it);
- a backup folder that cannot be listed counts as a failed restore, so the backup stays;
- the conflict purge moves a library file aside only when the staged files cover every episode it covers.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from personalscraper.dispatch import _transfer, _tv
from personalscraper.dispatch.crash_recovery import RootKind, SweepRoot, sweep_orphans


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


def test_the_orphan_sweep_never_removes_a_merge_backup(tmp_path: Path) -> None:
    """A ``.merge_backup`` left in a library show stays through the sweep (it may hold the only copy).

    On origin/prod the sweep removed it whole with ``force_rmtree``.
    """
    disk = tmp_path / "disk"
    backup = disk / "Series" / "Show (2024)" / ".merge_backup"
    _tree(backup, {"Saison 01/S01E01 - Old.mkv": b"the only copy"})

    sweep_orphans([SweepRoot(disk, RootKind.MEDIA_TREE)], dry_run=False)

    assert (backup / "Saison 01" / "S01E01 - Old.mkv").read_bytes() == b"the only copy"


@pytest.mark.skipif(shutil.which("rsync") is None, reason="rsync not available")
def test_a_merge_refuses_to_start_over_an_earlier_backup(tmp_path: Path) -> None:
    """A merge into a show holding an earlier ``.merge_backup`` refuses, and the backup stays whole.

    On origin/prod the merge ran, rsync's ``--backup`` wrote over the earlier backup's file, and the
    cleanup removed the backup: the original episode it held was gone.
    """
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E01 - Ep.mkv": b"new"})
    dest = _tree(
        tmp_path / "disk" / "Series" / "Show (2024)",
        {"Saison 01/S01E01 - Ep.mkv": b"current", ".merge_backup/Saison 01/S01E01 - Ep.mkv": b"original"},
    )

    assert _tv.merge(source, dest) is False
    assert (dest / ".merge_backup" / "Saison 01" / "S01E01 - Ep.mkv").read_bytes() == b"original"
    assert (dest / "Saison 01" / "S01E01 - Ep.mkv").read_bytes() == b"current"
    assert (source / "Saison 01" / "S01E01 - Ep.mkv").read_bytes() == b"new"


def test_a_restore_keeps_the_backup_when_one_of_its_folders_cannot_be_listed(tmp_path: Path) -> None:
    """A backup folder that cannot be listed counts as a failure: the backup is not removed.

    On origin/prod ``rglob`` skipped the folder in silence, the restore read no failure and went on to remove
    the backup; on Python 3.12 ``force_rmtree``'s retry then raised a ``TypeError`` out of the merge (its retry
    of ``os.open`` lacks the flags), on an interpreter whose retry succeeds it deleted the originals.
    """
    dest = _tree(tmp_path / "Show (2024)", {"Saison 02/keep.txt": b"x"})
    backup = _tree(dest / ".merge_backup", {"Saison 01/S01E01 - Ep.mkv": b"original"})
    locked = backup / "Saison 01"
    locked.chmod(0)
    try:
        _transfer.restore_merge_backup(dest, backup)
    finally:
        if locked.exists():
            locked.chmod(0o755)

    assert (locked / "S01E01 - Ep.mkv").read_bytes() == b"original"


def test_the_purge_keeps_a_double_episode_the_staged_show_only_half_covers(tmp_path: Path) -> None:
    """A library ``S01E01E02`` met by a staged ``S01E01`` alone stays: E02 would be in no copy once cleared.

    On origin/prod the purge keyed on the first episode only and moved the double episode into the backup,
    which a successful merge then removes.
    """
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E01 - New.mkv": b"new"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 01/S01E01E02 - Old.mkv": b"two episodes"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (dest / "Saison 01" / "S01E01E02 - Old.mkv").read_bytes() == b"two episodes"
    assert not backup.exists()


def test_the_purge_still_moves_a_file_the_staged_show_covers_whole(tmp_path: Path) -> None:
    """A library episode the staged show brings under another title is still moved aside (today's rule)."""
    source = _tree(
        tmp_path / "staging" / "Show (2024)",
        {"Saison 01/S01E01 - New.mkv": b"1", "Saison 01/S01E02 - New.mkv": b"2"},
    )
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 01/S01E01E02 - Old.mkv": b"two episodes"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (backup / "Saison 01" / "S01E01E02 - Old.mkv").read_bytes() == b"two episodes"


def test_the_purge_keeps_a_season_pack_the_staged_show_only_starts(tmp_path: Path) -> None:
    """A library season pack ``S02E01-E10`` met by a staged ``S02E01`` alone stays (correction 1, span)."""
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 02/S02E01 - New.mkv": b"new"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 02/S02E01-E10 - Pack.mkv": b"ten episodes"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (dest / "Saison 02" / "S02E01-E10 - Pack.mkv").read_bytes() == b"ten episodes"
    assert not backup.exists()


@pytest.mark.parametrize(
    "library_name",
    ["S01E01-02 - Old.mkv", "S01E01-S01E02 - Old.mkv", "1x01-1x02 - Old.mkv", "S01E01.E02 - Old.mkv"],
    ids=["indexer-span", "full-second-marker", "x-form-span", "dotted-chain"],
)
def test_the_purge_keeps_every_double_episode_form_a_single_staged_episode_meets(
    tmp_path: Path, library_name: str
) -> None:
    """A library double episode in any form stays when the staged show brings only its first half.

    ``S01E01-02`` is read (the indexer's span); the other forms are read by no v0 parser: their coverage is
    unknown, so the file stays (on a doubt, keep). On the round-1 head each was moved into the backup.
    """
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E01 - New.mkv": b"new"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {f"Saison 01/{library_name}": b"two episodes"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (dest / "Saison 01" / library_name).read_bytes() == b"two episodes"
    assert not backup.exists()


def test_the_purge_still_moves_an_indexer_span_the_staged_show_covers_whole(tmp_path: Path) -> None:
    """A library ``S01E01-02`` the staged show brings whole (``S01E01`` and ``S01E02``) is still moved aside."""
    source = _tree(
        tmp_path / "staging" / "Show (2024)",
        {"Saison 01/S01E01 - New.mkv": b"1", "Saison 01/S01E02 - New.mkv": b"2"},
    )
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 01/S01E01-02 - Old.mkv": b"two episodes"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (backup / "Saison 01" / "S01E01-02 - Old.mkv").read_bytes() == b"two episodes"


@pytest.mark.parametrize(
    ("staged", "library_name"),
    [
        (["S01E10 - New.mkv"], "S01E10-05 - Old.mkv"),
        (["S01E01 - New.mkv", "S02E01 - New.mkv"], "1x01 Recap S02E01 - Old.mkv"),
    ],
    ids=["reversed-span", "two-seasons"],
)
def test_the_purge_keeps_a_file_whose_markers_disagree(tmp_path: Path, staged: list[str], library_name: str) -> None:
    """A reversed span or two markers of two seasons leave the coverage unknown: the library file stays."""
    source = _tree(tmp_path / "staging" / "Show (2024)", {f"Saison 01/{name}": b"new" for name in staged})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {f"Saison 01/{library_name}": b"old"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (dest / "Saison 01" / library_name).read_bytes() == b"old"
    assert not backup.exists()


def test_the_purge_still_moves_an_x_form_episode_the_staged_show_brings(tmp_path: Path) -> None:
    """A library ``1x01`` the staged show brings as ``S01E01`` is still moved aside (the x form's season read)."""
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E01 - New.mkv": b"new"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 01/1x01 - Old.mkv": b"old"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (backup / "Saison 01" / "1x01 - Old.mkv").read_bytes() == b"old"
