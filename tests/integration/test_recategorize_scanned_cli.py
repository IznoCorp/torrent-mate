"""A cut move met by a full scan before the next run finishes it: one item, one row a file, nothing known lost.

The scan indexes the folder where it lies, beside the rows of where it was. Temporary folders and databases only.
"""

# ruff: noqa: F811 — the imported ``library`` fixture is requested by its name
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from typing import Any

import pytest

from personalscraper.app.library import refiling
from tests.integration.test_recategorize_cli import (
    Killed,
    Library,
    _dies_after,
    _dies_before,
    library,  # noqa: F401 — the fixture
)

_VIDEO = "Saison 01/S01E01 - Depart.mkv"


@pytest.fixture
def scanned(library: Library, monkeypatch: pytest.MonkeyPatch) -> Library:
    """The library of one show, indexed by a real full scan, its video carrying what only its row knows."""
    monkeypatch.setattr(
        "personalscraper.indexer.merkle.bootstrap_disk_identity", lambda path: "u1" if "Disk1" in str(path) else "u2"
    )
    library.owe(library.add())
    # The scan knows a disk by its configured id.
    library.conn.execute("UPDATE disk SET label = 'disk' || id")
    _scan(library)
    (video,) = library.conn.execute("SELECT id FROM media_file WHERE filename LIKE '%.mkv'").fetchone()
    library.conn.execute(
        "INSERT INTO media_stream(file_id, idx, kind, codec, lang) VALUES (?, 0, 'audio', 'eac3', 'fra')", (video,)
    )
    library.conn.execute(
        "INSERT INTO unread_video(file_id, size_bytes, mtime_ns, tries, tried_at, cause) VALUES (?, 64, 0, 2, 1, 'x')",
        (video,),
    )
    return library


def _scan(library: Library, times: int = 1) -> None:
    for _ in range(times):
        result = library.run("library-index", "--mode", "full")
        assert result.exit_code == 0, result.output


def _files(library: Library) -> list[tuple[Any, ...]]:
    """Each file row: its id, where it says it is, its holder, and whether it is live."""
    return library.conn.execute(
        "SELECT f.id, p.rel_path || '/' || f.filename, COALESCE(r.item_id, s.item_id), f.deleted_at, f.miss_strikes"
        " FROM media_file f JOIN path p ON p.id = f.path_id LEFT JOIN media_release r ON r.id = f.release_id"
        " LEFT JOIN episode e ON e.id = r.episode_id LEFT JOIN season s ON s.id = e.season_id ORDER BY f.id"
    ).fetchall()


def _expected(library: Library, former: list[tuple[Any, ...]], category: str) -> None:
    """The former rows, ids and holders kept, at the folder of *category*; what the video's row knew with it."""
    folder = library.folder(category).relative_to(library.roots[1]).as_posix()
    found = _files(library)
    assert [(row[0], row[2]) for row in found] == [(row[0], row[2]) for row in former]
    for was, now in zip(former, found, strict=True):
        below = was[1].split("/", 2)[2]
        assert (now[1], now[3], now[4]) == (f"{folder}/{below}", None, 0)
    assert library.conn.execute("SELECT COUNT(*) FROM media_item").fetchone() == (1,)
    assert library.conn.execute("SELECT category_id FROM media_item").fetchone() == (category,)
    (video,) = [row[0] for row in found if row[1].endswith(_VIDEO)]
    assert library.conn.execute("SELECT lang FROM media_stream WHERE file_id = ?", (video,)).fetchall() == [("fra",)]
    assert library.conn.execute("SELECT file_id, tries FROM unread_video").fetchall() == [(video, 2)]
    paths = [row[0] for row in library.conn.execute("SELECT rel_path FROM path WHERE disk_id = 1")]
    gone = "tv_shows_documentary" if category == "tv_shows" else "tv_shows"
    former_folder = library.folder(gone).relative_to(library.roots[1]).as_posix()
    assert not [path for path in paths if path == former_folder or path.startswith(f"{former_folder}/")]
    assert library.owed() == [str(library.folder(category))] * 4
    assert library.guarded(library.folder(category))


def _loose(library: Library) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(str(library.config.acquire.db_path))) as acquire:
        return acquire.execute("SELECT info_hash, dispatch_path FROM loose_filing ORDER BY 1, 2").fetchall()


#: Every instant before the index step at which a move may be cut.
_EARLY: dict[str, tuple[Callable[..., None], str]] = {
    "after the record": (_dies_after, "_write_record"),
    "after the category folder": (_dies_after, "_make_category"),
    "before the rename": (_dies_before, "_rename"),
    "after the rename": (_dies_after, "_rename"),
    "before the index": (_dies_before, "rebase_folder"),
}


def _cut(library: Library, monkeypatch: pytest.MonkeyPatch, cut: str, *args: str) -> None:
    dies, step = _EARLY[cut]
    with monkeypatch.context() as killed:
        dies(killed, refiling, step)
        with pytest.raises(Killed):
            library.run("library-recategorize", *args)


@pytest.mark.parametrize("scans", [1, 2, 3])
@pytest.mark.parametrize("cut", list(_EARLY))
def test_a_cut_move_scanned_is_finished(
    scanned: Library, monkeypatch: pytest.MonkeyPatch, cut: str, scans: int
) -> None:
    """Cut, scanned, finished: the former rows hold, whether the scan saw the folder moved or not."""
    former = _files(scanned)
    _cut(scanned, monkeypatch, cut, "--only", "tvdb:501", "--apply")
    moved = scanned.folder("tv_shows_documentary").is_dir()
    before = _loose(scanned)

    _scan(scanned, scans)
    assert _loose(scanned) == before
    scanned.payload("--apply")
    if not moved:
        scanned.payload("--only", "tvdb:501", "--apply")

    _expected(scanned, former, "tv_shows_documentary")
    assert [one["state"] for one in scanned.records()] == ["done"]
    _scan(scanned)
    _expected(scanned, former, "tv_shows_documentary")


@pytest.mark.parametrize("scans", [1, 2, 3])
@pytest.mark.parametrize("cut", list(_EARLY))
def test_a_cut_undo_scanned_is_finished(
    scanned: Library, monkeypatch: pytest.MonkeyPatch, cut: str, scans: int
) -> None:
    """The same on the way back, the sheet's row still describing what the move rewrote."""
    former = _files(scanned)
    scanned.payload("--only", "tvdb:501", "--apply")
    _cut(scanned, monkeypatch, cut, "--undo", "--apply")
    moved = scanned.folder("tv_shows").is_dir()

    _scan(scanned, scans)
    scanned.payload("--apply")
    if not moved:
        scanned.payload("--undo", "--apply")

    _expected(scanned, former, "tv_shows")


def _replaced(library: Library) -> None:
    """The video is another file than the one that was moved."""
    video = library.folder("tv_shows_documentary") / _VIDEO
    other = video.with_suffix(".tmp")
    other.write_bytes(b"y" * 96)
    other.replace(video)


def _taken_by_another(library: Library) -> None:
    """The scan's rows under the new name belong to a second item."""
    item = library.conn.execute(
        "INSERT INTO media_item(kind, title, title_sort, category_id, date_created, date_modified)"
        " VALUES ('movie', 'Intrus', 'Intrus', 'movies', 0, 0)"
    ).lastrowid
    release = library.conn.execute("INSERT INTO media_release(item_id) VALUES (?)", (item,)).lastrowid
    folder = library.folder("tv_shows_documentary").relative_to(library.roots[1]).as_posix()
    library.conn.execute(
        "UPDATE media_file SET release_id = ? WHERE filename LIKE '%.mkv'"
        " AND path_id IN (SELECT id FROM path WHERE rel_path LIKE ?)",
        (release, f"{folder}%"),
    )


@pytest.mark.parametrize("meddle", [_replaced, _taken_by_another])
def test_a_doubt_stops_with_words_and_touches_no_row(
    scanned: Library, monkeypatch: pytest.MonkeyPatch, meddle: Callable[[Library], None]
) -> None:
    """Rows that are not proved the same are both kept, and the run says what to do."""
    _cut(scanned, monkeypatch, "before the index", "--only", "tvdb:501", "--apply")
    if meddle is _replaced:
        meddle(scanned)
        _scan(scanned)
    else:
        _scan(scanned)
        meddle(scanned)
    rows = _files(scanned)

    said = scanned.said("--apply", code=1)

    assert "S01E01 - Depart.mkv" in said and "library-index --mode full" in said, said
    assert "constraint" not in said.lower()
    assert _files(scanned) == rows
    assert [one["state"] for one in scanned.records()] == ["moving"]


def test_the_doubt_s_own_words_lead_out_of_it(scanned: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """The file moved aside, three scans, ``--apply`` again: the move ends, the file comes back."""
    former = _files(scanned)
    _cut(scanned, monkeypatch, "before the index", "--only", "tvdb:501", "--apply")
    _replaced(scanned)
    _scan(scanned)
    scanned.said("--apply", code=1)

    video = scanned.folder("tv_shows_documentary") / _VIDEO
    aside = scanned.roots[1].parent / "aside.mkv"
    video.rename(aside)
    _scan(scanned, 3)
    scanned.payload("--apply")
    aside.rename(video)
    _scan(scanned)

    assert [one["state"] for one in scanned.records()] == ["done"]
    folder = scanned.folder("tv_shows_documentary").relative_to(scanned.roots[1]).as_posix()
    live = [row for row in _files(scanned) if row[3] is None]
    assert sorted(row[1] for row in live) == [f"{folder}/{_VIDEO}", f"{folder}/tvshow.nfo"]
    assert [(row[0], row[2]) for row in live] == [(row[0], row[2]) for row in former]
