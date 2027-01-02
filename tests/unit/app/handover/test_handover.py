"""The handover: what was asked since the cut leaves the preprod for production, and nothing is lost."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.handover import carry
from personalscraper.app.handover.selection import HandoverRefused
from personalscraper.app.reprise.aside import undo_reprise
from personalscraper.conf.models.config import Config
from personalscraper.dispatch import _transfer
from tests.unit.app.handover.world import AFTER, BEFORE, GUEST_PLEX, World, build, film, show

SHOW = '{"tvdb_id": 101, "tmdb_id": null, "imdb_id": null}'
FILM = '{"tvdb_id": null, "tmdb_id": 202, "imdb_id": null}'
OLD = '{"tvdb_id": null, "tmdb_id": 303, "imdb_id": null}'


@pytest.fixture
def world(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> World:
    """Production and the preprod, run as production."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    return build(tmp_path, test_config)


def _videos(folder: Path) -> list[str]:
    return sorted(str(one.relative_to(folder)) for one in folder.rglob("*.mkv"))


def _populate(world: World) -> None:
    """A show production holds too, a film it holds in an older copy, a film that is new, and an old trial."""
    show(world.prod_disk, "Kitchen (2022)", 101, [(1, 1)])
    season = show(world.pre_disk, "Kitchen (2022)", 101, [(2, 1), (2, 2)])
    film(world.prod_disk, "Sight (2021)", 202, size=100)
    newer = film(world.pre_disk, "Sight (2021)", 202)
    film(world.pre_disk, "Alone (2019)", 404)
    film(world.pre_disk, "Trial (2001)", 303)
    world.follow(1, "Trial", OLD, added_at=BEFORE, kind="movie", removed=True)
    world.follow(2, "Kitchen", SHOW)
    world.follow(3, "Sight", FILM, kind="movie", removed=True)  # retired once filed
    world.follow(4, "Alone", '{"tvdb_id": null, "tmdb_id": 404, "imdb_id": null}', kind="movie", asks=(), removed=True)
    world.filed("aaaa1111", season, 2)
    world.filed("bbbb2222", newer, 3)
    world.sql(
        world.preprod,
        "acquire",
        "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, status, enqueued_at)"
        " VALUES (2, ?, 'episode', 2, 3, 'abandoned', ?), (2, ?, 'episode', 2, 1, 'done', ?)",
        SHOW,
        AFTER,
        SHOW,
        AFTER,
    )
    world.index()


def test_a_handover_carries_what_was_asked_since_the_cut_and_nothing_else(world: World) -> None:
    """The show merges, the film replaces, the film with no follow left goes too; the old trial stays."""
    _populate(world)
    inodes = {p.stat().st_ino for p in world.pre_disk.rglob("*.mkv") if "Trial" not in str(p)}

    report = world.run()

    assert report.problems == []
    merged = world.prod_disk / "cat_tv_shows" / "Kitchen (2022)"
    assert _videos(merged) == [
        "Saison 01/S01E01 - Episode.mkv",
        "Saison 02/S02E01 - Episode.mkv",
        "Saison 02/S02E02 - Episode.mkv",
    ]
    replaced = world.prod_disk / "cat_movies" / "Sight (2021)"
    assert (replaced / "Sight (2021).mkv").stat().st_size == 4096
    assert (replaced / "Sight (2021).fr.srt").is_file()
    assert (world.prod_disk / "cat_movies" / "Alone (2019)" / "poster.jpg").is_file()
    # Filed by name, not by copy: the very same files.
    assert {p.stat().st_ino for p in world.prod_disk.rglob("*.mkv") if p.stat().st_size == 4096} >= inodes
    assert [p.name for p in (world.pre_disk / "cat_movies").iterdir()] == ["Trial (2001)"]
    assert not (world.pre_disk / "cat_tv_shows" / "Kitchen (2022)").exists()
    assert world.verify() == []


def test_the_standing_follow_its_requester_and_what_it_still_wants_are_carried_once(world: World) -> None:
    """Production gets the show's follow with its owner's ask; the preprod's one is paused, its history stays."""
    _populate(world)

    world.run()
    world.run()

    assert world.sql(world.prod, "acquire", "SELECT title, active FROM followed_series") == [("Kitchen", 1)]
    assert world.sql(world.prod, "acquire", "SELECT account_id, floor FROM acquisition_requester") == [
        ("account-prod-owner", 1080)
    ]
    assert world.sql(world.prod, "acquire", "SELECT season, episode, status FROM wanted") == [(2, 3, "abandoned")]
    assert world.sql(world.preprod, "acquire", "SELECT active FROM followed_series WHERE id = 2") == [(0,)]


def test_a_follow_production_holds_is_merged_and_keeps_its_own_values(world: World) -> None:
    """Production's row is not doubled nor rewritten: the preprod's requester is added to it."""
    _populate(world)
    world.sql(
        world.prod,
        "acquire",
        "INSERT INTO followed_series (id, media_ref_json, title, active, added_at, kind)"
        " VALUES (7, ?, 'K', 0, 5, 'show')",
        SHOW,
    )

    world.run()

    assert world.sql(world.prod, "acquire", "SELECT id, title, active FROM followed_series") == [(7, "K", 0)]
    assert world.sql(world.prod, "acquire", "SELECT followed_id FROM acquisition_requester") == [(7,)]


def test_each_torrent_moves_keeps_its_whole_debt_and_becomes_productions(world: World) -> None:
    """Files under production's folder, obligation with what was served, ingest tracker told, marks changed."""
    _populate(world)

    world.run()

    item = world.client.items["aaaa1111"]
    assert (item.category, sorted(item.tags)) == ("", ["c411", "tm-prod"])
    assert item.content_path == world.prod.config.paths.torrent_complete_dir / "aaaa1111.mkv"
    assert item.content_path.is_file()
    assert world.sql(
        world.prod,
        "acquire",
        "SELECT added_at, observed_ratio, observed_seed_time_s, seeding_since, dispatched_path FROM seed_obligation"
        " WHERE info_hash = 'aaaa1111'",
    ) == [(AFTER, 0.4, 3600, AFTER, str(world.prod_disk / "cat_tv_shows" / "Kitchen (2022)"))]
    assert "aaaa1111" in json.loads(world.prod.stores.tracker.read_text())


def test_a_second_run_changes_nothing(world: World) -> None:
    """No second move, no doubled row, the same files."""
    _populate(world)
    world.run()
    before = sorted(str(p) for p in world.prod_disk.rglob("*"))
    moves = list(world.client.moves)

    report = world.run()

    assert report.problems == []
    assert sorted(str(p) for p in world.prod_disk.rglob("*")) == before
    assert world.client.moves == moves
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM seed_obligation") == [(2,)]


def test_an_account_not_signed_in_to_production_holds_its_follow_not_its_media(world: World) -> None:
    """The follow is named and waits; the media leave; a later run, once signed in, carries it."""
    folder = show(world.pre_disk, "Kitchen (2022)", 101, [(1, 1)])
    world.follow(2, "Kitchen", SHOW, asks=("account-guest",))
    world.filed("aaaa1111", folder, 2)
    world.index()

    selection = world.select()
    world.run(selection)

    assert "not signed in" in selection.held[0].doubts[0]
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM followed_series") == [(0,)]
    assert (world.prod_disk / "cat_tv_shows" / "Kitchen (2022)").is_dir()
    assert world.sql(world.preprod, "acquire", "SELECT active FROM followed_series") == [(0,)]

    world.sign_in_to_production("account-prod-guest", "Guest", "g@x.test", GUEST_PLEX)
    assert world.run().problems == []

    # The pause was the handover's, not the guest's: production goes on looking for it.
    assert world.sql(world.prod, "acquire", "SELECT active FROM followed_series") == [(1,)]
    assert world.verify() == []


def test_a_follow_its_owner_paused_stays_paused_across_runs(world: World) -> None:
    """The handover gives back only the pause it put."""
    world.follow(2, "Kitchen", SHOW, active=0)
    world.index()

    world.run()
    world.run()

    assert world.sql(world.prod, "acquire", "SELECT active FROM followed_series") == [(0,)]


def test_a_run_after_the_undo_carries_the_follows_again(world: World) -> None:
    """Production's stores are put back: what the journal calls done is no longer there."""
    _populate(world)
    world.run()
    aside = json.loads((world.prod.config.paths.data_dir / "handover.json").read_text())["aside"]
    (world.prod.config.paths.data_dir / ".tm-environment").write_text("prod", encoding="utf-8")
    undo_reprise(world.prod.config, Path(aside))
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM followed_series") == [(0,)]

    assert world.run().problems == []

    assert world.sql(world.prod, "acquire", "SELECT title, active FROM followed_series") == [("Kitchen", 1)]
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM seed_obligation") == [(2,)]
    assert world.verify() == []


def _titles(world: World) -> list[tuple[Any, ...]]:
    """Production's indexed titles."""
    with closing(sqlite3.connect(world.prod.stores.library_db)) as conn:
        return conn.execute("SELECT kind, title, category_id FROM media_item ORDER BY title").fetchall()


def test_a_run_after_the_undo_gives_the_filed_titles_back_to_the_index(world: World) -> None:
    """The index put back holds no title of what was filed, and the scan of a filed folder creates none."""
    _populate(world)
    world.index()
    world.run()
    filed = _titles(world)
    assert filed
    aside = json.loads((world.prod.config.paths.data_dir / "handover.json").read_text())["aside"]
    (world.prod.config.paths.data_dir / ".tm-environment").write_text("prod", encoding="utf-8")
    undo_reprise(world.prod.config, Path(aside))
    assert _titles(world) != filed

    assert world.run().problems == []

    assert _titles(world) == filed


def _cross_seeded(world: World) -> None:
    """The film's torrent seeded a second time, from the same file."""
    folder = film(world.pre_disk, "Sight (2021)", 202)
    world.follow(3, "Sight", FILM, kind="movie", removed=True)
    world.filed("bbbb2222", folder, 3)
    first = world.client.items["bbbb2222"]
    world.client.items["cccc3333"] = replace(first, hash="cccc3333")
    world.sql(
        world.preprod,
        "acquire",
        "INSERT INTO staging_provenance (info_hash, followed_id, dispatch_path, dispatched_at, status)"
        " VALUES ('cccc3333', 3, ?, ?, 'dispatched')",
        str(folder),
        AFTER,
    )
    world.index()


def test_two_torrents_on_one_file_are_moved_once_and_both_handed_over(world: World) -> None:
    """The second is not judged on where it was before the first moved them."""
    _cross_seeded(world)

    assert world.run().problems == []

    assert not [line for line in world.lines if "stay where they are" in line]
    assert [world.client.items[one].category for one in ("bbbb2222", "cccc3333")] == ["", ""]


def _cross_seed_debt(world: World) -> Path:
    """The second torrent's debt, which names the downloaded file, as a cross-seed's does."""
    _cross_seeded(world)
    downloaded = world.client.items["cccc3333"].content_path
    assert downloaded is not None
    world.sql(
        world.preprod,
        "acquire",
        "INSERT INTO seed_obligation (info_hash, source_tracker, dispatched_path, min_seed_time_s, min_ratio,"
        " added_at, seed_rule, cross_seed_of) VALUES ('cccc3333', 'v3x', ?, 172800, 1.0, ?, 'time_only', 'bbbb2222')",
        str(downloaded),
        AFTER,
    )
    return downloaded


_DEBT_PATH = "SELECT dispatched_path FROM seed_obligation WHERE info_hash = 'cccc3333'"


def test_a_debt_naming_the_downloaded_files_follows_them_to_production(world: World) -> None:
    """The delete guard refuses only a path that still exists: the preprod's path would protect nothing."""
    downloaded = _cross_seed_debt(world)

    assert world.run().problems == []

    moved = world.prod.config.paths.torrent_complete_dir / downloaded.name
    assert moved.is_file()
    assert world.sql(world.prod, "acquire", _DEBT_PATH) == [(str(moved),)]
    assert world.verify() == []


def test_a_debt_of_files_that_stay_keeps_their_path(world: World) -> None:
    """Production already holds a file of that name: the torrent's files do not move, nor does what they owe."""
    downloaded = _cross_seed_debt(world)
    clash = world.prod.config.paths.torrent_complete_dir / downloaded.name
    clash.parent.mkdir(parents=True, exist_ok=True)
    clash.write_bytes(b"x")

    world.run()

    assert downloaded.is_file()
    assert world.sql(world.prod, "acquire", _DEBT_PATH) == [(str(downloaded),)]
    assert world.verify() == []


def _journal(world: World) -> dict[str, Any]:
    """The runs' journal."""
    read: dict[str, Any] = json.loads((world.prod.config.paths.data_dir / "handover.json").read_text())
    return read


def _put_back(world: World) -> None:
    """``reprise --undo``: production's stores as they were before the first run."""
    (world.prod.config.paths.data_dir / ".tm-environment").write_text("prod", encoding="utf-8")
    undo_reprise(world.prod.config, Path(_journal(world)["aside"]))


class _Cut(BaseException):
    """The process killed."""


def _clash(world: World, downloaded: Path) -> Path:
    """A file of production's that bears a downloaded file's name, so the preprod's does not move."""
    clash = world.prod.config.paths.torrent_complete_dir / downloaded.name
    clash.parent.mkdir(parents=True, exist_ok=True)
    clash.write_bytes(b"x")
    return clash


def _sight_held_as_animation(world: World) -> str:
    """Production files the film in another category than the preprod."""
    _populate(world)
    animation = world.prod.config.category("movies_animation").folder_name
    (world.prod_disk / animation).mkdir()
    (world.prod_disk / "cat_movies" / "Sight (2021)").rename(world.prod_disk / animation / "Sight (2021)")
    world.index()
    return "movies_animation"


_SIGHT = "SELECT category_id FROM media_item WHERE title LIKE 'Sight%'"


def test_a_film_production_files_in_another_category_stays_in_it(world: World) -> None:
    """The index says the folder's category, whatever the preprod filed the film under."""
    category = _sight_held_as_animation(world)

    assert world.run().problems == []

    with closing(sqlite3.connect(world.prod.stores.library_db)) as conn:
        assert conn.execute(_SIGHT).fetchall() == [(category,)]
    assert world.verify() == []


def test_the_check_says_a_title_indexed_in_another_category_than_its_folder(world: World) -> None:
    """The folder is what tells the category."""
    _sight_held_as_animation(world)
    world.run()
    with closing(sqlite3.connect(world.prod.stores.library_db)) as conn, conn:
        conn.execute("UPDATE media_item SET category_id = 'movies' WHERE title LIKE 'Sight%'")

    wrong = world.verify()

    assert len(wrong) == 1
    assert "movies_animation" in wrong[0]


def test_the_check_says_a_filed_folder_whose_title_the_index_lacks(world: World) -> None:
    """Its files may all be indexed: without a title, nobody sees them in the library."""
    _sight_held_as_animation(world)
    world.run()
    with closing(sqlite3.connect(world.prod.stores.library_db)) as conn, conn:
        conn.execute("UPDATE media_file SET release_id = NULL")
        conn.execute(
            "DELETE FROM item_attribute WHERE item_id IN (SELECT id FROM media_item WHERE title LIKE 'Sight%')"
        )
        conn.execute("DELETE FROM media_item WHERE title LIKE 'Sight%'")

    wrong = world.verify()

    assert len(wrong) == 1
    assert "no title" in wrong[0]


def test_a_journal_without_the_category_still_gives_the_titles_back(world: World) -> None:
    """A journal an earlier version wrote names neither the category nor the kind."""
    _populate(world)
    world.index()
    world.run()
    filed = _titles(world)
    journal = _journal(world)
    for entry in journal["titles"].values():
        entry.pop("category", None)
        entry.pop("media_type", None)
    (world.prod.config.paths.data_dir / "handover.json").write_text(json.dumps(journal), encoding="utf-8")
    _put_back(world)

    assert world.run().problems == []

    assert _titles(world) == filed


def test_a_cut_before_the_marks_change_still_knows_the_files_stayed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The journal says the files stayed before the client is told anything."""
    downloaded = _cross_seed_debt(world)
    _clash(world, downloaded)
    real = world.client.add_tags

    def cut(info_hash: str, tags: Any) -> None:
        if info_hash in ("bbbb2222", "cccc3333"):
            raise _Cut
        real(info_hash, tags)

    with monkeypatch.context() as patched:
        patched.setattr(world.client, "add_tags", cut)
        with pytest.raises(_Cut):
            world.run()

    assert all(_journal(world)["torrents"][one]["stays"] for one in ("bbbb2222", "cccc3333"))


def test_a_client_error_after_the_category_changed_keeps_the_debt_of_files_that_stayed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Undone and run again, the debt never names production's own file of the same name."""
    downloaded = _cross_seed_debt(world)
    _clash(world, downloaded)
    real = world.client.set_category

    def refused(info_hash: str, category: str) -> None:
        real(info_hash, category)
        if info_hash == "cccc3333":
            raise RuntimeError("the client timed out")

    with monkeypatch.context() as patched:
        patched.setattr(world.client, "set_category", refused)
        with pytest.raises(RuntimeError):
            world.run()
    _put_back(world)

    assert world.run().problems == []

    assert world.sql(world.prod, "acquire", _DEBT_PATH) == [(str(downloaded),)]
    assert world.verify() == []


def test_a_debt_written_for_files_that_stayed_follows_them_when_they_move(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cut mid-group, the other torrent already handed over: every torrent on the files goes with them."""
    downloaded = _cross_seed_debt(world)
    clash = _clash(world, downloaded)
    real = world.client.add_tags

    def cut(info_hash: str, tags: Any) -> None:
        if info_hash == "cccc3333":
            raise _Cut
        real(info_hash, tags)

    with monkeypatch.context() as patched:
        patched.setattr(world.client, "add_tags", cut)
        with pytest.raises(_Cut):
            world.run()
    assert world.sql(world.prod, "acquire", _DEBT_PATH) == [(str(downloaded),)]
    clash.unlink()

    assert world.run().problems == []

    moved = world.prod.config.paths.torrent_complete_dir / downloaded.name
    assert {world.client.items[one].content_path for one in ("bbbb2222", "cccc3333")} == {moved}
    assert world.sql(world.prod, "acquire", _DEBT_PATH) == [(str(moved),)]
    assert world.verify() == []


def test_a_move_half_reported_hands_over_both_or_neither(world: World) -> None:
    """The file arrived and one of its two torrents does not say so yet: neither is handed over, then both."""
    _cross_seeded(world)
    world.client.stalled = {"cccc3333"}

    report = world.run()

    assert len(report.problems) == 2
    assert [world.client.items[one].category for one in ("bbbb2222", "cccc3333")] == ["tm-preprod"] * 2

    world.client.stalled = set()
    assert world.run().problems == []
    assert [world.client.items[one].category for one in ("bbbb2222", "cccc3333")] == ["", ""]


def test_a_journey_still_running_refuses_the_run(world: World) -> None:
    """A torrent still downloading: nothing is written anywhere."""
    _populate(world)
    world.client.add("cccc3333", world.downloads / "cccc3333.mkv", progress=0.5)
    world.sql(
        world.preprod,
        "acquire",
        "INSERT INTO staging_provenance (info_hash, followed_id, grabbed_at, status)"
        " VALUES ('cccc3333', 2, ?, 'grabbed')",
        AFTER,
    )

    with pytest.raises(HandoverRefused, match="still running"):
        world.run()

    assert not (world.prod.config.paths.data_dir / "handover.json").exists()
    assert (world.pre_disk / "cat_tv_shows" / "Kitchen (2022)").is_dir()


def test_the_dry_run_writes_nothing_and_says_where_each_goes(world: World) -> None:
    """Every folder's destination and how, the ones that stay, and no file or row changed."""
    _populate(world)
    files = sorted(str(p) for p in world.pre_disk.parent.parent.rglob("*") if "data" not in p.parts)

    report = world.preview()

    assert report.problems == []
    assert sorted(str(p) for p in world.pre_disk.parent.parent.rglob("*") if "data" not in p.parts) == files
    assert not (world.prod.config.paths.data_dir / "handover.json").exists()
    said = "\n".join(world.lines)
    assert "by hard link, no byte copied" in said
    assert "carried without a follow" in said
    assert "Trial (2001): asked before the cut" in said


def test_a_refused_move_leaves_the_torrent_and_its_debt_to_the_preprod(world: World) -> None:
    """Said, resumable: nothing of it is written in production; the next run takes it."""
    _populate(world)
    world.client.refuse_move = True

    report = world.run()

    assert len(report.problems) == 2
    assert world.client.items["aaaa1111"].category == "tm-preprod"
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM seed_obligation") == [(0,)]

    world.client.refuse_move = False
    assert world.run().problems == []
    assert world.verify() == []


@pytest.mark.parametrize("stop_after", ["follows", "predict", "linked", "filed", "moved", "records"])
def test_a_run_cut_at_any_stage_is_finished_by_the_next(
    world: World, monkeypatch: pytest.MonkeyPatch, stop_after: str
) -> None:
    """Killed there, run again: the same end as one uncut run."""
    _populate(world)

    class Cut(BaseException):
        pass

    owner, name, before = {
        "follows": (carry, "_carry_follow", False),
        "predict": (carry, "_file", True),
        "linked": (os, "link", False),
        "filed": (carry, "_file", False),
        "moved": (world.client, "set_location", False),
        "records": (carry, "_carry_records", False),
    }[stop_after]
    real = getattr(owner, name)

    def cut(*args: object, **kwargs: object) -> object:
        if not before:
            real(*args, **kwargs)
        raise Cut

    selection = world.select()
    with monkeypatch.context() as patched:
        patched.setattr(owner, name, cut)
        with pytest.raises(Cut):
            world.run(selection)

    report = world.run()

    assert report.problems == []
    assert world.verify() == []
    assert _videos(world.prod_disk / "cat_tv_shows" / "Kitchen (2022)") == [
        "Saison 01/S01E01 - Episode.mkv",
        "Saison 02/S02E01 - Episode.mkv",
        "Saison 02/S02E02 - Episode.mkv",
    ]
    assert (world.prod_disk / "cat_movies" / "Sight (2021)" / "Sight (2021).mkv").stat().st_size == 4096
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM seed_obligation") == [(2,)]
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM followed_series") == [(1,)]


def test_a_volume_that_cannot_link_is_copied_only_when_asked(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """No silent copy: without the option nothing moves; with it the folder is copied."""
    _populate(world)
    monkeypatch.setattr(carry, "can_link", lambda _source, _dest: False)

    report = world.run()

    assert any("--allow-copy" in one for one in report.problems)
    # Its torrent waits with it: the debt follows the media, never ahead of it.
    assert world.client.items["bbbb2222"].category == "tm-preprod"
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM seed_obligation") == [(0,)]
    assert (world.pre_disk / "cat_movies" / "Sight (2021)" / "Sight (2021).mkv").is_file()
    assert (world.prod_disk / "cat_movies" / "Sight (2021)" / "Sight (2021).mkv").stat().st_size == 100

    assert world.run(allow_copy=True).problems == []
    assert world.verify() == []


def test_a_link_the_disk_refuses_moves_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A filesystem that answers no to link(2): the folder stays, the library keeps its copy, it is said."""
    _populate(world)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError(45, "Operation not supported")

    monkeypatch.setattr(os, "link", refuse)

    report = world.run()

    assert len(report.problems) >= 3
    assert (world.prod_disk / "cat_movies" / "Sight (2021)" / "Sight (2021).mkv").stat().st_size == 100
    assert (world.pre_disk / "cat_movies" / "Sight (2021)" / "Sight (2021).mkv").stat().st_size == 4096


@pytest.mark.parametrize("gone", [".mkv", ".nfo"])
def test_a_run_cut_while_it_emptied_a_folder_never_files_the_leftover(
    world: World, monkeypatch: pytest.MonkeyPatch, gone: str
) -> None:
    """Half a source folder is not the film: the whole one production received stays whole."""
    folder = film(world.pre_disk, "Sight (2021)", 202)
    film(world.prod_disk, "Sight (2021)", 202, size=100)
    world.follow(3, "Sight", FILM, kind="movie", removed=True)
    world.filed("bbbb2222", folder, 3)
    world.index()
    remove = _transfer.force_rmtree

    class Cut(BaseException):
        pass

    def die_half_way(path: Path) -> None:
        if path != folder:
            return remove(path)
        (path / f"Sight (2021){gone}").unlink()
        raise Cut

    with monkeypatch.context() as patched:
        patched.setattr(_transfer, "force_rmtree", die_half_way)
        with pytest.raises(Cut):
            world.run()

    assert world.run().problems == []
    filed = world.prod_disk / "cat_movies" / "Sight (2021)"
    assert (filed / "Sight (2021).mkv").stat().st_size == 4096
    assert (filed / "Sight (2021).nfo").is_file()
    assert not folder.exists()
    assert world.verify() == []


def test_a_follow_with_no_file_yet_is_carried_with_what_it_waits_for(world: World) -> None:
    """Followed since the cut and nothing arrived: production waits for it, the preprod stops asking."""
    world.follow(2, "Kitchen", SHOW, added_at=AFTER)
    world.sql(
        world.preprod,
        "acquire",
        "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, status, enqueued_at)"
        " VALUES (2, ?, 'episode', 1, 1, 'searching', ?)",
        SHOW,
        AFTER,
    )
    world.index()

    assert world.run().problems == []

    assert world.sql(world.prod, "acquire", "SELECT season, episode, status FROM wanted") == [(1, 1, "pending")]
    assert world.sql(world.preprod, "acquire", "SELECT active FROM followed_series") == [(0,)]
    assert world.verify() == []


def test_a_season_split_into_its_episodes_is_carried_with_them(world: World) -> None:
    """The season row holds what was tried and whether a pack may be asked again; its episodes alone do not."""
    world.follow(2, "Kitchen", SHOW, added_at=AFTER)
    world.sql(
        world.preprod,
        "acquire",
        "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, status, criteria_json, enqueued_at)"
        " VALUES (2, ?, 'season', 1, NULL, 'fallback_episodes', '{\"by_episodes\": true}', ?),"
        " (2, ?, 'episode', 1, 1, 'pending', NULL, ?)",
        SHOW,
        AFTER,
        SHOW,
        AFTER,
    )
    world.index()

    assert world.run().problems == []

    assert world.sql(world.prod, "acquire", "SELECT kind, status, criteria_json FROM wanted ORDER BY kind") == [
        ("episode", "pending", None),
        ("season", "fallback_episodes", '{"by_episodes": true}'),
    ]


def test_a_ratio_torrent_of_the_preprod_is_not_carried(world: World) -> None:
    """RWK's torrents stay the preprod's, tags, files and debt; the others leave, and the check finds nothing wrong."""
    _populate(world)
    kept = replace(world.client.items["bbbb2222"], tags=["tm-preprod", "rwk-preprod", "c411"])
    world.client.items["bbbb2222"] = kept

    report = world.run()

    assert report.problems == []
    assert world.client.items["bbbb2222"] == kept
    debts = "SELECT info_hash FROM seed_obligation"
    assert world.sql(world.prod, "acquire", debts) == [("aaaa1111",)]
    assert any("RWK" in line for line in world.lines)
    assert world.verify() == []


def test_the_preview_says_a_ratio_torrent_stays(world: World) -> None:
    """The preview says what the run does: the others move, RWK's stays."""
    _populate(world)
    world.client.items["bbbb2222"] = replace(world.client.items["bbbb2222"], tags=["tm-preprod", "rwk-preprod"])

    world.preview()

    (line,) = [one for one in world.lines if world.client.items["bbbb2222"].name in one and "RWK" in one]
    assert "moves to" not in line
    assert any("moves to" in one for one in world.lines)


def test_a_ratio_torrent_still_downloading_refuses_nothing(world: World) -> None:
    """It stays the preprod's, so its end is not waited for: neither the preview nor the run stops on it."""
    _populate(world)
    world.client.items["bbbb2222"] = replace(
        world.client.items["bbbb2222"], tags=["tm-preprod", "rwk-preprod"], progress=0.5
    )

    assert world.preview().problems == []
    assert world.run().problems == []
    assert world.client.items["bbbb2222"].progress == 0.5
