"""``--apply``: each line through its carried form, once; the dry run says what it will answer."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.errors import AppNotFound, RefusalCode
from personalscraper.app.reprise import write as write_module
from personalscraper.app.reprise.payloads import Destinations
from personalscraper.app.reprise.plan import End, Line, Plan, Reason, Table, plan_reprise
from personalscraper.app.reprise.report import build_report, render
from personalscraper.app.reprise.write import apply_reprise, rehearse_reprise
from personalscraper.cli import app as cli_app
from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.event_bus import EventBus
from personalscraper.ingest.tracker import TrackerUnwritable, tracker_file
from tests.conftest import make_cli_runner
from tests.unit.app.reprise.conftest import World
from tests.unit.app.reprise.world import (
    KNOWN_TRACKER,
    OWNER_ID,
    V0_TIME,
    external_ids,
    media_ref,
)

#: The tables a line of which is written (a ratio state is polled again, never carried).
_WRITTEN = [table for table in Table if table is not Table.RATIO]

#: What each of v1's stores holds that the reprise writes.
_ACQUIRE_TABLES = (
    "followed_series",
    "acquisition_requester",
    "wanted",
    "seed_obligation",
    "cross_seed_history",
    "staging_provenance",
)


def _apply(world: World) -> Plan:
    """Run the reprise for real.

    Args:
        world: The world.

    Returns:
        The lines with the ends their writes gave.
    """
    return apply_reprise(world.config, plan_reprise(world.config, world.v0.root))


def _dry(world: World) -> Plan:
    """Run the dry run.

    Args:
        world: The world.

    Returns:
        The lines with the ends the writes would give.
    """
    return rehearse_reprise(world.config, plan_reprise(world.config, world.v0.root))


def _query(db: Path, sql: str) -> list[tuple[Any, ...]]:
    """Read one of v1's stores.

    Args:
        db: The store.
        sql: The query.

    Returns:
        Its rows.
    """
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql).fetchall()


def _acquire(world: World, sql: str) -> list[tuple[Any, ...]]:
    """Read v1's ``acquire.db``.

    Args:
        world: The world.
        sql: The query.

    Returns:
        Its rows.
    """
    assert world.config.acquire.db_path is not None
    return _query(world.config.acquire.db_path, sql)


def _stores(world: World) -> dict[str, object]:
    """What v1 holds of what the reprise writes.

    Args:
        world: The world.

    Returns:
        Each table's rows in a stable order, and the ingest tracker.
    """
    held: dict[str, object] = {
        table: sorted(_acquire(world, f"SELECT * FROM {table}"), key=repr)  # noqa: S608
        for table in _ACQUIRE_TABLES
    }
    held["destructive_op"] = _query(world.index.db, "SELECT ts, op, path, actor, detail, run_uid FROM destructive_op")
    held["media_item"] = _query(world.index.db, "SELECT id, date_created FROM media_item ORDER BY id")
    held["ingested"] = json.loads(tracker_file(world.config.paths.data_dir).read_text(encoding="utf-8"))
    return held


def _of(plan: Plan, table: Table) -> dict[str, tuple[End, Reason | None, bool]]:
    """One table's ends by label.

    Args:
        plan: The plan.
        table: The table.

    Returns:
        Label to (end, reason, differs).
    """
    return {line.label: (line.end, line.reason, line.differs) for line in plan.lines if line.table is table}


def _carried(plan: Plan) -> int:
    """How many lines a run carried.

    Args:
        plan: The run's plan.

    Returns:
        The count.
    """
    return sum(line.end is End.CARRIED for line in plan.lines)


@pytest.fixture
def rich(filled: World) -> World:
    """The filled world with two lines to write in every table, and the ones only a write can judge.

    Args:
        filled: One line of each kind.

    Returns:
        The same world.
    """
    v0 = filled.v0
    paused = v0.follow(
        "Paused Show",
        media_ref(tvdb=300),
        active=0,
        quality_profile_json=json.dumps({"min_resolution": 1080}),
        poster_url="http://invented/poster.jpg",
        overview="Invented.",
        series_status="Ended",
        original_title="Original",
        year=2019,
    )
    ref = media_ref(tvdb=300)
    # The episodes a season absorbed are older than the season row that absorbed them.
    v0.wanted(paused, ref, status="absorbed", season=5, episode=1, absorbed_by=100)
    v0.wanted(paused, ref, status="absorbed", season=5, episode=2, absorbed_by=100)
    v0.wanted(paused, ref, id=100, status="pending", kind="season", season=5, episode=None)
    v0.wanted(
        paused,
        ref,
        status="grabbed",
        season=6,
        tried=["EE02", "ee01"],
        grabbed_hash="ee03",
        attempts=3,
        last_search_at=V0_TIME,
        last_search_outcome="grabbed",
        last_search_found=2,
        criteria_json="{}",
    )
    v0.wanted(paused, ref, status="pending", kind="season", season=10_000, episode=None)
    v0.obligation("aa03", added_at=V0_TIME + 1)
    v0.journal("/invented/other-folder", ts=float(V0_TIME + 1))
    v0.ingested(
        cc01={"name": "Some.Film.2020", "action": "copied", "date": "2023-01-01T00:00:00"},
        cc02="broken",
        cc03={"name": "Other.Film", "action": "moved", "date": "2023-02-01T00:00:00", "dest_path": "/invented/in"},
    )
    v0.journey("dd03", status="grabbed", followed_id=paused, release_name="Paused.Show.S06E01")
    filled.index.movie("Second Film", external_ids(tmdb=11))
    v0.title("Second Film", external_ids(tmdb=11))
    return filled


def test_apply_writes_what_v0_held(rich: World) -> None:
    """Dates, pause, floor, metadata, the absorbing season and the tried releases are kept."""
    plan = _apply(rich)

    assert _acquire(
        rich,
        "SELECT title, active, added_at, year, original_title, poster_url, overview, series_status"
        " FROM followed_series WHERE title = 'Paused Show'",
    ) == [("Paused Show", 0, V0_TIME, 2019, "Original", "http://invented/poster.jpg", "Invented.", "Ended")]
    ((paused,),) = _acquire(rich, "SELECT id FROM followed_series WHERE title = 'Paused Show'")
    assert _acquire(rich, f"SELECT floor, paused, since FROM acquisition_requester WHERE followed_id = {paused}") == [
        (1080, 1, V0_TIME)
    ]
    ((season,),) = _acquire(rich, "SELECT id FROM wanted WHERE kind = 'season' AND season = 5")
    assert _acquire(rich, "SELECT absorbed_by FROM wanted WHERE status = 'absorbed'") == [(season,), (season,)]
    assert _acquire(
        rich, "SELECT tried_hashes_json, grabbed_hash, attempts, enqueued_at FROM wanted WHERE season = 6"
    ) == [('["ee02", "ee01"]', "ee03", 3, V0_TIME)]
    assert _acquire(rich, "SELECT followed_id FROM staging_provenance WHERE info_hash = 'dd03'") == [(paused,)]
    assert _query(rich.index.db, "SELECT date_created FROM media_item WHERE title = 'Owned Film'") == [(V0_TIME,)]
    assert _of(plan, Table.WANTED)["Paused Show S10000"] == (End.CANNOT, Reason.INVALID_VALUE, False)
    assert build_report(plan).adds_up


def test_every_requester_is_the_owner_and_nothing_is_announced(rich: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lines are the Plex server's owner's; no event leaves, and no wanted row is minted beside v0's."""
    announced: list[object] = []
    monkeypatch.setattr(EventBus, "emit", lambda self, event: announced.append(event))

    plan = _apply(rich)

    assert {row[0] for row in _acquire(rich, "SELECT account_id FROM acquisition_requester")} == {OWNER_ID}
    assert announced == []
    written = sum(line.table is Table.WANTED and line.end is End.CARRIED for line in plan.lines)
    assert _acquire(rich, "SELECT COUNT(*) FROM wanted") == [(written,)]


def test_applied_again_carries_nothing(rich: World) -> None:
    """The second run finds every line and changes no store."""
    _apply(rich)
    before = _stores(rich)

    second = _apply(rich)

    assert _carried(second) == 0
    assert not [line for line in second.lines if line.differs]
    assert _stores(rich) == before


@pytest.mark.parametrize("table", _WRITTEN)
def test_a_run_cut_after_a_line_and_run_again_gives_the_same_stores(
    rich: World, monkeypatch: pytest.MonkeyPatch, table: Table
) -> None:
    """Each line is committed whole: the next run goes on where the cut left."""
    library = rich.index.db.read_bytes()
    _apply(rich)
    one_go = _stores(rich)

    assert rich.config.acquire.db_path is not None
    rich.config.acquire.db_path.unlink()
    tracker_file(rich.config.paths.data_dir).unlink()
    rich.index.db.write_bytes(library)

    write_line = write_module._write_line

    class Cut(Exception):
        """The process dies."""

    def cut_after(line: Line, destinations: Destinations) -> Line:
        written = write_line(line, destinations)
        if line.table is table and written.end is End.CARRIED:
            raise Cut
        return written

    monkeypatch.setattr(write_module, "_write_line", cut_after)
    with pytest.raises(Cut):
        _apply(rich)
    monkeypatch.setattr(write_module, "_write_line", write_line)

    _apply(rich)

    assert _stores(rich) == one_go


def test_a_line_changed_in_v1_in_between_is_left_and_listed(rich: World) -> None:
    """What v1 did since stays; the line is named."""
    _apply(rich)
    assert rich.config.acquire.db_path is not None
    with closing(sqlite3.connect(rich.config.acquire.db_path, isolation_level=None)) as conn:
        conn.execute("UPDATE wanted SET status = 'done' WHERE season = 6")

    second = _apply(rich)

    assert _of(second, Table.WANTED)["Paused Show S06E01"] == (End.ALREADY_THERE, None, True)
    assert _acquire(rich, "SELECT status FROM wanted WHERE season = 6") == [("done",)]
    assert "Paused Show S06E01" in render(build_report(second, applied=True))


def test_the_dry_run_says_what_apply_does(rich: World) -> None:
    """Same ends, same reasons, same counts, the lines only a write judges included."""
    dry = _dry(rich)
    applied = _apply(rich)

    assert dry.lines == applied.lines
    assert build_report(dry).tallies == build_report(applied).tallies


def test_the_dry_run_writes_no_store_of_v1(rich: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It writes private copies, deleted on leaving: v1 gains no row, no store and no tracker."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    library = rich.index.db.read_bytes()

    plan = _dry(rich)

    assert _carried(plan) > 0
    assert rich.config.acquire.db_path is not None
    assert not rich.config.acquire.db_path.exists()
    assert not tracker_file(rich.config.paths.data_dir).exists()
    assert rich.index.db.read_bytes() == library
    assert list(scratch.iterdir()) == []


def test_v1_holding_a_follow_and_a_requester_otherwise_is_listed(ready: World) -> None:
    """The writes compare more than the keys: another poster, another floor."""
    ready.v0.follow("Show", media_ref(tvdb=100), poster_url="http://invented/v0.jpg")
    _apply(ready)
    assert ready.config.acquire.db_path is not None
    with closing(sqlite3.connect(ready.config.acquire.db_path, isolation_level=None)) as conn:
        conn.execute("UPDATE followed_series SET poster_url = 'http://invented/v1.jpg'")
        conn.execute("UPDATE acquisition_requester SET floor = 2160")

    for plan in (_dry(ready), _apply(ready)):
        assert _of(plan, Table.FOLLOWS) == {"Show": (End.ALREADY_THERE, None, True)}
        assert _of(plan, Table.REQUESTERS) == {"Show": (End.ALREADY_THERE, None, True)}


def test_two_wanted_rows_of_one_key(ready: World) -> None:
    """The open row is written, the closed one differs and is listed."""
    show = ready.v0.follow("Owned Show", media_ref(tvdb=100))
    ready.v0.wanted(show, media_ref(tvdb=100), status="done", season=5)
    ready.v0.wanted(show, media_ref(tvdb=100), status="pending", season=5)

    plan = _apply(ready)

    assert [(line.end, line.differs) for line in plan.lines if line.table is Table.WANTED] == [
        (End.CARRIED, False),
        (End.ALREADY_THERE, True),
    ]
    assert _acquire(ready, "SELECT status FROM wanted") == [("pending",)]


def test_an_episode_follows_the_season_row_that_stands_at_the_key(ready: World) -> None:
    """The absorbing season row answers « differs »: the episode points at the one that is there."""
    show = ready.v0.follow("Show", media_ref(tvdb=300))
    ref = media_ref(tvdb=300)
    ready.v0.wanted(show, ref, id=10, status="pending", kind="season", season=5, episode=None)
    ready.v0.wanted(show, ref, id=11, status="done", kind="season", season=5, episode=None)
    ready.v0.wanted(show, ref, status="absorbed", season=5, absorbed_by=11)

    _apply(ready)

    ((season,),) = _acquire(ready, "SELECT id FROM wanted WHERE kind = 'season'")
    assert _acquire(ready, "SELECT absorbed_by FROM wanted WHERE kind = 'episode'") == [(season,)]


def test_a_closed_season_is_written_before_the_older_episodes_it_absorbed(ready: World) -> None:
    """Their ids say otherwise: the episodes were queued before the season row that took them."""
    show = ready.v0.follow("Show", media_ref(tvdb=300))
    ref = media_ref(tvdb=300)
    ready.v0.wanted(show, ref, status="absorbed", season=5, absorbed_by=100)
    ready.v0.wanted(show, ref, id=100, status="fallback_episodes", kind="season", season=5, episode=None)

    _apply(ready)

    ((season,),) = _acquire(ready, "SELECT id FROM wanted WHERE kind = 'season'")
    assert _acquire(ready, "SELECT absorbed_by FROM wanted WHERE kind = 'episode'") == [(season,)]


@pytest.mark.parametrize(
    "line",
    [
        "a floor the domain refuses",
        "a profile that cannot be read",
    ],
)
def test_a_value_only_the_domain_refuses_ends_its_line_alone(ready: World, line: str) -> None:
    """A ``ValueError`` is that line's « cannot be carried », never the end of the run."""
    if line == "a floor the domain refuses":
        with closing(sqlite3.connect(ready.v0.acquire, isolation_level=None)) as conn:
            conn.execute("PRAGMA ignore_check_constraints = ON")
            conn.execute(
                "INSERT INTO seed_obligation (info_hash, source_tracker, min_seed_time_s, min_ratio, added_at)"
                " VALUES ('aa07', ?, -1, 1.0, ?)",
                (KNOWN_TRACKER, V0_TIME),
            )
        table, label = Table.OBLIGATIONS, f"{KNOWN_TRACKER} aa07"
    else:
        ready.v0.follow("Broken", media_ref(tvdb=1), quality_profile_json="{")
        table, label = Table.REQUESTERS, "Broken"
    ready.v0.journal("/invented/after")

    for plan in (_dry(ready), _apply(ready)):
        assert _of(plan, table)[label] == (End.CANNOT, Reason.INVALID_VALUE, False)
    assert _query(ready.index.db, "SELECT path FROM destructive_op") == [("/invented/after",)]


def test_a_journey_whose_follow_cannot_be_carried(ready: World) -> None:
    """Writing it without its follow would lose the acquisition it belongs to."""
    nameless = ready.v0.follow("No Id", media_ref())
    ready.v0.journey("dd04", status="grabbed", followed_id=nameless)

    for plan in (_dry(ready), _apply(ready)):
        assert _of(plan, Table.IN_FLIGHT) == {"dd04": (End.CANNOT, Reason.FOLLOW_NOT_CARRIED, False)}
    # Nothing was writable, so v1 gained no store at all.
    assert ready.config.acquire.db_path is not None
    assert not ready.config.acquire.db_path.exists()


@pytest.mark.parametrize("source", ["journey", "ingested", "path", "follow"])
def test_an_obligation_is_named_by_a_title_too(ready: World, source: str) -> None:
    """A hash alone tells nobody which debt it is."""
    columns: dict[str, Any] = {}
    if source == "journey":
        ready.v0.journey("aa08", status="dispatched", release_name="Named.Film")
    elif source == "ingested":
        ready.v0.ingested(aa08={"name": "Named.Film", "action": "copied", "date": "2023-01-01T00:00:00"})
    elif source == "path":
        columns["dispatched_path"] = "/invented/Named.Film"
    else:
        show = ready.v0.follow("Named.Film", media_ref(tvdb=100))
        ready.v0.wanted(show, media_ref(tvdb=100), status="grabbed", season=4, grabbed_hash="AA08")
    ready.v0.obligation("aa08", "gonetracker", **columns)

    assert list(_of(_dry(ready), Table.OBLIGATIONS)) == ["gonetracker aa08 (Named.Film)"]


@pytest.mark.parametrize(("ratio", "blocks"), [(2.0, True), (1.0, False)])
def test_two_v0_obligations_of_one_torrent_and_tracker(ready: World, ratio: float, blocks: bool) -> None:
    """One debt only can be held: when the other asks for something else, the day stops."""
    ready.v0.obligation("aa05")
    ready.v0.obligation("AA05", min_ratio=ratio)

    first = _apply(ready)
    second = _apply(ready)

    assert build_report(first).blocking_obligations == int(blocks)
    assert build_report(second).blocking_obligations == int(blocks)
    # Named under its own heading, not only counted.
    section = render(build_report(first, applied=True)).partition("## Obligations that stop the day")[2]
    assert (f"{KNOWN_TRACKER} AA05" in section.partition("##")[0]) is blocks


def test_an_obligation_v1_moved_since_does_not_block(ready: World) -> None:
    """The sweep marks it met: a later run lists it and goes on."""
    ready.v0.obligation("aa05")
    _apply(ready)
    assert ready.config.acquire.db_path is not None
    with closing(sqlite3.connect(ready.config.acquire.db_path, isolation_level=None)) as conn:
        conn.execute("UPDATE seed_obligation SET satisfied_at = ?", (V0_TIME + 1,))

    report = build_report(_apply(ready))

    assert [line.differs for line in report.plan.lines] == [True]
    assert report.blocking_obligations == 0


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (CarriedAnswer.CARRIED, (End.CARRIED, None, False)),
        (CarriedAnswer.ALREADY_THERE, (End.ALREADY_THERE, None, False)),
        (CarriedAnswer.DIFFERS, (End.ALREADY_THERE, None, True)),
        (
            AppNotFound("No medium.", code=RefusalCode.MEDIA_NOT_FOUND),
            (End.LEFT, Reason.NOT_IN_NEW_INDEX, False),
        ),
    ],
)
def test_the_writes_answer_is_the_lines_end(
    answer: CarriedAnswer | Exception, expected: tuple[End, Reason | None, bool]
) -> None:
    """Whatever the line was judged before, its write has the last word."""

    def write(_destinations: Destinations) -> CarriedAnswer:
        if isinstance(answer, Exception):
            raise answer
        return answer

    line = Line(Table.ENTRY_DATES, "Film", End.CARRIED, write=write)

    written = write_module._write_line(line, None)  # type: ignore[arg-type]

    assert (written.end, written.reason, written.differs) == expected


def test_a_store_that_cannot_be_written_ends_the_run(ready: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """It is no line's fault: the run is made again once the store answers."""
    ready.v0.ingested(cc01={"name": "Film", "action": "copied", "date": "2023-01-01T00:00:00"})

    def refuse(*_args: object, **_kwargs: object) -> CarriedAnswer:
        raise TrackerUnwritable("invented")

    monkeypatch.setattr("personalscraper.ingest.tracker.IngestTracker.carry", refuse)

    with pytest.raises(TrackerUnwritable):
        _apply(ready)


def _documents(folder: Path) -> list[dict[str, Any]]:
    """The report files of a folder, oldest mode first.

    Args:
        folder: The data folder.

    Returns:
        Their documents.
    """
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("reprise-*.json"))]


def _run(world: World, *options: str) -> tuple[int, str, dict[str, Any]]:
    """Run the command and take the report it wrote away.

    Args:
        world: The world.
        *options: The options after ``--from``.

    Returns:
        Its exit code, its output and the report's document.
    """
    result = make_cli_runner().invoke(cli_app, ["reprise", "--from", str(world.v0.root), *options])
    (document,) = _documents(world.config.paths.data_dir)
    for path in world.config.paths.data_dir.glob("reprise-*"):
        path.unlink()
    return result.exit_code, result.output, document


def test_the_command_applies_and_its_report_is_the_dry_ones(rich: World) -> None:
    """The one obligation it cannot carry fails the run, after every other line is written."""
    dry_code, _, dry = _run(rich)
    code, output, applied = _run(rich, "--apply")
    again_code, _, again = _run(rich, "--apply")

    assert (dry_code, code, again_code) == (1, 1, 1)
    assert (dry["mode"], applied["mode"]) == ("dry-run", "apply")
    assert (applied["tables"], applied["lines"]) == (dry["tables"], dry["lines"])
    assert {table["table"]: table["carried"] for table in again["tables"]} == dict.fromkeys(
        (table.value for table in Table), 0
    )
    held = _stores(rich)
    assert [row[1] for row in held["seed_obligation"]] == ["aa01", "aa03"]  # type: ignore[attr-defined]
    assert "dry run" not in output
    assert Counter(line["end"] for line in applied["lines"])["carried"] > 0


def test_a_broken_trailers_state_refuses_nothing(ready: World) -> None:
    """It is left behind anyway."""
    (ready.v0.root / "trailers_state.json").write_text("{broken", encoding="utf-8")

    assert plan_reprise(ready.config, ready.v0.root).lines == ()
