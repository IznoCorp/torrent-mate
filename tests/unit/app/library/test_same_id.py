"""An id several library folders hold: read side by side, then settled by the operator, never without him (§ 8).

Temporary folders, a temporary index, a fake Plex and a fake deletion authority only.
"""

from __future__ import annotations

import errno
import os
import sqlite3
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.api.tracker import RankingConfig
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppBadRequest, AppConflict, AppForbidden, AppNotFound, RefusalCode
from personalscraper.app.library.deletion import KeptReason
from personalscraper.app.library.same_id import FolderBlock, SameIdFolders, SameIdMedium
from personalscraper.app.tunnels.decisions import Reopened
from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.http_v1.models.library import LibraryDeletion as LibraryDeletionBody
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.lock import library_folder_lock
from tests._fake_lengths import BROKEN, video
from tests.commands._e2e_helpers import make_test_config_with_db
from tests.unit.app.library.test_delete_media import Shelf, as_read, shelf

__all__ = ["shelf"]

_UNCUT = "series/Friends [UNCUT]"
_PLAIN = "series/Friends"


@pytest.fixture
def asked() -> list[tuple[object, ...]]:
    """What the folders' identities were asked with.

    Returns:
        The calls, without their actor.
    """
    return []


@pytest.fixture
def same_id(shelf: Shelf, asked: list[tuple[object, ...]]) -> SameIdFolders:
    """The service over the shelf's index and deletion.

    Args:
        shelf: The shelf.
        asked: Where an identity asked is written.

    Returns:
        The service.
    """

    def identify(actor: Actor, *call: object) -> Reopened:
        """Write the call down."""
        asked.append(call)
        return Reopened(decision_id=7, folder=str(call[0]), candidates_count=2)

    return SameIdFolders(
        index=LibraryIndex(shelf.index.path), deletion=shelf.deletion, ranking=RankingConfig(), identify=identify
    )


def _on_disk(shelf: Shelf) -> None:
    """Write on the disk every live file the index holds, at its size.

    Args:
        shelf: The shelf.
    """
    for rel_path, name in shelf.index.conn.execute(
        "SELECT p.rel_path, f.filename FROM media_file f JOIN path p ON p.id = f.path_id WHERE f.deleted_at IS NULL"
    ):
        folder = shelf.root / rel_path
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x")
    as_read(shelf)


def _friends(shelf: Shelf, *, rows: int = 1) -> list[int]:
    """« Friends » under one id in two folders: episodes 1 and 2 in one, 1 and 3 in the other.

    Args:
        shelf: The shelf.
        rows: How many library entries hold them: one for both, or one each.

    Returns:
        The entries.
    """
    first = shelf.index.item("Friends", kind="show", tvdb="79168")
    second = first if rows == 1 else shelf.index.item("Friends [UNCUT]", kind="show", tvdb="79168")
    shelf.index.attribute(first, "dispatch_path", str(shelf.root / _UNCUT))
    for item, folder, number in ((first, _PLAIN, 2), (second, _UNCUT, 3)):
        shelf.index.episodes(item, 1, [number], folder=f"{folder}/Saison 01")
    _also_in_uncut(shelf, first, 1, second)
    _on_disk(shelf)
    return sorted({first, second})


def _also_in_uncut(shelf: Shelf, item: int, number: int, second: int) -> None:
    """One episode held in both folders: a second file of the same episode, or an episode of the second entry.

    Args:
        shelf: The shelf.
        item: The first entry.
        number: The episode.
        second: The entry of the second folder.
    """
    shelf.index.episodes(item, 1, [number], folder=f"{_PLAIN}/Saison 01")
    if second != item:
        shelf.index.episodes(second, 1, [number], folder=f"{_UNCUT}/Saison 01")
        return
    conn = shelf.index.conn
    [release] = conn.execute(
        "SELECT r.id FROM media_release r JOIN episode e ON e.id = r.episode_id WHERE e.number = ?", (number,)
    ).fetchone()
    shelf.index._file(release, shelf.index._path(f"{_UNCUT}/Saison 01", 1), f"s1e{number}.mkv", False)


def _the_one(same_id: SameIdFolders, shelf: Shelf) -> SameIdMedium:
    """The one medium the service reads.

    Args:
        same_id: The service.
        shelf: The shelf.

    Returns:
        It.
    """
    [medium] = same_id.read(shelf.actor)
    return medium


def _keep(same_id: SameIdFolders, shelf: Shelf, folder: str, seen: str) -> KeptReason | None:
    """« Same medium, keep this one ».

    Args:
        same_id: The service.
        shelf: The shelf.
        folder: The folder that stays.
        seen: The state decided on.

    Returns:
        Why the others were kept, ``None`` when they went.
    """
    return same_id.keep(shelf.actor, "tvdb", "79168", "show", keep=f"Disk1:{folder}", seen=seen).kept_reason


def test_the_folders_are_told_apart(same_id: SameIdFolders, shelf: Shelf) -> None:
    """Each folder says its files, its weight and its episodes; a medium in one folder is not read."""
    _friends(shelf)
    shelf.movie("Alone (2020)", "11")

    medium = _the_one(same_id, shelf)

    assert (medium.provider, medium.provider_id, medium.kind, medium.title) == ("tvdb", "79168", "show", "Friends")
    assert {
        one.folder: (one.disk, one.videos, one.size_bytes, one.episodes, one.block, one.kept) for one in medium.folders
    } == {
        _PLAIN: ("Disk1", 2, 2, ("S01E01", "S01E02"), None, None),
        _UNCUT: ("Disk1", 2, 2, ("S01E01", "S01E03"), None, None),
    }


def test_a_folder_says_an_audio_track_that_names_no_language(same_id: SameIdFolders, shelf: Shelf) -> None:
    """MediaInfo's own « en » on a Matroska track is no English, and may be the French one: the comparison says so."""
    _friends(shelf)
    conn = shelf.index.conn
    for folder, lang in ((_PLAIN, "en"), (_UNCUT, "eng")):
        conn.execute(
            "INSERT INTO media_stream (file_id, idx, kind, codec, lang) SELECT f.id, 1, 'audio', 'A_AC3', ?"
            " FROM media_file f JOIN path p ON p.id = f.path_id WHERE p.rel_path = ?",
            (lang, f"{folder}/Saison 01"),
        )
    conn.commit()

    shown = {one.folder: (one.audio_languages, one.audio_unnamed) for one in _the_one(same_id, shelf).folders}

    assert shown == {_PLAIN: ((), True), _UNCUT: (("en",), False)}


def test_the_medium_has_the_title_its_tile_says(same_id: SameIdFolders, shelf: Shelf) -> None:
    """The title its NFO names, which the folder cannot spell: one medium, one title on every screen."""
    _friends(shelf)
    item = _the_one(same_id, shelf)
    assert item.title == "Friends"
    with shelf.index.conn:
        shelf.index.conn.execute(
            "INSERT INTO item_attribute (item_id, key, value) SELECT id, 'display_title', 'Friends: the show'"
            " FROM media_item WHERE title = 'Friends'"
        )

    assert _the_one(same_id, shelf).title == "Friends: the show"


@pytest.mark.parametrize("rows", [1, 2])
@pytest.mark.parametrize(("kept", "goes"), [(_PLAIN, _UNCUT), (_UNCUT, _PLAIN)])
def test_the_folder_named_stays_and_the_other_goes(
    same_id: SameIdFolders, shelf: Shelf, kept: str, goes: str, rows: int
) -> None:
    """The other folder leaves the disk and the index, journaled under the account; the id names one folder again.

    Killed by: planning the kept folder among the ones that go, or leaving the other entry behind.
    """
    _friends(shelf, rows=rows)
    seen = _the_one(same_id, shelf).seen

    assert _keep(same_id, shelf, kept, seen) is None

    assert (shelf.root / kept).is_dir()
    assert not (shelf.root / goes).exists()
    assert same_id.read(shelf.actor) == ()
    [row] = shelf.rows()
    with LibraryIndex(shelf.index.path).reader() as reader:
        [copy] = reader.item_copies(row)  # type: ignore[arg-type]
    assert copy.folder == kept
    assert {actor for _op, _path, actor in shelf.journal()} == {"web:owner"}
    if rows == 1:
        [value] = shelf.index.conn.execute("SELECT value FROM item_attribute WHERE key = 'dispatch_path'").fetchone()
        assert value == str(shelf.root / kept)


@pytest.mark.parametrize("sheet", ["readable", "none"])
def test_the_medium_bears_the_name_of_the_folder_kept(
    same_id: SameIdFolders, shelf: Shelf, test_config: Config, monkeypatch: pytest.MonkeyPatch, sheet: str
) -> None:
    """« Friends [UNCUT] » stayed the title, on every screen and in the search, once that folder was deleted.

    The sheet of the folder kept is read too: its spelling of the title replaces the deleted folder's.
    """
    [item] = _friends(shelf)
    conn = shelf.index.conn
    with conn:
        conn.execute("UPDATE media_item SET title = 'Friends [UNCUT]' WHERE id = ?", (item,))
    for key, value in (
        ("dispatch_normalized_title", "friends [uncut]"),
        ("dispatch_disk", "Disk1"),
        ("display_title", "Friends [UNCUT] (1994)"),
        ("other_titles", "Friends uncut"),
    ):
        shelf.index.attribute(item, key, value)
    if sheet == "readable":
        (shelf.root / _PLAIN / "tvshow.nfo").write_text(
            '<tvshow><title>Friends !</title><uniqueid type="tvdb" default="true">79168</uniqueid></tvshow>',
            encoding="utf-8",
        )
    config = make_test_config_with_db(test_config, shelf.index.path)
    disk = config.disks[0].model_copy(update={"path": shelf.root})
    shows = {**config.categories, "tv_shows": CategoryConfig(folder_name="series")}
    monkeypatch.setattr(shelf.deletion, "_config", config.model_copy(update={"disks": [disk], "categories": shows}))

    assert _keep(same_id, shelf, _PLAIN, _the_one(same_id, shelf).seen) is None

    assert conn.execute("SELECT id, title FROM media_item").fetchall() == [(item, "Friends")]
    said = dict(conn.execute("SELECT key, value FROM item_attribute WHERE item_id = ? AND value IS NOT NULL", (item,)))
    assert said.pop("dispatch_disk")
    assert said == {
        "dispatch_path": str(shelf.root / _PLAIN),
        "dispatch_normalized_title": "friends",
        **({"display_title": "Friends !"} if sheet == "readable" else {}),
    }


def test_an_empty_entry_goes_with_the_choice(same_id: SameIdFolders, shelf: Shelf) -> None:
    """One folder and an entry holding no file: keeping the folder removes the entry, and no file."""
    item, folder = shelf.movie("Film (2020)", "11")
    _on_disk(shelf)
    (folder / "movie.mkv").unlink()
    shelf.index.item("Film", tmdb="11")
    medium = _the_one(same_id, shelf)
    assert (medium.empty_entries, len(medium.folders)) == (1, 1)

    done = same_id.keep(shelf.actor, "tmdb", "11", "movie", keep=medium.folders[0].id, seen=medium.seen)

    assert (done.kept_reason, done.folders_deleted, done.rows_removed) == (None, 0, 1)
    assert shelf.rows() == [item]
    assert folder.is_dir()


def test_a_folder_that_owes_its_seeding_keeps_them_all(same_id: SameIdFolders, shelf: Shelf) -> None:
    """Three folders, one still owed to a tracker: none goes, and the read says which.

    Killed by: deleting plan by plan, each asking its own permit.
    """
    first, second = _friends(shelf, rows=2)
    shelf.index.episodes(second, 2, [1], folder="series/Friends 3/Saison 02")
    _on_disk(shelf)
    shelf.permit.kept = {shelf.root / _UNCUT}
    medium = _the_one(same_id, shelf)
    assert {one.folder: one.kept for one in medium.folders}[_UNCUT] is KeptReason.SEED_OWED

    assert _keep(same_id, shelf, "series/Friends 3", medium.seen) is KeptReason.SEED_OWED

    assert all((shelf.root / one).is_dir() for one in (_PLAIN, _UNCUT, "series/Friends 3"))
    assert shelf.rows() == [first, second]
    # The folder that owes is the one that may still be kept: nothing is taken from it.
    assert _keep(same_id, shelf, _UNCUT, medium.seen) is None


def test_a_removal_that_fails_part_way_says_files_are_gone(
    same_id: SameIdFolders, shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first folder loses a file, then its removal fails: no folder went, and one is said partly deleted.

    Killed by: counting the folder as failed alone (the screen then said that no file was deleted).
    """
    from personalscraper.indexer import deletion as primitive

    _friends(shelf)
    seen = _the_one(same_id, shelf).seen
    real_unlink = primitive.os.unlink

    def ghost_unlink(path: str | Path) -> None:
        """One file the kernel cannot unlink."""
        if str(path).endswith("s1e3.mkv"):
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(path))
        real_unlink(path)

    monkeypatch.setattr(primitive.os, "unlink", ghost_unlink)

    done = same_id.keep(shelf.actor, "tvdb", "79168", "show", keep=f"Disk1:{_PLAIN}", seen=seen)

    assert [one.name for one in (shelf.root / _UNCUT / "Saison 01").iterdir()] == ["s1e3.mkv"]
    assert (done.kept_reason, done.folders_deleted, done.folders_partial) == (KeptReason.FAILED, 0, 1)
    assert LibraryDeletionBody.from_deletion(done).folders_partly_deleted == 1


@pytest.mark.parametrize("missing", [Right.PIPELINE_CONTROL, Right.ACQUISITION_SEE_OTHERS, Right.LIBRARY_DELETE])
def test_an_account_that_could_not_settle_the_identity_does_not_open_it(
    same_id: SameIdFolders, shelf: Shelf, asked: list[tuple[object, ...]], missing: Right
) -> None:
    """The act leaves a decision to read and to settle: refused, naming the right that lacks, and nothing is asked.

    Killed by: asking ``library.delete`` alone (the folder's tunnels ended for a decision its account never saw).
    """
    _friends(shelf)
    seen = _the_one(same_id, shelf).seen
    needed = {Right.PIPELINE_CONTROL, Right.ACQUISITION_SEE_OTHERS, Right.LIBRARY_DELETE}

    def ask(rights: set[Right]) -> None:
        """Ask as a custom role holding these rights."""
        account = replace(shelf.actor, role_kind=RoleKind.ORDINARY, role_rights=frozenset(rights))
        same_id.reidentify(account, "tvdb", "79168", "show", folder=f"Disk1:{_UNCUT}", seen=seen)

    with pytest.raises(AppForbidden) as refused:
        ask(needed - {missing})
    assert refused.value.params == {"rights": [missing.value]}
    assert asked == []
    ask(needed)
    assert len(asked) == 1


def _new_file(shelf: Shelf) -> None:
    """A video lands in the folder that would go."""
    (shelf.root / _UNCUT / "Saison 01" / "s1e9.mkv").write_bytes(b"x")


def _heavier(shelf: Shelf) -> None:
    """A video of the folder that would go is replaced by a heavier one."""
    (shelf.root / _UNCUT / "Saison 01" / "s1e3.mkv").write_bytes(b"xxx")


@pytest.mark.parametrize("change", [_new_file, _heavier])
def test_folders_that_changed_since_refuse_the_act(
    same_id: SameIdFolders, shelf: Shelf, change: Callable[[Shelf], None]
) -> None:
    """What the confirmation showed is what may go: a file arrived or replaced since, and nothing does.

    Killed by: comparing the folders' names alone.
    """
    _friends(shelf)
    seen = _the_one(same_id, shelf).seen
    change(shelf)

    with pytest.raises(AppConflict) as refused:
        _keep(same_id, shelf, _PLAIN, seen)

    assert refused.value.code is RefusalCode.LIBRARY_FOLDERS_CHANGED
    assert (shelf.root / _UNCUT).is_dir()


def test_a_file_filed_while_the_folder_was_awaited_refuses_the_act(same_id: SameIdFolders, shelf: Shelf) -> None:
    """A dispatch holds the folder at the confirmation and files into it: the state is read again under the lock.

    Killed by: comparing the state before the locks only.
    """
    _friends(shelf)
    seen = _the_one(same_id, shelf).seen
    held = ExitStack()
    held.enter_context(library_folder_lock(shelf.root / _UNCUT, shelf.data_dir, timeout=1))

    def files_then_lets_go() -> None:
        """The dispatch files a last episode, then ends."""
        shelf.time.on_sleep.clear()  # type: ignore[attr-defined]
        _new_file(shelf)
        held.close()

    shelf.time.on_sleep.append(files_then_lets_go)  # type: ignore[attr-defined]

    with pytest.raises(AppConflict) as refused:
        _keep(same_id, shelf, _PLAIN, seen)

    assert refused.value.code is RefusalCode.LIBRARY_FOLDERS_CHANGED
    assert (shelf.root / _UNCUT).is_dir()


def _gone(shelf: Shelf) -> None:
    """The folder to keep has no video left on the disk, though the index lists them."""
    for file in (shelf.root / _PLAIN / "Saison 01").iterdir():
        file.unlink()


def _unmounted(shelf: Shelf) -> None:
    """The disk is not mounted."""
    shelf.index.conn.execute("UPDATE disk SET is_mounted = 0, mount_path = NULL")


@pytest.mark.parametrize(("state", "block"), [(_gone, "files_differ"), (_unmounted, "disk_unreachable")])
def test_a_folder_that_is_not_what_the_index_says_refuses_the_act(
    same_id: SameIdFolders, shelf: Shelf, state: Callable[[Shelf], None], block: str
) -> None:
    """The folder kept is empty on the disk, or out of reach: the only files left are never deleted for it.

    Killed by: judging only the folders that go.
    """
    _friends(shelf)
    state(shelf)
    medium = _the_one(same_id, shelf)
    assert {one.folder: one.block for one in medium.folders}[_PLAIN] is FolderBlock(block)

    with pytest.raises(AppConflict) as refused:
        _keep(same_id, shelf, _PLAIN, medium.seen)

    assert refused.value.code is RefusalCode.LIBRARY_FOLDER_UNREADABLE
    assert (shelf.root / _UNCUT / "Saison 01" / "s1e3.mkv").exists()


def test_a_folder_two_entries_share_is_never_acted_on(same_id: SameIdFolders, shelf: Shelf) -> None:
    """Two entries with files in one folder: removing one's folder would take the other's files."""
    first = shelf.index.item("Film", tmdb="11")
    second = shelf.index.item("Film again", tmdb="11")
    for item in (first, second):
        shelf.index.movie_file(item, "films/Film")
    _on_disk(shelf)

    medium = _the_one(same_id, shelf)

    assert [one.block for one in medium.folders] == [FolderBlock.SHARED]


def test_a_name_that_is_no_folder_and_an_id_held_once(same_id: SameIdFolders, shelf: Shelf) -> None:
    """Neither chooses in the operator's place: refused, naming the field, or as an id nothing holds twice."""
    _friends(shelf)
    seen = _the_one(same_id, shelf).seen

    with pytest.raises(AppBadRequest) as refused:
        _keep(same_id, shelf, "series/Else", seen)
    assert refused.value.params == {"fields": ["keep"]}
    with pytest.raises(AppNotFound):
        same_id.keep(shelf.actor, "tvdb", "1", "show", keep="x", seen=seen)
    assert (shelf.root / _PLAIN).is_dir() and (shelf.root / _UNCUT).is_dir()


def test_another_medium_awaits_its_identity_and_touches_nothing(
    same_id: SameIdFolders, shelf: Shelf, asked: list[tuple[object, ...]]
) -> None:
    """The folder is asked for its identity, searched under its own name, the id it does not have ruled out."""
    _friends(shelf)
    seen = _the_one(same_id, shelf).seen
    before = sorted(shelf.root.rglob("*"))
    dump = list(sqlite3.connect(shelf.index.path).iterdump())

    waits = same_id.reidentify(shelf.actor, "tvdb", "79168", "show", folder=f"Disk1:{_UNCUT}", seen=seen)

    assert waits.decision_id == 7
    assert asked == [(shelf.root / _UNCUT, "show", "Friends [UNCUT]", None, ("tvdb", "79168"))]
    assert sorted(shelf.root.rglob("*")) == before
    assert list(sqlite3.connect(shelf.index.path).iterdump()) == dump
    with pytest.raises(AppConflict):
        same_id.reidentify(shelf.actor, "tvdb", "79168", "show", folder=f"Disk1:{_UNCUT}", seen="other")


def _corrected(shelf: Shelf, folder: str, tvdb: str) -> None:
    """Write the show's NFO of a folder, as MediaElch does.

    Args:
        shelf: The shelf.
        folder: The folder.
        tvdb: The id it names.
    """
    (shelf.root / folder / "tvshow.nfo").write_text(f'<tvshow><uniqueid type="tvdb">{tvdb}</uniqueid></tvshow>')


@pytest.mark.parametrize("rows", [1, 2])
def test_keeping_a_folder_never_takes_one_that_names_another_medium(
    same_id: SameIdFolders, shelf: Shelf, rows: int
) -> None:
    """Three folders, one corrected by hand: it stays, the true copy goes, and both are said.

    Killed by: taking every folder but the one kept, as the index lists them.
    """
    _, second = [*_friends(shelf, rows=rows), 0][:2]
    holder = second if rows == 2 else shelf.rows()[0]
    shelf.index.episodes(holder, 2, [1], folder="series/Friends 3/Saison 02")
    _on_disk(shelf)
    _corrected(shelf, _UNCUT, "4242")
    medium = _the_one(same_id, shelf)
    assert {one.folder: one.kept for one in medium.folders}[_UNCUT] is KeptReason.ANOTHER_MEDIUM

    done = same_id.keep(shelf.actor, "tvdb", "79168", "show", keep=f"Disk1:{_PLAIN}", seen=medium.seen)

    assert (shelf.root / _UNCUT / "Saison 01" / "s1e3.mkv").is_file()
    assert (shelf.root / _PLAIN).is_dir()
    assert not (shelf.root / "series/Friends 3").exists()
    assert (done.kept_reason, done.folders_deleted, done.folders_of_another) == (None, 1, (_UNCUT,))


def test_the_only_other_folder_naming_another_medium_is_said_kept(same_id: SameIdFolders, shelf: Shelf) -> None:
    """Nothing goes: the act says why, never that the medium has one folder left."""
    _friends(shelf)
    _corrected(shelf, _UNCUT, "4242")

    seen = _the_one(same_id, shelf).seen

    assert _keep(same_id, shelf, _PLAIN, seen) is KeptReason.ANOTHER_MEDIUM
    assert (shelf.root / _UNCUT / "Saison 01" / "s1e3.mkv").is_file()


def test_a_folder_that_names_another_medium_is_not_kept_in_place_of_the_others(
    same_id: SameIdFolders, shelf: Shelf
) -> None:
    """« Same medium, keep this one » on the corrected folder: the other is no copy of it, and stays.

    Killed by: reading the folders that go, and never the one that stays.
    """
    _friends(shelf)
    _corrected(shelf, _UNCUT, "4242")

    seen = _the_one(same_id, shelf).seen

    assert _keep(same_id, shelf, _UNCUT, seen) is KeptReason.ANOTHER_MEDIUM
    assert (shelf.root / _PLAIN / "Saison 01" / "s1e2.mkv").is_file()


@pytest.mark.parametrize("now", ["79168", None])
def test_a_folder_shown_as_staying_is_never_taken_by_the_act(
    same_id: SameIdFolders, shelf: Shelf, now: str | None
) -> None:
    """The folder said to stay no longer names another medium when the act runs: the act is refused, nothing goes.

    Killed by: a fingerprint of the folders and their videos that leaves out what each folder was said to be.
    """
    _friends(shelf)
    shelf.index.episodes(shelf.rows()[0], 2, [1], folder="series/Friends 3/Saison 02")
    _on_disk(shelf)
    _corrected(shelf, _UNCUT, "4242")
    seen = _the_one(same_id, shelf).seen
    if now is None:
        (shelf.root / _UNCUT / "tvshow.nfo").unlink()
    else:
        _corrected(shelf, _UNCUT, now)

    with pytest.raises(AppConflict) as refused:
        same_id.keep(shelf.actor, "tvdb", "79168", "show", keep=f"Disk1:{_PLAIN}", seen=seen)

    assert refused.value.code is RefusalCode.LIBRARY_FOLDERS_CHANGED
    assert (shelf.root / _UNCUT / "Saison 01" / "s1e3.mkv").is_file()
    assert (shelf.root / "series/Friends 3/Saison 02/s2e1.mkv").is_file()


@pytest.mark.parametrize("doubt", ["broken", "cut", "unreadable", "replaced since it was read"])
def test_a_kept_folder_whose_video_cannot_be_proved_keeps_them_all(
    same_id: SameIdFolders, shelf: Shelf, doubt: str
) -> None:
    """« Garder » deletes the other folders only for a video proved on the disk now, whatever its header says."""
    _friends(shelf)
    files = sorted((shelf.root / _PLAIN / "Saison 01").glob("*.mkv"))
    first = files[0]
    if doubt in ("broken", "cut"):
        first.write_bytes(video(BROKEN, "a film") if doubt == "broken" else video(100, "a film", stops_at=10))
        as_read(shelf)
    seen = _the_one(same_id, shelf).seen
    if doubt == "unreadable":
        first.chmod(0)
    if doubt == "replaced since it was read":
        shelf.index.conn.execute("UPDATE media_file SET enriched_at = enriched_at - 3600")
        shelf.index.conn.commit()
        held = first.stat()
        first.write_bytes(b"y" * held.st_size)
        os.utime(first, ns=(held.st_atime_ns, held.st_mtime_ns))

    try:
        with pytest.raises(AppConflict) as refused:
            _keep(same_id, shelf, _PLAIN, seen)
    finally:
        first.chmod(0o644)

    assert refused.value.code == RefusalCode.LIBRARY_KEPT_VIDEO_UNSOUND
    assert refused.value.params == {"file": f"Saison 01/{first.name}"}
    assert (shelf.root / _UNCUT).is_dir() and shelf.journal() == []
