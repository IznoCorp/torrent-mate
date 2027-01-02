"""What each maintenance command finds to do: one small invented library a command, on the disk and in the index.

Each ``seed_<command>`` writes the situation its command exists for into a library of
:mod:`tests.app_e2e.maintenance_world`.
"""

from __future__ import annotations

import os
import subprocess
import time
import unicodedata
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Final, Literal

from personalscraper.acquire.domain import FollowedSeries, FollowRequester
from personalscraper.acquire.store import build_acquire_store
from personalscraper.core.identity import MediaRef
from tests._images import jpeg
from tests.app_e2e.maintenance_world import Library

SHOW: Final = "Quiet Harbour (2019)"


def nfo(kind: str, title: str, *, tmdb: str = "", tvdb: str = "", genre: str = "Drama", year: int = 2011) -> bytes:
    """A complete NFO of a film or a show.

    Args:
        kind: ``"movie"`` or ``"tvshow"``.
        title: Its title.
        tmdb: Its TMDB id, if any.
        tvdb: Its TVDB id, if any.
        genre: Its genre.
        year: Its year.

    Returns:
        The file's bytes.
    """
    ids = "".join(
        f'<uniqueid type="{name}" default="true">{value}</uniqueid>'
        for name, value in (("tmdb", tmdb), ("tvdb", tvdb))
        if value
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n<{kind}><title>{title}</title><year>{year}</year>'
        f"<plot>Invented.</plot><genre>{genre}</genre>{ids}</{kind}>\n"
    ).encode()


def film(lib: Library, title: str, *, year: int = 2011, ids: dict[str, str] | None = None) -> Path:
    """Answer the folder of a filed film, made with its video."""
    folder = lib.disk / "movies" / f"{title} ({year})"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def filed(
    lib: Library, title: str, *, tmdb: str, year: int = 2011, size: int = 2048, sheet: bool = True
) -> tuple[int, Path]:
    """File one film: its folder, its video, its sheet, its row.

    Args:
        lib: The library.
        title: The film.
        tmdb: Its TMDB id.
        year: Its year.
        size: Its video's size.
        sheet: Whether it holds an NFO.

    Returns:
        The row's id and the folder.
    """
    folder = film(lib, title, year=year)
    item = lib.item(title, year=year, ids={"tmdb": tmdb}, canonical="tmdb", folder=folder)
    lib.file(lib.release(item), folder / f"{title}.mkv", b"x" * size)
    if sheet:
        (folder / f"{title}.nfo").write_bytes(nfo("movie", title, tmdb=tmdb, year=year))
    return item, folder


def show(
    lib: Library, *, episodes: int = 2, ids: dict[str, str] | None = None, canonical: str | None = "tvdb"
) -> tuple[int, Path]:
    """File one show with its first season.

    Args:
        lib: The library.
        episodes: How many episodes it holds.
        ids: Its provider ids; a TVDB id by default.
        canonical: Its canonical provider.

    Returns:
        The row's id and the show's folder.
    """
    ids = {"tvdb": "9300001"} if ids is None else ids
    folder = lib.disk / "tv shows" / SHOW
    season = folder / "Saison 01"
    season.mkdir(parents=True, exist_ok=True)
    (folder / "tvshow.nfo").write_bytes(nfo("tvshow", "Quiet Harbour", tvdb=ids.get("tvdb", ""), year=2019))
    item = lib.item("Quiet Harbour", kind="show", year=2019, ids=ids, canonical=canonical, folder=folder)
    for number in range(1, episodes + 1):
        lib.file(lib.episode_release(item, 1, number), season / f"S01E{number:02d} - Part {number}.mkv", b"e" * 1024)
    return item, folder


def scanned(lib: Library, *, status: str = "ok") -> None:
    """Write the last full scan of every disk."""
    now = int(time.time())
    with closing(lib.index()) as conn:
        conn.execute(
            "INSERT INTO scan_run (mode, status, started_at, finished_at, generation, stats_json)"
            " VALUES ('full', ?, ?, ?, 1, '{\"disks_unfinished\": []}')",
            (status, now - 120, None if status == "running" else now - 60),
        )


def seed_library_status(lib: Library) -> None:
    """A finished scan."""
    filed(lib, "Amber Tide", tmdb="501")
    scanned(lib)


def seed_library_init_canonical(lib: Library) -> None:
    """A show whose row says no canonical provider, its sheet naming TVDB."""
    show(lib, ids={}, canonical=None)
    (lib.disk / "tv shows" / SHOW / "tvshow.nfo").write_bytes(
        nfo("tvshow", "Quiet Harbour", tvdb="9300001", tmdb="901", year=2019)
    )


def seed_library_verify(lib: Library) -> None:
    """A film whose video changed on the disk since it was indexed."""
    _, folder = filed(lib, "Amber Tide", tmdb="501")
    (folder / "Amber Tide.mkv").write_bytes(b"y" * 4096)


def seed_library_repair(lib: Library) -> None:
    """The same changed video, already waiting in the repair queue."""
    seed_library_verify(lib)
    with closing(lib.index()) as conn:
        (file_id,) = conn.execute("SELECT id FROM media_file").fetchone()
        conn.execute(
            "INSERT INTO repair_queue (scope, scope_id, reason, enqueued_at) VALUES ('file', ?, 'content_drift', 1)",
            (file_id,),
        )


def seed_library_clean(lib: Library) -> None:
    """Actors' thumbnails, a junk file and an empty folder beside a film."""
    _, folder = filed(lib, "Amber Tide", tmdb="501")
    (folder / ".actors").mkdir()
    (folder / ".actors" / "someone.jpg").write_bytes(b"j" * 32)
    (folder / ".DS_Store").write_bytes(b"d" * 16)
    (lib.disk / "movies" / "Hollow Reed (2009)").mkdir()


def seed_library_validate(lib: Library) -> None:
    """An empty folder, and a film with no sheet."""
    filed(lib, "Amber Tide", tmdb="501", sheet=False)
    (lib.disk / "movies" / "Hollow Reed (2009)").mkdir()


def seed_library_reconcile(lib: Library) -> None:
    """A film the index holds and the disk no longer has."""
    _, folder = filed(lib, "Amber Tide", tmdb="501")
    (folder / "Amber Tide.mkv").unlink()


def seed_library_ghost_audit(lib: Library) -> None:
    """A name the folder lists and cannot open."""
    _, folder = filed(lib, "Amber Tide", tmdb="501")
    os.symlink(folder / "gone.mkv", folder / "Amber Tide - bonus.mkv")


def seed_library_relink(lib: Library) -> None:
    """A film's second video lies in its folder with no release."""
    _, folder = filed(lib, "Amber Tide", tmdb="501")
    lib.file(None, folder / "Amber Tide - part 2.mkv", b"z" * 512)


def _stream(lib: Library) -> None:
    """Give every indexed video its picture and sound."""
    with closing(lib.index()) as conn:
        for (file_id,) in conn.execute("SELECT id FROM media_file").fetchall():
            conn.execute(
                "INSERT INTO media_stream(file_id, idx, kind, codec, width, height, duration_ms)"
                " VALUES (?, 0, 'video', 'V_MPEG4/ISO/AVC', 1280, 720, 5400000)",
                (file_id,),
            )
            conn.execute(
                "INSERT INTO media_stream(file_id, idx, kind, codec, lang) VALUES (?, 1, 'audio', 'A_AC3', 'eng')",
                (file_id,),
            )


def seed_library_analyze(lib: Library) -> None:
    """Two films with their picture and sound."""
    filed(lib, "Amber Tide", tmdb="501")
    filed(lib, "Copper Field", tmdb="502")
    _stream(lib)


def seed_library_recommend(lib: Library) -> None:
    """The same, in a codec the recommendations ask to replace."""
    seed_library_analyze(lib)


def seed_library_report(lib: Library) -> None:
    """The same."""
    seed_library_analyze(lib)


def seed_library_doctor(lib: Library) -> None:
    """A scan still marked running."""
    filed(lib, "Amber Tide", tmdb="501")
    scanned(lib, status="running")


def seed_library_gc(lib: Library) -> None:
    """One change the index took two months ago, one it still owes."""
    old = int(time.time()) - 60 * 86_400
    with closing(lib.index()) as conn:
        for status, processed in (("done", old), ("pending", None)):
            conn.execute(
                "INSERT INTO index_outbox (source, op, payload_json, created_at, processed_at, status)"
                " VALUES ('dispatch', 'move', '{}', ?, ?, ?)",
                (old, processed, status),
            )


def seed_library_fix_canonical_provider(lib: Library) -> None:
    """A show whose row names TMDB as canonical."""
    show(lib, ids={"tvdb": "9300001", "tmdb": "901"}, canonical="tmdb")


def seed_library_fix_nfo(lib: Library) -> None:
    """A sheet with a web address after its closing tag."""
    _, folder = filed(lib, "Amber Tide", tmdb="501")
    sheet = folder / "Amber Tide.nfo"
    sheet.write_bytes(sheet.read_bytes() + b"https://thetvdb.com/series/amber-tide\n")


def seed_library_fix_orphan_files(lib: Library) -> None:
    """A file with no release, of a film that has one."""
    seed_library_relink(lib)


def seed_library_fix_season_counts(lib: Library) -> None:
    """A season whose cached count is wrong."""
    show(lib)
    with closing(lib.index()) as conn:
        conn.execute("UPDATE season SET episode_count = 9")


def seed_library_dedup_titles(lib: Library) -> None:
    """One title written two ways, composed and decomposed."""
    title = "Été Pâle"  # french-ok: an invented title whose accents have two Unicode forms
    folder = film(lib, title)
    forms: tuple[tuple[Literal["NFC", "NFD"], dict[str, str]], ...] = (("NFC", {"tmdb": "503"}), ("NFD", {}))
    for form, ids in forms:
        lib.item(unicodedata.normalize(form, title), ids=ids, folder=folder)


def seed_library_duplicates_by_id(lib: Library) -> None:
    """Two folders of one TMDB id."""
    filed(lib, "Amber Tide", tmdb="501")
    filed(lib, "Amber Tide Restored", tmdb="501")


def seed_library_idless(lib: Library) -> None:
    """A film row with no id, its sheet naming one."""
    folder = film(lib, "Amber Tide")
    item = lib.item("Amber Tide", ids={}, folder=folder)
    lib.file(lib.release(item), folder / "Amber Tide.mkv", b"x" * 64)
    (folder / "Amber Tide.nfo").write_bytes(nfo("movie", "Amber Tide", tmdb="501"))


def video(path: Path, size: str) -> None:
    """Encode two real seconds of picture and sound.

    Args:
        path: The file.
        size: ``WxH``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=10:duration=2",
         "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "mpeg4", "-c:a", "ac3", "-shortest", str(path)],
        check=True,
        timeout=60,
    )  # fmt: skip


def seed_library_keep_best_copy(lib: Library) -> None:
    """One film held in two folders, one copy sharper than the other."""
    best = film(lib, "Amber Tide")
    lesser = lib.disk / "movies" / "Amber Tide (2011) copy"
    item = lib.item("Amber Tide", ids={"tmdb": "501"}, canonical="tmdb", folder=lesser)
    release = lib.release(item)
    for folder, width, height, codec in ((best, 1280, 720, "V_MPEG4/ISO/AVC"), (lesser, 640, 360, "V_MPEG4/ISO/ASP")):
        video(folder / "Amber Tide.mkv", f"{width}x{height}")
        file_id = lib.file(release, folder / "Amber Tide.mkv")
        with closing(lib.index()) as conn:
            conn.execute(
                "INSERT INTO media_stream(file_id, idx, kind, codec, width, height, duration_ms)"
                " VALUES (?, 0, 'video', ?, ?, ?, 2000)",
                (file_id, codec, width, height),
            )
            conn.execute(
                "INSERT INTO media_stream(file_id, idx, kind, codec, lang) VALUES (?, 1, 'audio', 'A_AC3', 'eng')",
                (file_id,),
            )


def seed_library_rescrape(lib: Library) -> None:
    """A filed film that has its images and no sheet."""
    _, folder = filed(lib, "Amber Tide", tmdb="501", sheet=False)
    for name, size in (("poster", (1000, 1500)), ("landscape", (1920, 1080))):
        (folder / f"Amber Tide-{name}.jpg").write_bytes(jpeg(size=size))


def seed_library_backfill_ids(lib: Library) -> None:
    """A film that has its TMDB id and no other."""
    filed(lib, "Amber Tide", tmdb="501")


def seed_library_name_subtitles(lib: Library) -> None:
    """A subtitle in a folder of its own, which Plex does not attach."""
    _, folder = filed(lib, "Amber Tide", tmdb="501")
    (folder / "Subs").mkdir()
    (folder / "Subs" / "English.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nThe tide is coming in and we have to leave before the night.\n"
    )


def seed_library_recategorize(lib: Library) -> None:
    """An animation film filed with the films."""
    _, folder = filed(lib, "Paper Kite", tmdb="504")
    (folder / "Paper Kite.nfo").write_bytes(nfo("movie", "Paper Kite", tmdb="504", genre="Animation"))


def seed_library_remove_phantom_rows(lib: Library) -> None:
    """A row with no file beside the row of the same id that holds the episodes."""
    show(lib)
    lib.item("Quiet Harbour bis", kind="show", year=2019, ids={"tvdb": "9300001"}, canonical="tvdb")


def seed_library_merge_duplicate_items(lib: Library) -> None:
    """Two rows of one folder."""
    item, folder = filed(lib, "Amber Tide", tmdb="501")
    lib.item("Amber Tide", ids={"tmdb": "501"}, canonical="tmdb", folder=folder)


def seed_library_retire_ghost_items(lib: Library) -> None:
    """A row whose folder is gone and that holds no file."""
    filed(lib, "Amber Tide", tmdb="501")
    lib.item("Hollow Reed", year=2009, ids={"tmdb": "505"}, folder=lib.disk / "movies" / "Hollow Reed (2009)")


def _follows(lib: Library, titles: list[tuple[str, MediaRef]]) -> None:
    """Have the Admin follow some shows."""
    owner = str(lib.app_read("SELECT account_id FROM session LIMIT 1")[0][0])
    now = int(time.time())
    with closing(build_acquire_store(lib.config.acquire)) as store:
        for title, ref in titles:
            followed = store.follow.add(FollowedSeries(media_ref=ref, title=title, added_at=now - 86_400, kind="show"))
            store.requesters.upsert(
                FollowRequester(followed, owner, via="follow", floor=None, paused=False, since=now - 86_400)
            )


def seed_acquisition_follow_duplicates(lib: Library) -> None:
    """One show followed twice, once under each provider's id."""
    _follows(
        lib,
        [("Paper Lanterns", MediaRef(tvdb_id=9_300_002)), ("Paper Lanterns", MediaRef(tmdb_id=902))],
    )


def seed_acquisition_follows_reproject(lib: Library) -> None:
    """A followed show."""
    _follows(lib, [("Paper Lanterns", MediaRef(tvdb_id=9_300_002))])


SEEDS: Final[dict[str, Callable[[Library], None]]] = {
    name.removeprefix("seed_").replace("_", "-"): function
    for name, function in list(globals().items())
    if name.startswith("seed_")
}
