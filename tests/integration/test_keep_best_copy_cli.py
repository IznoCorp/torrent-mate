"""``library-keep-best-copy``: the best copy of a medium held in several folders stays.

The copies are scored by the configured acquisition ranking on the index's own facts. Dry run
unless ``--apply``; a group the facts do not settle is kept whole, with its reason. Temporary
folders, a temporary index and a temporary ``acquire.db`` only.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import json5
import pytest

from personalscraper import lock
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.library import deleting
from personalscraper.app.library.copies import GroupReport, KeptWhole
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import MaintenanceJob, RunKind, RunRequest, RunTrigger
from personalscraper.commands.library.keep_best_copy import _group_lines
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.i18n import Language, t, use_language
from personalscraper.indexer.destructive_journal import INTENT_PREFIX
from personalscraper.indexer.mediainfo import MediaInfoUnavailableError
from personalscraper.indexer.repair import repair_content_drift
from personalscraper.indexer.schema import MediaStreamRow
from personalscraper.indexer.unread_videos import ENRICH_DUE_SQL
from tests._doubles.write_hold import free_hold
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, run_cli

_RANKING = Path(__file__).resolve().parents[2] / "config.example" / "ranking.json5"

#: Video facts as the scanner stores them: ``(codec id, width, height)``.
_UHD = ("V_MPEGH/ISO/HEVC", 3840, 1600)
_HD = ("V_MPEG4/ISO/AVC", 1920, 800)
_HD_IN_A_WRAPPER = ("V_MS/VFW/FOURCC / H264", 1920, 800)
_FRENCH_TRUEHD = (("A_TRUEHD", "fre"),)
_FRENCH_AC3 = (("A_AC3", "fre"),)


@dataclass
class Shelf:
    """A temporary library: two disks, one index, one ``acquire.db``."""

    conn: sqlite3.Connection
    config: Config
    db_path: Path
    roots: dict[int, Path]

    def movie(self, title: str = "Film (2020)", tmdb: str = "11") -> int:
        """Insert one movie row and its default release.

        Args:
            title: The row's title.
            tmdb: Its TMDB id.

        Returns:
            The release id both copies' files hang from.
        """
        item = self._item("movie", title, {"tmdb": {"series_id": tmdb, "episode_id": None}})
        release = self.conn.execute("INSERT INTO media_release(item_id) VALUES (?)", (item,)).lastrowid
        assert release is not None
        return release

    def show(self, episodes: int = 2) -> list[int]:
        """Insert one show row with a season of *episodes*.

        Args:
            episodes: How many episodes the season holds.

        Returns:
            One release id per episode, from episode 1.
        """
        item = self._item("show", "Show (2020)", {"tvdb": {"series_id": "21", "episode_id": None}})
        season = self.conn.execute("INSERT INTO season(item_id, number) VALUES (?, 1)", (item,)).lastrowid
        releases: list[int] = []
        for number in range(1, episodes + 1):
            episode = self.conn.execute(
                "INSERT INTO episode(season_id, number) VALUES (?, ?)", (season, number)
            ).lastrowid
            release = self.conn.execute("INSERT INTO media_release(episode_id) VALUES (?)", (episode,)).lastrowid
            assert release is not None
            releases.append(release)
        return releases

    def _item(self, kind: str, title: str, ids: dict[str, Any]) -> int:
        """Insert one ``media_item`` row."""
        item = self.conn.execute(
            "INSERT INTO media_item(kind, title, title_sort, category_id, date_created, date_modified,"
            " external_ids_json) VALUES (?, ?, ?, 'movies', 0, 0, ?)",
            (kind, title, title, json.dumps(ids)),
        ).lastrowid
        assert item is not None
        return item

    def file(
        self,
        release: int,
        disk: int,
        rel_dir: str,
        name: str,
        *,
        video: tuple[str, int, int] = _UHD,
        audio: Sequence[tuple[str, str]] = _FRENCH_TRUEHD,
        size: int = 4,
        duration: int | None = 6_000_000,
    ) -> Path:
        """Write one video file and its index rows.

        Args:
            release: The release the file belongs to.
            disk: The disk id, 1 or 2.
            rel_dir: Its directory below the disk's root.
            name: Its filename.
            video: ``(codec id, width, height)``.
            audio: One ``(codec id, language)`` per audio track.
            size: Its size in bytes.
            duration: Its duration in milliseconds, ``None`` when the index holds none.

        Returns:
            The file's path.
        """
        path = self.roots[disk] / rel_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        modified = path.stat().st_mtime_ns
        self.conn.execute("INSERT OR IGNORE INTO path(disk_id, rel_path) VALUES (?, ?)", (disk, rel_dir))
        (path_id,) = self.conn.execute(
            "SELECT id FROM path WHERE disk_id = ? AND rel_path = ?", (disk, rel_dir)
        ).fetchone()
        file_id = self.conn.execute(
            "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, oshash, scan_generation,"
            " last_verified_at, enriched_at) VALUES (?, ?, ?, ?, ?, '0', 1, 1, ?)",
            (release, path_id, name, size, modified, modified // 1_000_000_000 + 60),  # read after each write
        ).lastrowid
        self.conn.execute(
            "INSERT INTO media_stream(file_id, idx, kind, codec, width, height, duration_ms)"
            " VALUES (?, 0, 'video', ?, ?, ?, ?)",
            (file_id, *video, duration),
        )
        for index, (codec, language) in enumerate(audio, start=1):
            self.conn.execute(
                "INSERT INTO media_stream(file_id, idx, kind, codec, lang) VALUES (?, ?, 'audio', ?, ?)",
                (file_id, index, codec, language),
            )
        return path

    def run(self, *args: str) -> Any:
        """Run the command over this library, the hand commands' guard stood down.

        These tests hold the deletion's own guard (the writers, the folder locks); the guard that stands before
        the command is ``tests/commands/test_catalogue_hold.py``'s.
        """
        with (
            patch("personalscraper.conf.loader.load_config", return_value=self.config),
            patch("personalscraper.cli_helpers.catalogue_hold.write_hold", new_callable=free_hold),
        ):
            return run_cli([*args])

    def payload(self, *args: str) -> dict[str, Any]:
        """Run the command with ``--format json`` and decode what it printed."""
        result = self.run("--format", "json", "library-keep-best-copy", *args)
        raw = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
        assert "{\n" in raw, result.output
        answer: dict[str, Any] = json.loads(raw[raw.find("{\n") :])
        # Exit 1 when a file that should have gone did not, and on no other run.
        assert result.exit_code == int(bool(answer["apply"] and answer["failed"])), result.output
        return answer

    def journal(self) -> list[str]:
        """The paths the destruction journal holds."""
        return [row[0] for row in self.journal_rows("SELECT path FROM destructive_op ORDER BY id")]

    def journal_rows(self, sql: str) -> list[tuple[Any, ...]]:
        """Run one read query on the destruction journal (``app.db``)."""
        journal = sqlite3.connect(str(self.config.app_db_path))
        try:
            return journal.execute(sql).fetchall()
        finally:
            journal.close()


@pytest.fixture
def shelf(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Iterator[Shelf]:
    """Two mounted disks as temporary folders, an empty index, an empty ``acquire.db``, no Plex."""
    monkeypatch.setenv("PLEX_TOKEN", "")
    roots = {disk: (tmp_path / f"Disk{disk}" / "medias").resolve() for disk in (1, 2)}
    mounts = {root.parent for root in roots.values()} | {Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
    db_path = make_synthetic_db(tmp_path)
    ranking = RankingConfig.model_validate(json5.loads(_RANKING.read_text(encoding="utf-8"))["ranking"])
    config = make_test_config_with_db(test_config, db_path).model_copy(update={"ranking": ranking})
    assert config.acquire.db_path is not None and config.acquire.db_path.is_relative_to(tmp_path)
    store = build_acquire_store(config.acquire)
    store.seed.find_active_by_hash("")  # the store opens, and creates its file, on first use
    store.close()
    ensure_app_schema(config.app_db_path)
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    for disk, root in roots.items():
        root.mkdir(parents=True)
        conn.execute(
            "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (?, ?, ?, ?, 1)",
            (disk, f"u{disk}", f"Disk{disk}", str(root)),
        )
    yield Shelf(conn, config, db_path, roots)
    conn.close()


_FOLDER = "movies/Film (2020)"
_SEASON = "series/Show (2020)/Saison 01"


def test_the_lesser_copy_goes_only_with_apply(shelf: Shelf) -> None:
    """The dry run names the verdict, each copy's facts and score; ``--apply`` deletes the lesser one alone."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "fr-FR"),))
    # 3 % shorter: another cut of the credits, not a truncated file.
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_IN_A_WRAPPER, audio=_FRENCH_AC3, duration=5_820_000)
    shelf.conn.execute(
        "INSERT INTO item_attribute(item_id, key, value) VALUES (1, 'dispatch_path', ?), (1, 'dispatch_disk', 'Disk2')",
        (str(lesser.parent),),
    )

    for language in (Language.EN, Language.FR):
        with use_language(language):
            printed = shelf.run("library-keep-best-copy")
            summary = t("cli_library.keep_best_copy.summary_dry_run", copies=1, kept=0)
        assert printed.exit_code == 0, printed.output
        # The readable output reached its last line: a failed rendering falls back to the raw payload.
        assert summary in printed.output, printed.output
        assert "1:40:00" in printed.output and "1:37:00" in printed.output, printed.output
    dry = shelf.payload()

    assert lesser.exists() and best.exists() and shelf.journal() == []
    [group] = dry["groups"]
    assert (group["reason"], dry["to_delete"]) == (None, 1)
    kept, doomed = group["copies"]
    assert (kept["folder"], kept["verdict"], kept["score"]) == (f"Disk1:{_FOLDER}", "keep", 180)
    assert (doomed["folder"], doomed["verdict"], doomed["score"]) == (f"Disk2:{_FOLDER}", "delete", 129)
    [facts] = doomed["files"]
    assert facts["duration_ms"] == 5_820_000
    assert (facts["resolution"], facts["codec"], facts["audio"], facts["language"]) == (
        "1080p",
        "x264",
        ["AC3"],
        "FRENCH",
    )

    done = shelf.payload("--apply")

    assert done["deleted"] == 1
    assert not lesser.parent.exists() and best.exists()
    # Two rows (R-5): the intent before the unlink, then the act.
    assert shelf.journal() == [str(lesser.parent)] * 2
    details = [str(row[0]) for row in shelf.journal_rows("SELECT detail FROM destructive_op ORDER BY id")]
    assert details[0].startswith(INTENT_PREFIX) and not details[1].startswith(INTENT_PREFIX)
    live = shelf.conn.execute("SELECT path_id FROM media_file WHERE deleted_at IS NULL").fetchall()
    assert len(live) == 1
    attributes = dict(shelf.conn.execute("SELECT key, value FROM item_attribute").fetchall())
    assert attributes == {"dispatch_path": str(best.parent), "dispatch_disk": "Disk1"}
    assert shelf.payload("--apply")["groups"] == []


def test_the_page_is_given_each_copys_exact_bytes(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run asked from the interface words no size: it sends the bytes, and a small copy is never « 0 »."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "fr-FR"),))
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_IN_A_WRAPPER, audio=_FRENCH_AC3, duration=5_820_000)
    monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", "run-1")

    printed = shelf.run("library-keep-best-copy")

    assert printed.exit_code == 0, printed.output
    raw = re.sub(r"\x1b\[[0-9;]*m", "", printed.stdout)
    [line] = [one for one in raw.splitlines() if one.startswith('{"apply"')]
    [group] = json.loads(line)["copy_groups"]
    copies = [note for note in group["notes"] if isinstance(note, dict)]
    assert [note["size_bytes"] for note in copies] == [best.stat().st_size, lesser.stat().st_size]
    assert all("%size%" in note["text"] for note in copies)


def _tie(shelf: Shelf) -> None:
    """Two copies with the same facts."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    shelf.file(release, 2, _FOLDER, "Film.mkv")


def _heavier_lesser_copy(shelf: Shelf) -> None:
    """An x264 MKV of 6 beside an x265 MP4 of 4: the ranking marks the lighter one better."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", video=_HD, size=6)
    shelf.file(release, 2, _FOLDER, "Film.mp4", video=("V_MPEGH/ISO/HEVC", 1920, 800), size=4)


def _heavier_copy_of_a_show(shelf: Shelf) -> None:
    """One episode of the lesser copy weighs more, the whole of it less."""
    first, second = shelf.show()
    for disk, video, sizes in ((1, _UHD, (9, 4)), (2, _HD, (3, 6))):
        shelf.file(first, disk, _SEASON, "S01E01 - A.mkv", video=video, size=sizes[0])
        shelf.file(second, disk, _SEASON, "S01E02 - B.mkv", video=video, size=sizes[1])


def _heavier_third_copy(shelf: Shelf) -> None:
    """Of two lesser copies, one weighs more than the best: neither goes."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, size=2)
    shelf.file(release, 2, "movies/Film bis (2020)", "Film.mkv", video=_HD, size=9)


def _two_copies_told_apart_by_their_size_alone(shelf: Shelf) -> None:
    """The same facts, one six gigabytes heavier: the weight says nothing of the quality."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", size=4)
    shelf.file(release, 2, _FOLDER, "Film.mkv", size=10)


def _unknown_codec(shelf: Shelf) -> None:
    """A copy in a codec the translation does not know."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=("V_QUICKTIME", 1920, 800))


def _language_only_the_lesser_holds(shelf: Shelf) -> None:
    """The lesser copy alone holds an English track."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, audio=(("A_AC3", "fre"), ("A_AC3", "eng")))


def _french_subtitle_only_the_lesser_holds(shelf: Shelf) -> None:
    """No French audio anywhere, and the lesser copy alone holds a French subtitle."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "eng"),))
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, audio=(("A_AC3", "eng"),))
    lesser.with_name("Film.fr.srt").write_text("1", encoding="utf-8")


def _subtitle_of_no_episode_in_the_best_copy(shelf: Shelf) -> None:
    """The best copy's French subtitle is named after no episode: it covers none for certain."""
    [first] = shelf.show(1)
    best = shelf.file(first, 1, _SEASON, "S01E01 - A.mkv", audio=(("A_TRUEHD", "eng"),))
    lesser = shelf.file(first, 2, _SEASON, "S01E01 - A.mkv", video=_HD, audio=(("A_AC3", "eng"),))
    lesser.with_name("S01E01 - A.fr.srt").write_text("1", encoding="utf-8")
    best.with_name("French.srt").write_text("1", encoding="utf-8")


def _unmounted_disk(shelf: Shelf) -> None:
    """One copy on a disk the index says is not mounted."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    shelf.conn.execute("UPDATE disk SET is_mounted = 0, mount_path = NULL WHERE id = 2")


def _seed_obligation(shelf: Shelf) -> None:
    """The lesser copy still owes seeding."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    store = build_acquire_store(shelf.config.acquire)
    store.seed.add(
        SeedObligation(
            info_hash="a" * 40,
            source_tracker="c411",
            min_seed_time_s=3600,
            min_ratio=1.0,
            added_at=int(time.time()),
            dispatched_path=str(lesser),
        )
    )
    store.close()


def _file_the_index_does_not_hold(shelf: Shelf) -> None:
    """The lesser folder holds a video no index row knows."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    lesser.with_name("Bonus.mkv").write_bytes(b"x")


def _missing_episode(shelf: Shelf) -> None:
    """The second copy of a show lacks an episode."""
    first, second = shelf.show()
    shelf.file(first, 1, _SEASON, "S01E01 - A.mkv")
    shelf.file(second, 1, _SEASON, "S01E02 - B.mkv")
    shelf.file(first, 2, _SEASON, "S01E01 - A.mkv", video=_HD)


def _two_specials_of_one_number(shelf: Shelf) -> None:
    """Two copies of a show whose special of one number is not the same: one of them would be lost."""
    [release] = shelf.show(1)
    shelf.conn.execute("UPDATE season SET number = 0")
    folder = _SEASON.replace("Saison 01", "Saison 00")
    shelf.file(release, 1, folder, "S00E01 - A TV Film.mkv")
    shelf.file(release, 2, folder, "S00E01 - Opening.mkv", video=_HD)


def _two_specials_without_a_title(shelf: Shelf) -> None:
    """Two copies of a show hold « S00E01.mkv »: one name on two disks is no proof of one special."""
    [release] = shelf.show(1)
    shelf.conn.execute("UPDATE season SET number = 0")
    folder = _SEASON.replace("Saison 01", "Saison 00")
    shelf.file(release, 1, folder, "S00E01.mkv")
    shelf.file(release, 2, folder, "S00E01.mkv", video=_HD)


def _double_episode(shelf: Shelf) -> None:
    """A double-episode file against a single one linked to the same index episode."""
    first, _second = shelf.show()
    shelf.file(first, 1, _SEASON, "S01E01 - A.mkv")
    shelf.file(first, 2, _SEASON, "S01E01-E02 - A.mkv", video=_HD)


def _truncated_film(shelf: Shelf) -> None:
    """The better defined copy lasts half as long: a truncated file would take the whole one's place."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", duration=3_000_000)
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)


def _truncated_episode(shelf: Shelf) -> None:
    """One episode of the better copy is cut short, the others agree."""
    first, second = shelf.show()
    shelf.file(first, 1, _SEASON, "S01E01 - A.mkv")
    shelf.file(second, 1, _SEASON, "S01E02 - B.mkv", duration=5_000_000)
    shelf.file(first, 2, _SEASON, "S01E01 - A.mkv", video=_HD)
    shelf.file(second, 2, _SEASON, "S01E02 - B.mkv", video=_HD)


def _duration_not_held(shelf: Shelf) -> None:
    """The index holds no duration for one copy."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, duration=None)


def _two_copies(
    shelf: Shelf,
    first: tuple[str, str, str],
    second: tuple[str, str, str],
) -> None:
    """Two copies of one film, each ``(video codec id, audio codec id, audio language)``."""
    release = shelf.movie()
    for disk, (video, audio, language) in ((1, first), (2, second)):
        shelf.file(release, disk, _FOLDER, "Film.mkv", video=(video, 720, 400), audio=((audio, language),))


def _aac_and_xvid_spelt_two_ways(shelf: Shelf) -> None:
    """The same facts as two containers write them: they tie, they are not unknown."""
    _two_copies(shelf, ("XVID", "A_AAC-2", "fr"), ("V_MS/VFW/FOURCC / XVID", "A_AAC-5", "fr-CA"))


def _older_codecs(shelf: Shelf) -> None:
    """DivX 3 and Microsoft MPEG-4 v2 are named; the ranking gives neither a point."""
    _two_copies(shelf, ("DIV3", "55", "fre"), ("MP42", "55", "fra"))


def _wrapper_naming_no_codec(shelf: Shelf) -> None:
    """A VFW wrapper alone does not say what it holds."""
    _two_copies(shelf, ("V_MPEG4/ISO/AVC", "2000", "fr"), ("V_MS/VFW/FOURCC", "2000", "fr"))


def _private_language_code(shelf: Shelf) -> None:
    """A code of the private range names no language."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "qaa"),))
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, audio=(("A_AC3", "qaa"),))


def _language_written_as_not_known(shelf: Shelf) -> None:
    """Words for « no language » are not languages."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "non défini"),))
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, audio=(("A_AC3", "unk"),))


def _language_written_as_unknown_in_full(shelf: Shelf) -> None:
    """« unknown » on both copies is no language they share: either may be the French one."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "unknown"),))
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, audio=(("A_AC3", "Unknown"),))


def _lesser_copy_in_a_language_nobody_knows(shelf: Shelf) -> None:
    """A word that is no language's name is not taken for the French of the better copy."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "fre"),))
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, audio=(("A_AC3", "klingon"),))


def _french_track_that_names_no_language(shelf: Shelf) -> None:
    """The lesser copy's only track is French and names no language: MediaInfo gives it « en », no « eng »."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "eng"),))
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, audio=(("A_AC3", "en"),))


def _replaced_since_enrichment(shelf: Shelf) -> None:
    """The better copy was replaced and re-read by the drift repair; its streams describe the old file."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv")
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    best.write_bytes(b"y" * 15)
    (file_id,) = shelf.conn.execute("SELECT min(id) FROM media_file").fetchone()
    repair_content_drift(shelf.conn, file_id)


def _replaced_by_an_older_file(shelf: Shelf) -> None:
    """The better copy was replaced by a file dated before the enrichment, then a full scan read it."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv")
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    file_id, enriched_at = shelf.conn.execute("SELECT id, enriched_at FROM media_file ORDER BY id").fetchone()
    best.write_bytes(b"y" * 15)
    os.utime(best, (enriched_at - 3600, enriched_at - 3600))
    shelf.conn.execute(
        "UPDATE media_file SET size_bytes = 15, mtime_ns = ?, ctime_ns = ? WHERE id = ?",
        (best.stat().st_mtime_ns, (enriched_at + 60) * 1_000_000_000, file_id),
    )


def _replaced_since_the_last_scan(shelf: Shelf) -> None:
    """The better copy was replaced by a file of the same size the index has not seen yet."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv")
    shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    later = best.stat().st_mtime + 60
    os.utime(best, (later, later))


def _corrected_by_hand(shelf: Shelf) -> None:
    """The NFO of the lesser folder was corrected outside the application: it is another film."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    lesser.with_name("movie.nfo").write_text('<movie><uniqueid type="tmdb">12</uniqueid></movie>')


@pytest.mark.parametrize(
    ("seed", "reason"),
    [
        (_tie, "tie"),
        (_two_copies_told_apart_by_their_size_alone, "tie"),
        (_heavier_lesser_copy, "lesser_heavier"),
        (_heavier_copy_of_a_show, "lesser_heavier"),
        (_heavier_third_copy, "lesser_heavier"),
        (_corrected_by_hand, "another_medium"),
        (_unknown_codec, "facts_missing"),
        (_language_only_the_lesser_holds, "audio_language_lost"),
        (_french_subtitle_only_the_lesser_holds, "french_subtitle_lost"),
        (_subtitle_of_no_episode_in_the_best_copy, "french_subtitle_lost"),
        (_unmounted_disk, "disk_unmounted"),
        (_seed_obligation, "seed_owed"),
        (_file_the_index_does_not_hold, "files_differ"),
        (_missing_episode, "episodes_differ"),
        (_two_specials_of_one_number, "episodes_differ"),
        (_two_specials_without_a_title, "episodes_differ"),
        (_double_episode, "episodes_differ"),
        (_truncated_film, "durations_differ"),
        (_truncated_episode, "durations_differ"),
        (_duration_not_held, "facts_missing"),
        (_aac_and_xvid_spelt_two_ways, "tie"),
        (_older_codecs, "tie"),
        (_wrapper_naming_no_codec, "facts_missing"),
        (_private_language_code, "facts_missing"),
        (_language_written_as_not_known, "facts_missing"),
        (_language_written_as_unknown_in_full, "facts_missing"),
        (_lesser_copy_in_a_language_nobody_knows, "audio_language_lost"),
        (_french_track_that_names_no_language, "facts_missing"),
        (_replaced_since_enrichment, "facts_missing"),
        (_replaced_by_an_older_file, "facts_missing"),
        (_replaced_since_the_last_scan, "facts_missing"),
    ],
)
def test_a_group_the_facts_do_not_settle_is_kept_whole(
    shelf: Shelf, seed: Callable[[Shelf], None], reason: str
) -> None:
    """Even with ``--apply``, nothing of the group goes, and its reason is reported."""
    seed(shelf)
    before = sorted(path for root in shelf.roots.values() for path in root.rglob("*"))

    done = shelf.payload("--apply")

    assert [group["reason"] for group in done["groups"]] == [reason]
    assert {copy["verdict"] for copy in done["groups"][0]["copies"]} == {"kept"}
    assert done["deleted"] == 0
    assert sorted(path for root in shelf.roots.values() for path in root.rglob("*")) == before
    assert shelf.journal() == []


def test_a_file_the_deletion_would_lose_keeps_the_group_whole(shelf: Shelf) -> None:
    """A lesser copy goes with its metadata and extras alone; any other file keeps the group, and is named."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    for disposable in ("Film.nfo", "poster.jpg", ".DS_Store", "Film-trailer.mp4"):
        lesser.with_name(disposable).write_bytes(b"x")
    audio = lesser.with_name("Film.eng.mka")
    audio.write_bytes(b"x")

    kept = shelf.payload("--apply")

    [group] = kept["groups"]
    assert (group["reason"], group["detail"]) == ("other_files", f"Disk2:{_FOLDER}/Film.eng.mka")
    assert kept["deleted"] == 0 and lesser.exists() and shelf.journal() == []

    audio.unlink()

    assert shelf.payload("--apply")["deleted"] == 1
    assert not lesser.parent.exists()


def test_the_hint_plex_reads_goes_with_the_copy_it_describes(shelf: Shelf) -> None:
    """The application writes « .plexmatch » in every folder it scrapes: it held every lesser copy back."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    lesser.with_name(".plexmatch").write_text("# written by the scrape\ntitle: Film\ntmdbid: 12\n")

    assert shelf.payload("--apply")["deleted"] == 1
    assert not lesser.parent.exists()


def test_a_hint_that_says_more_than_who_the_folder_is_keeps_the_copy(shelf: Shelf) -> None:
    """A line placing a file as an episode was written by hand: lost with it, so the copy stays and it is named."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv")
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    lesser.with_name(".plexmatch").write_text("title: Film\nep: S01E01: Film.mkv\n")

    [group] = shelf.payload("--apply")["groups"]

    assert (group["reason"], group["detail"]) == ("other_files", f"Disk2:{_FOLDER}/.plexmatch")
    assert lesser.exists()


def test_a_half_failed_deletion_points_nothing_at_the_emptied_folder(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder that cannot be removed has lost its video: the index and the dispatch follow the copy kept."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv")
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    lesser.with_name("ghost.jpg").write_bytes(b"x")
    shelf.conn.execute(
        "INSERT INTO item_attribute(item_id, key, value) VALUES (1, 'dispatch_path', ?), (1, 'dispatch_disk', 'Disk2')",
        (str(lesser.parent),),
    )
    unlink = os.unlink

    def unreachable_entry(path: Any, *args: Any, **kwargs: Any) -> None:
        # An entry NTFS-macFUSE lists but cannot unlink: the folder's final rmdir then fails.
        if os.fspath(path).endswith("ghost.jpg"):
            raise FileNotFoundError(path)
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", unreachable_entry)

    done = shelf.payload("--apply")

    assert [copy["verdict"] for copy in done["groups"][0]["copies"]] == ["keep", "failed"]
    assert lesser.parent.exists() and not lesser.exists()
    attributes = dict(shelf.conn.execute("SELECT key, value FROM item_attribute").fetchall())
    assert attributes == {"dispatch_path": str(best.parent), "dispatch_disk": "Disk1"}
    live = shelf.conn.execute(
        "SELECT p.disk_id FROM media_file f JOIN path p ON p.id = f.path_id WHERE f.deleted_at IS NULL"
    ).fetchall()
    assert live == [(1,)]


@pytest.mark.parametrize(("env_uid", "journaled"), [("keepbestrun", "keepbestrun"), (None, None)])
def test_the_lesser_copy_is_journaled_under_the_runs_uid(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, env_uid: str | None, journaled: str | None
) -> None:
    """Launched by the maintenance runner, the deletion's journal row names its run; typed by hand, none."""
    if env_uid is None:
        monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    else:
        monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", env_uid)
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "fr-FR"),))
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_IN_A_WRAPPER, audio=_FRENCH_AC3, duration=5_820_000)

    assert shelf.payload("--apply")["deleted"] == 1

    rows = shelf.journal_rows("SELECT path, actor, run_uid, detail FROM destructive_op ORDER BY id")
    # Two rows (R-5): the intent before the unlink, then the act, both under the run's uid.
    assert [(path, run_uid) for path, _actor, run_uid, _detail in rows] == [(str(lesser.parent), journaled)] * 2
    assert [str(row[3]).startswith(INTENT_PREFIX) for row in rows] == [True, False]
    assert rows[0][1].startswith("cli:")


def _the_maintenance_requests_command(shelf: Shelf, monkeypatch: pytest.MonkeyPatch, *, named: bool) -> None:
    """Admit a maintenance request whose worker is alive, and run this process as its command.

    ``PERSONALSCRAPER_RUN_UID`` names the request unless *named* is false.

    Args:
        shelf: The library, whose configuration names the data folder.
        monkeypatch: Pytest's patcher.
        named: Whether the environment names the request.
    """
    data_dir = shelf.config.paths.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    request = RunRequest.ask(
        RunKind.MAINTENANCE,
        RunTrigger.WEB,
        MaintenanceJob(action="library-keep-best-copy", dry_run=False),
        AccountId("account-a"),
        time.time() - 1,
    )
    request.admit(os.getpid(), time.time())
    store = AppStore(store_path(data_dir, StoreName.APP))
    try:
        store.runs.insert(request)
    finally:
        store.close()
    if named:
        monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", request.uid)
    else:
        monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)


def test_a_maintenance_commands_own_apply_deletes_under_its_request(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command runs under its request: that request is not a writer against its deletion."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "fr-FR"),))
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_IN_A_WRAPPER, audio=_FRENCH_AC3, duration=5_820_000)
    _the_maintenance_requests_command(shelf, monkeypatch, named=True)

    assert shelf.payload("--apply")["deleted"] == 1

    assert best.exists() and not lesser.parent.exists()


def test_the_same_apply_typed_beside_a_running_request_is_refused(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The request is admitted and the command is not its own: the deletion is refused, nothing deleted."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "fr-FR"),))
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_IN_A_WRAPPER, audio=_FRENCH_AC3, duration=5_820_000)
    _the_maintenance_requests_command(shelf, monkeypatch, named=False)

    refused = shelf.run("--format", "json", "library-keep-best-copy", "--apply")

    assert refused.exit_code == 1, refused.output
    assert lesser.exists() and shelf.journal() == []


def _two_copies_to_settle(shelf: Shelf) -> tuple[Path, Path]:
    """One film on both disks, the second the lesser copy.

    Args:
        shelf: The temporary library.

    Returns:
        The best copy's file and the lesser copy's file.
    """
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "fr-FR"),))
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_IN_A_WRAPPER, audio=_FRENCH_AC3, duration=5_820_000)
    return best, lesser


def test_a_tunnel_filing_into_the_lesser_copys_folder_is_waited_for(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deletion takes the lesser copy's folder lock: held by a dispatch past the bound, nothing goes."""
    best, lesser = _two_copies_to_settle(shelf)
    monkeypatch.setitem(deleting.LibraryDeletion._hold.__kwdefaults__, "wait_s", 0.3)

    with lock.library_folder_lock(lesser.parent, shelf.config.paths.data_dir, timeout=0):
        refused = shelf.run("--format", "json", "library-keep-best-copy", "--apply")

    assert refused.exit_code == 1, refused.output
    assert best.exists() and lesser.exists() and shelf.journal() == []
    assert shelf.payload("--apply")["deleted"] == 1
    assert best.exists() and not lesser.parent.exists()


def test_a_tunnel_filing_into_the_lesser_copys_folder_under_the_index_spelling_is_waited_for(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The index spells the disk through a symlink: the dispatch's lock on that spelling still holds the deletion."""
    best, lesser = _two_copies_to_settle(shelf)
    link = tmp_path / "Disk2-link"
    link.symlink_to(shelf.roots[2])
    shelf.conn.execute("UPDATE disk SET mount_path = ? WHERE id = 2", (str(link),))
    monkeypatch.setitem(deleting.LibraryDeletion._hold.__kwdefaults__, "wait_s", 0.3)

    with lock.library_folder_lock(link / _FOLDER, shelf.config.paths.data_dir, timeout=0):
        refused = shelf.run("--format", "json", "library-keep-best-copy", "--apply")

    assert refused.exit_code == 1, refused.output
    assert best.exists() and lesser.exists() and shelf.journal() == []


def test_the_lesser_copys_files_leave_the_index_with_their_tombstones(shelf: Shelf) -> None:
    """Each file of a deleted lesser copy is retired as the scanner retires one: ``deleted_at`` and its tombstone.

    Row 662 (IX-17): the copy's files were marked deleted with no ``deleted_item`` row, the one soft-delete
    of the index that left no trace of what it retired.
    """
    _best, lesser = _two_copies_to_settle(shelf)
    (lesser_id,) = shelf.conn.execute(
        "SELECT f.id FROM media_file f JOIN path p ON p.id = f.path_id WHERE p.disk_id = 2"
    ).fetchone()

    assert shelf.payload("--apply")["deleted"] == 1

    tombstones = shelf.conn.execute("SELECT kind, original_id, reason, payload_json FROM deleted_item").fetchall()
    assert [(kind, original, reason) for kind, original, reason, _payload in tombstones] == [
        ("file", lesser_id, "lesser_copy_deleted")
    ]
    assert json.loads(tombstones[0][3])["filename"] == lesser.name
    (deleted_at,) = shelf.conn.execute("SELECT deleted_at FROM media_file WHERE id = ?", (lesser_id,)).fetchone()
    assert deleted_at is not None


def test_a_file_filed_into_the_lesser_copy_before_its_lock_is_taken_keeps_the_group_whole(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copies are judged again once their folders are held: a file filed after the first judgement is kept.

    Row 662 (N-5): the deletion judged the copies, then took their folder locks (waiting out a dispatch
    filing into the lesser one), then deleted on the first judgement, the new file with it.
    """
    best, lesser = _two_copies_to_settle(shelf)
    filed = lesser.with_name("Film.eng.mka")
    hold = deleting.LibraryDeletion._hold

    def filed_then_held(self: deleting.LibraryDeletion, held: Any, plans: Any) -> None:
        # A dispatch files into the lesser copy and lets go of its folder just before the lock is taken.
        filed.write_bytes(b"x")
        hold(self, held, plans)

    monkeypatch.setattr(deleting.LibraryDeletion, "_hold", filed_then_held)

    done = shelf.payload("--apply")

    [group] = done["groups"]
    assert (group["reason"], group["detail"]) == ("other_files", f"Disk2:{_FOLDER}/Film.eng.mka")
    assert [copy["verdict"] for copy in group["copies"]] == ["kept", "kept"]
    assert done["deleted"] == 0
    assert filed.is_file() and lesser.is_file() and best.is_file()
    assert shelf.journal() == []


def test_a_group_judged_again_to_delete_a_folder_not_held_is_kept_whole(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index changed while the locks were awaited and the other copy is now the lesser: neither goes.

    Only the folders held may be deleted; the copy chosen anew was not held (row 662, N-5).
    """
    best, lesser = _two_copies_to_settle(shelf)
    hold = deleting.LibraryDeletion._hold

    def swapped_then_held(self: deleting.LibraryDeletion, held: Any, plans: Any) -> None:
        # A rescan, meanwhile, recorded each copy's facts as the other's: the kept copy becomes the lesser.
        streams = dict(shelf.conn.execute("SELECT file_id, codec FROM media_stream WHERE kind = 'video'").fetchall())
        (first, codec_first), (second, codec_second) = sorted(streams.items())
        shelf.conn.execute("UPDATE media_stream SET file_id = -1 WHERE file_id = ?", (first,))
        shelf.conn.execute("UPDATE media_stream SET file_id = ? WHERE file_id = ?", (first, second))
        shelf.conn.execute("UPDATE media_stream SET file_id = ? WHERE file_id = -1", (second,))
        hold(self, held, plans)

    monkeypatch.setattr(deleting.LibraryDeletion, "_hold", swapped_then_held)

    done = shelf.payload("--apply")

    [group] = done["groups"]
    assert group["reason"] == "files_differ"
    assert [copy["verdict"] for copy in group["copies"]] == ["kept", "kept"]
    assert done["deleted"] == 0
    assert best.is_file() and lesser.is_file()
    assert shelf.journal() == []


def test_the_lesser_copys_deletion_drains_the_event_it_published(shelf: Shelf) -> None:
    """Row 885: the lesser folder's deletion event is applied by the command itself, nothing left pending."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "fr-FR"),))
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_IN_A_WRAPPER, audio=_FRENCH_AC3, duration=5_820_000)

    assert shelf.payload("--apply")["deleted"] == 1

    assert not lesser.parent.exists()
    statuses = shelf.conn.execute("SELECT status, COUNT(*) FROM index_outbox GROUP BY status").fetchall()
    assert dict(statuses) == {"done": 1}


def test_a_track_that_names_no_language_is_said_so_and_never_without_french(shelf: Shelf) -> None:
    """The copy is not said English, nor « VO »: what its track speaks is not known."""
    _french_track_that_names_no_language(shelf)

    (group,) = shelf.payload()["groups"]
    (named,), (unnamed,) = (copy["files"] for copy in group["copies"])

    assert (named["language"], named["audio_languages"], named["audio_unnamed"]) == ("VO", ["en"], False)
    assert (unnamed["language"], unnamed["audio_languages"], unnamed["audio_unnamed"]) == (None, [], True)
    assert group["detail"].endswith("audio language not named")


def test_a_french_written_in_full_is_the_french_of_the_other_copy(shelf: Shelf) -> None:
    """The better copy names its audio « Français »: it is French, and the copy kept, never the one to go."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv", audio=(("A_TRUEHD", "Français"),))
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD, audio=_FRENCH_AC3)

    done = shelf.payload("--apply")

    assert (done["deleted"], best.is_file(), lesser.exists()) == (1, True, False)


@pytest.mark.parametrize(("title", "ietf"), [("Anglais VO", None), ("", "en"), ("Français", None)])
def test_what_a_title_says_of_a_track_deletes_no_copy(shelf: Shelf, title: str, ietf: str | None) -> None:
    """The sheet names the track by its title; the choice between two copies still takes it for unnamed.

    Killed by: reading ``shown_language`` where a copy is chosen, which would let the lesser one go.
    """
    _, lesser = _two_copies_to_settle(shelf)
    shelf.conn.execute(
        "UPDATE media_stream SET lang = NULL, title = ?, lang_ietf = ? WHERE kind = 'audio'", (title, ietf)
    )

    done = shelf.payload("--apply")

    assert (done["deleted"], lesser.is_file()) == (0, True)
    assert done["groups"][0]["detail"].endswith("audio language not named")


def test_the_page_names_the_file_that_holds_a_copy_back() -> None:
    """The maintenance page's lines said a file would be lost, and not which."""
    held = f"Disk2:{_FOLDER}/Film.eng.mka"
    group = GroupReport("tmdb", "1", 1, "Film", KeptWhole.OTHER_FILES, held, ())

    assert held in "\n".join(_group_lines(group))


@pytest.mark.parametrize("seed", [_replaced_since_the_last_scan, _duration_not_held, _unknown_codec])
def test_the_missing_fact_is_said_in_the_persons_language(shelf: Shelf, seed: Callable[[Shelf], None]) -> None:
    """A French page never carries the English words of the fact it lacks."""
    seed(shelf)
    said = []

    for language in (Language.FR, Language.EN):
        with use_language(language):
            [group] = shelf.payload()["groups"]
        assert group["reason"] == "facts_missing"
        said.append(group["detail"].rsplit(": ", 1)[1])

    assert said[0] != said[1], said


# ---------------------------------------------------------------------------
# Streams read before the file last changed: the command reads the headers itself
# ---------------------------------------------------------------------------


class _Headers:
    """Stands in for the header reader: every video is French, UHD on disk 1, HD on disk 2 or named « Show. »."""

    def __init__(self, shelf: Shelf, *, fails: bool = False) -> None:
        """Answer for *shelf*'s disks, or fail every read.

        Args:
            shelf: The library.
            fails: Read nothing.
        """
        self.first = shelf.roots[1]
        self.fails = fails
        self.read: list[Path] = []

    def extract_streams(self, path: Path) -> list[MediaStreamRow]:
        """Answer a video track and a French audio track."""
        self.read.append(path)
        if self.fails:
            raise RuntimeError("could not be opened")
        uhd = path.is_relative_to(self.first) and not path.name.startswith("Show.")
        codec, width, height = _UHD if uhd else ("V_MPEG4/ISO/AVC", 1920, 1080)
        video = MediaStreamRow(
            id=0, file_id=0, idx=0, kind="video", codec=codec, lang=None, channels=None,
            width=width, height=height, duration_ms=6_000_000, bitrate=None,
        )  # fmt: skip
        audio = replace(video, kind="audio", codec="A_TRUEHD", lang="fr-FR", width=None, height=None)
        return [video, audio]


def _changed_since_read(shelf: Shelf) -> None:
    """Every video's change time is after its reading, as a rename or a copy between disks leaves it.

    All of it in the past: written, then read, then changed.
    """
    now = int(time.time())
    for root in shelf.roots.values():
        for path in root.rglob("*.mkv"):
            os.utime(path, (now - 300, now - 300))
    shelf.conn.execute(
        "UPDATE media_file SET mtime_ns = ?, enriched_at = ?, ctime_ns = ?",
        ((now - 300) * 1_000_000_000, now - 200, (now - 100) * 1_000_000_000),
    )


def _headers(reader: _Headers) -> Any:
    """Put *reader* in the place of the header reader."""
    return patch("personalscraper.indexer.scanner._modes.MediaInfoWrapper", return_value=reader)


def test_the_copies_compared_are_read_again_by_the_command(shelf: Shelf) -> None:
    """No enrichment is asked first: the trial reads the copies' headers, and stamps them read."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv")
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    _changed_since_read(shelf)
    reader = _Headers(shelf)

    with _headers(reader):
        dry = shelf.payload()
        again = shelf.payload()

    assert [(group["reason"], [one["verdict"] for one in group["copies"]]) for group in dry["groups"]] == [
        (None, ["keep", "delete"])
    ]
    assert again["to_delete"] == 1
    # One disk after the other, and once.
    assert reader.read == [best, lesser]


def test_a_video_the_command_compares_with_nothing_is_not_read(shelf: Shelf) -> None:
    """An ordinary video with a newer change time is read neither by the command nor by an enrichment."""
    shelf.file(shelf.movie(), 1, _FOLDER, "Film.mkv")
    _changed_since_read(shelf)
    reader = _Headers(shelf)

    with _headers(reader):
        assert shelf.payload()["groups"] == []
        assert shelf.payload("--in-folder")["episodes"] == []

    assert reader.read == []
    due = f"SELECT count(*) FROM media_file mf WHERE {ENRICH_DUE_SQL}"  # noqa: S608
    assert shelf.conn.execute(due).fetchone() == (0,)


@pytest.mark.parametrize("doubt", ["the read fails", "the file was written since the scan", "no reader"])
def test_a_video_the_command_could_not_read_again_keeps_every_copy(shelf: Shelf, doubt: str) -> None:
    """A doubt deletes nothing, and the index keeps the tracks it held."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv")
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD)
    _changed_since_read(shelf)
    if doubt == "the file was written since the scan":
        later = best.stat().st_mtime + 60
        for path in (best, lesser):
            os.utime(path, (later, later))
    reader = _Headers(shelf, fails=doubt == "the read fails")
    missing = patch(
        "personalscraper.indexer.scanner._modes.MediaInfoWrapper", side_effect=MediaInfoUnavailableError("none")
    )

    with missing if doubt == "no reader" else _headers(reader):
        done = shelf.payload("--apply")

    assert [group["reason"] for group in done["groups"]] == ["facts_missing"]
    assert done["deleted"] == 0 and best.exists() and lesser.exists()
    if doubt != "the read fails":
        assert reader.read == []
        assert shelf.conn.execute("SELECT count(*) FROM media_stream").fetchone() == (4,)
