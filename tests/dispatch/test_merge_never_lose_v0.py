"""v0 never-lose, wave 3 (row 645): a TV merge never loses a library episode through its backup or its purge.

Each test builds a real tree under ``tmp_path`` and runs the real merge primitives:

- a ``.merge_backup`` an earlier merge left is never removed by the orphan sweep, and a merge refuses to start
  over one (its own cleanup would delete it);
- a backup folder that cannot be listed counts as a failed restore, so the backup stays;
- the conflict purge moves a library file aside only when the staged files cover every episode it covers;
- a staged show holding a merge landing, or that cannot be listed whole, is not merged, and a backup holding a
  landing is never removed (correction 3, finding 3).
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.dispatch import _transfer, _tv
from personalscraper.dispatch.crash_recovery import RootKind, SweepRoot, sweep_orphans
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


@pytest.mark.parametrize(
    "library_name",
    ["S01E01 & S01E02.mkv", "S01E01+E02.mkv", "S01E01,E02.mkv", "S01E01~E02.mkv"],
    ids=["ampersand", "plus", "comma", "tilde"],
)
def test_the_purge_keeps_a_second_marker_whatever_joins_it(tmp_path: Path, library_name: str) -> None:
    """A further episode marker anywhere after the ones read leaves the coverage unknown: the file stays.

    On 2de40d3 only three separator characters were looked past, so each of these read as ``{(1, 1)}`` and was
    moved into the backup a successful merge removes (correction 3, finding 2).
    """
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E01 - New.mkv": b"new"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {f"Saison 01/{library_name}": b"two episodes"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (dest / "Saison 01" / library_name).read_bytes() == b"two episodes"
    assert not backup.exists()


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
@pytest.mark.parametrize("failing", ["backup", "source"])
def test_a_verified_merge_never_restores_the_backup_over_the_new_files(tmp_path: Path, failing: str) -> None:
    """A verified merge whose cleanup fails keeps the new files in the library; the failure is said.

    On 2de40d3 the cleanup's OSError reached the merge's handler, which copied the backup's old files back over
    the new ones, while the staged source could already be partly removed.
    """
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E01 - Pilot.mkv": b"new e01, another size"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {"Saison 01/S01E01 - Pilot.mkv": b"old e01"})
    target = dest / ".merge_backup" if failing == "backup" else source
    real = _transfer.force_rmtree

    def fail_on_target(path: Path) -> None:
        if path == target:
            raise OSError(f"force_rmtree incomplete for {path}: 1 file(s) could not be removed")
        real(path)

    with patch.object(_transfer, "force_rmtree", side_effect=fail_on_target):
        assert _tv.merge(source, dest) is True

    assert (dest / "Saison 01" / "S01E01 - Pilot.mkv").read_bytes() == b"new e01, another size"
