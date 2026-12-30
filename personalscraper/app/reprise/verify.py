"""The last act of the reprise: v0's rows and v1's compared one by one, and only counted.

Nothing here reads the plan or its report: a line the plan judged wrongly, or dropped, is found by what the
stores hold. Read-only, and it names rules and counts, never a title, a hash or a path. It answers for the
end of the reprise: once v1 works, its own changes (an obligation met, a follow edited) differ from v0.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from personalscraper.acquire import migrations as acquire_migrations
from personalscraper.acquire.domain import OPEN_WANTED_STATUSES
from personalscraper.app.acquisition.follow_repository import legacy_settings
from personalscraper.app.reprise.payloads import carried_search_date, series
from personalscraper.app.reprise.plan import Titles, check_environment, filed_folders, owned
from personalscraper.app.reprise.source import Row, V0Data, read_source
from personalscraper.app.reprise.target import StorePaths, V1Stores, open_target, read_ref, tried_hashes
from personalscraper.app.store import migrations as app_migrations
from personalscraper.conf.models.config import Config
from personalscraper.core.sqlite import connect_read_only
from personalscraper.indexer import migrations as library_migrations

#: The columns of a follow v1 keeps as v0 wrote them.
_FOLLOW_COLUMNS: Final = (
    "title",
    "active",
    "added_at",
    "year",
    "quality_profile_json",
    "cadence_json",
    "replace_owned",
)

#: The columns of an ask v1 keeps as v0 wrote them, beside its tried releases.
_ASK_COLUMNS: Final = (
    "status",
    "enqueued_at",
    "attempts",
    "grabbed_hash",
    "last_search_outcome",
    "last_search_found",
    "criteria_json",
)


class Rule(StrEnum):
    """What must be true of v1 once v0 is carried, in the order it is said."""

    STORES_SOUND = "stores_sound"
    FOLLOWS_HELD = "follows_held"
    FOLLOWS_UNCHANGED = "follows_unchanged"
    REQUESTERS_HELD = "requesters_held"
    ASKS_HELD = "asks_held"
    ASKS_UNCHANGED = "asks_unchanged"
    CLOSED_ASKS_ANSWERED = "closed_asks_answered"
    TRIED_RELEASES_KEPT = "tried_releases_kept"
    OBLIGATIONS_HELD = "obligations_held"
    OBLIGATIONS_NOT_LOOSENED = "obligations_not_loosened"
    OBLIGATIONS_HOLD_FOLDER = "obligations_hold_folder"
    RATIO_TRACKERS_POLLED = "ratio_trackers_polled"
    CROSS_SEED_KEPT = "cross_seed_kept"
    JOURNAL_KEPT = "journal_kept"
    INGESTED_KNOWN = "ingested_known"
    IN_FLIGHT_HELD = "in_flight_held"
    ENTRY_DATES_KEPT = "entry_dates_kept"


@dataclass(frozen=True)
class Verdict:
    """One rule's answer.

    Attributes:
        rule: The rule.
        checked: How many rows it was asked of.
        broken: How many of them break it.
    """

    rule: Rule
    checked: int
    broken: int


def _verdict(rule: Rule, answers: Iterable[bool]) -> Verdict:
    """Count a rule's answers.

    Args:
        rule: The rule.
        answers: One a row: whether the row keeps it.

    Returns:
        The counts.
    """
    counted = Counter(answers)
    return Verdict(rule, counted.total(), counted[False])


def _head(scripts: Path) -> int:
    """The newest schema number a store's scripts reach.

    Args:
        scripts: The store's migration folder.

    Returns:
        The number.
    """
    return max(int(script.name.split("_", 1)[0]) for script in scripts.glob("*.sql"))


def _sound(store: Path, scripts: Path) -> bool:
    """Whether a store is whole and at the schema of the code.

    Args:
        store: The store.
        scripts: Its migration folder.

    Returns:
        Whether it exists, passes SQLite's own checks and is at the newest number.
    """
    if not store.is_file():
        return False
    try:
        with closing(connect_read_only(store)) as conn:
            return (
                conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                and not conn.execute("PRAGMA foreign_key_check").fetchall()
                and conn.execute("PRAGMA user_version").fetchone()[0] == _head(scripts)
            )
    except sqlite3.DatabaseError:
        return False


def _rows(store: Path, sql: str) -> list[Row]:
    """Read one of v1's stores.

    Args:
        store: The store; one v1 has not made holds nothing.
        sql: The query.

    Returns:
        Its rows, by column name.
    """
    if not store.is_file():
        return []
    with closing(connect_read_only(store)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql)]


def _ids(row: Row) -> tuple[object, ...]:
    """What a follow is told by: its kind and its provider ids.

    Args:
        row: A ``followed_series`` row, of v0 or v1.

    Returns:
        The key.
    """
    ref, _refused = read_ref(row["media_ref_json"])
    return (row["kind"], ref)


def _follows(source: V0Data, paths: StorePaths, owner: str | None) -> tuple[list[Verdict], dict[int, int]]:
    """Compare the follows and their requester.

    A follow v0 holds with no provider id breaks its rule: it is lost, and the day must know it. Two v0
    lines of one medium may both answer to one v1 follow, whose values are the first line's.

    Args:
        source: v0's rows.
        paths: v1's stores.
        owner: The Plex server's owner, ``None`` when v1 knows no single one.

    Returns:
        The verdicts, and where each v0 follow stands in v1, by rowid.
    """
    held = {_ids(row): row for row in _rows(paths.acquire_db, "SELECT * FROM followed_series WHERE removed_at IS NULL")}
    where = {row["id"]: held[_ids(row)] for row in source.follows if _ids(row)[1] is not None and _ids(row) in held}
    asked = {
        row["followed_id"]: row
        for row in _rows(paths.acquire_db, "SELECT * FROM acquisition_requester")
        if row["account_id"] == owner
    }

    def requested(row: Row) -> bool:
        """Whether the owner asks for a follow as v0's row says.

        Args:
            row: The v0 follow, which v1 holds.

        Returns:
            Whether its ask keeps the date, the floor and the pause.
        """
        ask = asked.get(where[row["id"]]["id"])
        ref, _refused = read_ref(row["media_ref_json"])
        assert ref is not None  # a follow v1 holds is held by its ids
        settings = legacy_settings(series(row, ref))
        floor = None if settings.floor is None else int(settings.floor)
        return ask is not None and (ask["since"], ask["floor"], bool(ask["paused"])) == (
            row["added_at"],
            floor,
            settings.paused,
        )

    there = [row for row in source.follows if row["id"] in where]
    return [
        _verdict(Rule.FOLLOWS_HELD, (row["id"] in where for row in source.follows)),
        _verdict(
            Rule.FOLLOWS_UNCHANGED,
            (all(row[name] == where[row["id"]][name] for name in _FOLLOW_COLUMNS) for row in there),
        ),
        _verdict(Rule.REQUESTERS_HELD, (requested(row) for row in there)),
    ], {followed_id: row["id"] for followed_id, row in where.items()}


def _asks(source: V0Data, target: V1Stores, paths: StorePaths, where: Mapping[int, int]) -> list[Verdict]:
    """Compare the asks: the open and abandoned ones, the closed ones, and the releases all of them tried.

    Args:
        source: v0's rows.
        target: v1's stores, for what the library owns.
        paths: v1's stores.
        where: Where each v0 follow stands in v1.

    Returns:
        The verdicts.
    """
    held: dict[tuple[object, ...], Row] = {}
    for row in _rows(paths.acquire_db, "SELECT * FROM wanted ORDER BY id"):
        held.setdefault((row["followed_id"], row["kind"], row["season"], row["episode"]), row)

    def standing(row: Row) -> Row | None:
        """The v1 ask at a v0 ask's coordinates.

        Args:
            row: The v0 ask.

        Returns:
            The row, or ``None``.
        """
        return held.get((where.get(row["followed_id"]), row["kind"], row["season"], row["episode"]))

    def answered(row: Row) -> bool:
        """Whether nothing asks again for what a closed v0 ask closed.

        Args:
            row: A closed v0 ask of a follow.

        Returns:
            Whether v1 holds its line, or its library the medium.
        """
        if standing(row) is not None:
            return True
        ref, _refused = read_ref(row["media_ref_json"])
        return ref is not None and owned(row, ref, source, target)

    # Of two v0 rows of one key v1 holds the open one: an abandoned or closed twin is not lost with it.
    open_keys = {
        (row["followed_id"], row["kind"], row["season"], row["episode"])
        for row in source.wanted
        if row["status"] in OPEN_WANTED_STATUSES
    }
    live = [
        row
        for row in source.wanted
        if row["status"] in OPEN_WANTED_STATUSES
        or (
            row["status"] == "abandoned"
            and (row["followed_id"], row["kind"], row["season"], row["episode"]) not in open_keys
        )
    ]
    closed = [
        row
        for row in source.wanted
        if row["status"] not in OPEN_WANTED_STATUSES | {"abandoned"} and row["followed_id"] is not None
    ]
    unchanged = (
        carried_search_date(row) == ask["last_search_at"] and all(row[name] == ask[name] for name in _ASK_COLUMNS)
        for row in live
        if (ask := standing(row))
    )
    tried = (
        tried_hashes(row["tried_hashes_json"]) <= tried_hashes(ask["tried_hashes_json"])
        for row in source.wanted
        if row["followed_id"] is not None and (ask := standing(row))
    )
    return [
        _verdict(Rule.ASKS_HELD, (standing(row) is not None for row in live)),
        _verdict(Rule.ASKS_UNCHANGED, unchanged),
        _verdict(Rule.CLOSED_ASKS_ANSWERED, (answered(row) for row in closed)),
        _verdict(Rule.TRIED_RELEASES_KEPT, tried),
    ]


def _binds(debt: Row, held: Row) -> bool:
    """Whether v1's obligation asks for no less than v0's, and frees the torrent no sooner.

    Args:
        debt: v0's row.
        held: v1's row of the same torrent and tracker.

    Returns:
        Whether it is as binding.
    """
    # Each of these dates ends the debt, or starts the clock that ends it: one v1 holds alone, or earlier, is
    # a debt that ends sooner than v0 let it.
    ends = ("satisfied_at", "released_at", "absent_since")
    return (
        held["min_seed_time_s"] >= debt["min_seed_time_s"]
        and held["min_ratio"] >= debt["min_ratio"]
        and held["added_at"] >= debt["added_at"]
        and all(held[end] is None or (debt[end] is not None and held[end] >= debt[end]) for end in ends)
        and (debt["breached_at"] is None or held["breached_at"] is not None)
    )


def _obligations(source: V0Data, paths: StorePaths) -> list[Verdict]:
    """Compare the obligations: the worst loss, as it lets a file be removed too early.

    Args:
        source: v0's rows.
        paths: v1's stores.

    Returns:
        The verdicts.
    """

    def key(row: Row) -> tuple[str, str]:
        """An obligation's key.

        Args:
            row: The row.

        Returns:
            The torrent, whatever its letter case, and the tracker.
        """
        return str(row["info_hash"]).lower(), str(row["source_tracker"])

    held = {key(row): row for row in _rows(paths.acquire_db, "SELECT * FROM seed_obligation")}
    owed = {key(row) for row in source.obligations if row["released_at"] is None}
    # A released twin of a debt still owed is not what v1 must hold.
    debts = [row for row in source.obligations if row["released_at"] is None or key(row) not in owed]
    there = [(row, held[key(row)]) for row in debts if key(row) in held]
    filed = filed_folders(source)
    folders = [
        (row["dispatched_path"] or filed.get(str(row["info_hash"]).lower()), ours["dispatched_path"])
        for row, ours in there
    ]
    return [
        _verdict(Rule.OBLIGATIONS_HELD, (key(row) in held for row in debts)),
        _verdict(Rule.OBLIGATIONS_NOT_LOOSENED, (_binds(row, ours) for row, ours in there)),
        _verdict(Rule.OBLIGATIONS_HOLD_FOLDER, (theirs == ours for theirs, ours in folders if theirs is not None)),
    ]


def _history(source: V0Data, target: V1Stores, paths: StorePaths) -> list[Verdict]:
    """Compare the cross-seed dates, the destructive journal, the ingested torrents and the media in flight.

    Args:
        source: v0's rows.
        target: v1's stores.
        paths: v1's stores.

    Returns:
        The verdicts.
    """
    searched = {
        (str(row["source_hash"]).lower(), row["tracker"]): row["searched_at"]
        for row in _rows(paths.acquire_db, "SELECT * FROM cross_seed_history")
    }
    journal = target.journal()
    ingested = {info_hash.lower(): entry for info_hash, entry in target.ingested.items()}

    def dated(entry: Any) -> object:
        """The date of a tracker entry.

        Args:
            entry: The entry, as read.

        Returns:
            Its date, ``None`` when it holds none.
        """
        return entry.get("date") if isinstance(entry, Mapping) else None

    in_flight = [
        row
        for row in source.journeys
        if row["status"] not in ("dispatched", "reconciled") and not row["dispatch_path"] and not row["dispatched_at"]
    ]
    return [
        _verdict(
            Rule.CROSS_SEED_KEPT,
            (
                searched.get((str(row["source_hash"]).lower(), row["tracker"])) == row["searched_at"]
                for row in source.cross_seeds
            ),
        ),
        _verdict(
            Rule.JOURNAL_KEPT,
            (
                (row["actor"], row["detail"], row["run_uid"])
                in journal.get((float(row["ts"]), row["op"], row["path"]), set())
                for row in source.journal
            ),
        ),
        _verdict(
            Rule.INGESTED_KNOWN,
            (
                info_hash.lower() in ingested and dated(ingested[info_hash.lower()]) == dated(entry)
                for info_hash, entry in source.ingested.items()
            ),
        ),
        _verdict(Rule.IN_FLIGHT_HELD, (target.journey(str(row["info_hash"] or "")) is not None for row in in_flight)),
    ]


def _entry_dates(source: V0Data, target: V1Stores) -> Verdict:
    """Compare the date each title v1's index knows entered the library.

    Args:
        source: v0's titles.
        target: v1's index.

    Returns:
        The verdict; a title the new index does not hold is the scan's to answer, not the reprise's.
    """
    titles = Titles(target.titles())
    found = ((row["date_created"], *titles.find(row)) for row in source.titles if (row["date_created"] or 0) > 0)
    # Of a title several hold the id of, nobody can say which one should bear the date: it is not kept.
    return _verdict(
        Rule.ENTRY_DATES_KEPT,
        (
            title is not None and title.date_created <= date
            for date, title, ambiguous in found
            if title is not None or ambiguous
        ),
    )


def verify_reprise(
    config: Config, source_dir: Path, *, reader: Callable[[Path], V0Data] = read_source
) -> tuple[Verdict, ...]:
    """Compare what v0 holds with what v1 holds, and count. No store is written.

    Args:
        config: v1's configuration.
        source_dir: v0's data folder.
        reader: What reads v0.

    Returns:
        One verdict per rule, in the rules' order.

    Raises:
        RepriseRefused: v1's data folder names another environment, or v0's files are not readable.
    """
    check_environment(config)
    paths = StorePaths.of(config)
    source = reader(source_dir)
    sound = (
        _sound(paths.acquire_db, Path(acquire_migrations.__file__).parent),
        _sound(paths.library_db, Path(library_migrations.__file__).parent),
        _sound(paths.app_db, Path(app_migrations.__file__).parent),
    )
    verdicts = [_verdict(Rule.STORES_SOUND, sound)]
    if not all(sound):
        # A store that is broken, absent or at another schema answers no other question.
        return tuple(verdicts)
    with open_target(paths) as target:
        owners = target.owner_ids()
        follows, where = _follows(source, paths, owners[0] if len(owners) == 1 else None)
        verdicts += follows
        verdicts += _asks(source, target, paths, where)
        verdicts += _obligations(source, paths)
        verdicts.append(
            _verdict(
                Rule.RATIO_TRACKERS_POLLED,
                (row["tracker_name"] in config.tracker.providers for row in source.ratio_states),
            )
        )
        verdicts += _history(source, target, paths)
        verdicts.append(_entry_dates(source, target))
    return tuple(verdicts)


__all__ = ["Rule", "Verdict", "verify_reprise"]
