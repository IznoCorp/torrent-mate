"""``--verify``: each rule holds after a whole reprise, and is the one that breaks when its rows are spoilt."""

from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.acquire import migrations as acquire_migrations
from personalscraper.acquire import store as acquire_store
from personalscraper.app.reprise.aside import undo_reprise
from personalscraper.app.reprise.plan import End
from personalscraper.app.reprise.verify import Rule, Verdict, verify_reprise
from personalscraper.app.reprise.write import apply_reprise
from personalscraper.cli import app as cli_app
from personalscraper.ingest.tracker import tracker_file
from tests.conftest import make_cli_runner
from tests.unit.app.reprise.conftest import World
from tests.unit.app.reprise.world import KNOWN_TRACKER, V0_TIME, external_ids, media_ref

#: A torrent's folder, known to v0 by its journey alone.
_FOLDER = "/invented/library/Owed Film (2020)"


@pytest.fixture
def carried(ready: World) -> World:
    """v0 with rows for every rule and none v1 cannot take, carried whole.

    Args:
        ready: The world, v0 empty.

    Returns:
        The same world, after ``--apply``.
    """
    v0 = ready.v0
    show = v0.follow("Owned Show", media_ref(tvdb=100), quality_profile_json=json.dumps({"min_resolution": 1080}))
    v0.follow("Wanted Film", media_ref(tmdb=20), kind="movie")
    ref = media_ref(tvdb=100)
    v0.aired(show, 1, 1)
    v0.wanted(show, ref, status="pending", season=2, episode=2, tried=["ee01"], attempts=3, last_search_at=V0_TIME)
    v0.wanted(show, ref, status="abandoned", season=3, episode=1)
    v0.wanted(show, ref, status="done", season=1, episode=1)
    v0.obligation("aa01", added_at=V0_TIME)
    v0.obligation("aa02", released_at=V0_TIME + 5)
    v0.journey("aa01", status="dispatched", dispatched_at=V0_TIME, dispatch_path=_FOLDER)
    v0.journey("dd01", status="ingested")
    v0.ratio_state()
    v0.cross_seed("bb01", KNOWN_TRACKER)
    v0.journal("/invented/old-folder")
    v0.ingested(cc01={"name": "Some.Film.2020", "action": "copied", "date": "2023-01-01T00:00:00"})
    v0.title("Owned Film", external_ids(tmdb=10))
    apply_reprise(ready.config, v0.root)
    return ready


def _broken(verdicts: tuple[Verdict, ...]) -> set[Rule]:
    """The rules that do not hold.

    Args:
        verdicts: One per rule.

    Returns:
        The broken ones.
    """
    return {one.rule for one in verdicts if one.broken}


def _spoil(store: Path, sql: str) -> None:
    """Change one of v1's stores behind the reprise's back.

    Args:
        store: The store.
        sql: The statement; it must change a row, or the test would prove nothing.
    """
    with closing(sqlite3.connect(store, isolation_level=None)) as conn:
        assert conn.execute(sql).rowcount > 0


def test_every_rule_holds_after_a_whole_reprise(carried: World) -> None:
    """Each rule is asked of at least one row, so that none holds for want of rows."""
    verdicts = verify_reprise(carried.config, carried.v0.root)

    assert [one.rule for one in verdicts] == list(Rule)
    assert _broken(verdicts) == set()
    assert not [one.rule for one in verdicts if one.checked == 0]


@pytest.mark.parametrize(
    ("sql", "rules"),
    [
        ("UPDATE followed_series SET removed_at = 1 WHERE kind = 'movie'", {Rule.FOLLOWS_HELD}),
        ("UPDATE followed_series SET active = 0 WHERE kind = 'movie'", {Rule.FOLLOWS_UNCHANGED}),
        ("UPDATE acquisition_requester SET floor = 720 WHERE floor = 1080", {Rule.REQUESTERS_HELD}),
        ("DELETE FROM wanted WHERE status = 'abandoned'", {Rule.ASKS_HELD}),
        ("UPDATE wanted SET attempts = 0 WHERE status = 'pending'", {Rule.ASKS_UNCHANGED}),
        ("UPDATE wanted SET last_search_at = 1 WHERE status = 'pending'", {Rule.ASKS_UNCHANGED}),
        ("UPDATE wanted SET last_search_at = 1 WHERE status = 'abandoned'", {Rule.ASKS_UNCHANGED}),
        ("UPDATE wanted SET tried_hashes_json = '[]' WHERE status = 'pending'", {Rule.TRIED_RELEASES_KEPT}),
        (
            "DELETE FROM seed_obligation WHERE info_hash = 'aa01'",
            {Rule.OBLIGATIONS_HELD},
        ),
        ("UPDATE seed_obligation SET min_seed_time_s = 1 WHERE info_hash = 'aa01'", {Rule.OBLIGATIONS_NOT_LOOSENED}),
        ("UPDATE seed_obligation SET min_ratio = 0 WHERE info_hash = 'aa01'", {Rule.OBLIGATIONS_NOT_LOOSENED}),
        ("UPDATE seed_obligation SET added_at = added_at - 1", {Rule.OBLIGATIONS_NOT_LOOSENED}),
        ("UPDATE seed_obligation SET released_at = 1 WHERE info_hash = 'aa01'", {Rule.OBLIGATIONS_NOT_LOOSENED}),
        ("UPDATE seed_obligation SET satisfied_at = 1 WHERE info_hash = 'aa01'", {Rule.OBLIGATIONS_NOT_LOOSENED}),
        ("UPDATE seed_obligation SET dispatched_path = NULL", {Rule.OBLIGATIONS_HOLD_FOLDER}),
        ("DELETE FROM cross_seed_history", {Rule.CROSS_SEED_KEPT}),
        ("DELETE FROM staging_provenance WHERE info_hash = 'dd01'", {Rule.IN_FLIGHT_HELD}),
    ],
)
def test_a_row_spoilt_in_acquire_breaks_its_rule_alone(carried: World, sql: str, rules: set[Rule]) -> None:
    """The rule names what is wrong: the others go on holding."""
    assert carried.config.acquire.db_path is not None
    _spoil(carried.config.acquire.db_path, sql)

    assert _broken(verify_reprise(carried.config, carried.v0.root)) == rules


def test_what_lies_outside_acquire_breaks_its_rule_too(carried: World) -> None:
    """The journal, the entry dates, the ingest tracker, the owned media and the configured trackers."""
    _spoil(carried.config.app_db_path, "DELETE FROM destructive_op")
    _spoil(carried.index.db, "UPDATE media_item SET date_created = date_created + 1 WHERE title = 'Owned Film'")
    tracker_file(carried.config.paths.data_dir).write_text("{}", encoding="utf-8")
    del carried.config.tracker.providers[KNOWN_TRACKER]
    # The library no longer holds the episode v0 had done, and no line of v1's says it was.
    carried.v0.wanted(1, media_ref(tvdb=100), status="done", season=9, episode=9)

    assert _broken(verify_reprise(carried.config, carried.v0.root)) == {
        Rule.JOURNAL_KEPT,
        Rule.ENTRY_DATES_KEPT,
        Rule.INGESTED_KNOWN,
        Rule.RATIO_TRACKERS_POLLED,
        Rule.CLOSED_ASKS_ANSWERED,
    }


def test_a_store_at_another_schema_answers_nothing_else(carried: World) -> None:
    """A store the code cannot read right is said, and no other rule is claimed to hold."""
    with closing(sqlite3.connect(carried.config.app_db_path)) as conn:
        conn.execute("PRAGMA user_version = 3")

    assert verify_reprise(carried.config, carried.v0.root) == (Verdict(Rule.STORES_SOUND, 3, 1),)


def _tables(store: Path) -> dict[str, list[dict[str, object]]]:
    """Every row of a store, by table and column name.

    Args:
        store: The store.

    Returns:
        Its rows, without the schema's own list of numbers.
    """
    with closing(sqlite3.connect(store)) as conn:
        conn.row_factory = sqlite3.Row
        names = [str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {
            name: [dict(row) for row in conn.execute(f'SELECT * FROM "{name}"')]  # noqa: S608
            for name in names
            if name not in ("schema_version", "sqlite_sequence")
        }


def test_a_store_carried_before_the_ratio_measures_migrates_and_every_rule_still_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Carried at schema 53, taken to the code's own (054, the ratio measures) by a second run, and undone."""
    until_053 = tmp_path / "until-053"
    until_053.mkdir()
    for script in Path(acquire_migrations.__file__).parent.glob("*.sql"):
        if int(script.name.split("_", 1)[0]) <= 53:
            shutil.copy(script, until_053)
    with monkeypatch.context() as earlier:
        earlier.setattr(acquire_store, "_MIGRATIONS_DIR", until_053)
        world: World = request.getfixturevalue("carried")
    store = world.config.acquire.db_path
    assert store is not None
    with closing(sqlite3.connect(store)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 53
    before, unmigrated = _tables(store), _tables(store)
    # The check writes nothing: it says the store is not at the code's schema, and does not migrate it.
    assert _broken(verify_reprise(world.config, world.v0.root)) == {Rule.STORES_SOUND}
    assert _tables(store) == before

    second = apply_reprise(world.config, world.v0.root)

    assert not [line for line in second.lines if line.end is End.CARRIED]
    verdicts = verify_reprise(world.config, world.v0.root)
    assert [one.rule for one in verdicts] == list(Rule)
    assert _broken(verdicts) == set()
    after = _tables(store)
    assert before["seed_obligation"] and before["wanted"] and before["followed_series"]
    # 058 marks the torrents added by hand: a carried journey is a follow's, and is read as one.
    assert before["staging_provenance"]
    assert [row.pop("by_hand") for row in after["staging_provenance"]] == [0] * len(before["staging_provenance"])
    # 060 adds why the engine asked a season whole: nothing carried says it.
    assert [row.pop("season_reason_json") for row in after["wanted"]] == [None] * len(before["wanted"])
    # 068 keeps the instant a switched download's title was asked: nothing carried was switched.
    assert [row.pop("asked_at") for row in after["wanted"]] == [None] * len(before["wanted"])
    # 073 remembers when an unreadable request was last said: nothing carried was.
    assert [row.pop("unreadable_said_at") for row in after["wanted"]] == [None] * len(before["wanted"])
    # 062 folds the detection's lists into the one catalogue: its tables and the follows' status column go.
    moved = {"aired_episode", "aired_season_undated", "catalogue_show", "catalogue_episode"}
    statuses = [row.pop("series_status") for row in before["followed_series"]]
    assert {row["status"] for row in after["catalogue_show"]} >= {one for one in statuses if one is not None}
    # 063 drops the ratio table, which the reprise never carries.
    assert before.pop("ratio_state") == []
    # The migration dates the start of its recording; every other row is as it was carried.
    assert [row["key"] for row in after["watch_state"] if row not in before["watch_state"]] == ["grab_cost_since"]
    assert all(after[name] == rows for name, rows in before.items() if name not in moved | {"watch_state"})

    assert second.aside is not None
    undo_reprise(world.config, second.aside)
    assert _tables(store) == unmigrated


def test_the_command_counts_exits_and_names_no_medium(carried: World) -> None:
    """Exit 0 when all hold, 1 when one breaks; the page can be shown to anyone."""
    command = ["reprise", "--from", str(carried.v0.root), "--verify"]
    held = make_cli_runner().invoke(cli_app, command)
    assert held.exit_code == 0, held.output

    assert carried.config.acquire.db_path is not None
    _spoil(carried.config.acquire.db_path, "DELETE FROM seed_obligation")
    broken = make_cli_runner().invoke(cli_app, command)

    assert broken.exit_code == 1
    assert Rule.OBLIGATIONS_HELD.value in broken.output
    for secret in ("Owned", "Wanted Film", "aa01", "/invented"):
        assert secret not in held.output + broken.output
