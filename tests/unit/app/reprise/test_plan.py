"""Each v0 line ends in exactly one of four ends, with its reason; nothing is written."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, FollowRequester, SeedObligation, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.reprise.plan import End, LeftBehind, Line, Plan, Reason, Table, plan_reprise
from personalscraper.app.reprise.report import build_report, render
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.destructive_journal import record_destruction
from personalscraper.ingest.tracker import IngestTracker, tracker_file
from tests.unit.app.reprise.conftest import World
from tests.unit.app.reprise.world import (
    KNOWN_TRACKER,
    OWNER_ID,
    REMOVED_TRACKER,
    V0_TIME,
    external_ids,
    media_ref,
)


def _ends(plan: Plan, table: Table) -> dict[str, tuple[End, Reason | None]]:
    """The ends of one table's lines, by label.

    Args:
        plan: The plan.
        table: The table.

    Returns:
        Label to (end, reason); a label read twice fails the test.
    """
    lines = [line for line in plan.lines if line.table is table]
    ends = {line.label: (line.end, line.reason) for line in lines}
    assert len(ends) == len(lines), [line.label for line in lines]
    return ends


def _only(plan: Plan, table: Table) -> Line:
    """The single line of a table.

    Args:
        plan: The plan.
        table: The table.

    Returns:
        The line.
    """
    (line,) = [line for line in plan.lines if line.table is table]
    return line


def _sums(*folders: Path) -> dict[str, tuple[int, str]]:
    """Size and sum of every data file of some folders; SQLite's side files are not data.

    Args:
        *folders: The folders.

    Returns:
        Path to (size, sha256).
    """
    return {
        str(path): (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
        for folder in folders
        for path in sorted(folder.rglob("*"))
        if path.is_file() and not path.name.endswith(("-wal", "-shm", ".lock"))
    }


def test_follows_and_their_requester(filled: World) -> None:
    """A follow with an id is carried with its requester; one without cannot be, nor can its requester."""
    plan = plan_reprise(filled.config, filled.v0.root)

    assert _ends(plan, Table.FOLLOWS) == {
        "Owned Show": (End.CARRIED, None),
        "Wanted Film": (End.CARRIED, None),
        "No Id": (End.CANNOT, Reason.NO_PROVIDER_ID),
    }
    assert _ends(plan, Table.REQUESTERS) == {
        "Owned Show": (End.CARRIED, None),
        "Wanted Film": (End.CARRIED, None),
        "No Id": (End.CANNOT, Reason.FOLLOW_NOT_CARRIED),
    }


def test_wanted_rows_open_abandoned_closed_and_orphan(filled: World) -> None:
    """Open and abandoned rows are carried; a closed one only when its medium is not owned."""
    plan = plan_reprise(filled.config, filled.v0.root)

    assert _ends(plan, Table.WANTED) == {
        "Owned Show S02E02": (End.CARRIED, None),
        "Owned Show S01E01": (End.LEFT, Reason.OWNED),
        "Owned Show S03E01": (End.CARRIED, None),
        "Owned Show S01": (End.LEFT, Reason.OWNED),
        "Owned Show S02": (End.CARRIED, None),
        "Owned Show S01E02": (End.CARRIED, None),
        "Wanted Film": (End.CARRIED, None),
        "tvdb:500 S01E01": (End.CANNOT, Reason.NO_FOLLOW),
        "tvdb:501 S01E01": (End.LEFT, Reason.NO_FOLLOW),
        "No Id S01E01": (End.CANNOT, Reason.FOLLOW_NOT_CARRIED),
    }


def test_a_closed_season_with_no_aired_episode_known_is_carried(ready: World) -> None:
    """Nothing says the season is owned: its row, detection's memory, is carried."""
    show = ready.v0.follow("Owned Show", media_ref(tvdb=100))
    ready.v0.wanted(show, media_ref(tvdb=100), status="done", kind="season", season=1, episode=None)

    assert _only(plan_reprise(ready.config, ready.v0.root), Table.WANTED).end is End.CARRIED


def test_the_other_tables(filled: World) -> None:
    """Obligations, ratio states, cross-seed dates, journal, ingested, journeys and entry dates."""
    plan = plan_reprise(filled.config, filled.v0.root)

    assert _ends(plan, Table.OBLIGATIONS) == {
        f"{KNOWN_TRACKER} aa01": (End.CARRIED, None),
        f"{REMOVED_TRACKER} aa02": (End.CANNOT, Reason.UNKNOWN_TRACKER),
    }
    assert _ends(plan, Table.RATIO) == {KNOWN_TRACKER: (End.LEFT, Reason.POLLED_AGAIN)}
    assert _ends(plan, Table.CROSS_SEED) == {
        f"{KNOWN_TRACKER} bb01": (End.CARRIED, None),
        f"{REMOVED_TRACKER} bb01": (End.CARRIED, Reason.TRACKER_REMOVED),
    }
    assert _ends(plan, Table.JOURNAL) == {"/invented/old-folder": (End.CARRIED, None)}
    assert _ends(plan, Table.INGESTED) == {
        "Some.Film.2020": (End.CARRIED, None),
        "cc02": (End.CANNOT, Reason.INVALID_VALUE),
    }
    assert _ends(plan, Table.IN_FLIGHT) == {"dd01": (End.LEFT, Reason.FILED), "dd02": (End.CARRIED, None)}
    assert _ends(plan, Table.ENTRY_DATES) == {
        "Owned Film": (End.CARRIED, None),
        "Gone Film": (End.LEFT, Reason.NOT_IN_NEW_INDEX),
    }


def test_an_entry_date_is_found_by_folder_and_a_title_without_a_date_is_left(ready: World) -> None:
    """The provider id first, then the folder; no date, nothing to carry."""
    ready.index.movie("Folder Film", external_ids(), folder="/invented/Folder Film (2020)")
    ready.v0.title("Folder Film", external_ids(), folder="/invented/Folder Film (2020)")
    ready.v0.title("Owned Film", external_ids(tmdb=10), date_created=0)

    assert _ends(plan_reprise(ready.config, ready.v0.root), Table.ENTRY_DATES) == {
        "Folder Film": (End.CARRIED, None),
        "Owned Film": (End.LEFT, Reason.NO_DATE),
    }


def test_what_is_left_behind_is_counted(filled: World) -> None:
    """The runs and decisions start empty; the caches and v0's own state are counted."""
    plan = plan_reprise(filled.config, filled.v0.root)

    assert plan.left_behind[LeftBehind.RUNS] == 1
    assert plan.left_behind[LeftBehind.DECISIONS] == 1
    assert plan.left_behind[LeftBehind.AIRED_CACHE] == 4
    assert plan.left_behind[LeftBehind.TRAILERS] == 0


def test_the_deleted_titles_count_only_the_titles_tombstones(ready: World) -> None:
    """A file's tombstone is no title: one title and two files deleted count one deleted title."""
    conn = sqlite3.connect(ready.v0.library, isolation_level=None)
    try:
        conn.executemany(
            "INSERT INTO deleted_item (kind, original_id, deleted_at) VALUES (?, ?, ?)",
            [("item", 1, V0_TIME), ("file", 2, V0_TIME), ("file", 3, V0_TIME)],
        )
    finally:
        conn.close()

    plan = plan_reprise(ready.config, ready.v0.root)

    assert plan.left_behind[LeftBehind.DELETED_TITLES] == 1


def test_a_follow_with_no_title_is_named_by_its_id_in_the_report(ready: World) -> None:
    """Its line was blank: which follow it spoke of was not known."""
    ready.v0.follow("", media_ref(tvdb=700))

    plan = plan_reprise(ready.config, ready.v0.root)

    assert list(_ends(plan, Table.FOLLOWS)) == list(_ends(plan, Table.REQUESTERS)) == ["tvdb:700"]


def test_two_follows_of_one_medium_in_v0(ready: World) -> None:
    """The second finds the first, as a second write would: already there, listed."""
    ready.v0.follow("First", media_ref(tvdb=700))
    ready.v0.follow("Second", media_ref(tvdb=700, tmdb=701))

    plan = plan_reprise(ready.config, ready.v0.root)

    assert _ends(plan, Table.FOLLOWS) == {
        "First": (End.CARRIED, None),
        "Second": (End.ALREADY_THERE, Reason.DUPLICATE_LINE),
    }
    assert [line.differs for line in plan.lines if line.table is Table.FOLLOWS] == [False, True]


def test_follows_v1_holds_otherwise(ready: World) -> None:
    """Two rows on one id: neither is picked. The very ids under the other kind are not written over."""
    ready.v0.follow("Twice", media_ref(tvdb=900, tmdb=901))
    taken = ready.v0.follow("A Film", media_ref(tmdb=902), kind="movie")
    ready.v0.wanted(taken, media_ref(tmdb=902), status="pending", kind="movie", season=None, episode=None)
    ready.v0.follow("Another Film", media_ref(tmdb=903, imdb="tt0000903"), kind="movie")
    store = build_acquire_store(ready.config.acquire)
    try:
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=900), title="One", added_at=V0_TIME))
        store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=901), title="Other", added_at=V0_TIME))
        store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=902), title="A Show", added_at=V0_TIME))
        store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=903), title="Its Show", added_at=V0_TIME))
    finally:
        store.close()

    plan = plan_reprise(ready.config, ready.v0.root)

    assert _ends(plan, Table.FOLLOWS) == {
        "Twice": (End.CANNOT, Reason.FOLLOW_AMBIGUOUS),
        "A Film": (End.ALREADY_THERE, None),
        # A show's TMDB id is not a film's, and the ids are not the very same.
        "Another Film": (End.CARRIED, None),
    }
    assert _only(plan, Table.WANTED).reason is Reason.FOLLOW_NOT_CARRIED


def test_what_v1_already_holds_is_left_as_it_is(ready: World) -> None:
    """Every key is looked up in v1: same values are already there, other values are listed."""
    config = ready.config
    v0 = ready.v0
    same = v0.follow("Same", media_ref(tvdb=100))
    changed = v0.follow("Changed", media_ref(tvdb=800))
    v0.wanted(same, media_ref(tvdb=100), status="pending", season=4, episode=1)
    v0.wanted(changed, media_ref(tvdb=800), status="pending", season=1, episode=1)
    v0.obligation("AA01")
    v0.cross_seed("bb01", KNOWN_TRACKER)
    v0.journal("/invented/old-folder")
    v0.ingested(cc01={"name": "Some.Film.2020", "date": "2023-01-01T00:00:00"})
    v0.journey("dd02", status="ingested")
    v0.title("Owned Film", external_ids(tmdb=10), date_created=1_790_000_000)

    store = build_acquire_store(config.acquire)
    try:
        same_id = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=100), title="Same", added_at=V0_TIME))
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=800), title="Renamed", added_at=V0_TIME))
        store.requesters.upsert(
            FollowRequester(
                followed_id=same_id, account_id=OWNER_ID, via="follow", floor=None, paused=False, since=V0_TIME
            )
        )
        store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=100),
                kind="episode",
                status="done",
                enqueued_at=V0_TIME,
                followed_id=same_id,
                season=4,
                episode=1,
            )
        )
        store.seed.add(
            SeedObligation(
                info_hash="aa01",
                source_tracker=KNOWN_TRACKER,
                min_seed_time_s=259200,
                min_ratio=1.0,
                added_at=V0_TIME,
            )
        )
        store.cross_seed.record_search("bb01", KNOWN_TRACKER)
    finally:
        store.close()
    assert config.acquire.db_path is not None
    conn = sqlite3.connect(config.acquire.db_path, isolation_level=None)
    conn.execute(
        "INSERT INTO staging_provenance (info_hash, status, grabbed_at) VALUES ('dd02', 'ingested', ?)", (V0_TIME,)
    )
    conn.close()
    record_destruction(
        config.app_db_path, op="delete", path="/invented/old-folder", actor="disk-clean", detail="invented"
    )
    conn = sqlite3.connect(config.app_db_path, isolation_level=None)
    conn.execute("UPDATE destructive_op SET ts = ?", (float(V0_TIME),))
    conn.close()
    IngestTracker(tracker_file(config.paths.data_dir)).mark_ingested("cc01", "Some.Film.2020", "copied")

    plan = plan_reprise(config, v0.root)

    assert {(line.table, line.label): (line.end, line.differs) for line in plan.lines} == {
        (Table.FOLLOWS, "Same"): (End.ALREADY_THERE, False),
        (Table.FOLLOWS, "Changed"): (End.ALREADY_THERE, True),
        (Table.REQUESTERS, "Same"): (End.ALREADY_THERE, False),
        (Table.REQUESTERS, "Changed"): (End.CARRIED, False),
        (Table.WANTED, "Same S04E01"): (End.ALREADY_THERE, True),
        (Table.WANTED, "Changed S01E01"): (End.CARRIED, False),
        (Table.OBLIGATIONS, f"{KNOWN_TRACKER} AA01"): (End.ALREADY_THERE, False),
        (Table.CROSS_SEED, f"{KNOWN_TRACKER} bb01"): (End.ALREADY_THERE, True),
        (Table.JOURNAL, "/invented/old-folder"): (End.ALREADY_THERE, False),
        (Table.INGESTED, "Some.Film.2020"): (End.ALREADY_THERE, True),
        (Table.IN_FLIGHT, "dd02"): (End.ALREADY_THERE, False),
        (Table.ENTRY_DATES, "Owned Film"): (End.ALREADY_THERE, False),
    }


def test_a_wanted_row_with_other_tried_releases_is_listed(ready: World) -> None:
    """Same status, but v1 does not know a release v0 tried: kept as v1 has it, and listed."""
    follow = ready.v0.follow("Show", media_ref(tvdb=100))
    ready.v0.wanted(follow, media_ref(tvdb=100), status="pending", season=4, tried=["ee01"])
    store = build_acquire_store(ready.config.acquire)
    try:
        held = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=100), title="Show", added_at=V0_TIME))
        store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=100),
                kind="episode",
                status="pending",
                enqueued_at=V0_TIME,
                followed_id=held,
                season=4,
                episode=1,
            )
        )
    finally:
        store.close()

    line = _only(plan_reprise(ready.config, ready.v0.root), Table.WANTED)

    assert (line.end, line.differs) == (End.ALREADY_THERE, True)


def test_the_values_v1_refuses_cannot_be_carried(ready: World) -> None:
    """Each table refuses what the carried write refuses; a tracker v1 does not name is unknown."""
    v0 = ready.v0
    film = v0.follow("Film", media_ref(tmdb=30), kind="movie")
    v0.follow("Bad Id", media_ref(tvdb=31, imdb="nonsense"))
    v0.wanted(film, media_ref(tmdb=30), status="pending", season=1, episode=1)
    v0.obligation("aa09", "v3x")
    v0.journal("/invented/undated", ts=0.0)
    v0.ingested(cc09={"name": "Undated", "action": "copied"})
    v0.journey("dd09", status=None)
    ready.index.movie("Twin", external_ids(tmdb=40))
    ready.index.movie("Twin Again", external_ids(tmdb=40))
    v0.title("Twin", external_ids(tmdb=40))

    ends = {
        (line.table, line.label): line.reason
        for line in plan_reprise(ready.config, v0.root).lines
        if line.end is End.CANNOT
    }

    assert ends == {
        (Table.FOLLOWS, "Bad Id"): Reason.INVALID_VALUE,
        (Table.REQUESTERS, "Bad Id"): Reason.FOLLOW_NOT_CARRIED,
        (Table.WANTED, "Film S01E01"): Reason.INVALID_VALUE,
        (Table.OBLIGATIONS, "v3x aa09"): Reason.UNKNOWN_TRACKER,
        (Table.JOURNAL, "/invented/undated"): Reason.INVALID_VALUE,
        (Table.INGESTED, "cc09"): Reason.INVALID_VALUE,
        (Table.IN_FLIGHT, "dd09"): Reason.INVALID_VALUE,
        (Table.ENTRY_DATES, "Twin"): Reason.TITLE_AMBIGUOUS,
    }


def test_the_dry_run_writes_no_store(filled: World) -> None:
    """v0's files and v1's stores have the same size and sum after; v1 gains no store."""
    folders = (filled.v0.root, filled.config.paths.data_dir)
    before = _sums(*folders)

    plan_reprise(filled.config, filled.v0.root)

    assert _sums(*folders) == before
    assert filled.config.acquire.db_path is not None
    assert not filled.config.acquire.db_path.exists()


def _verdicts(plan: Plan, table: Table) -> list[tuple[End, Reason | None, bool]]:
    """The ends of one table's lines, in the order they were judged.

    Args:
        plan: The plan.
        table: The table.

    Returns:
        (end, reason, differs) per line.
    """
    return [(line.end, line.reason, line.differs) for line in plan.lines if line.table is table]


def test_the_open_wanted_row_holds_the_key_over_an_older_closed_one(ready: World) -> None:
    """The open row is judged first: its twin is the same as it, the closed one differs."""
    show = ready.v0.follow("Owned Show", media_ref(tvdb=100))
    ref = media_ref(tvdb=100)
    ready.v0.wanted(show, ref, status="done", season=5)
    ready.v0.wanted(show, ref, status="pending", season=5)
    ready.v0.wanted(show, ref, status="pending", season=5)

    assert _verdicts(plan_reprise(ready.config, ready.v0.root), Table.WANTED) == [
        (End.CARRIED, None, False),
        (End.ALREADY_THERE, Reason.DUPLICATE_LINE, False),
        (End.ALREADY_THERE, Reason.DUPLICATE_LINE, True),
    ]


@pytest.mark.parametrize("status", ["pending", "searching", "available", "grabbed", "abandoned"])
def test_an_open_or_abandoned_row_of_an_owned_episode_is_carried(ready: World, status: str) -> None:
    """Only a closed row is left when the library holds its medium."""
    show = ready.v0.follow("Owned Show", media_ref(tvdb=100))
    ready.v0.wanted(show, media_ref(tvdb=100), status=status, season=1, episode=1)

    assert _only(plan_reprise(ready.config, ready.v0.root), Table.WANTED).end is End.CARRIED


def test_the_unreleased_obligation_holds_the_key_over_an_older_released_one(ready: World) -> None:
    """The debt is carried; the released line of the same torrent is listed."""
    ready.v0.obligation("aa05", released_at=V0_TIME)
    ready.v0.obligation("AA05")

    plan = plan_reprise(ready.config, ready.v0.root)

    assert _ends(plan, Table.OBLIGATIONS) == {
        f"{KNOWN_TRACKER} AA05": (End.CARRIED, None),
        f"{KNOWN_TRACKER} aa05": (End.ALREADY_THERE, Reason.DUPLICATE_LINE),
    }


@pytest.mark.parametrize(
    ("seed_time", "ratio", "differs"), [(259200, 1.0, False), (2592000, 1.0, True), (259200, 2.0, True)]
)
def test_a_second_obligation_of_one_torrent_is_listed_when_its_floors_differ(
    ready: World, seed_time: int, ratio: float, differs: bool
) -> None:
    """A duplicate with other floors is named among the lines already there with other values."""
    ready.v0.obligation("aa06")
    ready.v0.obligation("aa06", min_seed_time_s=seed_time, min_ratio=ratio)

    plan = plan_reprise(ready.config, ready.v0.root)

    assert _verdicts(plan, Table.OBLIGATIONS) == [
        (End.CARRIED, None, False),
        (End.ALREADY_THERE, Reason.DUPLICATE_LINE, differs),
    ]
    assert (f"{KNOWN_TRACKER} aa06" in render(build_report(plan))) is differs


def test_a_journal_line_read_twice_is_carried_once(ready: World) -> None:
    """Same date, operation and path: the second finds the first."""
    ready.v0.journal("/invented/twice")
    ready.v0.journal("/invented/twice")

    assert _verdicts(plan_reprise(ready.config, ready.v0.root), Table.JOURNAL) == [
        (End.CARRIED, None, False),
        (End.ALREADY_THERE, Reason.DUPLICATE_LINE, False),
    ]


def test_a_filed_journey_is_left_whatever_says_it(ready: World) -> None:
    """Its status, its date of filing or its filed path: each one says the medium is no longer in flight."""
    ready.v0.journey("ee01", status="reconciled")
    ready.v0.journey("ee02", status="scraped", dispatched_at=V0_TIME)
    ready.v0.journey("ee03", status="scraped", dispatch_path="/invented/filed")

    assert _ends(plan_reprise(ready.config, ready.v0.root), Table.IN_FLIGHT) == {
        "ee01": (End.LEFT, Reason.FILED),
        "ee02": (End.LEFT, Reason.FILED),
        "ee03": (End.LEFT, Reason.FILED),
    }


def test_two_v0_titles_of_one_new_title_give_one_date(ready: World) -> None:
    """The earlier date is carried; the later title finds it taken."""
    ready.index.movie("Merged", external_ids(tmdb=60))
    ready.v0.title("Later", external_ids(tmdb=60), date_created=V0_TIME + 1)
    ready.v0.title("Earlier", external_ids(tmdb=60), date_created=V0_TIME)

    assert _ends(plan_reprise(ready.config, ready.v0.root), Table.ENTRY_DATES) == {
        "Earlier": (End.CARRIED, None),
        "Later": (End.ALREADY_THERE, Reason.DUPLICATE_LINE),
    }


def test_two_new_titles_of_one_id_are_told_apart_by_folder(ready: World) -> None:
    """Each v0 title takes the new title in its folder."""
    for name in ("Short Cut", "Long Cut"):
        ready.index.movie(name, external_ids(tmdb=50), folder=f"/invented/{name}")
        ready.v0.title(name, external_ids(tmdb=50), folder=f"/invented/{name}")

    assert _ends(plan_reprise(ready.config, ready.v0.root), Table.ENTRY_DATES) == {
        "Short Cut": (End.CARRIED, None),
        "Long Cut": (End.CARRIED, None),
    }
