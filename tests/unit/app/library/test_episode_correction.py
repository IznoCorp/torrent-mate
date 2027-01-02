"""An episode file renamed as the episode it is, and put back: the table of ``episode_correction``, line by line.

Temporary folders, a temporary index, the real ``app.db`` and ``acquire.db`` in a temporary directory, a fake Plex.
"""

from __future__ import annotations

import builtins
import ctypes
import errno
import io
import os
import shutil
import sqlite3
import subprocess
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.acquire.delete_authority import build_delete_authority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.errors import AppConflict, AppForbidden, AppInternalError, AppNotFound, RefusalCode
from personalscraper.app.library import episode_moves
from personalscraper.app.library.episode_correction import (
    CorrectionBlock,
    CorrectionDone,
    CorrectionPreview,
    CorrectionState,
    CorrectionView,
    EpisodeCorrections,
    EpisodeTarget,
)
from personalscraper.app.library.off_catalogue import OffCatalogue
from personalscraper.app.store.store import AppStore
from personalscraper.conf import ids as CID
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import FiledRecords
from personalscraper.core.identity import MediaRef
from personalscraper.dispatch import _item
from personalscraper.dispatch.disk_scanner import DiskStatus
from personalscraper.dispatch.dispatcher import Dispatcher
from personalscraper.dispatch.media_index import MediaIndex
from personalscraper.indexer.db import indexer_lock
from personalscraper.indexer.destructive_journal import AppDestructionJournal, read_page
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.lock import library_folder_lock
from personalscraper.written_files import WrittenFiles, media_named_by
from tests.unit.app.library.test_delete_media import Shelf, _sandboxed, shelf
from tests.unit.app.library.world import catalogued

__all__ = ["shelf"]

_SHOW = "series/Orbit (2020)"
_AIRED = date(2020, 1, 1)
_NFO = (
    "<episodedetails><title>Wrong</title><season>1</season><episode>12</episode>"
    "<uniqueid type='tvdb'>999</uniqueid><plot>Of another episode</plot>"
    "<fileinfo><streamdetails><video><codec>hevc</codec></video></streamdetails></fileinfo></episodedetails>"
)


@dataclass
class Desk:
    """What one test touches."""

    shelf: Shelf
    queue: OffCatalogue
    corrections: EpisodeCorrections
    store: AppStore
    acquire_db: Path
    torrents: list[TorrentItem] = field(default_factory=list)
    client_down: bool = False
    said: list[int] = field(default_factory=list)

    def file(self, item: int, season: int, first: int, name: str, *, last: int | None = None, folder: str) -> int:
        """Write one episode file on the disk and in the index.

        Args:
            item: Its show.
            season: Its season.
            first: Its first number.
            name: Its name.
            last: Its last number, for a file of several.
            folder: Its directory below the disk's root.

        Returns:
            Its ``media_file.id``.
        """
        index = self.shelf.index
        index.episodes(item, season, [first], folder=folder)
        [file_id] = index.conn.execute("SELECT MAX(id) FROM media_file").fetchone()
        index.conn.execute("UPDATE media_file SET filename = ? WHERE id = ?", (name, file_id))
        if last is not None:
            [season_id] = index.conn.execute(
                "SELECT id FROM season WHERE item_id = ? AND number = ?", (item, season)
            ).fetchone()
            end = index.conn.execute(
                "INSERT INTO episode(season_id, number) VALUES (?, ?)", (season_id, last)
            ).lastrowid
            index.conn.execute(
                "UPDATE media_release SET episode_end_id = ? WHERE id ="
                " (SELECT release_id FROM media_file WHERE id = ?)",
                (end, file_id),
            )
        directory = self.shelf.root / folder
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_bytes(b"x")
        return int(file_id)

    def tree(self) -> set[str]:
        """Every file of the disk, below its root.

        Returns:
            Their paths.
        """
        return {str(one.relative_to(self.shelf.root)) for one in self.shelf.root.rglob("*") if one.is_file()}

    def indexed(self, file_id: int) -> tuple[str, str, int, int]:
        """Where the index says a file is, and what it says it holds.

        Args:
            file_id: The file.

        Returns:
            Its directory, its name, its season and its first number.
        """
        row = self.shelf.index.conn.execute(
            "SELECT p.rel_path, f.filename, s.number, e.number FROM media_file f JOIN path p ON p.id = f.path_id"
            " JOIN media_release r ON r.id = f.release_id JOIN episode e ON e.id = r.episode_id"
            " JOIN season s ON s.id = e.season_id WHERE f.id = ?",
            (file_id,),
        ).fetchone()
        return (str(row[0]), str(row[1]), int(row[2]), int(row[3]))

    def waiting(self) -> list[tuple[str, int, int, int]]:
        """The queue.

        Returns:
            Each file's show, season, first and last number.
        """
        return [
            (show.title, one.file.season, one.file.first, one.file.last)
            for show in self.queue.read(self.shelf.actor).shows
            for one in show.files
        ]

    def preview(self, file_id: int, target: EpisodeTarget) -> CorrectionPreview:
        """What a correction would do.

        Args:
            file_id: The file.
            target: What it is.

        Returns:
            The preview.
        """
        return self.corrections.preview(self.shelf.actor, file_id, target)

    def seen(self, correction_id: int) -> str:
        """What the page shows of a correction.

        Args:
            correction_id: The correction.

        Returns:
            Its ``seen``; empty when it stands no more.
        """
        one = self.store.corrections.correction(correction_id)
        return "" if one is None else one.seen

    def undo(self, correction_id: int, *, wait_s: float = 5) -> CorrectionDone:
        """Undo a correction as the page that shows it does.

        Args:
            correction_id: The correction.
            wait_s: How long a held folder is waited for.

        Returns:
            What was put back.
        """
        return self.corrections.undo(self.shelf.actor, correction_id, seen=self.seen(correction_id), wait_s=wait_s)

    def dismiss(self, correction_id: int, *, wait_s: float = 5) -> None:
        """Close a correction as the page that shows it does.

        Args:
            correction_id: The correction.
            wait_s: How long a held folder is waited for.
        """
        self.corrections.dismiss(self.shelf.actor, correction_id, seen=self.seen(correction_id), wait_s=wait_s)


@pytest.fixture
def desk(shelf: Shelf, tmp_path: Path) -> Iterator[Desk]:
    """The queue and the corrections over the shelf.

    Args:
        shelf: The shelf.
        tmp_path: The temporary directory.

    Yields:
        The desk; its store is closed after the test.
    """
    store = AppStore(tmp_path / "app.db")
    acquire_db = tmp_path / "acquire.db"

    @contextmanager
    def records() -> Iterator[FiledRecords]:
        """The seeding records, as the composition opens them."""
        opened = build_acquire_store(AcquireConfig(db_path=acquire_db))
        try:
            yield opened.seed
        finally:
            opened.close()

    def torrents() -> Sequence[TorrentItem]:
        """The client's torrents, or its silence."""
        if made.client_down:
            raise ConnectionError("client down")
        return made.torrents

    index = LibraryIndex(shelf.index.path)
    queue = OffCatalogue(index=index, view=shelf.view, store=store, bus=shelf.bus)
    corrections = EpisodeCorrections(
        queue=queue,
        index=index,
        index_db=shelf.index.path,
        store=store,
        deletion=shelf.deletion,
        journal=AppDestructionJournal(tmp_path / "app.db"),
        records=records,
        torrents=torrents,
        bus=shelf.bus,
        written=WrittenFiles(tmp_path / "app.db"),
        min_free_gb=0,
    )
    made = Desk(shelf, queue, corrections, store, acquire_db)
    shelf.bus.subscribe(LibraryEpisodesCorrected, lambda event: made.said.append(event.files))
    yield made
    store.close()


@pytest.fixture
def orbit(desk: Desk) -> int:
    """« Orbit »: ten catalogued episodes of season 1, two specials, and episode 12 the catalogue does not know.

    Args:
        desk: The desk.

    Returns:
        The file of episode 12, with a subtitle, a thumbnail and an NFO.
    """
    item = desk.shelf.index.item("Orbit", kind="show", year=2020, tvdb="501")
    desk.shelf.index.attribute(item, "dispatch_path", str(desk.shelf.root / _SHOW))
    catalogue = CatalogueStore(desk.acquire_db)
    catalogued(catalogue, "tvdb", "501", {0: [_AIRED] * 2, 1: [_AIRED] * 10})
    catalogue.close()
    desk.file(item, 1, 1, "S01E01 - S1E1.mkv", folder=f"{_SHOW}/Saison 01")
    file_id = desk.file(item, 1, 12, "S01E12 - Wrong.mkv", folder=f"{_SHOW}/Saison 01")
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12 - Wrong.fr.srt").write_text("subtitle")
    (season / "S01E12 - Wrong-thumb.jpg").write_bytes(b"thumb")
    (season / "S01E12 - Wrong.nfo").write_text(_NFO, encoding="utf-8")
    return file_id


def _refusal(act: Callable[[], object]) -> tuple[RefusalCode | None, object]:
    """Run an act that is refused.

    Args:
        act: The act.

    Returns:
        The refusal's code and its reason.
    """
    with pytest.raises(AppConflict) as refused:
        act()
    return refused.value.code, refused.value.params.get("reason")


def _standing(view: CorrectionView) -> tuple[str, str | None, bool]:
    """Where a correction stands, as a person is told it.

    Args:
        view: The correction.

    Returns:
        Its state, why it cannot be undone, and whether it can be closed.
    """
    return view.state.value, None if view.block is None else view.block.value, view.closable


# --- 1 and 5. to check, then corrected, then undone


def test_another_number_renames_the_video_and_everything_of_its_own(desk: Desk, orbit: int) -> None:
    """The preview names every file, the act does that very thing, the index, the NFO and the journal follow."""
    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))

    assert preview.block is None and preview.episodes == ("S1E5",)
    assert preview.renames == (
        ("S01E12 - Wrong.mkv", "S01E05 - S1E5.mkv"),
        ("S01E12 - Wrong-thumb.jpg", "S01E05 - S1E5-thumb.jpg"),
        ("S01E12 - Wrong.fr.srt", "S01E05 - S1E5.fr.srt"),
        ("S01E12 - Wrong.nfo", "S01E05 - S1E5.nfo"),
    )
    before = desk.tree()
    assert "series/Orbit (2020)/Saison 01/S01E12 - Wrong.mkv" in before, "a preview touches nothing"

    done = desk.corrections.correct(desk.shelf.actor, orbit, EpisodeTarget(1, 5, 5), seen=preview.seen)

    season = f"{_SHOW}/Saison 01"
    assert (done.name, done.files) == ("S01E05 - S1E5.mkv", 4)
    assert desk.tree() == {f"{season}/S01E01 - S1E1.mkv", *(f"{season}/{after}" for _, after in preview.renames)}
    assert desk.indexed(orbit) == (season, "S01E05 - S1E5.mkv", 1, 5)
    assert desk.waiting() == []
    nfo = ET.parse(desk.shelf.root / season / "S01E05 - S1E5.nfo").getroot()
    assert [nfo.findtext(tag) for tag in ("title", "showtitle", "season", "episode")] == ["S1E5", "Orbit", "1", "5"]
    assert nfo.findtext("fileinfo/streamdetails/video/codec") == "hevc"
    assert nfo.find("uniqueid[@type='tvdb']") is None and "Of another episode" not in (nfo.findtext("plot") or "")
    ops = desk.shelf.journal()
    assert [op for op, _, _ in ops].count("move") == 5, "the intent, then each file"
    assert {actor for _, _, actor in ops} == {"web:owner"}
    assert ("refresh", str(desk.shelf.root / season)) in desk.shelf.plex.calls


def test_an_undo_puts_every_file_and_the_nfo_back(desk: Desk, orbit: int) -> None:
    """The names, the NFO's very text and the index are what they were; the file waits again."""
    before = desk.tree()
    target = EpisodeTarget(0, 2, 2)
    done = desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)
    assert (desk.shelf.root / _SHOW / "Saison 00" / "S00E02 - S0E2.mkv").is_file()
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert (view.before, view.after) == ("S01E12 - Wrong.mkv", "S00E02 - S0E2.mkv")
    assert _standing(view) == ("corrected", None, False)

    desk.undo(done.id)

    assert desk.tree() == before
    assert (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.nfo").read_text(encoding="utf-8") == _NFO
    assert not (desk.shelf.root / _SHOW / "Saison 00").exists(), "the season it made is not left empty"
    assert desk.indexed(orbit) == (f"{_SHOW}/Saison 01", "S01E12 - Wrong.mkv", 1, 12)
    assert desk.waiting() == [("Orbit", 1, 12, 12)]
    assert desk.corrections.lately(desk.shelf.actor) == ()
    with pytest.raises(AppNotFound):
        desk.undo(done.id)


def test_a_file_of_several_episodes_keeps_them_all(desk: Desk, orbit: int) -> None:
    """« E11-E12 » said to be « E03-E04 »: one name for both, one NFO root for each."""
    [item] = desk.shelf.index.conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    double = desk.file(item, 1, 13, "S01E13-E14 - Double.mkv", last=14, folder=f"{_SHOW}/Saison 01")
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E13-E14 - Double.nfo").write_text(_NFO, encoding="utf-8")
    target = EpisodeTarget(1, 3, 4)

    desk.corrections.correct(desk.shelf.actor, double, target, seen=desk.preview(double, target).seen)

    text = (season / "S01E03-E04 - S1E3.nfo").read_text(encoding="utf-8")
    assert text.count("<episodedetails>") == 2 and "<episode>4</episode>" in text
    assert desk.waiting() == [("Orbit", 1, 12, 12)]


def test_a_companion_of_another_video_is_left_alone(desk: Desk, orbit: int) -> None:
    """« S01E12 - Wrong.bis.mkv » and its subtitle are not the companions of « S01E12 - Wrong.mkv »."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12 - Wrong.bis.mkv").write_bytes(b"y")
    (season / "S01E12 - Wrong.bis.fr.srt").write_text("other")

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))

    assert not any("bis" in before for before, _ in preview.renames)


def test_the_seeding_records_follow_the_file(desk: Desk, orbit: int) -> None:
    """What is recorded at the file's path is found at its new one, or a deletion would believe it owes nothing."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    build_acquire_store(AcquireConfig(db_path=desk.acquire_db)).seed  # noqa: B018 — opens and migrates the store
    with sqlite3.connect(desk.acquire_db) as conn:
        conn.execute(
            "INSERT INTO seed_obligation (info_hash, source_tracker, min_seed_time_s, min_ratio, added_at,"
            " dispatched_path) VALUES ('ab', 't', 1, 1.0, 1, ?)",
            (str(season / "S01E12 - Wrong.mkv"),),
        )
    target = EpisodeTarget(1, 5, 5)

    desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)

    with sqlite3.connect(desk.acquire_db) as conn:
        [path] = conn.execute("SELECT dispatched_path FROM seed_obligation").fetchone()
    assert path == str(season / "S01E05 - S1E5.mkv")


# --- 2. refused: nothing is touched


def test_an_episode_the_catalogue_lacks_is_no_correction(desk: Desk, orbit: int) -> None:
    """The way out of a number the catalogue lacks is « it is right », never a name of our own."""
    assert desk.preview(orbit, EpisodeTarget(1, 11, 11)).block is CorrectionBlock.UNKNOWN_EPISODE


def test_an_episode_the_library_holds_is_never_taken(desk: Desk, orbit: int) -> None:
    """Held by the index, or by a file of the disk no scan has read yet: refused, and nothing moved."""
    before = desk.tree()

    assert desk.preview(orbit, EpisodeTarget(1, 1, 1)).block is CorrectionBlock.EPISODE_HELD
    (desk.shelf.root / _SHOW / "Saison 01" / "s01e07.mp4").write_bytes(b"new")
    assert desk.preview(orbit, EpisodeTarget(1, 7, 7)).block is CorrectionBlock.EPISODE_HELD
    assert desk.tree() == before | {f"{_SHOW}/Saison 01/s01e07.mp4"}


def test_a_name_somebody_bears_is_never_overwritten(desk: Desk, orbit: int) -> None:
    """A subtitle already under the new name, in another letter case, refuses the whole correction."""
    left = desk.shelf.root / _SHOW / "Saison 01" / "s01e05 - s1e5.FR.srt"
    left.write_text("somebody's")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block is CorrectionBlock.NAME_TAKEN
    assert left.read_text() == "somebody's"


def test_a_name_taken_between_two_renames_puts_everything_back(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The names are looked for again right before each rename: what came meanwhile is kept, and so is the rest."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    late = desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.nfo"
    real = os.rename
    renamed: list[str] = []

    def rename(old: Path, new: Path) -> None:
        """Rename, a stranger writing the last name after the first."""
        real(old, new)
        renamed.append(Path(new).name)
        if len(renamed) == 1:
            late.write_text("a stranger's")

    monkeypatch.setattr(episode_moves, "_renamex", None)
    monkeypatch.setattr(episode_moves.os, "rename", rename)

    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "name_taken")
    assert desk.tree() == before | {f"{_SHOW}/Saison 01/S01E05 - S1E5.nfo"}
    assert late.read_text() == "a stranger's"
    assert desk.corrections.lately(desk.shelf.actor) == ()
    assert desk.shelf.journal_details()[-1].startswith("failed: ")


def test_an_index_that_refuses_puts_everything_back(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The files, the NFO and the index say the same again, and the seeding records never moved."""
    before = desk.tree()
    target = EpisodeTarget(0, 1, 1)
    seen = desk.preview(orbit, target).seen

    def refuse(*_args: object, **_kwargs: object) -> int:
        """An index that is locked for good."""
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)

    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "failed")
    assert desk.tree() == before
    assert (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.nfo").read_text(encoding="utf-8") == _NFO
    assert not (desk.shelf.root / _SHOW / "Saison 00").exists()


def test_a_file_changed_since_the_preview_is_not_renamed(desk: Desk, orbit: int) -> None:
    """A companion that came after the names were shown: what was confirmed is no longer what would be done."""
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.en.srt").write_text("new")

    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused == (RefusalCode.LIBRARY_FOLDERS_CHANGED, None)


def test_a_folder_somebody_holds_refuses_the_act(desk: Desk, orbit: int) -> None:
    """A dispatch into the show's folder: ``library.locked``, which the caller queues; nothing moved."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen

    with library_folder_lock(desk.shelf.root / _SHOW, desk.shelf.data_dir, timeout=0):
        refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen, wait_s=0))

    assert refused[0] is RefusalCode.LIBRARY_LOCKED
    assert desk.tree() == before


def _torrent(content: str, *, save: str = "") -> TorrentItem:
    """A torrent of the client.

    Args:
        content: Where its content is.
        save: Its save directory.

    Returns:
        It.
    """
    return TorrentItem(
        hash="ab", name="x", size_bytes=1, progress=1.0, state="uploading", content_path=content, save_path=save
    )


def test_a_file_a_torrent_seeds_from_is_never_renamed(desk: Desk, orbit: int) -> None:
    """Its content over the file refuses, as one that does not say where, or a silent client; elsewhere it does not."""
    target = EpisodeTarget(1, 5, 5)
    show = desk.shelf.root / _SHOW
    desk.torrents = [_torrent("/downloads/elsewhere")]
    seen = desk.preview(orbit, target).seen
    assert seen

    desk.torrents = [_torrent(str(show))]
    assert desk.preview(orbit, target).block is CorrectionBlock.SEEDING
    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))
    assert refused == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "seeding")

    desk.torrents = [_torrent("")]
    assert desk.preview(orbit, target).block is CorrectionBlock.SEEDING_UNKNOWN
    desk.torrents = [_torrent("", save="/downloads")]
    assert desk.preview(orbit, target).block is None
    desk.client_down = True
    assert desk.preview(orbit, target).block is CorrectionBlock.SEEDING_UNKNOWN
    assert (show / "Saison 01" / "S01E12 - Wrong.mkv").is_file()


def test_an_undo_refuses_what_changed_since(desk: Desk, orbit: int) -> None:
    """The old name taken, then the file replaced: each is said, and nothing is overwritten."""
    target = EpisodeTarget(1, 5, 5)
    done = desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12 - Wrong.mkv").write_bytes(b"another")

    assert _refusal(lambda: desk.undo(done.id))[1] == "name_taken"
    assert (season / "S01E12 - Wrong.mkv").read_bytes() == b"another"

    (season / "S01E05 - S1E5.mkv").write_bytes(b"replaced since")
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert view.block is CorrectionBlock.REPLACED


def test_a_link_is_never_followed(desk: Desk, orbit: int) -> None:
    """A season that is a link leads to files that are not this disk's."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    elsewhere = desk.shelf.data_dir / "elsewhere"
    os.rename(season, elsewhere)
    season.symlink_to(elsewhere)

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block is CorrectionBlock.UNREADABLE


def test_a_disk_that_is_not_mounted_is_said(desk: Desk, orbit: int) -> None:
    """The file is still listed, and its correction waits for the disk."""
    desk.shelf.index.mount(1, None)

    assert desk.waiting() == [("Orbit", 1, 12, 12)]
    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block is CorrectionBlock.DISK_UNREACHABLE


def test_a_row_long_gone_does_not_hold_the_new_name(desk: Desk, orbit: int) -> None:
    """The tombstone of a file deleted under the name to take leaves it to the file renamed."""
    [path_id] = desk.shelf.index.conn.execute("SELECT path_id FROM media_file WHERE id = ?", (orbit,)).fetchone()
    [release] = desk.shelf.index.conn.execute("SELECT MIN(release_id) FROM media_file").fetchone()
    desk.shelf.index._file(release, path_id, "S01E05 - S1E5.mkv", True)
    target = EpisodeTarget(1, 5, 5)

    desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)

    assert desk.indexed(orbit)[1:] == ("S01E05 - S1E5.mkv", 1, 5)


def test_an_account_without_the_right_reads_and_renames_nothing(desk: Desk, orbit: int) -> None:
    """The queue, the preview and the acts ask ``library.rescrape``."""
    nobody = replace(desk.shelf.actor, role_kind=RoleKind.ORDINARY, role_rights=frozenset())

    with pytest.raises(AppForbidden):
        desk.queue.read(nobody)
    with pytest.raises(AppForbidden):
        desk.corrections.correct(nobody, orbit, EpisodeTarget(1, 5, 5), seen="")


# --- 8. stopped: the process, or the disk, went in the middle


class _Cut(BaseException):
    """The process is gone: nothing that would put anything back runs."""


def _cut(patch: pytest.MonkeyPatch, *, after: int) -> None:
    """Stop the process at a rename, as a kill or a power cut does.

    Args:
        patch: The patcher, undone when the process starts again.
        after: How many renames are done before.
    """
    real = os.rename
    calls: list[int] = []

    def rename(old: Path, new: Path) -> None:
        """Rename, until the cut."""
        if len(calls) == after:
            raise _Cut
        calls.append(1)
        real(old, new)

    patch.setattr(episode_moves, "_renamex", None)
    patch.setattr(episode_moves.os, "rename", rename)
    patch.setattr(episode_moves, "_put_back", _gone)


def _gone(*_args: object, **_named: object) -> NoReturn:
    """What a process that is gone does."""
    raise _Cut


def _corrected(desk: Desk, file_id: int) -> CorrectionDone:
    """Say the file is episode 5.

    Args:
        desk: The desk.
        file_id: The file.

    Returns:
        The correction.
    """
    target = EpisodeTarget(1, 5, 5)
    return desk.corrections.correct(desk.shelf.actor, file_id, target, seen=desk.preview(file_id, target).seen)


def _is_as_before(desk: Desk, file_id: int, before: set[str]) -> None:
    """Hold the disk, the NFO, the index and the queue to what they were before the correction.

    Args:
        desk: The desk.
        file_id: The file.
        before: The tree then.
    """
    assert desk.tree() == before
    assert (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.nfo").read_text(encoding="utf-8") == _NFO
    assert desk.indexed(file_id) == (f"{_SHOW}/Saison 01", "S01E12 - Wrong.mkv", 1, 12)
    assert desk.waiting() == [("Orbit", 1, 12, 12)]
    assert desk.corrections.lately(desk.shelf.actor) == ()


@pytest.mark.parametrize("step", ["rename 0", "rename 1", "rename 2", "rename 3", "nfo"])
def test_an_undo_cut_anywhere_is_taken_up_to_its_end(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """Whatever was back already: listed as stopped, never as a file that changed, and finished by the next undo."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    with monkeypatch.context() as cut:
        if step == "nfo":
            cut.setattr(episode_moves, "atomic_write_text", _gone)
        _cut(cut, after=int(step[-1]) if step.startswith("rename") else 9)
        with pytest.raises(_Cut):
            desk.undo(done.id)

    [stopped] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(stopped) == ("stopped", None, False)
    desk.undo(done.id)

    _is_as_before(desk, orbit, before)


def test_an_undo_the_disk_fails_is_listed_and_finished_once_it_answers(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two files back, then a disk that refuses everything, the way back included."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    real = os.rename
    calls: list[int] = []

    def rename(old: Path, new: Path) -> None:
        """Two renames, then a disk that refuses every other."""
        calls.append(1)
        if len(calls) > 2:
            raise OSError("I/O error")
        real(old, new)

    with monkeypatch.context() as broken:
        broken.setattr(episode_moves, "_renamex", None)
        broken.setattr(episode_moves.os, "rename", rename)
        with pytest.raises(AppInternalError):
            desk.undo(done.id)
    [stopped] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(stopped) == ("stopped", None, False)

    desk.undo(done.id)

    _is_as_before(desk, orbit, before)


def test_an_undo_wholly_put_back_leaves_the_correction_whole(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index refuses: every file is where the correction left it, which is whole again."""
    done = _corrected(desk, orbit)
    after = desk.tree()

    def refuse(*_args: object, **_kwargs: object) -> int:
        """An index that is locked."""
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as locked:
        locked.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)
        assert _refusal(lambda: desk.undo(done.id))[1] == "failed"

    assert desk.tree() == after
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(view) == ("corrected", None, False)


def test_what_could_not_be_put_back_is_said_and_its_undo_finishes(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk that fails for good in the middle: said broken, listed as stopped, and put back once it answers."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    real = os.rename
    calls: list[int] = []

    def rename(old: Path, new: Path) -> None:
        """One rename, then a disk that refuses every other."""
        calls.append(1)
        if len(calls) > 1:
            raise OSError("I/O error")
        real(old, new)

    with monkeypatch.context() as broken:
        broken.setattr(episode_moves, "_renamex", None)
        broken.setattr(episode_moves.os, "rename", rename)
        with pytest.raises(AppInternalError):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
    [stopped] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(stopped) == ("stopped", None, False)

    assert desk.undo(stopped.id).files == 1

    assert desk.tree() == before


def _scanned(desk: Desk, orbit: int, *, size: int | None = None) -> None:
    """What a full scan writes of a correction cut after its first rename: a second row, the first one missed.

    Args:
        desk: The desk.
        orbit: The file's row.
        size: What the first row says of its size, when it is another file's.
    """
    conn = desk.shelf.index.conn
    stat = os.stat(desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.mkv")
    [item] = conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    desk.shelf.index.episodes(item, 1, [5], folder=f"{_SHOW}/Saison 01")
    [made] = conn.execute("SELECT MAX(id) FROM media_file").fetchone()
    conn.execute(
        "UPDATE media_file SET filename = 'S01E05 - S1E5.mkv', size_bytes = ?, mtime_ns = ? WHERE id = ?",
        (stat.st_size, stat.st_mtime_ns, made),
    )
    conn.execute(
        "UPDATE media_file SET size_bytes = ?, mtime_ns = ?, miss_strikes = 1 WHERE id = ?",
        (stat.st_size if size is None else size, stat.st_mtime_ns, orbit),
    )


def test_a_correction_cut_then_scanned_is_undone(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The scan's second row for the very same file does not stand in the way: one row is left, at the old name."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    with monkeypatch.context() as cut:
        _cut(cut, after=1)
        with pytest.raises(_Cut):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
    assert desk.preview(orbit, target).block == "stopped", "it sends to the undo, never to a scan"
    _scanned(desk, orbit)
    [stopped] = desk.corrections.lately(desk.shelf.actor)

    desk.undo(stopped.id)

    _is_as_before(desk, orbit, before)
    rows = desk.shelf.index.conn.execute(
        "SELECT id, miss_strikes FROM media_file WHERE filename <> 'S01E01 - S1E1.mkv' AND deleted_at IS NULL"
    ).fetchall()
    assert [tuple(row) for row in rows] == [(orbit, 0)]


def test_the_row_of_another_file_is_never_taken_over(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """A live row at the old name that is not this file's: refused, and its row stays."""
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    with monkeypatch.context() as cut:
        _cut(cut, after=1)
        with pytest.raises(_Cut):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
    _scanned(desk, orbit, size=77)
    after = desk.tree()
    [stopped] = desk.corrections.lately(desk.shelf.actor)

    assert _refusal(lambda: desk.undo(stopped.id))[1] == "failed"

    assert desk.tree() == after
    assert desk.indexed(orbit)[1] == "S01E12 - Wrong.mkv"


def test_a_stopped_correction_is_listed_whatever_its_age(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whole one leaves the list after its thirty days; one stopped in the middle stays until it is undone."""
    done = _corrected(desk, orbit)
    with monkeypatch.context() as later:
        later.setattr(desk.corrections, "_clock", lambda: time.time() + 40 * 24 * 3600.0)
        assert desk.corrections.lately(desk.shelf.actor) == ()
        with pytest.raises(AppNotFound):
            desk.undo(done.id)
    with monkeypatch.context() as cut:
        _cut(cut, after=1)
        with pytest.raises(_Cut):
            desk.undo(done.id)
    monkeypatch.setattr(desk.corrections, "_clock", lambda: time.time() + 40 * 24 * 3600.0)

    [stopped] = desk.corrections.lately(desk.shelf.actor)

    assert (stopped.id, stopped.state) == (done.id, "stopped")


# --- what an undo and a preview look at besides


def test_a_companion_that_came_since_follows_the_undo(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """A subtitle fetched for the corrected file is still its own once it is back, a cut in the middle included."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E05 - S1E5.en.srt").write_text("english")

    with monkeypatch.context() as cut:
        _cut(cut, after=1)
        with pytest.raises(_Cut):
            desk.undo(done.id)
    desk.undo(done.id)

    _is_as_before(desk, orbit, before | {f"{_SHOW}/Saison 01/S01E12 - Wrong.en.srt"})


def test_an_undo_never_doubles_an_episode_that_came_since(desk: Desk, orbit: int) -> None:
    """The old number has a file of its own now, under another name: refused, and nothing moved."""
    done = _corrected(desk, orbit)
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - The real one.mkv").write_bytes(b"real")
    after = desk.tree()

    [view] = desk.corrections.lately(desk.shelf.actor)
    assert view.block is CorrectionBlock.EPISODE_HELD
    assert _refusal(lambda: desk.undo(done.id))[1] == "episode_held"
    assert desk.tree() == after


@pytest.mark.parametrize("exclusive", [True, False])
def test_a_name_born_after_the_last_look_is_not_overwritten(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, exclusive: bool
) -> None:
    """The disk itself refuses the name where it can; elsewhere the look right before the rename does."""
    if exclusive and episode_moves._renamex is None:
        pytest.skip("this system has no exclusive rename")
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    late = desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.mkv"
    looked = episode_moves.bearer_of
    if not exclusive:
        monkeypatch.setattr(episode_moves, "_renamex", None)

    def look(place: Path, *, but: Path | None = None) -> str | None:
        """Say the name is free, then lose the race; without the disk's refusal the look comes after the birth."""
        born = looked(place, but=but)
        late.write_bytes(b"born")
        return born if exclusive else looked(place, but=but)

    monkeypatch.setattr(episode_moves, "bearer_of", look)

    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused[1] == "name_taken"
    assert late.read_bytes() == b"born"
    assert desk.tree() == before | {f"{_SHOW}/Saison 01/S01E05 - S1E5.mkv"}


@pytest.mark.parametrize("code", [errno.ENOTSUP, errno.EINVAL, errno.EEXIST, errno.EIO])
def test_a_disk_without_the_exclusive_rename_is_looked_at_instead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    """NTFS and exFAT refuse the exclusive form: the name just looked for is taken; any other refusal is one."""
    source, dest = tmp_path / "a", tmp_path / "b"
    source.write_bytes(b"x")

    def refuse(_old: bytes, _new: bytes, _flag: int) -> int:
        """The system's rename, refusing."""
        ctypes.set_errno(code)
        return -1

    monkeypatch.setattr(episode_moves, "_renamex", refuse)
    if code in (errno.ENOTSUP, errno.EINVAL):
        episode_moves._rename(source, dest)
        assert (source.exists(), dest.read_bytes()) == (False, b"x")
        source.write_bytes(b"other")
        with pytest.raises(episode_moves.NameTaken):
            episode_moves._rename(source, dest)
        assert dest.read_bytes() == b"x"
        return
    with pytest.raises(episode_moves.NameTaken if code == errno.EEXIST else OSError):
        episode_moves._rename(source, dest)
    assert (source.read_bytes(), dest.exists()) == (b"x", False)


def test_a_scan_of_the_library_holds_the_correction_back(desk: Desk, orbit: int) -> None:
    """The index has one writer: the act waits its turn rather than leave the scan a row of a name that is gone."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen

    with indexer_lock(desk.shelf.index.path):
        refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen, wait_s=0))

    assert refused[0] is RefusalCode.LIBRARY_LOCKED
    assert desk.tree() == before
    assert desk.corrections.lately(desk.shelf.actor) == ()


def test_a_folder_that_names_another_show_is_left_alone(desk: Desk, orbit: int) -> None:
    """Its own NFO says it is not the show the index files it under: nothing is written into it."""
    (desk.shelf.root / _SHOW / "tvshow.nfo").write_text(
        "<tvshow><title>Lantern</title><uniqueid type='tvdb' default='true'>909</uniqueid></tvshow>"
    )

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block == "other_medium"


def test_an_nfo_in_capitals_is_rewritten_too(desk: Desk, orbit: int) -> None:
    """« .NFO » is an NFO: left as it was, it would say the other episode."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    os.rename(season / "S01E12 - Wrong.nfo", season / "moving")
    os.rename(season / "moving", season / "S01E12 - Wrong.NFO")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).rewrites_nfo
    done = _corrected(desk, orbit)
    assert "<episode>5</episode>" in (season / "S01E05 - S1E5.NFO").read_text(encoding="utf-8")

    desk.undo(done.id)
    assert (season / "S01E12 - Wrong.NFO").read_text(encoding="utf-8") == _NFO


def test_companions_under_another_name_go_with_their_episode(desk: Desk, orbit: int) -> None:
    """Named after the episode alone, or after its title: taken along, and put back under their own names."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12.srt").write_text("plain")
    (season / "Orbit S01E12 Wrong.en.srt").write_text("english")
    (season / "S01E12 - Other.de.srt").write_text("of another title")
    (season / "S01E12.nfo").write_text(_NFO, encoding="utf-8")
    before = desk.tree()

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))
    assert ("S01E12.srt", "S01E05 - S1E5.srt") in preview.renames
    assert ("Orbit S01E12 Wrong.en.srt", "S01E05 - S1E5.en.srt") in preview.renames
    assert preview.left == ("S01E12 - Other.de.srt", "S01E12.nfo"), "another title, or a second NFO: said, and stays"
    done = _corrected(desk, orbit)
    assert (season / "S01E12.nfo").is_file()
    desk.undo(done.id)

    _is_as_before(desk, orbit, before)


def test_a_companion_two_videos_may_claim_is_said_and_stays(desk: Desk, orbit: int) -> None:
    """Two videos of episode 12: whose « S01E12.srt » is cannot be told."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12 - Other cut.mkv").write_bytes(b"cut")
    (season / "S01E12.srt").write_text("plain")

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))

    assert preview.left == ("S01E12.srt",)
    assert "S01E12.srt" not in {before for before, _ in preview.renames}


@pytest.mark.parametrize("silent", [False, True])
def test_the_old_nfo_is_kept_until_it_is_seen_back(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, silent: bool
) -> None:
    """A correction that fails, then an NFO that cannot be written back, or was not: its text is not dropped."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    real = episode_moves.atomic_write_text

    def write(path: Path, text: str) -> None:
        """Write the new NFO; the old one is refused, or lost without a word."""
        if text != _NFO:
            real(path, text)
        elif not silent:
            raise OSError("I/O error")

    def refuse(*_args: object, **_kwargs: object) -> int:
        """An index that is locked."""
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as broken:
        broken.setattr(episode_moves, "atomic_write_text", write)
        broken.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)
        with pytest.raises(AppInternalError):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
    [stopped] = desk.corrections.lately(desk.shelf.actor)

    desk.undo(stopped.id)

    _is_as_before(desk, orbit, before)


def test_a_name_the_disk_cannot_hold_is_refused_at_the_preview(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit is counted in bytes, the longest companion's tail included."""
    stem = "S01E05 - " + "é" * 120
    monkeypatch.setattr("personalscraper.app.library.episode_correction.episode_file_stem", lambda *_args: stem)

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block == "name_too_long"


# --- a disk that spells names its own way (HFS+ lists every name decomposed)

_ACCENTED = "Été à l'île"


def _decomposed(text: str) -> str:
    """The spelling HFS+ lists a name in.

    Args:
        text: The name.

    Returns:
        It, decomposed.
    """
    return unicodedata.normalize("NFD", text)


def _decomposing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every file call go through a volume that keeps names decomposed and finds them in any spelling.

    A file system that tells the two spellings apart (Linux's) then answers as HFS+ does.

    Args:
        monkeypatch: Pytest's patcher.
    """

    def spelled(value: object) -> object:
        """A path in the volume's spelling; anything else as it is."""
        return _decomposed(os.fspath(value)) if isinstance(value, (str, Path)) else value

    def through(real: Callable[..., Any]) -> Callable[..., Any]:
        """A call whose paths are spelled by the volume."""
        return lambda *args, **named: real(*map(spelled, args[:2]), *args[2:], **named)

    calls = ("stat", "lstat", "listdir", "scandir", "rename", "replace", "unlink", "mkdir", "rmdir", "open", "utime")
    for name in calls:
        monkeypatch.setattr(os, name, through(getattr(os, name)))
    for module in (io, builtins):
        monkeypatch.setattr(module, "open", through(module.open))


@pytest.fixture(params=["fake", "image"])
def hfs(desk: Desk, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[int]:
    """The show on a disk that keeps names decomposed, and an accented title for episode 5.

    Args:
        desk: The desk.
        monkeypatch: The patcher.
        request: Which disk: a fake one, everywhere, or a real HFS+ image, on a machine that makes them.

    Yields:
        The file of episode 12.
    """
    image = request.param == "image"
    volume = desk.shelf.root / "series"
    if image and shutil.which("hdiutil") is None:
        pytest.skip("this system makes no HFS+ image")
    if image:
        volume.mkdir()
        made = desk.shelf.data_dir / "volume.dmg"
        subprocess.run(["hdiutil", "create", "-quiet", "-size", "4m", "-fs", "HFS+", str(made)], check=True)
        subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(volume), str(made)], check=True)
    try:
        orbit: int = request.getfixturevalue("orbit")
        with sqlite3.connect(desk.acquire_db) as conn:
            conn.execute("UPDATE catalogue_episode SET title = ? WHERE season = 1 AND episode = 5", (_ACCENTED,))
        with monkeypatch.context() as spelling:
            if not image:
                spelling.setattr(episode_moves, "_renamex", None)
                _decomposing(spelling)
            yield orbit
    finally:
        if image:
            subprocess.run(["hdiutil", "detach", "-quiet", "-force", str(volume)], check=True)


def test_the_undo_knows_the_video_the_disk_spells_its_own_way(desk: Desk, hfs: int) -> None:
    """Corrected to an accented title: it is no rival of itself, its companions are its own, and it is undone."""
    before = desk.tree()
    done = _corrected(desk, hfs)
    names = os.listdir(desk.shelf.root / _SHOW / "Saison 01")
    [listed] = [name for name in names if name.startswith("S01E05") and name.endswith(".mkv")]
    assert desk.indexed(hfs)[1] == listed, "a scan would take another spelling for another file"
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(view) == ("corrected", None, False)

    assert desk.undo(done.id).files == 4

    _is_as_before(desk, hfs, before)


@pytest.mark.parametrize("undoing", [False, True])
def test_an_act_cut_on_such_a_disk_is_taken_up(
    desk: Desk, hfs: int, monkeypatch: pytest.MonkeyPatch, undoing: bool
) -> None:
    """The correction, or its undo, stopped after two renames."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    if undoing:
        _corrected(desk, hfs)
    seen = "" if undoing else desk.preview(hfs, target).seen
    with monkeypatch.context() as cut:
        _cut(cut, after=2)
        with pytest.raises(_Cut):
            if undoing:
                desk.undo(desk.corrections.lately(desk.shelf.actor)[0].id)
            else:
                desk.corrections.correct(desk.shelf.actor, hfs, target, seen=seen)
    [stopped] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(stopped) == ("stopped", None, False)

    desk.undo(stopped.id)

    _is_as_before(desk, hfs, before)


def test_names_are_compared_in_one_spelling(tmp_path: Path) -> None:
    """A folder listed decomposed, asked composed: the video is itself, its companions its own, its name its own."""
    video = tmp_path / f"S01E05 - {_ACCENTED}.mkv"
    for tail in (".mkv", ".fr.srt"):
        (tmp_path / _decomposed(f"S01E05 - {_ACCENTED}{tail}")).write_bytes(b"x")
    (tmp_path / "S01E05.srt").write_bytes(b"x")

    found = episode_moves.companions_of(video)

    assert found == [_decomposed(f"S01E05 - {_ACCENTED}.fr.srt")]
    assert episode_moves.strays_of(video, [f"S01E05 - {_ACCENTED}.fr.srt"]) == ({"S01E05.srt": ".srt"}, [])
    assert not episode_moves.bearer_of(video, but=video)
    assert episode_moves.bearer_of(video, but=tmp_path / "S01E05.srt")
    places = [PurePosixPath(_decomposed(f"S01E05 - {_ACCENTED}.nfo"))]
    assert episode_moves.nfo_of(PurePosixPath(video.name), places) == places[0]


# --- the former NFO, whatever became of the new one


def test_an_nfo_under_another_name_says_again_what_it_said(desk: Desk, orbit: int) -> None:
    """« S01E12.nfo » is the episode's NFO: corrected with it, and its text put back by the undo."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    os.rename(season / "S01E12 - Wrong.nfo", season / "S01E12.nfo")
    before = desk.tree()
    done = _corrected(desk, orbit)
    assert "<episode>5</episode>" in (season / "S01E05 - S1E5.nfo").read_text(encoding="utf-8")

    desk.undo(done.id)

    assert desk.tree() == before
    assert (season / "S01E12.nfo").read_text(encoding="utf-8") == _NFO


def test_an_nfo_gone_since_is_written_back(desk: Desk, orbit: int) -> None:
    """The corrected NFO was deleted: the undo writes the former one at its place."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.nfo").unlink()

    desk.undo(done.id)

    _is_as_before(desk, orbit, before)


def test_an_nfo_written_back_is_taken_away_when_the_undo_fails(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index refuses: everything is where the correction had it, without the NFO the undo had written."""
    done = _corrected(desk, orbit)
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E05 - S1E5.nfo").unlink()
    after = desk.tree()

    def refuse(*_args: object, **_kwargs: object) -> int:
        """An index that is locked."""
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as locked:
        locked.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)
        assert _refusal(lambda: desk.undo(done.id))[1] == "failed"
    assert desk.tree() == after

    (season / "S01E12 - Wrong.nfo").write_text("somebody's")
    assert _refusal(lambda: desk.undo(done.id))[1] == "name_taken"
    assert (season / "S01E12 - Wrong.nfo").read_text() == "somebody's"


# --- what a person finds again


def test_every_correction_of_the_thirty_days_keeps_its_undo(desk: Desk, orbit: int) -> None:
    """However many came after it, the first one is still listed, and can be undone."""
    done = _corrected(desk, orbit)
    first = desk.store.corrections.correction(done.id)
    assert first is not None
    for _ in range(45):
        desk.store.corrections.done(desk.store.corrections.begin(first), time.time())

    listed = desk.corrections.lately(desk.shelf.actor)

    assert len(listed) == 46
    assert (listed[-1].id, listed[-1].block) == (done.id, None)


# --- whose a file is


@pytest.mark.parametrize("suffix", ["divx", "ogm", "iso", "mk3d", "asf", "f4v", "rm", "mxf", "strm", "mkv.part", "txt"])
def test_only_a_known_kind_of_companion_goes_along(desk: Desk, orbit: int, suffix: str) -> None:
    """Another video of the number, whatever its extension, and a file of no known kind: named, and left alone."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    other = f"S01E12 - True.{suffix}"
    (season / other).write_bytes(b"another video")

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))
    assert other not in {before for before, _ in preview.renames}
    assert preview.left == (other,)
    _corrected(desk, orbit)

    assert (season / other).read_bytes() == b"another video"


@pytest.mark.parametrize("suffix", ["divx", "iso", "mkv.part"])
def test_a_video_of_the_very_name_under_any_extension_refuses(desk: Desk, orbit: int, suffix: str) -> None:
    """Whose the subtitles are cannot be told."""
    (desk.shelf.root / _SHOW / "Saison 01" / f"S01E12 - Wrong.{suffix}").write_bytes(b"another")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block == "shared_name"


def test_a_file_of_no_known_kind_under_the_very_name_is_said(desk: Desk, orbit: int) -> None:
    """« .txt » is no companion: it stays, and the preview says so."""
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.txt").write_text("notes")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).left == ("S01E12 - Wrong.txt",)


@pytest.mark.parametrize("name", ["S01E12-S01E13 - True.mkv", "S01E12E14 - True.mkv", "S01E11 & E13 - True.mkv"])
def test_a_video_whose_episodes_cannot_be_read_claims_its_number(desk: Desk, orbit: int, name: str) -> None:
    """It may be the one « S01E12.srt » goes with, and it may hold the episode a file is said to be."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / name).write_bytes(b"several")
    (season / "S01E12.srt").write_text("plain")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).left == ("S01E12.srt",)
    (season / name).rename(season / name.replace("E12", "E05").replace("E11", "E04"))
    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block == "episode_held"


def test_a_video_of_an_extension_the_pipeline_ignores_holds_its_episode(desk: Desk, orbit: int) -> None:
    """« S01E05.iso » is episode 5, whether a scan reads it or not."""
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - Five.iso").write_bytes(b"disc")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block == "episode_held"


def test_what_macos_writes_beside_a_file_is_no_video(desk: Desk, orbit: int) -> None:
    """« ._ » files hold attributes: they claim no subtitle, hold no episode, and are not renamed."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    for name in ("._S01E12 - Wrong.mkv", "._S01E12 - True.mkv", "._S01E05 - S1E5.mkv", "._S01E12 - Wrong.fr.srt"):
        (season / name).write_bytes(b"attributes")
    (season / "S01E12.srt").write_text("plain")

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))

    assert (preview.block, preview.left) == (None, ())
    assert ("S01E12.srt", "S01E05 - S1E5.srt") in preview.renames
    assert not any(before.startswith("._") for before, _ in preview.renames)


# --- a stopped act nothing can put back


def _stopped(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> int:
    """Stop a correction after its first rename, as a machine that goes down does.

    Args:
        desk: The desk.
        orbit: The file.
        monkeypatch: Pytest's patcher.

    Returns:
        The correction.
    """
    real = episode_moves._rename
    calls: list[int] = []

    def rename(source: Path, dest: Path) -> None:
        """One rename, then nothing works."""
        calls.append(1)
        if len(calls) > 1:
            raise OSError("I/O error")
        real(source, dest)

    with monkeypatch.context() as down:
        down.setattr(episode_moves, "_rename", rename)
        with pytest.raises(AppInternalError):
            _corrected(desk, orbit)
    [stopped] = desk.corrections.lately(desk.shelf.actor)
    return stopped.id


def test_a_stopped_act_whose_video_was_replaced_can_be_closed(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The undo refuses for ever: the person is told where each file is, closes it, and the name is free again."""
    stopped = _stopped(desk, orbit, monkeypatch)
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E05 - S1E5.mkv").unlink()
    (season / "S01E12 - Wrong.mkv").write_bytes(b"x")
    assert desk.preview(orbit, EpisodeTarget(1, 6, 6)).block == "stopped"
    (season / "S01E12 - Wrong.mkv").rename(season / "S01E05 - S1E5.mkv")
    os.utime(season / "S01E05 - S1E5.mkv", (1, 1))
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(view) == ("stopped", "replaced", True)
    folder = f"{_SHOW}/Saison 01"
    assert view.stays == (
        f"{folder}/S01E05 - S1E5.mkv",
        f"{folder}/S01E12 - Wrong-thumb.jpg",
        f"{folder}/S01E12 - Wrong.fr.srt",
        f"{folder}/S01E12 - Wrong.nfo",
    )
    before = desk.tree()

    desk.dismiss(stopped)

    assert (desk.tree(), desk.corrections.lately(desk.shelf.actor)) == (before, ())
    (season / "S01E05 - S1E5.mkv").rename(season / "S01E12 - Wrong.mkv")
    assert desk.preview(orbit, EpisodeTarget(1, 6, 6)).block is None
    with pytest.raises(AppNotFound):
        desk.dismiss(stopped)


def test_the_seeding_records_say_where_a_closed_act_left_the_files(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cut came before they followed: closing tells them, so that the protection names the file that is there."""
    old = desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.mkv"
    moved: list[tuple[Path, Path]] = []
    stopped = _stopped(desk, orbit, monkeypatch)
    (old.parent / "S01E12 - True.mkv").write_bytes(b"the real one came")

    @contextmanager
    def moving(_seed: object, was: Path, now: Path) -> Iterator[None]:
        """Note what is pointed elsewhere."""
        moved.append((was, now))
        yield

    monkeypatch.setattr("personalscraper.acquire.store._SeedSubStore.moving_filed", moving)
    desk.dismiss(stopped)

    assert moved == [(old, old.with_name("S01E05 - S1E5.mkv"))]


# --- the protections, each held to refuse


@pytest.mark.parametrize("undoing", [False, True])
def test_a_folder_outside_the_sandbox_is_never_touched(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, undoing: bool
) -> None:
    """A sandbox whose roots do not hold the folder: neither a correction nor its undo renames anything."""
    done = _corrected(desk, orbit) if undoing else None
    target = EpisodeTarget(1, 5, 5)
    seen = "" if undoing else desk.preview(orbit, target).seen
    before = desk.tree()
    _sandboxed(desk.shelf, monkeypatch, "staging")
    for marker in desk.shelf.root.glob(".*"):
        marker.unlink()

    refused = _refusal(
        lambda: (
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen) if done is None else desk.undo(done.id)
        )
    )

    assert refused == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "outside_sandbox")
    assert desk.tree() == before


def test_a_corrected_file_a_torrent_seeds_from_is_not_put_back(desk: Desk, orbit: int) -> None:
    """The undo asks the client too: a torrent over the file, then a silent client, refuse it."""
    done = _corrected(desk, orbit)
    after = desk.tree()

    desk.torrents = [_torrent(str(desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.mkv"))]
    assert _refusal(lambda: desk.undo(done.id))[1] == "seeding"
    desk.client_down = True
    assert _refusal(lambda: desk.undo(done.id))[1] == "seeding_unknown"

    assert desk.tree() == after
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert view.state == "corrected", "refused before anything: it is not said stopped"


def test_a_scan_of_the_library_holds_the_undo_back(desk: Desk, orbit: int) -> None:
    """The index has one writer at the undo too."""
    done = _corrected(desk, orbit)
    after = desk.tree()

    with indexer_lock(desk.shelf.index.path):
        refused = _refusal(lambda: desk.undo(done.id, wait_s=0))

    assert refused[0] is RefusalCode.LIBRARY_LOCKED
    assert desk.tree() == after


def test_what_was_confirmed_is_compared_again_once_the_folders_are_held(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file written while the locks were awaited: the names shown are no longer what would be done."""
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    late = desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.en.srt"
    hold = desk.shelf.deletion._hold

    def held(*args: Any, **named: Any) -> None:
        """Take the locks, a dispatch having filed a subtitle right before it gave them back."""
        late.write_text("filed meanwhile")
        hold(*args, **named)

    monkeypatch.setattr(desk.shelf.deletion, "_hold", held)
    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused == (RefusalCode.LIBRARY_FOLDERS_CHANGED, None)
    assert (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.mkv").is_file()


# --- the table, line by line: what is read on the disk decides what is said


def _season(desk: Desk) -> Path:
    """The season's folder.

    Args:
        desk: The desk.

    Returns:
        Its path.
    """
    return desk.shelf.root / _SHOW / "Saison 01"


def _refuse_index(*_args: object) -> int:
    """An index that is locked for good."""
    raise sqlite3.OperationalError("database is locked")


def _cut_undo(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, *, after: int) -> int:
    """Correct the file, then stop the process during the undo.

    Args:
        desk: The desk.
        orbit: The file.
        monkeypatch: Pytest's patcher.
        after: How many files are back before the cut.

    Returns:
        The correction.
    """
    done = _corrected(desk, orbit)
    with monkeypatch.context() as cut:
        _cut(cut, after=after)
        with pytest.raises(_Cut):
            desk.undo(done.id)
    return done.id


@pytest.mark.parametrize("undoing", [False, True])
def test_state_1_a_crash_that_left_every_file_under_its_old_name_leaves_nothing_to_undo(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, undoing: bool
) -> None:
    """The cut came before the first rename, or once an undo had put all back: the file waits, as in the beginning."""
    before = desk.tree()
    if undoing:
        _corrected(desk, orbit)
    target = EpisodeTarget(1, 5, 5)
    seen = "" if undoing else desk.preview(orbit, target).seen
    with monkeypatch.context() as cut:
        if undoing:
            cut.setattr("personalscraper.app.library.episode_correction.follow_moves", _gone)
        _cut(cut, after=9 if undoing else 0)
        with pytest.raises(_Cut):
            if undoing:
                desk.undo(desk.corrections.lately(desk.shelf.actor)[0].id)
            else:
                desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)

    assert desk.corrections.lately(desk.shelf.actor) == ()

    _is_as_before(desk, orbit, before)
    assert desk.store.corrections.corrections(since=0) == ()
    assert desk.preview(orbit, target).block is None


def test_state_1_waits_for_what_names_the_files_to_follow(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every file is back, and a scan writes the index: listed as stopped, with where they are, until it can follow."""
    before = desk.tree()
    _corrected(desk, orbit)
    with monkeypatch.context() as cut:
        cut.setattr("personalscraper.app.library.episode_correction.follow_moves", _gone)
        _cut(cut, after=9)
        with pytest.raises(_Cut):
            desk.undo(desk.corrections.lately(desk.shelf.actor)[0].id)

    with indexer_lock(desk.shelf.index.path):
        [held] = desk.corrections.lately(desk.shelf.actor)
    assert held.state is CorrectionState.STOPPED
    assert held.stays is not None and all("S01E12" in one for one in held.stays)

    assert desk.corrections.lately(desk.shelf.actor) == ()
    _is_as_before(desk, orbit, before)


def test_state_2_a_journal_that_refuses_the_intent_stops_the_act_before_the_first_rename(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is renamed that is not traced: no file moves, and nothing is left to undo."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    renamed: list[Path] = []
    monkeypatch.setattr(episode_moves, "_rename", lambda source, _dest: renamed.append(source))

    def refuse(*_args: object, **_named: object) -> None:
        """A journal that cannot be written."""
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(AppDestructionJournal, "record_strict", refuse)

    assert _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))[1] == "failed"

    assert (renamed, desk.tree()) == ([], before)
    assert desk.corrections.lately(desk.shelf.actor) == ()


def test_state_2_a_number_the_index_cannot_read_back_is_refused(desk: Desk, orbit: int) -> None:
    """« E10000 » is read as no episode: the file would leave the queue for none. 1000 and 1005 are read, and taken."""
    with sqlite3.connect(desk.acquire_db) as conn:
        for episode in (1000, 1005, 10000):
            conn.execute(
                "UPDATE catalogue_episode SET episode = ? WHERE rowid ="
                " (SELECT MIN(rowid) FROM catalogue_episode WHERE season = 1 AND episode BETWEEN 2 AND 9)",
                (episode,),
            )

    blocks = {one: desk.preview(orbit, EpisodeTarget(1, one, one)).block for one in (1000, 1005, 10000)}
    assert blocks == {1000: None, 1005: None, 10000: "number_unreadable"}


@pytest.mark.parametrize("undoing", [False, True])
def test_state_4_an_act_that_holds_the_folder_and_the_index_is_said_under_way(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, undoing: bool
) -> None:
    """Read in the middle of the renames: under way, nothing to undo nor to close. Then it is whole, or back."""
    done = _corrected(desk, orbit) if undoing else None
    target = EpisodeTarget(1, 5, 5)
    seen = "" if undoing else desk.preview(orbit, target).seen
    real = episode_moves._rename
    read: list[CorrectionView] = []

    def rename(source: Path, dest: Path) -> None:
        """Rename, a person reading the queue after the first file."""
        real(source, dest)
        if not read:
            read.extend(desk.corrections.lately(desk.shelf.actor))
            refused = _refusal(lambda: desk.dismiss(read[0].id, wait_s=0))
            assert refused[0] is RefusalCode.LIBRARY_LOCKED

    monkeypatch.setattr(episode_moves, "_rename", rename)
    if done is None:
        desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
    else:
        desk.undo(done.id)

    assert [_standing(one) for one in read] == [("under_way", None, False)]
    assert [_standing(one) for one in desk.corrections.lately(desk.shelf.actor)] == (
        [] if undoing else [("corrected", None, False)]
    )


def test_state_5_keeps_the_size_and_the_date_read_at_the_rename(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The date moved after the plan was compared: the undo knows the video by the later one."""
    video = _season(desk) / "S01E12 - Wrong.mkv"
    with monkeypatch.context() as late:
        late.setattr(desk.corrections, "_judge_torrents", lambda _rename: os.utime(video, (7, 7)))
        done = _corrected(desk, orbit)

    kept = desk.store.corrections.correction(done.id)
    assert kept is not None and kept.mtime_ns == 7_000_000_000
    assert desk.undo(done.id).files == 4


def _away(desk: Desk) -> None:
    """Take the disk away: its folder stays, on the system's own volume."""
    desk.shelf.mounts.discard(desk.shelf.root.parent.resolve())


@pytest.mark.parametrize("disk", ["folder_left", "gone"])
def test_a_waiting_undo_says_the_disk_is_not_connected(desk: Desk, orbit: int, disk: str) -> None:
    """An undo that waits its turn names what it touches: a disk unplugged is said away, never unreadable."""
    done = _corrected(desk, orbit)
    [view] = desk.corrections.lately(desk.shelf.actor)
    _away(desk)
    if disk == "gone":
        desk.shelf.root.rename(desk.shelf.root.with_name("elsewhere"))

    assert _refusal(lambda: desk.corrections.going_back(done.id, view.seen))[1] == "disk_unreachable"


def _silent(desk: Desk) -> None:
    """The torrent client does not answer."""
    desk.client_down = True


def _seeded(desk: Desk) -> None:
    """A torrent seeds from the corrected file."""
    desk.torrents = [_torrent(str(_season(desk) / "S01E05 - S1E5.mkv"))]


def _unreadable(desk: Desk) -> None:
    """The season cannot be listed."""
    _season(desk).chmod(0)


@pytest.mark.parametrize(
    ("happens", "reason"),
    [
        (_away, "disk_unreachable"),
        (_unreadable, "unreadable"),
        (_silent, "seeding_unknown"),
        (_seeded, "seeding"),
    ],
)
def test_state_6_what_may_pass_leaves_the_undo_for_later(
    desk: Desk, orbit: int, happens: Callable[[Desk], None], reason: str
) -> None:
    """The reason is listed, the undo is refused with it, and closing is not offered: once it passed, it is undone."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    happens(desk)
    try:
        [view] = desk.corrections.lately(desk.shelf.actor)
        assert _standing(view) == ("corrected", reason, False)
        assert _refusal(lambda: desk.undo(done.id))[1] == reason
        closed = _refusal(lambda: desk.dismiss(done.id))
        assert closed[0] is RefusalCode.LIBRARY_FOLDERS_CHANGED
    finally:
        _season(desk).chmod(0o755)
    desk.shelf.mounts.add(desk.shelf.root.parent.resolve())
    desk.client_down, desk.torrents = False, []

    desk.undo(done.id)

    _is_as_before(desk, orbit, before)


def _replaced(desk: Desk) -> None:
    """Another video of the same size under the corrected name."""
    os.utime(_season(desk) / "S01E05 - S1E5.mkv", (1, 1))


def _deleted(desk: Desk) -> None:
    """The corrected video was deleted."""
    (_season(desk) / "S01E05 - S1E5.mkv").unlink()


def _show_deleted(desk: Desk) -> None:
    """The whole show was moved out of the library."""
    os.rename(desk.shelf.root / _SHOW, desk.shelf.data_dir / "gone")


def _old_name(desk: Desk) -> None:
    """Another subtitle bears the old name."""
    (_season(desk) / "S01E12 - Wrong.fr.srt").write_text("another")


def _old_number(desk: Desk) -> None:
    """Another video holds episode 12."""
    (_season(desk) / "S01E12 - True.mkv").write_bytes(b"true")


def _two_videos(desk: Desk) -> None:
    """Another video bears the corrected name under another extension."""
    (_season(desk) / "S01E05 - S1E5.avi").write_bytes(b"other")


@pytest.mark.parametrize(
    ("happens", "reason"),
    [
        (_replaced, "replaced"),
        (_deleted, "replaced"),
        (_show_deleted, "replaced"),
        (_old_name, "name_taken"),
        (_old_number, "episode_held"),
        (_two_videos, "shared_name"),
    ],
)
def test_state_7_what_will_not_pass_by_itself_lets_the_correction_be_closed(
    desk: Desk, orbit: int, happens: Callable[[Desk], None], reason: str
) -> None:
    """The reason is listed with « close », which moves no file, drops the former NFO and takes the line away."""
    done = _corrected(desk, orbit)
    happens(desk)
    after = desk.tree()

    [view] = desk.corrections.lately(desk.shelf.actor)
    assert (_standing(view), view.former_nfo) == (("corrected", reason, True), True)
    assert _refusal(lambda: desk.undo(done.id))[1] == reason
    [still] = desk.store.corrections.corrections(since=0)
    assert still.nfo_before == _NFO, "kept as long as the undo may still go"
    desk.dismiss(done.id)

    assert (desk.tree(), desk.corrections.lately(desk.shelf.actor)) == (after, ())
    assert desk.store.corrections.correction(done.id) is None


def test_state_7_a_name_freed_is_undone(desk: Desk, orbit: int) -> None:
    """« Free the name and undo » is the other way out, and the former NFO is still there for it."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    _old_name(desk)
    assert _refusal(lambda: desk.undo(done.id))[1] == "name_taken"
    (_season(desk) / "S01E12 - Wrong.fr.srt").unlink()

    desk.undo(done.id)

    _is_as_before(desk, orbit, before)


def test_state_7_closing_a_whole_one_leaves_the_seeding_records_where_they_are(desk: Desk, orbit: int) -> None:
    """They followed the files already: another file under the old name is not the one that owes."""
    _obliged(desk, _season(desk) / "S01E12 - Wrong.mkv")
    done = _corrected(desk, orbit)
    _deleted(desk)
    (_season(desk) / "S01E12 - Wrong.mkv").write_bytes(b"x")

    desk.dismiss(done.id)

    assert _owed_at(desk) == [str(_season(desk) / "S01E05 - S1E5.mkv")]


def test_state_8_a_crash_after_the_last_rename_is_still_stopped(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every file has its new name, and the index did not follow: it is not said corrected, and the undo goes."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    with monkeypatch.context() as cut:
        cut.setattr("personalscraper.app.library.episode_correction.follow_moves", _gone)
        _cut(cut, after=9)
        with pytest.raises(_Cut):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)

    [stopped] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(stopped) == ("stopped", None, False)
    assert stopped.stays is not None and all("S01E05" in one for one in stopped.stays)
    desk.undo(stopped.id)

    _is_as_before(desk, orbit, before)


def test_state_8_says_where_each_file_is(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two files back, two not: each is read under the name it has."""
    _cut_undo(desk, orbit, monkeypatch, after=2)

    [stopped] = desk.corrections.lately(desk.shelf.actor)

    assert stopped.stays is not None
    assert sorted(Path(one).name for one in stopped.stays) == sorted(
        one.name for one in _season(desk).iterdir() if one.name != "S01E01 - S1E1.mkv"
    )


@pytest.mark.parametrize("undoing", [False, True])
def test_state_8_a_video_gone_from_the_disk_lets_the_act_be_closed(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, undoing: bool
) -> None:
    """The undo can never go: the line leaves by closing, whether the correction or its undo was cut."""
    stopped = _cut_undo(desk, orbit, monkeypatch, after=1) if undoing else _stopped(desk, orbit, monkeypatch)
    (_season(desk) / ("S01E12 - Wrong.mkv" if undoing else "S01E05 - S1E5.mkv")).unlink()
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(view) == ("stopped", "replaced", True)
    after = desk.tree()

    desk.dismiss(stopped)

    assert (desk.tree(), desk.corrections.lately(desk.shelf.actor)) == (after, ())


@pytest.mark.parametrize("happens", [_away, _unreadable])
def test_state_8_a_disk_that_cannot_be_read_says_no_place_and_is_not_closed(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, happens: Callable[[Desk], None]
) -> None:
    """« Gone » is only what a listing says: where the files are is not known, and closing waits."""
    stopped = _stopped(desk, orbit, monkeypatch)
    happens(desk)
    try:
        [view] = desk.corrections.lately(desk.shelf.actor)
        assert (view.state, view.closable, view.stays) == (CorrectionState.STOPPED, False, None)
        refused = _refusal(lambda: desk.dismiss(stopped))
        assert refused[0] is RefusalCode.LIBRARY_FOLDERS_CHANGED
    finally:
        _season(desk).chmod(0o755)


def test_state_8_a_name_listed_that_no_longer_answers_is_not_gone(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk that lists the video and refuses to say anything of it: unreadable, never deleted."""
    _stopped(desk, orbit, monkeypatch)
    real = os.lstat

    def lstat(path: Any, **named: Any) -> os.stat_result:
        """A ghost of the disk: listed, and not found."""
        if str(path).endswith("S01E05 - S1E5.mkv"):
            raise FileNotFoundError(path)
        return real(path, **named)

    with monkeypatch.context() as ghost:
        ghost.setattr(os, "lstat", lstat)
        [view] = desk.corrections.lately(desk.shelf.actor)

    assert (_standing(view), view.stays) == (("stopped", "unreadable", False), None)


def test_state_8_a_cut_undo_whose_old_number_was_taken_is_not_doubled(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The video is not back yet, and episode 12 has its own file now: refused, and it can be closed."""
    stopped = _cut_undo(desk, orbit, monkeypatch, after=0)
    _old_number(desk)

    [view] = desk.corrections.lately(desk.shelf.actor)

    assert _standing(view) == ("stopped", "episode_held", True)
    assert _refusal(lambda: desk.undo(stopped))[1] == "episode_held"


@pytest.mark.parametrize("undoing", [False, True])
def test_states_8_and_9_nothing_is_said_unchanged_that_the_disk_does_not_show(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, undoing: bool
) -> None:
    """A put-back that believes it did, and a disk that shows otherwise: it is stopped, never « nothing changed »."""
    done = _corrected(desk, orbit) if undoing else None
    target = EpisodeTarget(1, 5, 5)
    seen = "" if undoing else desk.preview(orbit, target).seen
    with monkeypatch.context() as lying:
        lying.setattr("personalscraper.app.library.episode_correction.follow_moves", _refuse_index)
        lying.setattr(episode_moves, "_put_back", lambda *_args: [])
        with pytest.raises(AppInternalError):
            if done is None:
                desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
            else:
                desk.undo(done.id)

    if undoing:
        # Every file and the NFO are back, the index alone is late: read, it is as it was.
        assert desk.corrections.lately(desk.shelf.actor) == ()
    else:
        [stopped] = desk.corrections.lately(desk.shelf.actor)
        assert stopped.state is CorrectionState.STOPPED
    assert desk.said[-1:] == [1], "the screens are told"


def test_state_8_a_success_the_disk_does_not_show_is_not_said_done(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Renames that answered and did nothing: the act is stopped, not corrected."""
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    with monkeypatch.context() as lying:
        lying.setattr("personalscraper.app.library.episode_correction.carry_out", lambda *_args, **_named: None)
        with pytest.raises(AppInternalError):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)

    assert desk.corrections.lately(desk.shelf.actor) == (), "read at the next display: everything is as it was"


def test_state_8_a_disk_that_went_away_during_the_act_is_not_said_unchanged(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It failed and can no longer be read: where the files are is not known."""
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen

    def refuse(*_args: object, **_kwargs: object) -> int:
        """The disk goes with the index's refusal."""
        _away(desk)
        raise OSError("I/O error")

    monkeypatch.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)
    with pytest.raises(AppInternalError):
        desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)

    [view] = desk.corrections.lately(desk.shelf.actor)
    assert (_standing(view), view.stays) == (("stopped", "disk_unreachable", False), None)


@pytest.mark.parametrize("before_it", [True, False])
def test_state_9_the_former_nfo_is_read_back_and_its_text_then_dropped(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, before_it: bool
) -> None:
    """A failure and an undo both end with the former NFO on the disk, and only then is it kept no more."""
    if before_it:
        target = EpisodeTarget(1, 5, 5)
        seen = desk.preview(orbit, target).seen
        with monkeypatch.context() as locked:
            locked.setattr("personalscraper.app.library.episode_correction.follow_moves", _refuse_index)
            assert _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))[1] == "failed"
    else:
        desk.undo(_corrected(desk, orbit).id)

    assert (_season(desk) / "S01E12 - Wrong.nfo").read_text(encoding="utf-8") == _NFO
    assert desk.store.corrections.corrections(since=0) == ()


def test_the_former_nfo_goes_thirty_days_after_a_whole_correction(desk: Desk, orbit: int) -> None:
    """Nothing can use it any more: the next correction takes the row away."""
    done = _corrected(desk, orbit)
    corrections = desk.store.corrections
    corrections.expire(before=time.time() - 29 * 24 * 3600.0)
    assert corrections.correction(done.id) is not None

    corrections.expire(before=time.time() + 1)

    assert corrections.correction(done.id) is None


def test_state_10_a_closed_correction_leaves_a_file_that_can_be_corrected_again(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index follows where the files were left: episode 12 is listed under the name it has, and is corrected."""
    stopped = _cut_undo(desk, orbit, monkeypatch, after=1)
    (_season(desk) / "S01E12 - Wrong.fr.srt").write_text("another")
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(view) == ("stopped", "name_taken", True)

    desk.dismiss(stopped)

    assert desk.indexed(orbit)[1:] == ("S01E12 - Wrong.mkv", 1, 12)
    assert desk.waiting() == [("Orbit", 1, 12, 12)]
    assert desk.preview(orbit, EpisodeTarget(1, 6, 6)).block is None


# --- an NFO that came after the correction


def test_an_nfo_that_came_since_stays_with_the_corrected_episode_and_is_said(desk: Desk, orbit: int) -> None:
    """There was none, and a rescrape wrote one: it describes episode 5, and the undo does not make it say 12."""
    (_season(desk) / "S01E12 - Wrong.nfo").unlink()
    before = desk.tree()
    done = _corrected(desk, orbit)
    (_season(desk) / "S01E05 - S1E5.nfo").write_text("<episodedetails/>")
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert (view.leaves, view.former_nfo) == (("S01E05 - S1E5.nfo",), False)

    undone = desk.undo(done.id)

    assert undone.left == ("S01E05 - S1E5.nfo",)
    assert desk.tree() == before | {f"{_SHOW}/Saison 01/S01E05 - S1E5.nfo"}


# --- an NFO that stayed under the new name when its video went


#: What is on the disk once the second file of episode 12 is back under its name.
_ALONE = ("S01E01 - S1E1.mkv", "S01E12 - Wrong.mkv", "S01E12 - Wrong.nfo")


def _video_gone_and_back(desk: Desk, file_id: int) -> int:
    """Correct the file, lose its video and close the correction; then the same episode 12 comes again.

    Args:
        desk: The desk.
        file_id: The file.

    Returns:
        The file that came. The corrected NFO is still under its name, alone.
    """
    conn = desk.shelf.index.conn
    done = _corrected(desk, file_id)
    for name in ("S01E05 - S1E5.mkv", "S01E05 - S1E5.fr.srt", "S01E05 - S1E5-thumb.jpg"):
        (_season(desk) / name).unlink()
    desk.dismiss(done.id)
    conn.execute("UPDATE media_file SET deleted_at = 1 WHERE id = ?", (file_id,))
    [item] = conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    again = desk.file(item, 1, 99, "S01E12 - Wrong.mkv", folder=f"{_SHOW}/Saison 01")
    conn.execute(
        "UPDATE media_release SET episode_id = (SELECT id FROM episode WHERE number = 12)"
        " WHERE id = (SELECT release_id FROM media_file WHERE id = ?)",
        (again,),
    )
    (_season(desk) / "S01E12 - Wrong.nfo").write_text(_NFO, encoding="utf-8")
    return again


def test_an_nfo_a_correction_wrote_and_left_gives_way_to_the_next_one(desk: Desk, orbit: int) -> None:
    """The journal says it is ours: it is said in the preview, and the video's own NFO takes its name."""
    again = _video_gone_and_back(desk, orbit)
    nfo = _season(desk) / "S01E05 - S1E5.nfo"
    assert "<codec>hevc</codec>" in nfo.read_text(encoding="utf-8")
    (_season(desk) / "S01E12 - Wrong.nfo").write_text(_NFO.replace("hevc", "av1"), encoding="utf-8")
    assert desk.preview(again, EpisodeTarget(1, 5, 5)).replaces_nfo == "S01E05 - S1E5.nfo"

    done = _corrected(desk, again)

    assert "<codec>av1</codec>" in nfo.read_text(encoding="utf-8")
    desk.undo(done.id)
    assert desk.tree() == {f"{_SHOW}/Saison 01/{name}" for name in _ALONE}


def test_an_nfo_a_correction_wrote_is_put_back_when_the_next_one_fails(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """« Nothing changed » holds of it too."""
    again = _video_gone_and_back(desk, orbit)
    before = {name: (desk.shelf.root / name).read_bytes() for name in desk.tree()}
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(again, target).seen

    def refuse(*_args: object, **_kwargs: object) -> int:
        """An index that is locked."""
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)
    assert _refusal(lambda: desk.corrections.correct(desk.shelf.actor, again, target, seen=seen))[1] == "failed"

    assert {name: (desk.shelf.root / name).read_bytes() for name in desk.tree()} == before


def test_an_nfo_a_correction_wrote_becomes_the_one_of_a_video_that_has_none(desk: Desk, orbit: int) -> None:
    """It describes the very episode: it stays as it is, and blocks nothing."""
    again = _video_gone_and_back(desk, orbit)
    (_season(desk) / "S01E12 - Wrong.nfo").unlink()
    nfo = _season(desk) / "S01E05 - S1E5.nfo"
    text = nfo.read_bytes()
    assert desk.preview(again, EpisodeTarget(1, 5, 5)).replaces_nfo is None

    _corrected(desk, again)

    assert nfo.read_bytes() == text


def _rewritten(desk: Desk, file_id: int) -> int:
    """The NFO a correction left was changed since."""
    again = _video_gone_and_back(desk, file_id)
    (_season(desk) / "S01E05 - S1E5.nfo").write_text("<episodedetails><plot>By hand</plot></episodedetails>")
    return again


def _left_by_the_undo(desk: Desk, file_id: int) -> int:
    """A rescrape wrote it after the correction, and the undo left it."""
    (_season(desk) / "S01E12 - Wrong.nfo").unlink()
    done = _corrected(desk, file_id)
    (_season(desk) / "S01E05 - S1E5.nfo").write_text("<episodedetails/>")
    desk.undo(done.id)
    return file_id


@pytest.mark.parametrize("left", [_rewritten, _left_by_the_undo])
def test_an_nfo_that_is_not_ours_is_named_and_never_overwritten(
    desk: Desk, orbit: int, left: Callable[[Desk, int], int]
) -> None:
    """The preview names it, and so does the refusal of the act."""
    file_id = left(desk, orbit)
    nfo = _season(desk) / "S01E05 - S1E5.nfo"
    text = nfo.read_bytes()

    preview = desk.preview(file_id, EpisodeTarget(1, 5, 5))
    assert (preview.block, preview.taken_by) == ("name_taken", "S01E05 - S1E5.nfo")
    with pytest.raises(AppConflict) as refused:
        desk.corrections.correct(desk.shelf.actor, file_id, EpisodeTarget(1, 5, 5), seen="")

    assert refused.value.params == {"reason": "name_taken", "name": "S01E05 - S1E5.nfo"}
    assert nfo.read_bytes() == text


def test_a_journal_that_cannot_be_read_proves_nothing(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whose the NFO is stays unknown: it is refused like anybody's."""
    again = _video_gone_and_back(desk, orbit)

    def unread(*_args: object, **_named: object) -> NoReturn:
        """A journal that does not open."""
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr("personalscraper.indexer.destructive_journal.connect_read_only", unread)

    assert desk.preview(again, EpisodeTarget(1, 5, 5)).block == "name_taken"


def test_a_blocked_undo_names_the_file_that_bears_the_old_name(desk: Desk, orbit: int) -> None:
    """« Free the name »: the person is told which."""
    done = _corrected(desk, orbit)
    _old_name(desk)

    [view] = desk.corrections.lately(desk.shelf.actor)
    assert (view.block, view.taken_by) == ("name_taken", "S01E12 - Wrong.fr.srt")
    with pytest.raises(AppConflict) as refused:
        desk.undo(done.id)
    assert refused.value.params["name"] == "S01E12 - Wrong.fr.srt"


# --- the protections, each held by a test that fails without it


@contextmanager
def _no_client(desk: Desk, *, records: bool = True) -> Iterator[None]:
    """No torrent client is configured: the real deletion authority answers, over the seeding records.

    Args:
        desk: The desk.
        records: Whether they can be read.

    Yields:
        Nothing.
    """
    store = build_acquire_store(AcquireConfig(db_path=desk.acquire_db))
    economy = {"c411": TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=259200)}
    held = desk.corrections._torrents, desk.shelf.deletion._delete_permit
    desk.corrections._torrents = lambda: None
    desk.shelf.deletion._delete_permit = build_delete_authority(
        store if records else None, None, economy, event_bus=EventBus()
    )
    try:
        yield
    finally:
        desk.corrections._torrents, desk.shelf.deletion._delete_permit = held
        store.close()


def _refused_everywhere(desk: Desk, orbit: int, refusing: Callable[[], AbstractContextManager[None]]) -> None:
    """Hold the preview, the act, the list and the undo to one refusal, and the disk to what it was.

    Args:
        desk: The desk.
        orbit: The file.
        refusing: What makes the seeding unknown while it is entered.
    """
    target = EpisodeTarget(1, 5, 5)
    seen, before = desk.preview(orbit, target).seen, desk.tree()
    with refusing():
        assert desk.preview(orbit, target).block is CorrectionBlock.SEEDING_UNKNOWN
        refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))
        assert refused == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "seeding_unknown")
    assert desk.tree() == before
    done = _corrected(desk, orbit)
    after = desk.tree()
    with refusing():
        [view] = desk.corrections.lately(desk.shelf.actor)
        assert _standing(view) == ("corrected", "seeding_unknown", False)
        assert _refusal(lambda: desk.undo(done.id))[1] == "seeding_unknown"
    assert desk.tree() == after


@pytest.mark.parametrize("recorded", ["the show's folder", "the file"])
def test_without_a_client_a_file_that_owes_seeding_stays(desk: Desk, orbit: int, recorded: str) -> None:
    """The seeding records decide, whether they name the show's folder, as a dispatch does, or the file."""
    _obliged(desk, desk.shelf.root / _SHOW if recorded == "the show's folder" else _season(desk) / "S01E12 - Wrong.mkv")

    _refused_everywhere(desk, orbit, lambda: _no_client(desk))


def test_without_a_client_a_show_that_owes_nothing_is_corrected(desk: Desk, orbit: int) -> None:
    """The records are read, and another show's debt is not this one's."""
    other = desk.shelf.root / "series" / "Orbit (2020) bis"
    other.mkdir()
    _obliged(desk, other)
    before = desk.tree()

    with _no_client(desk):
        desk.undo(_corrected(desk, orbit).id)

    assert desk.tree() == before


def test_without_a_client_records_that_cannot_be_read_refuse(desk: Desk, orbit: int) -> None:
    """The authority raises: what is owed is unknown, which is a reason and never an error of the page."""
    _refused_everywhere(desk, orbit, lambda: _no_client(desk, records=False))


# --- a mount that is dead


@contextmanager
def _dead(root: Path, code: int) -> Iterator[None]:
    """A disk whose mount answers every question with an I/O error.

    Args:
        root: The disk's root.
        code: The error.

    Yields:
        Nothing.
    """
    with pytest.MonkeyPatch.context() as patch:
        for name in ("stat", "lstat", "listdir"):
            real = getattr(os, name)

            def asked(path: Any = ".", *args: Any, _real: Any = real, **named: Any) -> Any:
                """Fail below the root."""
                if not isinstance(path, int) and Path(os.fsdecode(path)).is_relative_to(root):
                    raise OSError(code, os.strerror(code), str(path))
                return _real(path, *args, **named)

            patch.setattr(os, name, asked)
        yield


@pytest.mark.parametrize("code", [errno.EIO, errno.ENXIO])
def test_a_dead_mount_is_a_reason_for_its_own_entry_alone(desk: Desk, orbit: int, code: int) -> None:
    """The list is served, the other entry has its own reason, and every act on the dead one is refused."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    kept = desk.store.corrections.correction(done.id)
    assert kept is not None
    other = desk.store.corrections.begin(replace(kept, root=desk.shelf.data_dir / "Disk9"))
    desk.store.corrections.done(other, time.time())
    target = EpisodeTarget(1, 6, 6)

    with _dead(desk.shelf.root, code):
        said = {one.id: _standing(one) for one in desk.corrections.lately(desk.shelf.actor)}
        assert said == {
            done.id: ("corrected", "unreadable", False),
            other: ("corrected", "disk_unreachable", False),
        }
        assert _refusal(lambda: desk.undo(done.id))[1] == "unreadable"
        assert _refusal(lambda: desk.corrections.going_back(done.id, desk.seen(done.id)))[1] == "unreadable"
        closed = _refusal(lambda: desk.dismiss(done.id))
        assert closed[0] is RefusalCode.LIBRARY_FOLDERS_CHANGED

    desk.store.corrections.forget(other)
    desk.undo(done.id)
    _is_as_before(desk, orbit, before)
    with _dead(desk.shelf.root, code):
        assert desk.preview(orbit, target).block is CorrectionBlock.UNREADABLE


# --- a number two files bear


def _twin(desk: Desk, name: str, *, folder: str = f"{_SHOW}/Saison 01", row: int = 99) -> int:
    """A second file of episode 12, in the index and on the disk.

    Args:
        desk: The desk.
        name: Its name.
        folder: Its directory.
        row: A number no other file was written under, before it is said to be episode 12.

    Returns:
        The file.
    """
    conn = desk.shelf.index.conn
    [item] = conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    twin = desk.file(item, 1, row, name, folder=folder)
    conn.execute(
        "UPDATE media_release SET episode_id = (SELECT id FROM episode WHERE number = 12) WHERE id ="
        " (SELECT release_id FROM media_file WHERE id = ?)",
        (twin,),
    )
    return twin


@pytest.mark.parametrize("folder", [f"{_SHOW}/Saison 01", f"{_SHOW}/Extras"])
def test_a_twin_there_at_the_correction_does_not_hold_the_undo(desk: Desk, orbit: int, folder: str) -> None:
    """Two files said episode 12, one of them wrong: the undo puts back the two of them."""
    twin = _twin(desk, "S01E12 - The real one.mkv", folder=folder)
    before = desk.tree()
    done = _corrected(desk, orbit)
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(view) == ("corrected", None, False)

    desk.undo(done.id)

    assert desk.tree() == before
    assert desk.indexed(orbit) == (f"{_SHOW}/Saison 01", "S01E12 - Wrong.mkv", 1, 12)
    assert desk.indexed(twin) == (folder, "S01E12 - The real one.mkv", 1, 12)


def _another_came(desk: Desk) -> None:
    """A third file of episode 12, which no scan has read."""
    (_season(desk) / "S01E12 - A third.mkv").write_bytes(b"third")


def _another_indexed(desk: Desk) -> None:
    """A third one, which the index alone knows by its number."""
    _twin(desk, "A third.mkv", folder=f"{_SHOW}/Extras", row=98)


def _twin_replaced(desk: Desk) -> None:
    """Another video took the twin's name."""
    (_season(desk) / "S01E12 - The real one.mkv").write_bytes(b"a better one")


@pytest.mark.parametrize(
    ("happens", "reason"),
    [
        (_another_came, "episode_held"),
        (_another_indexed, "episode_held"),
        (_twin_replaced, "episode_held"),
        (_old_name, "name_taken"),
    ],
)
def test_beside_a_twin_what_came_since_still_refuses_the_undo(
    desk: Desk, orbit: int, happens: Callable[[Desk], None], reason: str
) -> None:
    """Only the files that were there at the correction are let by, and never a name."""
    _twin(desk, "S01E12 - The real one.mkv")
    done = _corrected(desk, orbit)
    happens(desk)
    after = desk.tree()

    [view] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(view) == ("corrected", reason, True)
    assert _refusal(lambda: desk.undo(done.id))[1] == reason
    assert desk.tree() == after


def _both_corrected(desk: Desk, orbit: int) -> tuple[int, int]:
    """Two files said episode 12, both wrong: the first becomes episode 5, then the other episode 6.

    Args:
        desk: The desk.
        orbit: The first.

    Returns:
        The two corrections.
    """
    twin = _twin(desk, "S01E12 - Wrong too.mkv")
    first, target = _corrected(desk, orbit), EpisodeTarget(1, 6, 6)
    seen = desk.preview(twin, target).seen
    return first.id, desk.corrections.correct(desk.shelf.actor, twin, target, seen=seen).id


@pytest.mark.parametrize("first_back", [0, 1])
def test_two_twins_corrected_are_both_undone_in_either_order(desk: Desk, orbit: int, first_back: int) -> None:
    """A file our own undo put back did not come since: it does not hold the other's undo."""
    both = _both_corrected(desk, orbit)
    desk.undo(both[first_back])
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert _standing(view) == ("corrected", None, False)

    desk.undo(both[1 - first_back])

    assert {f"{_SHOW}/Saison 01/S01E12 - Wrong.mkv", f"{_SHOW}/Saison 01/S01E12 - Wrong too.mkv"} <= desk.tree()
    assert sorted(desk.waiting()) == [("Orbit", 1, 12, 12)] * 2


def test_a_twin_put_back_by_an_undo_cut_since_does_not_hold_the_other(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its video is back and the rest is not: whichever way that act ends, our undo brought it there."""
    first, second = _both_corrected(desk, orbit)
    with monkeypatch.context() as cut:
        _cut(cut, after=1)
        with pytest.raises(_Cut):
            desk.undo(first)

    desk.undo(second)

    assert [one.id for one in desk.corrections.lately(desk.shelf.actor)] == [first]


@pytest.mark.parametrize("happens", [_another_came, _another_indexed])
def test_beside_a_twin_put_back_any_other_file_still_refuses(
    desk: Desk, orbit: int, happens: Callable[[Desk], None]
) -> None:
    """The undo of the first lets by the file it put back, and nothing else."""
    first, second = _both_corrected(desk, orbit)
    desk.undo(first)
    happens(desk)

    assert _refusal(lambda: desk.undo(second))[1] == "episode_held"


def test_a_twin_put_back_then_replaced_refuses(desk: Desk, orbit: int) -> None:
    """Another video under the name our undo gave back is another file."""
    first, second = _both_corrected(desk, orbit)
    desk.undo(first)
    (_season(desk) / "S01E12 - Wrong.mkv").write_bytes(b"a better one")

    assert _refusal(lambda: desk.undo(second))[1] == "episode_held"


def test_a_crash_before_any_rename_beside_the_nfo_of_a_former_correction_leaves_nothing(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing moved, whatever lies under the new name: no correction is listed, and the file is corrected again."""
    again = _video_gone_and_back(desk, orbit)
    before = {name: (desk.shelf.root / name).read_bytes() for name in desk.tree()}
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(again, target).seen
    with monkeypatch.context() as cut:
        cut.setattr("personalscraper.app.library.episode_correction.carry_out", _gone)
        with pytest.raises(_Cut):
            desk.corrections.correct(desk.shelf.actor, again, target, seen=seen)

    assert desk.corrections.lately(desk.shelf.actor) == ()

    assert {name: (desk.shelf.root / name).read_bytes() for name in desk.tree()} == before
    assert desk.preview(again, target).seen == seen
    _corrected(desk, again)


def test_an_episode_the_index_alone_holds_is_never_taken(desk: Desk, orbit: int) -> None:
    """Its file lies in another folder, where no listing of the season sees it: at the correction and at the undo."""
    [item] = desk.shelf.index.conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    held = desk.file(item, 1, 5, "S01E05 - Elsewhere.mkv", folder=f"{_SHOW}/Extras")
    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block is CorrectionBlock.EPISODE_HELD
    desk.shelf.index.conn.execute("UPDATE media_file SET deleted_at = 1 WHERE id = ?", (held,))
    done = _corrected(desk, orbit)
    other = desk.file(item, 1, 13, "S01E12 - Elsewhere.mkv", folder=f"{_SHOW}/Extras")
    desk.shelf.index.conn.execute(
        "UPDATE media_release SET episode_id = (SELECT id FROM episode WHERE number = 12) WHERE id ="
        " (SELECT release_id FROM media_file WHERE id = ?)",
        (other,),
    )

    assert _refusal(lambda: desk.undo(done.id))[1] == "episode_held"


def test_an_episode_another_row_of_the_show_holds_is_never_taken(desk: Desk, orbit: int) -> None:
    """Two rows of one provider id are one show: an episode either holds is held."""
    twin = desk.shelf.index.item("Orbit", kind="show", year=2020, tvdb="501")
    desk.file(twin, 1, 5, "S01E05 - Twin.mkv", folder="series/Orbit bis (2020)/Saison 01")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block is CorrectionBlock.EPISODE_HELD


def test_a_video_replaced_under_the_same_name_since_the_scan_is_not_renamed(desk: Desk, orbit: int) -> None:
    """The index knows another file under that name: it is said, and the preview offers nothing."""
    (_season(desk) / "S01E12 - Wrong.mkv").write_bytes(b"another video altogether")

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))

    assert (preview.block, preview.renames, preview.seen) == (CorrectionBlock.FILE_CHANGED, (), "")


def test_no_file_ever_leaves_its_disk_nor_its_show(desk: Desk, orbit: int) -> None:
    """Whatever the episode, every new name is below the show's own folder of the same disk."""
    for target in (EpisodeTarget(1, 5, 5), EpisodeTarget(0, 1, 1), EpisodeTarget(1, 2, 2)):
        done = desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)
        kept = desk.store.corrections.correction(done.id)
        assert kept is not None and kept.root == desk.shelf.root
        assert {move.new.parts[:2] for move in kept.moves} == {PurePosixPath(_SHOW).parts}
        desk.undo(done.id)


def test_a_late_failure_puts_the_index_back_too(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The index followed, then the seeding records could not be committed: it names the old place again."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen

    @contextmanager
    def failing(_seed: object, _was: Path, _now: Path) -> Iterator[None]:
        """Records whose commit fails."""
        yield
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr("personalscraper.acquire.store._SeedSubStore.moving_filed", failing)

    assert _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))[1] == "failed"

    _is_as_before(desk, orbit, before)


# --- what is owed, on the records a dispatch writes


def _obliged(desk: Desk, place: Path) -> None:
    """Record an obligation at a place.

    Args:
        desk: The desk.
        place: Where its files were filed.
    """
    store = build_acquire_store(AcquireConfig(db_path=desk.acquire_db))
    store.seed.add(
        SeedObligation(
            info_hash="ab",
            source_tracker="c411",
            min_seed_time_s=259200,
            min_ratio=1.0,
            added_at=int(time.time()),
            dispatched_path=str(place),
        )
    )
    store.close()


def _owed_at(desk: Desk) -> list[str]:
    """Where the obligations say their files are.

    Args:
        desk: The desk.

    Returns:
        Each one's place.
    """
    with sqlite3.connect(desk.acquire_db) as conn:
        return [row[0] for row in conn.execute("SELECT dispatched_path FROM seed_obligation ORDER BY id")]


def test_a_cut_undo_taken_up_again_makes_the_seeding_records_follow_every_file(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The video was back before the cut, its record was not: the undo that ends it names the old place."""
    video = _season(desk) / "S01E12 - Wrong.mkv"
    _obliged(desk, video)
    stopped = _cut_undo(desk, orbit, monkeypatch, after=1)
    assert _owed_at(desk) == [str(video.with_name("S01E05 - S1E5.mkv"))]

    desk.undo(stopped)

    assert _owed_at(desk) == [str(video)]


def test_closing_a_cut_undo_makes_the_seeding_records_follow_or_is_refused(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The video is back, a stranger took the subtitle's name: records that cannot be written keep the act listed."""
    video = _season(desk) / "S01E12 - Wrong.mkv"
    _obliged(desk, video)
    stopped = _cut_undo(desk, orbit, monkeypatch, after=1)
    (_season(desk) / "S01E12 - Wrong.fr.srt").write_text("a stranger's")

    def refuse(_seed: object, _was: Path, _now: Path) -> NoReturn:
        """Records that cannot be written."""
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as locked:
        locked.setattr("personalscraper.acquire.store._SeedSubStore.moving_filed", refuse)
        assert _refusal(lambda: desk.dismiss(stopped))[1] == "failed"
    assert [one.id for one in desk.corrections.lately(desk.shelf.actor)] == [stopped]

    desk.dismiss(stopped)

    assert _owed_at(desk) == [str(video)]


@pytest.mark.parametrize("ending", ["corrected", "undone", "closed"])
def test_what_a_real_dispatch_recorded_is_neither_lost_nor_doubled(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, test_config: Config, tmp_path: Path, ending: str
) -> None:
    """The dispatch records the show's folder: whatever becomes of the file in it, the folder owes what it owed."""
    show = desk.shelf.root / _SHOW
    staged = tmp_path / "staging" / show.name
    (staged / "Saison 01").mkdir(parents=True)
    (staged / "Saison 01" / "S01E12 - Wrong.mkv").write_bytes(b"x")
    torrent = replace(_torrent(str(tmp_path / "downloads" / show.name)), name=show.name, tags=["c411"])
    client = MagicMock(get_completed=lambda: [torrent], is_seeding=lambda _item: True)
    client.get_by_hashes.return_value = [torrent]
    store = build_acquire_store(AcquireConfig(db_path=desk.acquire_db))
    economy = {"c411": TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=259200)}
    store.provenance.upsert_grab(
        torrent.hash, followed_id=None, media_ref=MediaRef(tvdb_id=501), kind="episode", grabbed_at=1
    )
    store.provenance.set_ingest(torrent.hash, ingest_path=str(staged), ingested_at=2)
    for disk in test_config.disks:
        disk.path.mkdir(parents=True, exist_ok=True)
        desk.shelf.mounts.add(disk.path.resolve())
    authority = build_delete_authority(store, client, economy, event_bus=EventBus())
    filing = Dispatcher(
        test_config,
        MagicMock(),
        MediaIndex(tmp_path / "media-index.db", event_bus=EventBus()),
        event_bus=EventBus(),
        permit=authority,
        recorder=authority,
    )
    monkeypatch.setattr("personalscraper.conf.resolver.folder_for", lambda *_args: show.parent)
    monkeypatch.setattr(filing, "_move_new", lambda *_args, **_named: True)
    monkeypatch.setattr(
        _item,
        "get_disk_status",
        lambda disk: DiskStatus(config=disk, free_space_gb=500.0, is_mounted=True),
    )
    filed = filing.dispatch_tvshow(staged, CID.TV_SHOWS)
    assert filed.action == "moved", filed.reason

    def owed() -> tuple[object, ...]:
        """What both records say, and what the deletion of the folder is answered."""
        with sqlite3.connect(desk.acquire_db) as conn:
            obligations = conn.execute(
                "SELECT info_hash, source_tracker, dispatched_path, satisfied_at, breached_at, released_at"
                " FROM seed_obligation ORDER BY id"
            ).fetchall()
            filed = conn.execute("SELECT info_hash, dispatch_path FROM staging_provenance").fetchall()
        return obligations, filed, authority.may_delete(show) is ALLOW

    recorded = owed()
    assert recorded == ([("ab", "c411", str(show), None, None, None)], [("ab", str(show))], False)

    if ending == "closed":
        stopped = _stopped(desk, orbit, monkeypatch)
        _deleted(desk)
        desk.dismiss(stopped)
    else:
        done = _corrected(desk, orbit)
        if ending == "undone":
            desk.undo(done.id)

    assert owed() == recorded
    store.close()


_SPAN_DIR = f"{_SHOW}/Saison 02"


def _orbit_two(desk: Desk, *names: tuple[str, int]) -> dict[str, int]:
    """Files of a second season that all start at its episode 6, linked as the scan of an earlier version left them.

    One release for all, whose end is the last file's.

    Args:
        desk: The desk.
        names: Each file's name and last number.

    Returns:
        Their ids, by name.
    """
    [item] = desk.shelf.index.conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    ids = {
        name: desk.file(item, 2, 6 if name == names[-1][0] else 60 + last, name, last=last, folder=_SPAN_DIR)
        for name, last in names
    }
    conn = desk.shelf.index.conn
    conn.execute(
        "UPDATE media_file SET release_id = (SELECT release_id FROM media_file WHERE id = ?)"
        f" WHERE id IN ({','.join('?' * len(ids))})",
        (list(ids.values())[-1], *ids.values()),
    )
    return ids


def _held_by(desk: Desk) -> dict[str, tuple[int, ...]]:
    """What the application says each file of the second season holds.

    Args:
        desk: The desk.

    Returns:
        Its episodes, by name.
    """
    with LibraryIndex(desk.shelf.index.path).reader() as reader:
        return {one.name: tuple(one.numbers) for one in reader.episode_files() if one.season == 2}


def test_two_files_that_start_at_one_episode_each_keep_their_own_span(desk: Desk, orbit: int) -> None:
    """Correcting the triple renames it to three numbers, and the double holds its two, after it and after the undo."""
    triple, double = "S02E06-E08 - Triple.mkv", "S02E06-E07 - Double.mkv"
    ids = _orbit_two(desk, (triple, 8), (double, 7))
    assert _held_by(desk) == {triple: (6, 7, 8), double: (6, 7)}
    before = desk.tree()

    two = desk.preview(ids[triple], EpisodeTarget(1, 3, 4))
    assert two.block == "other_span"
    three = desk.preview(ids[triple], EpisodeTarget(1, 3, 5))
    assert (three.block, three.renames[0][1][:10]) == (None, "S01E03-E05")

    done = desk.corrections.correct(desk.shelf.actor, ids[triple], EpisodeTarget(1, 3, 5), seen=three.seen)
    assert _held_by(desk) == {double: (6, 7)}
    desk.undo(done.id)

    assert desk.tree() == before
    assert _held_by(desk) == {triple: (6, 7, 8), double: (6, 7)}
    ends = desk.shelf.index.conn.execute(
        "SELECT f.filename, e.number FROM media_file f JOIN media_release r ON r.id = f.release_id"
        " LEFT JOIN episode e ON e.id = r.episode_end_id WHERE f.id IN (?, ?)",
        (ids[triple], ids[double]),
    )
    assert dict(ends.fetchall()) == {triple: 8, double: 7}, "the index itself, not only its reading"


def test_a_span_other_than_the_files_own_is_refused_whoever_asks(desk: Desk, orbit: int) -> None:
    """The engine compares it, not only the form: a file of one episode never becomes one of two."""
    assert desk.preview(orbit, EpisodeTarget(1, 5, 6)).block == "other_span"
    assert (
        _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, EpisodeTarget(1, 5, 6), seen=""))[1]
        == "other_span"
    )


def test_an_id_is_never_given_twice(desk: Desk, orbit: int) -> None:
    """A page left open names an act that is over: no later one answers to its number."""
    first = _corrected(desk, orbit)
    desk.undo(first.id)

    second = _corrected(desk, orbit)

    assert second.id > first.id


@pytest.mark.parametrize("act", ["undo", "dismiss", "going_back", "going_closed"])
def test_an_act_on_a_correction_says_which_one_it_was_shown(desk: Desk, orbit: int, act: str) -> None:
    """The number of another show's correction, with what the page showed of its own: refused, nothing is touched."""
    done = _corrected(desk, orbit)
    after = desk.tree()
    call = getattr(desk.corrections, act)

    with pytest.raises(AppConflict) as refused:
        if act.startswith("going"):
            call(done.id, "what another page showed")
        else:
            call(desk.shelf.actor, done.id, seen="what another page showed")

    assert refused.value.code == "library.folders_changed"
    assert desk.tree() == after
    [still] = desk.store.corrections.corrections(since=0)
    assert (still.id, still.nfo_before) == (done.id, _NFO)


def test_closing_is_journalled_as_a_closing_of_its_own_files(desk: Desk, orbit: int) -> None:
    """It moved nothing and stopped nowhere, and a file that took the former name since is not the correction's."""
    done = _corrected(desk, orbit)
    (_season(desk) / "S01E12 - Wrong.mkv").write_bytes(b"a newcomer")
    (_season(desk) / "S01E12 - Wrong.fr.srt").write_text("its subtitle")

    desk.dismiss(done.id)

    op, path, _actor = desk.shelf.journal()[-1]
    detail = desk.shelf.journal_details()[-1]
    assert (op, Path(path).name) == ("correction-closed", "S01E05 - S1E5.mkv")
    assert detail.startswith("closed as it is: ") and "S01E05 - S1E5.fr.srt" in detail
    assert "S01E12" not in detail


def test_the_journal_says_both_names_of_a_rename(desk: Desk, orbit: int) -> None:
    """What the page reads of the video's line and of a companion's."""
    _corrected(desk, orbit)

    _total, rows = read_page(desk.shelf.data_dir / "app.db", limit=50, offset=0)

    said = {Path(one.path).name: one.renamed_to for one in rows if one.op == "move" and not one.unconfirmed}
    assert said["S01E12 - Wrong.mkv"] == "S01E05 - S1E5.mkv"
    assert said["S01E12 - Wrong.fr.srt"] == "S01E05 - S1E5.fr.srt"


def test_the_sheet_a_correction_writes_is_known_as_the_application_s(desk: Desk, orbit: int) -> None:
    """A show corrected later into another one loses it, as it loses every sheet the application wrote."""
    (_season(desk).parent / "tvshow.nfo").write_text(
        '<tvshow><title>Orbit</title><uniqueid type="tvdb" default="true">501</uniqueid></tvshow>'
    )
    _corrected(desk, orbit)

    sheet = _season(desk) / "S01E05 - S1E5.nfo"
    app_db = desk.shelf.data_dir / "app.db"
    assert WrittenFiles(app_db)._written_for(sheet) == media_named_by(_season(desk).parent) != frozenset()
