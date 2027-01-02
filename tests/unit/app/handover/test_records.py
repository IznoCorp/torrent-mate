"""What production keeps of the preprod's records: the debts of a corrected file, the refusals, the index."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.acquisition.seasons import SeasonAsk
from personalscraper.app.handover import carry
from personalscraper.app.handover.selection import Side
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from tests.unit.app.handover.world import AFTER, BEFORE, GUEST_PLEX, World, build, film, show

SHOW = '{"tvdb_id": 101, "tmdb_id": null, "imdb_id": null}'
FILM = '{"tvdb_id": null, "tmdb_id": 202, "imdb_id": null}'


@pytest.fixture
def world(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> World:
    """Production and the preprod, run as production."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    return build(tmp_path, test_config)


def _corrected(world: World, *, followed_at: int = AFTER) -> Path:
    """A torrent filed in « Kitchen », one of its files since corrected to « Other »."""
    kitchen = show(world.pre_disk, "Kitchen (2022)", 101, [(1, 1)])
    other = show(world.pre_disk, "Other (2020)", 909, [(1, 2)])
    world.follow(2, "Kitchen", SHOW, added_at=followed_at)
    world.filed("aaaa1111", kitchen, 2)
    world.sql(
        world.preprod,
        "acquire",
        "INSERT INTO loose_filing (info_hash, dispatch_path) VALUES ('aaaa1111', ?)",
        str(other),
    )
    world.index()
    return world.prod_disk / "cat_tv_shows" / "Other (2020)"


def test_the_debt_a_corrected_file_took_along_follows_it(world: World) -> None:
    """The torrent still owes what moved to the other show: production must refuse to delete it there too."""
    other = _corrected(world)

    assert world.run().problems == []

    assert world.sql(world.prod, "acquire", "SELECT info_hash, dispatch_path FROM loose_filing") == [
        ("aaaa1111", str(other))
    ]
    assert world.verify() == []
    world.run()
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM loose_filing") == [(1,)]
    world.sql(world.prod, "acquire", "DELETE FROM loose_filing")
    assert any("Other (2020)" in line for line in world.verify())


def test_a_folder_holding_only_a_corrected_file_takes_its_torrent_along(world: World) -> None:
    """« Other » alone leaves: the torrent that owes it is selected by that record alone."""
    other = _corrected(world, followed_at=BEFORE)

    selection = world.select(include=["Other (2020)"])
    world.run(selection)

    assert "aaaa1111" in selection.hashes
    assert world.sql(world.prod, "acquire", "SELECT dispatch_path FROM loose_filing") == [(str(other),)]
    assert world.sql(world.prod, "acquire", "SELECT COUNT(*) FROM seed_obligation") == [(1,)]


def test_what_a_person_stopped_waiting_for_stays_refused(world: World) -> None:
    """An abandoned episode goes with its mark, or production's detection would ask for it again."""
    world.follow(2, "Kitchen", SHOW)
    world.sql(
        world.preprod,
        "acquire",
        "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, status, enqueued_at)"
        " VALUES (2, ?, 'episode', 1, 1, 'abandoned', ?)",
        SHOW,
        AFTER,
    )
    world.sql(
        world.preprod,
        "acquire",
        "INSERT INTO episode_set_aside (followed_id, season, episode, set_aside_at, account_id)"
        " VALUES (2, 1, 1, ?, 'account-owner'), (2, 2, NULL, ?, 'account-guest')",
        AFTER,
        AFTER,
    )
    world.index()

    assert world.run().problems == []
    world.run()

    assert world.sql(
        world.prod, "acquire", "SELECT season, episode, account_id FROM episode_set_aside ORDER BY season"
    ) == [(1, 1, "account-prod-owner"), (2, None, None)]
    assert world.verify() == []
    world.sql(world.prod, "acquire", "DELETE FROM episode_set_aside WHERE season = 2")
    assert any("set aside" in line for line in world.verify())


def _two_films(world: World) -> None:
    """Two films asked since the cut."""
    for number, (title, tmdb) in enumerate((("Alone (2019)", 404), ("Sight (2021)", 202)), start=3):
        folder = film(world.pre_disk, title, tmdb)
        world.follow(number, title[:-7], f'{{"tmdb_id": {tmdb}}}', kind="movie", removed=True)
        world.filed(f"{number}{number}{number}{number}", folder, number)
    world.index()


def test_a_run_cut_between_two_folders_indexes_the_first_too(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """What an earlier run filed and never indexed is indexed by the next."""
    _two_films(world)
    real = carry._file
    calls: list[object] = []

    class Cut(BaseException):
        pass

    def cut_at_second(*args: object) -> object:
        if calls:
            raise Cut
        calls.append(args)
        return real(*args)  # type: ignore[arg-type]

    with monkeypatch.context() as patched:
        patched.setattr(carry, "_file", cut_at_second)
        with pytest.raises(Cut):
            world.run()

    assert world.run().problems == []

    assert {"Alone (2019).mkv", "Sight (2021).mkv"} <= world.indexed()
    assert world.verify() == []


def test_an_index_that_did_not_take_a_folder_is_said_and_asked_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed maintenance is a problem of the run and of the check, and the next run does it."""
    _two_films(world)

    with monkeypatch.context() as patched:
        patched.setattr(carry, "maybe_run_post_dispatch_maintenance", lambda *_args, **_kwargs: False)
        report = world.run()

    assert any("index" in line for line in report.problems)
    assert any("index" in line for line in world.verify())

    assert world.run().problems == []
    assert world.verify() == []


def test_a_scan_plex_did_not_take_is_asked_again(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The next run asks for the folders Plex was not told of."""
    _two_films(world)
    with monkeypatch.context() as patched:
        patched.setattr(world.plex, "refresh", lambda _folder: False)
        assert world.run().problems

    assert world.run().problems == []

    assert world.prod_disk / "cat_movies" / "Alone (2019)" in world.plex.scanned


def test_what_else_is_recorded_of_a_carried_torrent_and_medium_goes_along(world: World) -> None:
    """Its cost, its upload, its publication, the refusals since the cut, and what was said of its files."""
    folder = film(world.pre_disk, "Sight (2021)", 202)
    world.follow(3, "Sight", FILM, kind="movie", removed=True)
    world.filed("bbbb2222", folder, 3)
    world.follow(2, "Kitchen", SHOW)
    world.filed("aaaa1111", show(world.pre_disk, "Kitchen (2022)", 101, [(1, 1)]), 2)
    world.index()
    for statement in (
        "INSERT INTO grab_cost VALUES ('bbbb2222', 10, 'c411', 4096, 1.0)",
        "INSERT INTO torrent_upload VALUES ('bbbb2222', 'n', 'c411', 4096, 1, 1, 7, 7, 9)",
        "INSERT INTO torrent_upload_day VALUES ('bbbb2222', '2026-01-01', 9, 7)",
        "INSERT INTO cross_seed_publication (source_hash, tracker, state, sheet_digest, asked_by, prepared_at)"
        " VALUES ('bbbb2222', 'other', 'sent', 'd', 'account-owner', 1)",
        f"INSERT INTO cross_seed_exclusion VALUES ('title', 'new', '', {AFTER}), ('title', 'old', '', {BEFORE})",
    ):
        world.sql(world.preprod, "acquire", statement)
    for statement in (
        "INSERT INTO written_file (sha256, medium, written_at, category_by_person)"
        " VALUES ('s', 'movie:tmdb:202', 1, 1), ('t', 'movie:tmdb:999', 1, 0)",
        "INSERT INTO off_catalogue_accepted VALUES ('tvdb', '101', 1, 1, 1, 1, 'account-owner'),"
        " ('tvdb', '999', 1, 1, 1, 1, 'account-owner')",
        "INSERT INTO owed (medium, kind, since, next_try) VALUES ('movie:tmdb:202', 'trailer', 1, 2)",
    ):
        world.sql(world.preprod, "app", statement)

    assert world.run().problems == []
    world.run()

    for table in ("grab_cost", "torrent_upload", "torrent_upload_day", "cross_seed_publication"):
        assert world.sql(world.prod, "acquire", f"SELECT COUNT(*) FROM {table}") == [(1,)], table
    assert world.sql(world.prod, "acquire", "SELECT key FROM cross_seed_exclusion") == [("new",)]
    assert world.sql(world.prod, "app", "SELECT sha256, category_by_person FROM written_file") == [("s", 1)]
    assert world.sql(world.prod, "app", "SELECT provider_id, accepted_by FROM off_catalogue_accepted") == [
        ("101", "account-prod-owner")
    ]
    assert world.sql(world.prod, "app", "SELECT medium, kind FROM owed") == [("movie:tmdb:202", "trailer")]
    assert world.verify() == []

    for store, table in (
        ("acquire", "grab_cost"),
        ("acquire", "torrent_upload_day"),
        ("acquire", "torrent_upload"),
        ("acquire", "cross_seed_publication"),
        ("acquire", "cross_seed_exclusion"),
        ("app", "written_file"),
        ("app", "off_catalogue_accepted"),
        ("app", "owed"),
    ):
        world.sql(world.prod, store, f"DELETE FROM {table}")
        assert any(table in line for line in world.verify()), table


_MARKS = "SELECT account_id, provider_id, rejected_at, also_ids FROM suggestion_rejection ORDER BY 1, 2"


def _refuse(world: World, side: Side, account_id: str, provider_id: str, at: float, also: str = "") -> None:
    """Write one « not interested » mark of an environment."""
    world.sql(
        side,
        "app",
        "INSERT INTO suggestion_rejection (account_id, provider, provider_id, kind, rejected_at, also_ids)"
        " VALUES (?, 'tmdb', ?, 'movie', ?, ?)",
        account_id,
        provider_id,
        at,
        also,
    )


def test_a_title_refused_in_the_preprod_stays_refused_in_production(world: World) -> None:
    """Each mark goes to the same person's production account, is added to hers and never replaces one."""
    _refuse(world, world.preprod, "account-owner", "1", 10.0, "imdb:tt1")
    _refuse(world, world.preprod, "account-owner", "2", 20.0)
    _refuse(world, world.preprod, "account-guest", "3", 30.0)
    _refuse(world, world.prod, "account-prod-owner", "2", 5.0)
    world.index()

    assert world.preview().problems == []
    assert world.run().problems == []

    held = [("account-prod-owner", "1", 10.0, "imdb:tt1"), ("account-prod-owner", "2", 5.0, "")]
    assert world.sql(world.prod, "app", _MARKS) == held
    assert world.verify() == []
    assert world.run().problems == []
    assert world.sql(world.prod, "app", _MARKS) == held

    world.sign_in_to_production("account-prod-guest", "Guest", "g@x.test", GUEST_PLEX)
    assert any("suggestion_rejection" in line for line in world.verify())
    assert world.run().problems == []
    assert world.sql(world.prod, "app", _MARKS) == [("account-prod-guest", "3", 30.0, ""), *held]
    assert world.verify() == []


_KEPT = "SELECT followed_id, account_id, last_aired, kept_at FROM long_wait_kept ORDER BY 1, 2"


def _keep(world: World, side: Side, followed_id: int, account_id: str, aired: str, at: int) -> None:
    """Write one « Garder » of an environment."""
    world.sql(
        side, "acquire", "INSERT INTO long_wait_kept VALUES (?, ?, ?, ?)", followed_id, account_id, last_aired, at
    )


def test_a_show_kept_in_the_preprod_is_not_proposed_again_in_production(world: World) -> None:
    """Most are followed since before the cut: production holds them from v0, and the answer goes on its own follow."""
    world.follow(2, "Kitchen", SHOW, added_at=BEFORE)
    world.follow(3, "Lighthouse", '{"tvdb_id": 303}', added_at=BEFORE)
    world.follow(4, "Harbour", '{"tvdb_id": 404}')
    for followed_id, tvdb_id in ((7, 101), (8, 505)):
        world.sql(
            world.prod,
            "acquire",
            "INSERT INTO followed_series (id, media_ref_json, title, active, added_at, kind)"
            " VALUES (?, ?, 'Held', 1, ?, 'show')",
            followed_id,
            f'{{"tvdb_id": {tvdb_id}}}',
            BEFORE,
        )
    _keep(world, world.preprod, 2, "account-owner", "2020-01-01", 10)
    _keep(world, world.preprod, 2, "account-guest", "2020-01-01", 20)
    _keep(world, world.preprod, 3, "account-owner", "2020-01-01", 30)
    _keep(world, world.preprod, 4, "account-owner", "2020-01-01", 40)
    world.index()

    assert world.preview().problems == []
    assert world.run().problems == []

    [harbour] = world.sql(world.prod, "acquire", "SELECT id FROM followed_series WHERE media_ref_json LIKE '%404%'")
    held = sorted([(7, "account-prod-owner", "2020-01-01", 10), (*harbour, "account-prod-owner", "2020-01-01", 40)])
    assert world.sql(world.prod, "acquire", _KEPT) == held
    assert world.verify() == []
    assert world.run().problems == []
    assert world.sql(world.prod, "acquire", _KEPT) == held

    world.sql(world.prod, "acquire", "DELETE FROM long_wait_kept WHERE followed_id = 7")
    assert any("kept" in line for line in world.verify())


@pytest.mark.parametrize("there, stands", [("2021-01-01", ("2021-01-01", 5)), ("2019-01-01", ("2020-01-01", 10))])
def test_the_answer_on_the_later_episode_stands(world: World, there: str, stands: tuple[str, int]) -> None:
    """Production's own answer gives way only to one given on a later episode."""
    world.follow(2, "Kitchen", SHOW, added_at=BEFORE)
    world.sql(
        world.prod,
        "acquire",
        "INSERT INTO followed_series (id, media_ref_json, title, active, added_at, kind)"
        " VALUES (7, ?, 'Kitchen', 1, ?, 'show')",
        SHOW,
        BEFORE,
    )
    _keep(world, world.prod, 7, "account-prod-owner", there, 5)
    _keep(world, world.preprod, 2, "account-owner", "2020-01-01", 10)
    world.index()

    assert world.run().problems == []

    assert world.sql(world.prod, "acquire", _KEPT) == [(7, "account-prod-owner", *stands)]
    assert world.verify() == []


def _season_asked_again(world: World, side: Side, followed_id: int) -> None:
    """A season split into its episodes, then asked whole again, each row by the application's own writer."""
    ref = MediaRef(tvdb_id=101)
    with closing(build_acquire_store(side.config.acquire)) as store:
        first = store.wanted.add(
            WantedItem(
                media_ref=ref, kind="season", status="pending", enqueued_at=AFTER, followed_id=followed_id, season=1
            )
        )
        assert store.wanted.fallback_season(first)
        subject = SimpleNamespace(follow=SimpleNamespace(id=followed_id), row=SimpleNamespace(media_ref=ref))
        SeasonAsk._write_season(store, cast(Any, subject), 1, AFTER + 1)


_SEASON_ROWS = "SELECT status FROM wanted WHERE kind = 'season' ORDER BY status"


def test_a_season_asked_whole_again_stays_asked(world: World) -> None:
    """Its closed row and its open one stand at one key: the open one is never lost to the closed one."""
    world.follow(2, "Kitchen", SHOW)
    _season_asked_again(world, world.preprod, 2)
    world.index()

    assert world.run().problems == []

    assert world.sql(world.prod, "acquire", _SEASON_ROWS) == [("fallback_episodes",), ("pending",)]
    assert world.verify() == []
    world.run()
    assert world.sql(world.prod, "acquire", _SEASON_ROWS) == [("fallback_episodes",), ("pending",)]

    world.sql(world.prod, "acquire", "DELETE FROM wanted WHERE status = 'pending'")
    assert any("season 1" in line for line in world.verify())


@pytest.mark.parametrize("held", ["fallback_episodes", "done", "pending"])
def test_an_open_season_request_wins_over_production_s_closed_row(world: World, held: str) -> None:
    """Production's closed row of the season does not hide the preprod's open one; its open one stands alone."""
    world.follow(2, "Kitchen", SHOW)
    _season_asked_again(world, world.preprod, 2)
    world.sql(
        world.prod,
        "acquire",
        "INSERT INTO followed_series (id, media_ref_json, title, active, added_at, kind)"
        " SELECT 7, ?, 'Kitchen', 1, ?, 'show'",
        SHOW,
        BEFORE,
    )
    world.sql(
        world.prod,
        "acquire",
        "INSERT INTO wanted (followed_id, media_ref_json, kind, season, status, enqueued_at)"
        " VALUES (7, ?, 'season', 1, ?, ?)",
        SHOW,
        held,
        BEFORE,
    )
    world.index()

    assert world.run().problems == []

    rows = world.sql(world.prod, "acquire", _SEASON_ROWS)
    assert rows == ([("pending",)] if held == "pending" else sorted([(held,), ("pending",)]))
    assert world.verify() == []
