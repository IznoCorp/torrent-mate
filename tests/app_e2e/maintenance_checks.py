"""What each maintenance command must leave behind: what its two panels and its run's page say, and what is held.

A check reads one fact of the library before the command, again after its dry run (which changes nothing), and after
its run. The words are the ones the account reads, in English.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from tests.app_e2e.maintenance_world import Library

_SHOW: Final = "tv shows/Quiet Harbour (2019)"


@dataclass(frozen=True)
class Check:
    """One command's expected end.

    Attributes:
        held: Reads the fact the command is about.
        before: That fact before the command, and after its dry run.
        after: That fact after its run.
        dry: What the panel says after the dry run, beside the words every dry run shares.
        real: What the panel and the run's page say after the run.
    """

    held: Callable[[Library], object]
    before: object
    after: object
    dry: tuple[str, ...]
    real: tuple[str, ...]


def files(lib: Library) -> list[str]:
    """Every file and folder of the disk, by its path from the disk."""
    return sorted(str(path.relative_to(lib.disk)) for path in lib.disk.rglob("*"))


def _has(*names: str) -> Callable[[Library], list[bool]]:
    """Read whether each of some paths is on the disk."""
    return lambda lib: [(lib.disk / name).exists() for name in names]


def _column(sql: str) -> Callable[[Library], list[object]]:
    """Read the first column of a query."""
    return lambda lib: [row[0] for row in lib.read(sql)]


def _providers(lib: Library) -> list[list[str]]:
    """The providers each row holds an id of."""
    rows = lib.read("SELECT external_ids_json FROM media_item ORDER BY id")
    return [sorted(json.loads(str(row[0]))) for row in rows]


_titles = _column("SELECT title FROM media_item ORDER BY title")


def _trailing(lib: Library) -> bool:
    """Whether the sheet still ends on an address."""
    return b"thetvdb.com" in (lib.disk / "movies/Amber Tide (2011)/Amber Tide.nfo").read_bytes()


def unchanged(dry: tuple[str, ...], real: tuple[str, ...]) -> Check:
    """A command that only reads, or only lists from the page: the disk and the index stay as they were."""
    return Check(held=lambda lib: "kept", before="kept", after="kept", dry=dry, real=real)


CHECKS: Final[dict[str, Check]] = {
    "library-status": unchanged((), ("Library disks: 1", "drive_a connected")),
    "library-analyze": unchanged((), ("Titles analysed: 2", "Files analysed: 2")),
    "library-recommend": unchanged((), ("Titles to improve: 2", "Non-preferred codec h264")),
    "library-report": unchanged((), ("Titles: 2", "Space used: 4.0 KiB")),
    "library-doctor": unchanged((), ("To look at: 2", "incomplete videos: 1")),
    "library-reconcile": unchanged((), ("Differences between the index and the disks: 0",)),
    "library-ghost-audit": unchanged((), ("Files listed by a disk but not found: 1", "Amber Tide - bonus.mkv")),
    "library-duplicates-by-id": unchanged((), ("Duplicate groups: 1", "tmdb 501")),
    "acquisition-follow-duplicates": unchanged((), ("Duplicate groups: 0",)),
    "acquisition-follows-reproject": unchanged((), ("Follows recomputed: 1",)),
    "library-verify": unchanged((), ("Files read: 1",)),
    "library-validate": unchanged(("Titles to fix: 2",), ("Titles fixed: 0", "Titles to fix: 2")),
    "library-recategorize": unchanged(
        ("Media filed elsewhere than the rules say: 1",), ("Media moved: 0", "Paper Kite")
    ),
    "library-repair": Check(
        _column("SELECT count(*) FROM repair_queue WHERE status = 'pending'"),
        [1],
        [0],
        ("Pending repairs that would be handled: 1",),
        ("Repairs handled: 1", "Succeeded: 1"),
    ),
    "library-gc": Check(
        _column("SELECT status FROM index_outbox ORDER BY status"),
        ["done", "pending"],
        ["pending"],
        ("Settled writes that would be deleted: 1",),
        ("Settled writes deleted: 1",),
    ),
    "library-init-canonical": Check(
        _column("SELECT canonical_provider FROM media_item"),
        [None],
        ["tvdb"],
        ("Reference providers that would be filled in: 1",),
        ("Reference providers filled in: 1",),
    ),
    "library-fix-canonical-provider": Check(
        _column("SELECT canonical_provider FROM media_item"),
        ["tmdb"],
        ["tvdb"],
        ("Shows that would be fixed: 1",),
        ("Shows fixed: 1",),
    ),
    "library-clean": Check(
        _has(
            "movies/Amber Tide (2011)/.DS_Store",
            "movies/Amber Tide (2011)/.actors",
            "movies/Amber Tide (2011)/Amber Tide.mkv",
        ),
        [True, True, True],
        [False, False, True],
        ("Entries that would be deleted: 2", ".DS_Store", ".actors"),
        ("Entries deleted: 2",),
    ),
    "library-fix-nfo": Check(
        _trailing,
        True,
        False,
        ("Would rewrite:", "Amber Tide.nfo"),
        ("Entries examined: 1", "NFO found: 1"),
    ),
    "library-relink": Check(
        _column("SELECT count(*) FROM media_file WHERE release_id IS NULL"),
        [1],
        [0],
        ("Files that would be attached to their entry: 1",),
        ("attached to their entry: 1",),
    ),
    "library-fix-orphan-files": Check(
        _column("SELECT count(*) FROM media_file WHERE release_id IS NULL"),
        [1],
        [0],
        ("Would be fixed: 1",),
        ("Attached to an entry: 1", "Fixed: 1"),
    ),
    "library-fix-season-counts": Check(
        _column("SELECT episode_count FROM season"),
        [9],
        [2],
        ("Would be fixed: 1", "9 episodes remembered, 2 in the index"),
        ("Fixed: 1",),
    ),
    "library-dedup-titles": Check(
        _column("SELECT count(*) FROM media_item"),
        [2],
        [1],
        ("Would delete the entry:",),
        ("Entries deleted: 1",),
    ),
    "library-idless": Check(
        _providers,
        [[]],
        [["tmdb"]],
        ("Entries that would be repaired: 1",),
        ("Entries repaired: 1",),
    ),
    "library-backfill-ids": Check(
        _providers,
        [["tmdb"]],
        [["imdb", "tmdb"]],
        ("Entries examined: 1",),
        ("Ids added: 1",),
    ),
    "library-keep-best-copy": Check(
        _has("movies/Amber Tide (2011)/Amber Tide.mkv", "movies/Amber Tide (2011) copy/Amber Tide.mkv"),
        [True, True],
        [True, False],
        ("Copies to delete: 1", "keep: drive_a:movies/Amber Tide (2011) (720p"),
        ("Copies deleted: 1",),
    ),
    "library-rescrape": Check(
        _has("movies/Amber Tide (2011)/Amber Tide.nfo"),
        [False],
        [True],
        ("Titles that would be completed: 1",),
        ("Titles completed: 1",),
    ),
    "library-name-subtitles": Check(
        _has("movies/Amber Tide (2011)/Amber Tide.en.srt", "movies/Amber Tide (2011)/Subs/English.srt"),
        [False, True],
        [True, False],
        ("Subtitles to name: 1", "Subs/English.srt → Amber Tide.en.srt"),
        ("Subtitles named: 1",),
    ),
    "library-remove-phantom-rows": Check(
        _titles,
        ["Quiet Harbour", "Quiet Harbour bis"],
        ["Quiet Harbour"],
        ("Would delete the entry: Quiet Harbour bis",),
        ("Entries deleted: 1",),
    ),
    "library-merge-duplicate-items": Check(
        _titles,
        ["Amber Tide", "Amber Tide"],
        ["Amber Tide"],
        ("Would delete the entry: Amber Tide",),
        ("Entries merged: 1",),
    ),
    "library-retire-ghost-items": Check(
        _titles,
        ["Amber Tide", "Hollow Reed"],
        ["Amber Tide"],
        ("Would delete the entry: Hollow Reed",),
        (),
    ),
}
