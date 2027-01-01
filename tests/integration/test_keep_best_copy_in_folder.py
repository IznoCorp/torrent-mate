"""``library-keep-best-copy --in-folder``: of several videos of one episode inside one folder, one stays.

Temporary folders with tiny stand-in files, a temporary index, ``app.db`` and ``acquire.db``. The reading of a
video's damage is stood in for: the files are no videos.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire.catalogue import CatalogueEpisode, CatalogueStore
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.library import deleting, kept_video
from personalscraper.core.video_length import Damage
from personalscraper.i18n import Language, t, use_language
from tests.integration.test_keep_best_copy_cli import (
    _HD,
    _SEASON,
    _UHD,
    Shelf,
    _changed_since_read,
    _Headers,
    _headers,
    _the_maintenance_requests_command,
    shelf,
)

__all__ = ["shelf"]


@pytest.fixture(autouse=True)
def damaged(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Damage]]:
    """What the reading of each file answers, by name; sound unless said."""
    said: dict[str, Damage] = {}
    monkeypatch.setattr(kept_video, "damage_of", lambda path: said.get(path.name))
    yield said


def _put(
    shelf: Shelf,
    release: int,
    name: str,
    content: str = "x",
    *,
    size: int = 4,
    season: str = _SEASON,
    **facts: Any,
) -> Path:
    """One indexed video of *content* repeated; two of one content and size are the same bytes."""
    path = shelf.file(release, 1, season, name, size=size, **facts)
    modified = path.stat().st_mtime_ns
    path.write_bytes(content.encode() * size)
    os.utime(path, ns=(modified, modified))
    return path


def _run(shelf: Shelf, *args: str) -> dict[str, Any]:
    """The command's JSON."""
    return shelf.payload("--in-folder", *args)


def _verdicts(entry: dict[str, Any]) -> dict[str, str]:
    """``{file: verdict}`` of one episode."""
    return {one["file"]: one["verdict"] for one in entry["files"]}


def _reasons(payload: dict[str, Any]) -> list[str | None]:
    """Why each episode is kept whole."""
    return [entry["reason"] for entry in payload["episodes"]]


def test_the_lesser_video_and_its_companions_go_only_with_apply(shelf: Shelf) -> None:
    """The dry run lists and deletes nothing; ``--apply`` takes the lesser one, its NFO, subtitle and thumbnail."""
    release = shelf.show(1)[0]
    best = _put(shelf, release, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    gone = [lesser.with_name(f"Show.S01E01{end}") for end in (".nfo", ".en.srt", "-thumb.jpg")]
    trailer = lesser.with_name("Show.S01E01-trailer.mp4")
    trailer.write_bytes(b"t")
    stay = [best.with_name(f"S01E01 - A{end}") for end in (".nfo", ".fr.srt")]
    for path in (*gone, *stay):
        path.write_text("1", encoding="utf-8")
    stay.append(trailer)

    for language in (Language.EN, Language.FR):
        with use_language(language):
            printed = shelf.run("library-keep-best-copy", "--in-folder")
            summary = t("cli_library.keep_best_copy.episodes_dry_run", files=1, size="0", kept=0)
        assert printed.exit_code == 0, printed.output
        assert summary.split("{")[0][:12] in printed.output and lesser.name in printed.output, printed.output
    dry = _run(shelf)

    assert lesser.exists() and shelf.journal() == []
    assert (dry["to_delete"], dry["size_bytes"], dry["kept_whole"]) == (1, 4, 0)
    assert _verdicts(dry["episodes"][0]) == {best.name: "keep", lesser.name: "delete"}

    done = _run(shelf, "--apply")

    assert done["deleted"] == 1
    assert not any(path.exists() for path in (lesser, *gone))
    assert all(path.exists() for path in (best, *stay))
    assert sorted(set(shelf.journal())) == sorted(str(path) for path in (lesser, *gone))
    live = shelf.conn.execute("SELECT filename FROM media_file WHERE deleted_at IS NULL").fetchall()
    assert live == [(best.name,)]
    assert _run(shelf)["episodes"] == []


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("S01E01 - A B-part1.mp4", "S01E01 - A B-part2.mp4"),
        ("S01E01 - A - pt1.mp4", "S01E01 - A - pt2.mp4"),
        ("S01E01 - cd1 - A.mp4", "S01E01 - cd2 - A.mp4"),
        ("S01E01 - A disc 1.mp4", "S01E01 - A disc 2.mp4"),
        ("S01E01 - A Partie 1.mp4", "S01E01 - A Partie 2.mp4"),
        ("S01E01 - A.mp4", "S01E01 - A part1.mp4"),
    ],
)
def test_the_parts_of_an_episode_are_no_copies(shelf: Shelf, first: str, second: str) -> None:
    """Two parts stay, and so do a part and a file that says none."""
    release = shelf.show(1)[0]
    one = _put(shelf, release, first, "a")
    two = _put(shelf, release, second, "b", video=_HD)

    assert _reasons(_run(shelf, "--apply")) == ["parts"]
    assert one.exists() and two.exists()


def test_of_one_content_the_librarys_own_name_stays(shelf: Shelf) -> None:
    """A release's raw name goes and the library's stays, though no stream of either was read."""
    release = shelf.show(1)[0]
    library = _put(shelf, release, "S01E01 - A.mkv", "a", audio=(), duration=None)
    raw = _put(shelf, release, "Show.S01E01.MULTi.1080p.mkv", "a", audio=(), duration=None)

    done = _run(shelf, "--apply")

    assert done["episodes"][0]["identical"] and done["deleted"] == 1
    assert library.exists() and not raw.exists()


def _catalogue(shelf: Shelf, title: str) -> None:
    """The show's catalogue says *title* of its first episode."""
    build = build_acquire_store(shelf.config.acquire)
    store = CatalogueStore.over(build._ensure_open(), db_path=shelf.config.acquire.db_path)
    store.replace_show("tvdb", "21", None, [CatalogueEpisode(1, 1, None, title)], time.time())
    build.close()


def test_of_one_content_under_two_titles_the_catalogues_title_stays(shelf: Shelf) -> None:
    """Unknown, both stay and it is said; known, the title the show's catalogue gives stays."""
    release = shelf.show(1)[0]
    wrong = _put(shelf, release, "S01E01 - A.mkv", "a")
    right = _put(shelf, release, "S01E01 - The Long Night.mkv", "a")

    assert _reasons(_run(shelf, "--apply")) == ["title_unknown"]
    assert wrong.exists() and right.exists()
    _catalogue(shelf, "The long night")

    assert _run(shelf, "--apply")["deleted"] == 1
    assert right.exists() and not wrong.exists()


def test_different_content_under_two_titles_stays(shelf: Shelf) -> None:
    """A better picture under another title may be another episode."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    _put(shelf, release, "S01E01 - B.mkv", "b", video=_HD)

    assert _reasons(_run(shelf)) == ["titles_differ"]


@pytest.mark.parametrize(
    ("lesser", "reason"),
    [
        ({"video": _UHD}, "tie"),
        ({"video": _HD, "audio": (("A_AC3", ""),)}, "facts_missing"),
        ({"video": _HD, "duration": None}, "facts_missing"),
        ({"video": _HD, "audio": ()}, "facts_missing"),
        ({"video": _HD, "duration": 3_000_000}, "durations_differ"),
        ({"video": _HD, "audio": (("A_AC3", "fre"), ("A_AC3", "eng"))}, "audio_language_lost"),
        ({"video": _HD, "size": 9}, "lesser_heavier"),
    ],
)
def test_a_doubt_keeps_both(shelf: Shelf, lesser: dict[str, Any], reason: str) -> None:
    """Same quality, a fact unread, a length apart, a language or a weight only the other has: both stay."""
    release = shelf.show(1)[0]
    one = _put(shelf, release, "S01E01 - A.mkv", "a")
    two = _put(shelf, release, "Show.S01E01.mkv", "b", **lesser)

    assert _reasons(_run(shelf, "--apply")) == [reason]
    assert one.exists() and two.exists() and shelf.journal() == []


def test_french_audio_is_not_lost_for_a_better_picture(shelf: Shelf) -> None:
    """The better picture has no French track: both stay."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a", audio=(("A_TRUEHD", "eng"),))
    french = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)

    [reason] = _reasons(_run(shelf, "--apply"))

    assert reason is not None and french.exists()


def test_a_french_subtitle_only_the_twin_has_keeps_both(shelf: Shelf) -> None:
    """One content, no French audio, a French subtitle beside the one that would go."""
    release = shelf.show(1)[0]
    english = (("A_AC3", "eng"),)
    _put(shelf, release, "S01E01 - A.mkv", "a", audio=english)
    raw = _put(shelf, release, "Show.S01E01.mkv", "a", audio=english)
    raw.with_suffix(".fr.srt").write_text("1", encoding="utf-8")

    assert _reasons(_run(shelf, "--apply")) == ["french_subtitle_lost"]
    assert raw.exists()


@pytest.mark.parametrize(("damage", "reason"), [(Damage.CUT, "damaged"), (Damage.UNREAD, "unread")])
def test_a_damaged_video_is_never_the_one_kept(
    shelf: Shelf, damaged: dict[str, Damage], damage: Damage, reason: str
) -> None:
    """The better scored file is damaged, or cannot be read: both stay."""
    release = shelf.show(1)[0]
    best = _put(shelf, release, "S01E01 - A.mkv", "a")
    other = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    damaged[best.name] = damage

    assert _reasons(_run(shelf, "--apply")) == [reason]
    assert best.exists() and other.exists()


@pytest.mark.parametrize(
    "names",
    [("S01E01 - X.avi", "S01E01-02 - X.avi"), ("S01E01-E02 - A.mkv", "S01E01 - A.mkv", "S01E02 - B.mkv")],
)
def test_a_file_of_several_episodes_is_no_copy_of_one(shelf: Shelf, names: tuple[str, ...]) -> None:
    """Different ranges: nothing goes, even with each episode also held alone."""
    release = shelf.show()[0]
    paths = [_put(shelf, release, name, str(index)) for index, name in enumerate(names)]

    assert set(_reasons(_run(shelf, "--apply"))) == {"ranges_differ"}
    assert all(path.exists() for path in paths)


def test_two_copies_of_one_episode_go_down_to_one_beside_a_double(shelf: Shelf) -> None:
    """The singles are settled between themselves; the double stays."""
    release = shelf.show()[0]
    double = _put(shelf, release, "S01E01-E02 - A.mkv", "c")
    best = _put(shelf, release, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)

    _run(shelf, "--apply")

    assert double.exists() and best.exists() and not lesser.exists()


def test_videos_in_two_season_folders_are_left_to_nobody(shelf: Shelf) -> None:
    """Only one folder is looked at at a time."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv")
    _put(shelf, release, "S01E01 - A.mkv", season="series/Show (2020)/Extras")

    assert _run(shelf)["episodes"] == []


def test_one_file_under_two_rows_is_never_deleted(shelf: Shelf) -> None:
    """The index spells one file twice: nothing goes."""
    release = shelf.show(1)[0]
    path = _put(shelf, release, "S01E01 - A.mkv")
    other = path.with_name("S01E01 - A (2).mkv")
    os.link(path, other)
    shelf.conn.execute(
        "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, oshash, scan_generation,"
        " last_verified_at, enriched_at) SELECT release_id, path_id, ?, size_bytes, mtime_ns, oshash,"
        " scan_generation, last_verified_at, enriched_at FROM media_file",
        (other.name,),
    )

    assert _reasons(_run(shelf, "--apply")) == ["files_differ"]
    assert path.exists() and other.exists()


def test_a_file_changed_since_the_scan_keeps_both(shelf: Shelf) -> None:
    """The disk is read again before the act."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    lesser.write_bytes(b"replaced")

    assert _reasons(_run(shelf, "--apply")) == ["files_differ"]
    assert lesser.exists()


@pytest.mark.parametrize("owed", [True, False])
def test_a_show_that_owes_seeding_or_may_keeps_every_file(shelf: Shelf, owed: bool) -> None:
    """A debt on the show's folder keeps its files; an unreadable store refuses the whole run."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    if owed:
        store = build_acquire_store(shelf.config.acquire)
        store.seed.add(
            SeedObligation(
                info_hash="a" * 40,
                source_tracker="c411",
                min_seed_time_s=3600,
                min_ratio=1.0,
                added_at=int(time.time()),
                # The show's folder, above the season's.
                dispatched_path=str(lesser.parent.parent),
            )
        )
        store.close()
        assert _reasons(_run(shelf, "--apply")) == ["seed_owed"]
    else:
        assert shelf.config.acquire.db_path is not None
        shelf.config.acquire.db_path.write_bytes(b"not a database" * 100)
        assert shelf.run("library-keep-best-copy", "--in-folder", "--apply").exit_code == 1
    assert lesser.exists()


def test_apply_can_be_limited_to_a_show(shelf: Shelf) -> None:
    """Another show is left, and counted; an unknown name deletes nothing."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)

    assert shelf.run("library-keep-best-copy", "--in-folder", "--apply", "--show", "Nope").exit_code == 1
    assert shelf.run("library-keep-best-copy", "--apply", "--show", "21").exit_code == 1
    item = shelf._item("show", "Other (2020)", {"tvdb": {"series_id": "31", "episode_id": None}})
    season = shelf.conn.execute("INSERT INTO season(item_id, number) VALUES (?, 1)", (item,)).lastrowid
    episode = shelf.conn.execute("INSERT INTO episode(season_id, number) VALUES (?, 1)", (season,)).lastrowid
    other = shelf.conn.execute("INSERT INTO media_release(episode_id) VALUES (?)", (episode,)).lastrowid
    assert other is not None
    there = "series/Other (2020)/Saison 01"
    _put(shelf, other, "S01E01 - A.mkv", "a", season=there)
    spared = _put(shelf, other, "Show.S01E01.mkv", "b", season=there, video=_HD)

    done = _run(shelf, "--apply", "--show", "show (2020)")

    assert (done["deleted"], done["left_in_other_shows"], done["left_size_bytes"]) == (1, 1, 4)
    assert not lesser.exists() and spared.exists()
    assert _run(shelf, "--apply", "--show", "31")["deleted"] == 1


def test_a_sandbox_deletes_nothing_outside_its_roots(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """The guard stands before the unlink."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")

    assert _run(shelf, "--apply")["failed"] == 1
    assert lesser.exists() and shelf.journal() == []


def test_apply_beside_a_running_request_is_refused(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """A writer excludes the deletion."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    _the_maintenance_requests_command(shelf, monkeypatch, named=False)

    assert shelf.run("library-keep-best-copy", "--in-folder", "--apply").exit_code == 1
    assert lesser.exists() and shelf.journal() == []


def test_the_folders_lock_is_held_and_the_judgement_made_again(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file replaced while the lock was awaited stays."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    hold = deleting.LibraryDeletion._hold
    held_folders: list[str] = []

    def replaced_then_held(self: deleting.LibraryDeletion, held: Any, plans: Any) -> None:
        held_folders.extend(str(folder) for plan in plans for _root, folder in plan.targets)
        lesser.write_bytes(b"replaced")
        hold(self, held, plans)

    monkeypatch.setattr(deleting.LibraryDeletion, "_hold", replaced_then_held)

    done = _run(shelf, "--apply")

    assert held_folders == [str(lesser.parent.parent)]
    assert (done["deleted"], _reasons(done)) == (0, ["files_differ"])
    assert lesser.read_bytes() == b"replaced"


def test_two_files_of_the_very_same_range_are_copies(shelf: Shelf) -> None:
    """« E01-02 » and « E01-E02 » say the same episodes."""
    release = shelf.show()[0]
    best = _put(shelf, release, "S01E01-02 - A.mkv", "a")
    lesser = _put(shelf, release, "S01E01-E02 - A.mkv", "b", video=_HD)

    assert _run(shelf, "--apply")["deleted"] == 1
    assert best.exists() and not lesser.exists()


def _differ_in_the_middle(path: Path) -> None:
    """Change one byte neither the size nor the OSHash sees."""
    modified = path.stat().st_mtime_ns
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(bytes(data))
    os.utime(path, ns=(modified, modified))


#: Longer than the two ends the OSHash reads.
_LONG = 200_000


def test_a_twin_of_the_kept_file_is_compared_even_beside_another_content(shelf: Shelf) -> None:
    """Mixed contents: the file going as « the same as the kept one » is read byte for byte."""
    release = shelf.show(1)[0]
    kept = _put(shelf, release, "S01E01 - A.mkv", "a", size=_LONG)
    twin = _put(shelf, release, "Show.S01E01.mkv", "a", size=_LONG)
    _differ_in_the_middle(twin)
    other = _put(shelf, release, "Show.S01E01.HD.mkv", "b", size=_LONG, video=_HD)

    done = _run(shelf, "--apply")

    assert kept.exists() and twin.exists() and not other.exists()
    assert _verdicts(done["episodes"][0])[twin.name] == "differs"


def test_a_twin_that_differs_in_the_middle_is_said_kept_for_it(shelf: Shelf) -> None:
    """Listed « same content », refused at ``--apply``: it says the contents differ, never a deletion that failed."""
    release = shelf.show(1)[0]
    kept = _put(shelf, release, "S01E01 - A.mkv", "a", size=_LONG)
    twin = _put(shelf, release, "Show.S01E01.mkv", "a", size=_LONG)
    _differ_in_the_middle(twin)

    with use_language(Language.EN):
        printed = shelf.run("library-keep-best-copy", "--in-folder", "--apply")

    assert kept.exists() and twin.exists()
    assert "the contents differ, kept: Show.S01E01.mkv" in printed.output, printed.output
    assert "deletion failed" not in printed.output and "have the content" not in printed.output, printed.output
    # It was listed to go and did not: exit 1, as `trailers remove-vertical` does.
    assert printed.exit_code == 1, printed.output


def test_two_of_one_hash_that_neither_stays_are_compared_together(shelf: Shelf) -> None:
    """The second of two lesser files goes only as the first's twin: it differs, so it stays."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a", size=_LONG)
    one = _put(shelf, release, "Show.S01E01.mkv", "b", size=_LONG, video=_HD)
    two = _put(shelf, release, "Show.S01E01.HD.mkv", "b", size=_LONG, video=_HD)
    _differ_in_the_middle(two)

    done = _run(shelf, "--apply")

    assert done["deleted"] == 1 and done["failed"] == 1
    assert one.exists() != two.exists()


def test_two_true_twins_that_neither_stays_both_go(shelf: Shelf) -> None:
    """The twin is compared while the file it is the same as is still there."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    _put(shelf, release, "Show.S01E01.HD.mkv", "b", video=_HD)

    assert _run(shelf, "--apply")["deleted"] == 2


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("S01E01 - Storm (1).mkv", "S01E01 - Storm (2).mkv"),
        ("S01E01 - A.mkv", "S01E01 - A (2).mkv"),
        ("Show.S01E01.mkv", "Show.S01E01 (2).mkv"),
    ],
)
def test_a_number_in_brackets_may_be_another_short(shelf: Shelf, first: str, second: str) -> None:
    """Different contents and not the same number: the better picture proves nothing."""
    release = shelf.show(1)[0]
    one = _put(shelf, release, first, "a")
    two = _put(shelf, release, second, "b", video=_HD)

    assert _reasons(_run(shelf, "--apply")) == ["titles_differ"]
    assert one.exists() and two.exists()


def test_of_one_content_a_second_download_goes(shelf: Shelf) -> None:
    """« A » and « A (2) » byte for byte."""
    release = shelf.show(1)[0]
    kept = _put(shelf, release, "S01E01 - A.mkv", "a")
    again = _put(shelf, release, "S01E01 - A (2).mkv", "a")

    assert _run(shelf, "--apply")["deleted"] == 1
    assert kept.exists() and not again.exists()


def test_of_one_content_two_numbers_are_two_titles(shelf: Shelf) -> None:
    """« Storm (1) » and « Storm (2) » byte for byte: which number is right is the catalogue's to say."""
    release = shelf.show(1)[0]
    one = _put(shelf, release, "S01E01 - Storm (1).mkv", "a")
    two = _put(shelf, release, "S01E01 - Storm (2).mkv", "a")

    assert _reasons(_run(shelf, "--apply")) == ["title_unknown"]
    _catalogue(shelf, "Storm (2)")
    assert _run(shelf, "--apply")["deleted"] == 1
    assert two.exists() and not one.exists()


def test_each_video_that_goes_takes_only_its_own_companions(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """A video refused after another went keeps its NFO and subtitle, though their names start alike."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    short = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    long = _put(shelf, release, "Show.S01E01.VO.mkv", "c", video=_HD)
    theirs = [long.with_suffix(".nfo"), long.with_suffix(".en.srt")]
    for path in (*theirs, short.with_suffix(".nfo")):
        path.write_text("1", encoding="utf-8")
    real = deleting.LibraryDeletion._still_a_copy
    monkeypatch.setattr(
        deleting.LibraryDeletion,
        "_still_a_copy",
        lambda self, video, *rest: video.path.name != long.name and real(self, video, *rest),
    )

    done = _run(shelf, "--apply")

    assert (done["deleted"], done["failed"]) == (1, 1)
    assert not short.exists() and not short.with_suffix(".nfo").exists()
    assert long.exists() and all(path.exists() for path in theirs)


def test_both_that_go_take_each_their_own(shelf: Shelf) -> None:
    """Two videos go, each with its NFO; one they share the stem of goes once both have gone."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    goes = [_put(shelf, release, name, name[-3], video=_HD) for name in ("Show.S01E01.mkv", "Show.S01E01.avi")]
    nfo = goes[0].with_suffix(".nfo")
    nfo.write_text("1", encoding="utf-8")

    assert _run(shelf, "--apply")["deleted"] == 2
    assert not nfo.exists()


def test_a_file_named_after_another_episode_or_title_stays(shelf: Shelf) -> None:
    """Only what is named exactly after the video goes, with a language or a picture's word."""
    release = shelf.show(1)[0]
    _put(shelf, release, "Show.S01E01.BEST.mkv", "a")
    lesser = _put(shelf, release, "S01E01.mkv", "b", video=_HD)
    stay = [lesser.with_name(name) for name in ("S01E01-E02.nfo", "S01E01 - Other.nfo", "S01E01 (2).srt")]
    for path in stay:
        path.write_text("1", encoding="utf-8")

    assert _run(shelf, "--apply")["deleted"] == 1
    assert all(path.exists() for path in stay)


def test_an_extra_named_after_an_episode_is_left_alone(shelf: Shelf) -> None:
    """A bonus is no copy of an episode."""
    release = shelf.show(1)[0]
    for name, content in (("S01E01.mkv", "a"), ("Show.S01E01.mkv", "b")):
        _put(shelf, release, name, content, season=f"{_SEASON}/Featurettes")

    assert _run(shelf)["episodes"] == []


def test_a_show_named_by_a_name_two_shows_bear_deletes_nothing(shelf: Shelf) -> None:
    """Two shows of one title: which was meant is not guessed."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD)
    item = shelf._item("show", "Show (2020)", {"tvdb": {"series_id": "31", "episode_id": None}})
    season = shelf.conn.execute("INSERT INTO season(item_id, number) VALUES (?, 1)", (item,)).lastrowid
    episode = shelf.conn.execute("INSERT INTO episode(season_id, number) VALUES (?, 1)", (season,)).lastrowid
    other = shelf.conn.execute("INSERT INTO media_release(episode_id) VALUES (?)", (episode,)).lastrowid
    assert other is not None
    there = "series/Show bis (2020)/Saison 01"
    _put(shelf, other, "S01E01 - A.mkv", "a", season=there)
    _put(shelf, other, "Show.S01E01.mkv", "b", season=there, video=_HD)

    assert shelf.run("library-keep-best-copy", "--in-folder", "--apply", "--show", "Show (2020)").exit_code == 1
    assert lesser.exists()
    assert _run(shelf, "--apply", "--show", "21")["deleted"] == 1


def test_the_videos_of_a_doubled_episode_are_read_again_by_the_command(shelf: Shelf) -> None:
    """The episode held twice is read; the episode held once is not."""
    first, second = shelf.show(2)
    best = _put(shelf, first, "S01E01 - A.mkv", "a")
    lesser = _put(shelf, first, "Show.S01E01.mkv", "b", video=_HD)
    _put(shelf, second, "S01E02 - B.mkv", "c")
    _changed_since_read(shelf)
    reader = _Headers(shelf)

    with _headers(reader):
        [entry] = _run(shelf)["episodes"]

    assert entry["reason"] is None and set(_verdicts(entry).values()) == {"keep", "delete"}
    assert sorted(reader.read) == sorted([best, lesser])


def test_the_file_a_reason_is_about_is_written_once(shelf: Shelf) -> None:
    """Inside one folder a file is its own « copy »: its path is not said twice."""
    release = shelf.show(1)[0]
    _put(shelf, release, "S01E01 - A.mkv", "a")
    _put(shelf, release, "Show.S01E01.mkv", "b", video=_HD, size=9)

    [entry] = _run(shelf)["episodes"]

    assert (entry["reason"], entry["detail"]) == ("lesser_heavier", "Saison 01/Show.S01E01.mkv")
