"""``run_scoped_refresh``: a targeted refresh touches only the given subtrees.

Every test builds its library in ``tmp_path`` and drives the real scanner visitor, the
real linker and the real repair drain over a migrated indexer database.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
import unicodedata
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch import post_maintenance
from personalscraper.dispatch.post_maintenance import (
    ScopedRefreshIncomplete,
    _run_fix_season_counts,
    _run_realign_moved_files,
    _run_relink,
    _run_repair_drain,
    _Scope,
    run_post_dispatch_maintenance,
    run_scoped_refresh,
)
from personalscraper.indexer.events import LibraryEpisodesCorrected
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, seed_disk

_NTFS_QMARK = ""


@pytest.fixture
def library(tmp_path: Path, test_config):
    """A migrated indexer DB plus a config whose first disk is rooted in ``tmp_path``."""
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    disk = cfg.disks[0]
    mount = Path(disk.path)
    mount.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    disk_id = seed_disk(conn, disk.id, mount)
    conn.close()
    return cfg, disk.id, disk_id, mount, db_path


def _make_show(mount: Path, name: str, episodes: list[str]) -> Path:
    show = mount / "series" / name / "Season 01"
    show.mkdir(parents=True, exist_ok=True)
    for ep in episodes:
        (show / ep).write_bytes(b"x" * 2048)
    return mount / "series" / name


def _rows(db_path: Path, like: str) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT p.rel_path, mf.filename, mf.size_bytes, mf.mtime_ns, mf.scan_generation, mf.miss_strikes, "
            "mf.deleted_at FROM media_file mf JOIN path p ON p.id = mf.path_id "
            "WHERE p.rel_path LIKE ? ORDER BY 1, 2",
            (like,),
        ).fetchall()
    finally:
        conn.close()


def _path_rows(db_path: Path, like: str) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT rel_path, dir_mtime_ns, last_walked_at FROM path WHERE rel_path LIKE ? ORDER BY 1", (like,)
        ).fetchall()
    finally:
        conn.close()


def test_refresh_touches_only_the_given_path(library) -> None:
    """A second show on the same disk keeps every row; only the given show is rescanned."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    show_b = _make_show(mount, "Show B (2021)", ["Show.B.S01E01.mkv"])
    run_scoped_refresh(cfg, label, [show_a, show_b])
    b_files_before = _rows(db_path, "series/Show B%")
    b_paths_before = _path_rows(db_path, "series/Show B%")
    assert b_files_before

    (show_a / "Season 01" / "Show.A.S01E02.mkv").write_bytes(b"y" * 4096)
    (show_b / "Season 01" / "Show.B.S01E02.mkv").write_bytes(b"y" * 4096)
    run_scoped_refresh(cfg, label, [show_a])

    assert {r[1] for r in _rows(db_path, "series/Show A%")} == {"Show.A.S01E01.mkv", "Show.A.S01E02.mkv"}
    assert _rows(db_path, "series/Show B%") == b_files_before
    assert _path_rows(db_path, "series/Show B%") == b_paths_before


def test_refresh_does_not_walk_the_rest_of_the_disk(library, monkeypatch) -> None:
    """The scan visits only files under the given path (no whole-disk incremental)."""
    cfg, label, _disk_id, mount, _db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    _make_show(mount, "Show B (2021)", ["Show.B.S01E01.mkv"])
    seen: list[str] = []
    from personalscraper.indexer.scanner._modes import incremental

    original = incremental.IncrementalVisitor.visit_file

    def spy(self, entry, st, parent_rel):
        seen.append(entry.path)
        return original(self, entry, st, parent_rel)

    monkeypatch.setattr(incremental.IncrementalVisitor, "visit_file", spy)
    run_scoped_refresh(cfg, label, [show_a])

    assert seen
    assert all(p.startswith(str(show_a)) for p in seen)


def test_deleted_path_is_removed_from_the_index(library) -> None:
    """A path gone from the disk has its live files soft-deleted with a tombstone; others are untouched."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv", "Show.A.S01E02.mkv"])
    show_b = _make_show(mount, "Show B (2021)", ["Show.B.S01E01.mkv"])
    run_scoped_refresh(cfg, label, [show_a, show_b])
    b_before = _rows(db_path, "series/Show B%")

    for f in (show_a / "Season 01").iterdir():
        f.unlink()
    (show_a / "Season 01").rmdir()
    show_a.rmdir()
    report = run_scoped_refresh(cfg, label, [show_a])

    assert report.files_removed == 2
    assert all(r[6] is not None for r in _rows(db_path, "series/Show A%"))
    assert _rows(db_path, "series/Show B%") == b_before
    conn = sqlite3.connect(db_path)
    reasons = {r[0] for r in conn.execute("SELECT reason FROM deleted_item WHERE kind = 'file'")}
    conn.close()
    assert reasons == {"refresh_path"}


def test_dry_run_writes_nothing(library) -> None:
    """--dry-run reports the removal and leaves the database byte-identical."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    run_scoped_refresh(cfg, label, [show_a])
    (show_a / "Season 01" / "Show.A.S01E01.mkv").unlink()
    (show_a / "Season 01").rmdir()
    show_a.rmdir()
    new_show = _make_show(mount, "Show C (2022)", ["Show.C.S01E01.mkv"])
    before = _dump(db_path)

    report = run_scoped_refresh(cfg, label, [show_a, new_show], dry_run=True)

    assert report.files_removed == 1
    assert report.removed == [show_a]
    assert report.scanned == [new_show]
    assert _dump(db_path) == before


def test_question_mark_path_finds_its_private_use_twin_on_disk(library) -> None:
    """A path typed with « ? » that exists on disk as U+F025 is refreshed, not treated as deleted."""
    cfg, label, _disk_id, mount, db_path = library
    real = _make_show(mount, f"What Is It{_NTFS_QMARK} (2020)", ["What.S01E01.mkv"])
    typed = mount / "series" / "What Is It? (2020)"

    report = run_scoped_refresh(cfg, label, [typed])

    assert report.scanned == [real]
    assert report.files_removed == 0
    assert [r[6] for r in _rows(db_path, "series/What%")] == [None]


def test_deleted_path_typed_with_question_mark_matches_rows_stored_with_private_use(library) -> None:
    """Rows stored under U+F025 are removed when the vanished path is typed with « ? »."""
    cfg, label, _disk_id, mount, db_path = library
    real = _make_show(mount, f"What Is It{_NTFS_QMARK} (2020)", ["What.S01E01.mkv"])
    run_scoped_refresh(cfg, label, [real])
    (real / "Season 01" / "What.S01E01.mkv").unlink()
    (real / "Season 01").rmdir()
    real.rmdir()

    report = run_scoped_refresh(cfg, label, [mount / "series" / "What Is It? (2020)"])

    assert report.files_removed == 1


def test_path_outside_the_disk_is_refused(library) -> None:
    """A path that is not under the disk's mount raises instead of touching anything."""
    cfg, label, _disk_id, _mount, _db_path = library
    with pytest.raises(ValueError, match="not under"):
        run_scoped_refresh(cfg, label, [Path("/nowhere/at/all")])


# ---------------------------------------------------------------------------
# The DB-only passes, scoped
# ---------------------------------------------------------------------------


def _seed_two_movies(db_path: Path, mount: Path) -> None:
    """Two unlinked movie files, each with an item + release findable by dispatch_path."""
    conn = sqlite3.connect(db_path)
    disk_id = conn.execute("SELECT id FROM disk").fetchone()[0]
    for n, title in enumerate(("Movie A", "Movie B"), start=1):
        folder = mount / "movies" / f"{title} (2020)"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{title.replace(' ', '.')}.2020.1080p.mkv").write_bytes(b"x" * 100)
        conn.execute(
            "INSERT INTO media_item (id, kind, title, title_sort, year, category_id, date_created, date_modified,"
            " preferred_lang) VALUES (?, 'movie', ?, ?, 2020, 'movies', 1, 1, 'fr')",
            (n, title, title),
        )
        conn.execute("INSERT INTO media_release (id, item_id) VALUES (?, ?)", (n, n))
        conn.execute(
            "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)", (n, str(folder))
        )
        cur = conn.execute(
            "INSERT INTO path (disk_id, rel_path, dir_mtime_ns) VALUES (?, ?, 0)", (disk_id, f"movies/{title} (2020)")
        )
        conn.execute(
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, scan_generation,"
            " last_verified_at) VALUES (NULL, ?, ?, 100, 1, 1, 1)",
            (cur.lastrowid, f"{title.replace(' ', '.')}.2020.1080p.mkv"),
        )
    conn.commit()
    conn.close()


def _scope_for(db_path: Path, mount: Path, rel: str) -> _Scope:
    conn = sqlite3.connect(db_path)
    disk_id = conn.execute("SELECT id FROM disk").fetchone()[0]
    conn.close()
    return _Scope(disk_id=disk_id, mount=str(mount), rel_variants=frozenset({rel}))


def test_relink_is_restricted_to_the_scope(library) -> None:
    """Only the scoped folder's unlinked files are linked; the other stays unlinked."""
    cfg, _label, _disk_id, mount, db_path = library
    _seed_two_movies(db_path, mount)

    counts = _run_relink(cfg, scopes=[_scope_for(db_path, mount, "movies/Movie A (2020)")])

    conn = sqlite3.connect(db_path)
    linked = dict(conn.execute("SELECT p.rel_path, mf.release_id FROM media_file mf JOIN path p ON p.id = mf.path_id"))
    conn.close()
    assert counts["linked"] == 1
    assert linked["movies/Movie A (2020)"] is not None
    assert linked["movies/Movie B (2020)"] is None


def test_fix_season_counts_is_restricted_to_the_scope(library) -> None:
    """Only the seasons of items living under the scope are corrected."""
    cfg, _label, _disk_id, mount, db_path = library
    conn = sqlite3.connect(db_path)
    for n, title in enumerate(("Show A", "Show B"), start=1):
        folder = mount / "series" / title
        conn.execute(
            "INSERT INTO media_item (id, kind, title, title_sort, year, category_id, date_created, date_modified,"
            " preferred_lang) VALUES (?, 'show', ?, ?, 2020, 'tv_shows', 1, 1, 'fr')",
            (n, title, title),
        )
        conn.execute(
            "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)", (n, str(folder))
        )
        conn.execute("INSERT INTO season (id, item_id, number) VALUES (?, ?, 1)", (n, n))
        conn.execute("INSERT INTO episode (season_id, number) VALUES (?, 1)", (n,))
    # The episode triggers keep the counts right; drift is forced afterwards.
    conn.execute("UPDATE season SET episode_count = 99")
    conn.commit()
    conn.close()

    fixed = _run_fix_season_counts(cfg, scopes=[_scope_for(db_path, mount, "series/Show A")])

    conn = sqlite3.connect(db_path)
    counts = dict(conn.execute("SELECT item_id, episode_count FROM season"))
    conn.close()
    assert fixed == 1
    assert counts == {1: 1, 2: 99}


def test_repair_drain_is_restricted_to_the_scope(library) -> None:
    """Pending repairs of files outside the scope stay pending."""
    cfg, _label, _disk_id, mount, db_path = library
    _seed_two_movies(db_path, mount)
    conn = sqlite3.connect(db_path)
    ids = {
        rel: fid
        for rel, fid in conn.execute("SELECT p.rel_path, mf.id FROM media_file mf JOIN path p ON p.id = mf.path_id")
    }
    for fid in ids.values():
        conn.execute(
            "INSERT INTO repair_queue (scope, scope_id, reason, enqueued_at, status)"
            " VALUES ('file', ?, 'noop', 1, 'pending')",
            (fid,),
        )
    conn.commit()
    conn.close()

    processed = _run_repair_drain(cfg, scopes=[_scope_for(db_path, mount, "movies/Movie A (2020)")])

    conn = sqlite3.connect(db_path)
    status = dict(conn.execute("SELECT scope_id, status FROM repair_queue"))
    conn.close()
    assert processed == 1
    # 'noop' has no treatment: drained, it is marked failed, not done (X-7).
    assert status[ids["movies/Movie A (2020)"]] == "failed"
    assert status[ids["movies/Movie B (2020)"]] == "pending"


# ---------------------------------------------------------------------------
# The mount guard
# ---------------------------------------------------------------------------


def _dump(db_path: Path) -> list[str]:
    """The whole database as SQL statements: equal dumps mean nothing was written."""
    conn = sqlite3.connect(db_path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def _indexed_show(library, name: str = "Show A (2020)") -> Path:
    """Index one show (plus a sibling, so the disk holds more than one folder) and return it."""
    cfg, label, _disk_id, mount, _db_path = library
    show = _make_show(mount, name, ["Show.A.S01E01.mkv"])
    other = _make_show(mount, "Show B (2021)", ["Show.B.S01E01.mkv"])
    run_scoped_refresh(cfg, label, [show, other])
    return show


def test_unmounted_disk_root_refuses_to_remove_a_path(library) -> None:
    """A mount root that is empty (disk not mounted) must not retire the subtree: nothing is written."""
    cfg, label, _disk_id, mount, db_path = library
    show = _indexed_show(library)
    shutil.rmtree(mount / "series")
    assert not any(mount.iterdir())
    before = _dump(db_path)

    with pytest.raises(ValueError, match="empty or missing"):
        run_scoped_refresh(cfg, label, [show])

    assert _dump(db_path) == before


def test_missing_disk_root_refuses_to_remove_a_path(library) -> None:
    """A mount root that is gone altogether is refused the same way."""
    cfg, label, _disk_id, mount, db_path = library
    show = _indexed_show(library)
    shutil.rmtree(mount)
    before = _dump(db_path)

    with pytest.raises(ValueError, match="empty or missing"):
        run_scoped_refresh(cfg, label, [show])

    assert _dump(db_path) == before


def test_vanished_path_whose_parent_is_gone_is_refused(library) -> None:
    """The mount is populated but the vanished path's parent folder is gone too: refused, nothing written."""
    cfg, label, _disk_id, mount, db_path = library
    show = _indexed_show(library)
    shutil.rmtree(mount / "series")
    (mount / "elsewhere").mkdir()
    (mount / "elsewhere" / "file.bin").write_bytes(b"x")
    before = _dump(db_path)

    with pytest.raises(ValueError, match="parent"):
        run_scoped_refresh(cfg, label, [show])

    assert _dump(db_path) == before


def test_a_folder_its_parent_still_lists_is_not_removed(library) -> None:
    """R-4: one failed stat retired the subtree, though the folder still lists the entry.

    A dangling symlink answers « no such file » to a stat while its folder lists it: the
    shape of a macFUSE ghost entry on NTFS.
    """
    cfg, label, _disk_id, mount, db_path = library
    show = _indexed_show(library)
    shutil.rmtree(show)
    show.symlink_to(mount / "nowhere")
    before = _dump(db_path)

    with pytest.raises(ValueError, match="cannot tell whether"):
        run_scoped_refresh(cfg, label, [show])

    assert _dump(db_path) == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_a_given_folder_whose_parent_cannot_be_listed_is_not_removed(library) -> None:
    """A folder whose parent refuses its listing is unknown, never « gone » (audit 8, QUESTION 4)."""
    cfg, label, _disk_id, mount, db_path = library
    show = _indexed_show(library)
    before = _dump(db_path)

    with _unreadable(show.parent), pytest.raises((ValueError, PermissionError)):
        run_scoped_refresh(cfg, label, [show])

    assert _dump(db_path) == before


def test_a_scan_root_on_the_system_volume_removes_nothing(library, monkeypatch: pytest.MonkeyPatch) -> None:
    """IX-7: a stale folder left under the mount path listed something, so the disk read mounted.

    The mount-root seam is put back to its real reading once the show is indexed: a
    ``tmp_path`` folder lies on the system volume, as a stale mount path does.
    """
    import os

    from personalscraper.core.sqlite import _fs_probe

    cfg, label, _disk_id, mount, db_path = library
    show = _indexed_show(library)
    shutil.rmtree(show)
    before = _dump(db_path)
    # The seam's real reading (``os.path.ismount``), the autouse « yes » of the conftest replaced.
    monkeypatch.setattr(_fs_probe, "_is_mount_root", os.path.ismount)
    assert any(mount.iterdir()) and not _fs_probe.is_mounted(mount)

    with pytest.raises(ValueError, match="empty or missing"):
        run_scoped_refresh(cfg, label, [show])

    assert _dump(db_path) == before


def test_dry_run_is_refused_by_the_same_guard(library) -> None:
    """A preview must not announce a removal the real run would refuse."""
    cfg, label, _disk_id, mount, _db_path = library
    show = _indexed_show(library)
    shutil.rmtree(mount / "series")

    with pytest.raises(ValueError, match="empty or missing"):
        run_scoped_refresh(cfg, label, [show], dry_run=True)


# ---------------------------------------------------------------------------
# Files that vanished inside a path that still exists
# ---------------------------------------------------------------------------


def test_file_gone_from_a_refreshed_path_is_soft_deleted(library) -> None:
    """A file the walk no longer sees under an existing path is tombstoned; its siblings and other shows are not."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv", "Show.A.S01E02.mkv"])
    show_b = _make_show(mount, "Show B (2021)", ["Show.B.S01E01.mkv", "Show.B.S01E02.mkv"])
    run_scoped_refresh(cfg, label, [show_a, show_b])
    b_before = _rows(db_path, "series/Show B%")
    (show_a / "Season 01" / "Show.A.S01E02.mkv").unlink()
    (show_b / "Season 01" / "Show.B.S01E02.mkv").unlink()

    report = run_scoped_refresh(cfg, label, [show_a])

    assert report.files_removed == 1
    deleted = {r[1]: r[6] for r in _rows(db_path, "series/Show A%")}
    assert deleted["Show.A.S01E01.mkv"] is None
    assert deleted["Show.A.S01E02.mkv"] is not None
    assert _rows(db_path, "series/Show B%") == b_before
    conn = sqlite3.connect(db_path)
    tombstones = conn.execute("SELECT reason FROM deleted_item WHERE kind = 'file'").fetchall()
    conn.close()
    assert tombstones == [("refresh_path",)]


def test_dry_run_counts_the_files_gone_from_a_refreshed_path(library) -> None:
    """The preview reports the same removal and writes nothing."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv", "Show.A.S01E02.mkv"])
    run_scoped_refresh(cfg, label, [show_a])
    (show_a / "Season 01" / "Show.A.S01E02.mkv").unlink()
    before = _dump(db_path)

    report = run_scoped_refresh(cfg, label, [show_a], dry_run=True)

    assert report.files_removed == 1
    assert _dump(db_path) == before


# ---------------------------------------------------------------------------
# A walk that did not finish
# ---------------------------------------------------------------------------


def test_stopped_walk_rolls_back_and_is_reported(library, monkeypatch) -> None:
    """A shutdown request mid-walk must not commit a half-seen subtree as a success."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv", "Show.A.S01E02.mkv"])
    run_scoped_refresh(cfg, label, [show_a])
    (show_a / "Season 01" / "Show.A.S01E03.mkv").write_bytes(b"z" * 512)
    before = _dump(db_path)
    monkeypatch.setattr("personalscraper.indexer.scanner._shutdown.is_shutdown_requested", lambda: True)

    with pytest.raises(ScopedRefreshIncomplete, match="did not finish"):
        run_scoped_refresh(cfg, label, [show_a])

    assert _dump(db_path) == before


@pytest.mark.parametrize(
    ("failing", "event", "step"),
    [
        ("_run_realign_moved_files", "scoped_refresh_realign_exception", "realign"),
        ("_run_relink", "scoped_refresh_relink_exception", "relink"),
        ("_run_recount_season_files", "scoped_refresh_recount_season_files_exception", "recount-season-files"),
        ("_run_fix_season_counts", "scoped_refresh_fix_season_counts_exception", "fix-season-counts"),
        ("_run_repair_drain", "scoped_refresh_repair_drain_exception", "repair-drain"),
    ],
)
def test_failed_pass_is_logged_with_its_traceback(library, monkeypatch, failing, event, step) -> None:
    """A DB-only pass that raises lands in ``failed_steps`` and is logged with ``exc_info``."""
    cfg, label, _disk_id, mount, _db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])

    def boom(*args, **kwargs):
        raise RuntimeError("pass failed")

    monkeypatch.setattr(f"personalscraper.dispatch.post_maintenance.{failing}", boom)
    with patch("personalscraper.dispatch.post_maintenance._log") as fake_log:
        report = run_scoped_refresh(cfg, label, [show_a])

    assert report.failed_steps == [step]
    calls = [c for c in fake_log.warning.call_args_list if c.args[0] == event]
    assert len(calls) == 1
    assert calls[0].kwargs.get("exc_info") is True


def test_a_file_the_relink_could_not_link_leaves_the_refresh_unfinished(library, monkeypatch) -> None:
    """The first pass counted it as a failure; the one that tries again must too, or the file is never linked."""
    cfg, label, _disk_id, mount, _db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    monkeypatch.setattr(
        "personalscraper.dispatch.post_maintenance._run_relink",
        lambda *_a, **_k: {"linked": 2, "unmatched": 0, "errors": 1},
    )

    report = run_scoped_refresh(cfg, label, [show_a])

    assert (report.relinked, report.failed_steps) == (2, ["relink"])


# ---------------------------------------------------------------------------
# Edge inputs: a file, a path typed in another case
# ---------------------------------------------------------------------------


def test_a_file_given_as_path_is_refused(library) -> None:
    """A file is not a media folder: a clear error, not a raw NotADirectoryError inside the transaction."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    run_scoped_refresh(cfg, label, [show_a])
    before = _dump(db_path)

    with pytest.raises(ValueError, match="not a folder"):
        run_scoped_refresh(cfg, label, [show_a / "Season 01" / "Show.A.S01E01.mkv"])

    assert _dump(db_path) == before


def _stored_rel_paths(db_path: Path) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        return {r[0] for r in conn.execute("SELECT rel_path FROM path")}
    finally:
        conn.close()


def test_path_typed_in_another_case_is_resolved_to_the_stored_spelling(library) -> None:
    """The filesystem ignores case, the index does not: the typed spelling must not create or hide rows."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    run_scoped_refresh(cfg, label, [show_a])
    paths_before = _stored_rel_paths(db_path)
    files_before = _rows(db_path, "%")

    report = run_scoped_refresh(cfg, label, [mount / "series" / "show a (2020)"])

    assert report.removed == []
    assert report.scanned == [show_a]
    assert report.files_removed == 0
    assert _stored_rel_paths(db_path) == paths_before
    assert [r[:2] + r[6:] for r in _rows(db_path, "%")] == [r[:2] + r[6:] for r in files_before]


def test_vanished_path_typed_in_another_case_removes_the_stored_rows(library) -> None:
    """A deleted folder typed with another case still retires the rows stored under its real spelling."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv", "Show.A.S01E02.mkv"])
    show_b = _make_show(mount, "Show B (2021)", ["Show.B.S01E01.mkv"])
    run_scoped_refresh(cfg, label, [show_a, show_b])
    shutil.rmtree(show_a)

    report = run_scoped_refresh(cfg, label, [mount / "series" / "SHOW A (2020)"])

    assert report.files_removed == 2
    assert all(r[6] is not None for r in _rows(db_path, "series/Show A%"))
    assert all(r[6] is None for r in _rows(db_path, "series/Show B%"))


# ---------------------------------------------------------------------------
# Scenarios the help text announces, and the prefix / strike / unknown-path edges
# ---------------------------------------------------------------------------


def _distinct_show(mount: Path, name: str, episodes: list[str], salt: int = 0) -> Path:
    """A show whose files differ in size and content, so each has its own OSHash (rename detection)."""
    season = mount / "series" / name / "Season 01"
    season.mkdir(parents=True, exist_ok=True)
    for n, ep in enumerate(episodes, start=1):
        (season / ep).write_bytes(bytes([n + salt]) * (70_000 + n * 1_000 + salt))
    return mount / "series" / name


def _file_ids(db_path: Path, like: str) -> dict[str, tuple[int, int | None]]:
    """``rel_path/filename -> (media_file.id, deleted_at)`` for the paths matching *like*."""
    conn = sqlite3.connect(db_path)
    try:
        return {
            f"{rel}/{name}": (fid, deleted)
            for rel, name, fid, deleted in conn.execute(
                "SELECT p.rel_path, mf.filename, mf.id, mf.deleted_at FROM media_file mf "
                "JOIN path p ON p.id = mf.path_id WHERE p.rel_path LIKE ?",
                (like,),
            )
        }
    finally:
        conn.close()


@pytest.mark.parametrize("new_first", [True, False])
def test_rename_given_as_new_and_old_keeps_the_file_rows(library, new_first) -> None:
    """Both paths given, new existing, old gone: the rows follow the files, whatever the order given."""
    cfg, label, _disk_id, mount, db_path = library
    old = _distinct_show(mount, "Old Name (2020)", ["E01.mkv", "E02.mkv"])
    _distinct_show(mount, "Other (2021)", ["E01.mkv"], salt=50)
    run_scoped_refresh(cfg, label, [old, mount / "series" / "Other (2021)"])
    ids_before = {name.rsplit("/", 1)[1]: fid for name, (fid, _) in _file_ids(db_path, "series/Old Name%").items()}
    assert len(ids_before) == 2
    new = mount / "series" / "New Name (2020)"
    old.rename(new)

    run_scoped_refresh(cfg, label, [new, old] if new_first else [old, new])

    moved = _file_ids(db_path, "series/New Name%")
    assert {name.rsplit("/", 1)[1]: fid for name, (fid, _) in moved.items()} == ids_before
    assert all(deleted is None for _, deleted in moved.values())
    assert all(deleted is None for _, deleted in _file_ids(db_path, "series/Other%").values())
    conn = sqlite3.connect(db_path)
    tombstones = conn.execute("SELECT COUNT(*) FROM deleted_item").fetchone()[0]
    conn.close()
    assert tombstones == 0


def test_sibling_prefix_is_not_touched_by_a_refresh_or_a_removal(library) -> None:
    """« Show » never reaches « Show 2 »; ``_`` and ``%`` in a name are literal, not wildcards."""
    cfg, label, _disk_id, mount, db_path = library
    names = ["Show", "Show 2", "Show_A", "ShowXA", "Show%B", "ShowQQB"]
    shows = {
        n: _make_show(mount, n, [f"{n.replace(' ', '.')}.S01E01.mkv", f"{n.replace(' ', '.')}.S01E02.mkv"])
        for n in names
    }
    run_scoped_refresh(cfg, label, list(shows.values()))
    # A file vanishes from every show; only the ones refreshed may notice.
    for n, show in shows.items():
        (show / "Season 01" / f"{n.replace(' ', '.')}.S01E02.mkv").unlink()
    shutil.rmtree(shows["Show_A"])
    shutil.rmtree(shows["Show%B"])

    run_scoped_refresh(cfg, label, [shows["Show"], shows["Show_A"], shows["Show%B"]])

    live = {name for name, (_, deleted) in _file_ids(db_path, "series/%").items() if deleted is None}
    assert "series/Show 2/Season 01/Show.2.S01E02.mkv" in live
    assert "series/ShowXA/Season 01/ShowXA.S01E02.mkv" in live
    assert "series/ShowQQB/Season 01/ShowQQB.S01E02.mkv" in live
    assert "series/ShowXA/Season 01/ShowXA.S01E01.mkv" in live
    assert "series/ShowQQB/Season 01/ShowQQB.S01E01.mkv" in live
    assert "series/Show 2/Season 01/Show.2.S01E01.mkv" in live
    assert "series/Show/Season 01/Show.S01E02.mkv" not in live
    assert "series/Show/Season 01/Show.S01E01.mkv" in live
    assert not any(n.startswith(("series/Show_A", "series/Show%B")) for n in live)


def test_deleted_path_tombstone_records_the_miss_strikes(library) -> None:
    """The tombstone keeps the strike count the retired row carried, as the helper's docstring promises."""
    cfg, label, _disk_id, mount, db_path = library
    show_a = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    show_b = _make_show(mount, "Show B (2021)", ["Show.B.S01E01.mkv"])
    run_scoped_refresh(cfg, label, [show_a, show_b])
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE media_file SET miss_strikes = 2")
    conn.commit()
    conn.close()
    shutil.rmtree(show_a)

    run_scoped_refresh(cfg, label, [show_a])

    conn = sqlite3.connect(db_path)
    payloads = [json.loads(r[0]) for r in conn.execute("SELECT payload_json FROM deleted_item WHERE kind = 'file'")]
    conn.close()
    assert [p["miss_strikes"] for p in payloads] == [2]


def test_path_never_on_disk_and_not_indexed_is_refused(library) -> None:
    """A typo is not a deletion: nothing to remove is an error naming the path, not a silent « removed »."""
    cfg, label, _disk_id, mount, db_path = library
    _indexed_show(library)
    before = _dump(db_path)

    with pytest.raises(ValueError, match="not indexed"):
        run_scoped_refresh(cfg, label, [mount / "series" / "Typo (2020)"])

    assert _dump(db_path) == before


@contextlib.contextmanager
def _unreadable(path: Path):
    """Make *path* unlistable for the block, restoring its mode whatever happens."""
    path.chmod(0o000)
    try:
        yield
    finally:
        path.chmod(0o755)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_refresh_keeps_the_files_of_an_unreadable_directory(library) -> None:
    """Defect: a directory the walk could not list lost every file to the unseen-file removal."""
    cfg, label, _disk_id, mount, db_path = library
    show = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv", "Show.A.S01E02.mkv"])
    season2 = show / "Season 02"
    season2.mkdir()
    (season2 / "Show.A.S02E01.mkv").write_bytes(b"x" * 2048)
    run_scoped_refresh(cfg, label, [show])
    (show / "Season 01" / "Show.A.S01E02.mkv").unlink()

    with _unreadable(season2):
        report = run_scoped_refresh(cfg, label, [show])

    live = {r[1]: r[6] for r in _rows(db_path, "series/Show A%")}
    assert live["Show.A.S02E01.mkv"] is None
    assert live["Show.A.S01E02.mkv"] is not None  # a file really gone is still retired
    assert live["Show.A.S01E01.mkv"] is None
    assert report.files_removed == 1
    assert report.unreadable == [season2]
    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM deleted_item WHERE kind = 'file'").fetchone()[0] == 1
    conn.close()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_dry_run_names_the_unreadable_directory_and_does_not_count_its_files(library) -> None:
    """The preview reports the skipped directory and counts only the files really gone."""
    cfg, label, _disk_id, mount, db_path = library
    show = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    season2 = show / "Season 02"
    season2.mkdir()
    (season2 / "Show.A.S02E01.mkv").write_bytes(b"x" * 2048)
    run_scoped_refresh(cfg, label, [show])
    before = _rows(db_path, "%")

    with _unreadable(season2):
        report = run_scoped_refresh(cfg, label, [show], dry_run=True)

    assert report.files_removed == 0
    assert report.unreadable == [season2]
    assert _rows(db_path, "%") == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_a_neighbour_sharing_the_prefix_of_an_unreadable_directory_is_still_retired(library) -> None:
    """``Season 02`` unreadable must not shelter ``Season 02 Extras``, which is truly gone."""
    cfg, label, _disk_id, mount, db_path = library
    show = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    season2 = show / "Season 02"
    extras = show / "Season 02 Extras"
    for folder in (season2, extras):
        folder.mkdir()
        (folder / f"{folder.name}.mkv").write_bytes(b"x" * 2048)
    run_scoped_refresh(cfg, label, [show])
    (extras / "Season 02 Extras.mkv").unlink()

    with _unreadable(season2):
        dry = run_scoped_refresh(cfg, label, [show], dry_run=True)
        report = run_scoped_refresh(cfg, label, [show])

    live = {r[1]: r[6] for r in _rows(db_path, "series/Show A%")}
    assert dry.files_removed == 1
    assert report.files_removed == 1
    assert live["Season 02.mkv"] is None
    assert live["Season 02 Extras.mkv"] is not None


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_a_row_stored_in_the_other_normalisation_is_sheltered_by_the_refresh(library) -> None:
    """Defect: the shelter compared the disk's spelling only; an NFD-stored row was counted gone or retired."""
    cfg, label, disk_id, mount, db_path = library
    name = unicodedata.normalize("NFC", "Bjo" + chr(0x308) + "rk Season 02")
    show = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    hidden = show / name
    hidden.mkdir()
    (hidden / "Track.mkv").write_bytes(b"x" * 2048)
    run_scoped_refresh(cfg, label, [show])
    nfc_rel, nfd_rel = (unicodedata.normalize(f, f"series/Show A (2020)/{name}") for f in ("NFC", "NFD"))
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE path SET rel_path = ? WHERE rel_path = ?", (nfd_rel, nfc_rel))
    conn.commit()
    conn.close()

    with _unreadable(hidden):
        dry = run_scoped_refresh(cfg, label, [show], dry_run=True)
        report = run_scoped_refresh(cfg, label, [show])

    assert dry.files_removed == 0
    assert report.files_removed == 0
    assert [r[6] for r in _rows(db_path, "series/Show A%") if r[1] == "Track.mkv"] == [None]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_an_unreadable_given_folder_gets_no_path_row(library) -> None:
    """Defect: the folder the walk could not list was still upserted, so a later scan skipped it as unchanged."""
    cfg, label, _disk_id, mount, db_path = library
    show = _make_show(mount, "Show A (2020)", ["Show.A.S01E01.mkv"])
    new = mount / "series" / "New (2021)"
    new.mkdir()
    (new / "New.mkv").write_bytes(b"x" * 2048)

    with _unreadable(new):
        report = run_scoped_refresh(cfg, label, [show, new])

    assert report.unreadable == [new]
    assert _path_rows(db_path, "series/New%") == []


# ---------------------------------------------------------------------------
# Hotfix prod-library-nfd: files moved to another season follow it in the index
# ---------------------------------------------------------------------------


def _seed_show_item(db_path: Path, show_dir: Path) -> int:
    """A show ``media_item`` the linker finds through its ``dispatch_path``."""
    conn = sqlite3.connect(db_path)
    try:
        item_id = conn.execute(
            "INSERT INTO media_item (kind, title, title_sort, year, category_id, date_created, date_modified,"
            " preferred_lang) VALUES ('show', 'Les Groos', 'Les Groos', 2022, 'tv_shows', 1, 1, 'fr')"
        ).lastrowid
        conn.execute(
            "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)", (item_id, str(show_dir))
        )
        conn.commit()
        return int(item_id)
    finally:
        conn.close()


def _episode_of(db_path: Path, filename: str) -> tuple[int, int] | None:
    """``(season number, episode number)`` of the release a live file is linked to."""
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT s.number, e.number FROM media_file mf JOIN media_release mr ON mr.id = mf.release_id "
            "JOIN episode e ON e.id = mr.episode_id JOIN season s ON s.id = e.season_id "
            "WHERE mf.filename = ? AND mf.deleted_at IS NULL",
            (filename,),
        ).fetchone()
    finally:
        conn.close()


def _move_season(show: Path, renames: dict[str, str]) -> Path:
    """Move every file of ``Season 01`` to ``Saison 02`` under its new name; return the new season dir."""
    old_season = show / "Season 01"
    new_season = show / "Saison 02"
    new_season.mkdir()
    for old_name, new_name in renames.items():
        (old_season / old_name).rename(new_season / new_name)
    old_season.rmdir()
    return new_season


def test_files_moved_to_another_season_follow_it(library) -> None:
    """Les Groos: mkvs moved from season 1 to season 2 are linked to the season 2 episodes."""
    cfg, label, _disk_id, mount, db_path = library
    show = _distinct_show(mount, "Les Groos (2022)", ["Les.Groos.S01E01.mkv", "Les.Groos.S01E02.mkv"])
    _seed_show_item(db_path, show)
    run_scoped_refresh(cfg, label, [show])
    assert _episode_of(db_path, "Les.Groos.S01E01.mkv") == (1, 1)

    _move_season(show, {"Les.Groos.S01E01.mkv": "S02E01 - Moisi.mkv", "Les.Groos.S01E02.mkv": "S02E02 - Gala.mkv"})
    run_scoped_refresh(cfg, label, [show])

    assert _episode_of(db_path, "S02E01 - Moisi.mkv") == (2, 1)
    assert _episode_of(db_path, "S02E02 - Gala.mkv") == (2, 2)


def test_refresh_recounts_the_seasons_nfos_and_poster(library) -> None:
    """The seasons of a refreshed show carry the NFO count and the poster flag of the disk."""
    cfg, label, _disk_id, mount, db_path = library
    show = _distinct_show(mount, "Les Groos (2022)", ["Les.Groos.S01E01.mkv", "Les.Groos.S01E02.mkv"])
    item_id = _seed_show_item(db_path, show)
    run_scoped_refresh(cfg, label, [show])

    new_season = _move_season(
        show, {"Les.Groos.S01E01.mkv": "S02E01 - Moisi.mkv", "Les.Groos.S01E02.mkv": "S02E02 - Gala.mkv"}
    )
    (new_season / "S02E01 - Moisi.nfo").write_text("<episodedetails><title>Moisi</title></episodedetails>")
    (new_season / "S02E02 - Gala.nfo").write_text("<episodedetails><title>Gala</title></episodedetails>")
    (show / "season02-poster.jpg").write_bytes(b"jpg")
    run_scoped_refresh(cfg, label, [show])

    conn = sqlite3.connect(db_path)
    seasons = {
        number: (with_nfo, has_poster)
        for number, with_nfo, has_poster in conn.execute(
            "SELECT number, episodes_with_nfo, has_poster FROM season WHERE item_id = ?", (item_id,)
        )
    }
    conn.close()
    assert seasons[2] == (2, 1)
    # Season 1 is gone from the disk: nothing of it is counted any more.
    assert seasons.get(1, (0, 0)) == (0, 0)


def _season_counts(db_path: Path, item_id: int) -> dict[int, tuple[int, int]]:
    """``season number -> (episodes_with_nfo, has_poster)`` of an item."""
    conn = sqlite3.connect(db_path)
    try:
        return {
            number: (with_nfo, has_poster)
            for number, with_nfo, has_poster in conn.execute(
                "SELECT number, episodes_with_nfo, has_poster FROM season WHERE item_id = ?", (item_id,)
            )
        }
    finally:
        conn.close()


def test_a_season_with_no_folder_left_is_recounted_to_zero(library) -> None:
    """A season emptied by a move loses the NFO count and the poster flag it held."""
    cfg, label, _disk_id, mount, db_path = library
    show = _distinct_show(mount, "Les Groos (2022)", ["Les.Groos.S01E01.mkv", "Les.Groos.S01E02.mkv"])
    item_id = _seed_show_item(db_path, show)
    run_scoped_refresh(cfg, label, [show])
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE season SET episodes_with_nfo = 2, has_poster = 1 WHERE item_id = ? AND number = 1", (item_id,))
    conn.commit()
    conn.close()

    _move_season(show, {"Les.Groos.S01E01.mkv": "S02E01 - Moisi.mkv", "Les.Groos.S01E02.mkv": "S02E02 - Gala.mkv"})
    run_scoped_refresh(cfg, label, [show])

    assert _season_counts(db_path, item_id)[1] == (0, 0)


def test_an_unreadable_show_folder_keeps_its_counts_and_fails_the_step(library, monkeypatch) -> None:
    """A show folder that cannot be listed leaves its seasons as they are and reports the step failed."""
    cfg, label, _disk_id, mount, db_path = library
    show = _distinct_show(mount, "Les Groos (2022)", ["Les.Groos.S01E01.mkv"])
    item_id = _seed_show_item(db_path, show)
    run_scoped_refresh(cfg, label, [show])
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE season SET episodes_with_nfo = 3, has_poster = 1 WHERE item_id = ?", (item_id,))
    conn.commit()
    conn.close()

    def unreadable(show_dir: Path) -> list:
        raise PermissionError(13, "Permission denied", str(show_dir))

    monkeypatch.setattr("personalscraper.indexer.scanner._modes._item_stage._scan_seasons", unreadable)
    report = run_scoped_refresh(cfg, label, [show])

    assert _season_counts(db_path, item_id) == {1: (3, 1)}
    assert "recount-season-files" in report.failed_steps


def _releases(db_path: Path) -> dict[str, int | None]:
    """``filename -> release_id`` of every live file."""
    conn = sqlite3.connect(db_path)
    try:
        return dict(conn.execute("SELECT filename, release_id FROM media_file WHERE deleted_at IS NULL"))
    finally:
        conn.close()


def test_realign_leaves_correctly_linked_files_alone(library) -> None:
    """Files whose folder and marker agree with their release, or make no claim, are not unlinked."""
    cfg, label, disk_id, mount, db_path = library
    show = _distinct_show(mount, "Les Groos (2022)", ["S01E01-E02 - Pilot.mkv", "S01E03 - Gala.mkv", "Bonus.mkv"])
    specials = show / "Specials"
    specials.mkdir()
    (specials / "S00E01 - Making of.mkv").write_bytes(b"s" * 80_000)
    _seed_show_item(db_path, show)
    run_scoped_refresh(cfg, label, [show])
    # A file with no episode marker, linked to an episode: its name makes no claim, it stays.
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE media_file SET release_id = (SELECT release_id FROM media_file WHERE filename = ?) WHERE filename = ?",
        ("S01E03 - Gala.mkv", "Bonus.mkv"),
    )
    conn.commit()
    conn.close()
    before = _releases(db_path)
    assert all(release is not None for release in before.values())
    assert _episode_of(db_path, "S01E01-E02 - Pilot.mkv") == (1, 1)
    assert _episode_of(db_path, "S00E01 - Making of.mkv") == (0, 1)

    unlinked = _run_realign_moved_files(cfg, scopes=[_scope_for(db_path, mount, "series/Les Groos (2022)")])

    assert unlinked == 0
    assert _releases(db_path) == before


def test_a_filing_gives_the_files_of_its_show_their_own_spans(library, monkeypatch) -> None:
    """An older index holds one release for the files that start at one episode: the show just filed is put right."""
    cfg, label, _disk_id, mount, db_path = library
    names = ["S01E06-E08 - Triple.mkv", "S01E06-E07 - Double.mkv"]
    show = _distinct_show(mount, "Les Groos (2022)", names)
    _seed_show_item(db_path, show)
    run_scoped_refresh(cfg, label, [show])
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE media_file SET release_id = (SELECT release_id FROM media_file WHERE filename = ?)", (names[1],)
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(post_maintenance, "_scan_disk_incremental", lambda *_a, **_k: 0)

    run_post_dispatch_maintenance(cfg, {label}, event_bus=EventBus(), destinations={label: {show}})

    conn = sqlite3.connect(db_path)
    ends = conn.execute(
        "SELECT f.filename, e.number FROM media_file f JOIN media_release r ON r.id = f.release_id"
        " JOIN episode e ON e.id = r.episode_end_id"
    ).fetchall()
    conn.close()
    assert dict(ends) == {names[0]: 8, names[1]: 7}


def _filed(cfg, label: str, show: Path, monkeypatch, *, mounted: bool = True) -> list[int]:
    """Run what follows a filing into *show*, its own scan included; the files said to have left the index."""
    monkeypatch.setattr("personalscraper.conf.loader.load_config", lambda *_a, **_k: cfg)
    monkeypatch.setattr("personalscraper.conf.loader.resolve_config_path", lambda *_a, **_k: Path("config"))
    # The test's disks are folders of the system disk, which the live reading refuses as a dropped mount.
    monkeypatch.setattr(post_maintenance, "is_mounted", lambda _path: mounted)
    monkeypatch.setattr("personalscraper.indexer.scanner.guard_disk_mounted", lambda _disk: None)
    bus, said = EventBus(), []
    bus.subscribe(LibraryEpisodesCorrected, lambda event: said.append(event.files))
    run_post_dispatch_maintenance(cfg, {label}, event_bus=bus, destinations={label: {show}})
    return said


def test_a_file_a_filing_replaced_leaves_the_index_with_it(library, monkeypatch) -> None:
    """« E06-E08 » took the place of « E06-E07 »: the old one is not owned until three full scans missed it."""
    cfg, label, _disk_id, mount, db_path = library
    kept, old, new = "S01E01 - Pilot.mkv", "S01E06-E07 - Double.mkv", "S01E06-E08 - Triple.mkv"
    show = _distinct_show(mount, "Les Groos (2022)", [kept, old])
    beside = _distinct_show(mount, "Another (2020)", ["S01E01 - One.mkv", "S01E02 - Two.mkv"], salt=40)
    _seed_show_item(db_path, show)
    run_scoped_refresh(cfg, label, [show, beside])
    (show / "Season 01" / old).unlink()
    (show / "Season 01" / new).write_bytes(b"n" * 90_000)
    # Gone too, but not from where this filing went: only a full scan answers for it.
    (beside / "Season 01" / "S01E02 - Two.mkv").unlink()

    assert _filed(cfg, label, show, monkeypatch) == [1]

    assert set(_releases(db_path)) == {kept, new, "S01E01 - One.mkv", "S01E02 - Two.mkv"}
    assert _episode_of(db_path, new) == (1, 6)
    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT reason FROM deleted_item").fetchall() == [("dispatch_replaced",)]
    conn.close()
    assert _filed(cfg, label, show, monkeypatch) == [0], "a filing is told to the pages, and nothing more left the index"


def test_a_disk_that_dropped_retires_nothing_after_a_filing(library, monkeypatch) -> None:
    """Under the mount path of a dropped disk every file reads gone: none leaves the index."""
    cfg, label, _disk_id, mount, db_path = library
    names = ["S01E01 - Pilot.mkv", "S01E06-E07 - Double.mkv"]
    show = _distinct_show(mount, "Les Groos (2022)", names)
    run_scoped_refresh(cfg, label, [show])
    (show / "Season 01" / names[1]).unlink()

    assert _filed(cfg, label, show, monkeypatch, mounted=False) == [0]

    assert set(_releases(db_path)) == set(names)


def test_a_file_moved_by_hand_is_followed_not_retired_by_a_filing(library, monkeypatch) -> None:
    """The scan follows it to where it is before anything is taken for gone: it keeps its row."""
    cfg, label, _disk_id, mount, db_path = library
    show = _distinct_show(mount, "Les Groos (2022)", ["S01E01 - Pilot.mkv", "S01E02 - Gala.mkv"])
    run_scoped_refresh(cfg, label, [show])
    before = {name.rsplit("/", 1)[1]: row for name, row in _file_ids(db_path, "series/%").items()}
    (show / "Season 01" / "S01E02 - Gala.mkv").rename(show / "Season 01" / "S01E02 - Ball.mkv")

    assert _filed(cfg, label, show, monkeypatch) == [0]

    after = {name.rsplit("/", 1)[1]: row for name, row in _file_ids(db_path, "series/%").items()}
    assert after["S01E02 - Ball.mkv"] == before["S01E02 - Gala.mkv"]
