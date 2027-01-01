"""Each line v0 holds, judged: carried, already there, left, or cannot be carried.

Every key is looked up in v1's stores first, and a key an earlier line takes counts as there for the
later ones. A line judged left or impossible ends there; each of the others carries its write, whose
answer has the last word (:mod:`personalscraper.app.reprise.write`).
"""

from __future__ import annotations

import json
import math
import socket
import subprocess
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Final

from personalscraper.acquire.domain import OPEN_WANTED_STATUSES
from personalscraper.acquire.entry_tracker import TRACKER_BASE_URLS
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.library.identity import ref_key
from personalscraper.app.reprise import payloads
from personalscraper.app.reprise.payloads import Write
from personalscraper.app.reprise.refusals import Refusal, RepriseRefused
from personalscraper.app.reprise.source import LeftBehind, Row, V0Data, read_source
from personalscraper.app.reprise.target import (
    HeldFollow,
    IndexTitle,
    StorePaths,
    V1Stores,
    folder_key,
    open_target,
    provider_ids,
    read_ref,
    ref_keys,
    tried_hashes,
)
from personalscraper.app.supervisor import hold
from personalscraper.conf.environment import Environment, current_environment
from personalscraper.conf.isolation import ENVIRONMENT_MARKER, EnvironmentIsolationError, read_marker
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.destructive_journal import OP_CLOSED, OP_DELETE, OP_METADATA_REFRESH, OP_MOVE, OP_OVERWRITE
from personalscraper.lock import any_tunnel_active, is_lock_held, tunnel_locks_dir_for
from personalscraper.logger import get_logger
from personalscraper.run_reaper import pid_alive

log = get_logger("app.reprise")

#: The share of the index's live files that must be linked to a title, in percent: an unlinked
#: file owns nothing, so the library would read as not holding what it holds.
_LINKED_PERCENT: Final = 99

#: v0's PM2 apps (``~/deploy/torrentmate``). Its web and watcher write ``acquire.db`` with no run and
#: outside ``pipeline.lock``, which alone does not say v0 is stopped. Its scheduled jobs sit ``stopped``
#: between two ticks and PM2 starts them again by their ``cron_restart``: the first eight write a
#: store (``health-check`` reaps the library's stale runs), and ``autodeploy`` restarts the web when
#: ``prod`` moves.
V0_PM2_APPS: Final = (
    "torrentmate-web",
    "personalscraper-watch",
    "personalscraper-seed-sweep",
    "personalscraper-grab",
    "personalscraper-search",
    "personalscraper-follow-detect",
    "personalscraper-index-full",
    "personalscraper-index-enrich",
    "personalscraper-backfill-ids",
    "personalscraper-health-check",
    "torrentmate-autodeploy",
)

#: The PM2 states of an app PM2 keeps running: up, starting, or between two of its own restarts.
_PM2_RUNNING: Final = frozenset({"online", "launching", "waiting restart"})

#: The wanted statuses carried whatever the library holds; the others only when unowned.
_CARRIED_STATUSES: Final = OPEN_WANTED_STATUSES | {"abandoned"}
_CLOSED_STATUSES: Final = frozenset({"done", "absorbed", "fallback_episodes"})

#: The journey statuses of a medium already filed, and of one still on its way.
_FILED_STATUSES: Final = frozenset({"dispatched", "reconciled"})
_IN_FLIGHT_STATUSES: Final = frozenset({"grabbed", "ingested", "scraped"})

#: The operations the destructive journal holds.
_JOURNAL_OPERATIONS: Final = frozenset({OP_OVERWRITE, OP_DELETE, OP_METADATA_REFRESH, OP_MOVE, OP_CLOSED})

#: The fields of an ingest tracker's entry.
_INGESTED_FIELDS: Final = ("name", "action", "date", "dest_path")


class Table(StrEnum):
    """The tables the report counts, in the order they are carried (parents first)."""

    FOLLOWS = "followed_series"
    REQUESTERS = "acquisition_requester"
    WANTED = "wanted"
    OBLIGATIONS = "seed_obligation"
    RATIO = "ratio_state"
    CROSS_SEED = "cross_seed_history"
    JOURNAL = "destructive_op"
    INGESTED = "ingested_torrents"
    IN_FLIGHT = "staging_provenance"
    ENTRY_DATES = "media_item"


class End(StrEnum):
    """The one end of a line."""

    CARRIED = "carried"
    ALREADY_THERE = "already_there"
    LEFT = "left"
    CANNOT = "cannot_be_carried"


class Reason(StrEnum):
    """Why a line ends as it does, when its end alone does not say."""

    OWNED = "owned"
    FILED = "filed"
    NO_FOLLOW = "no_follow"
    FOLLOW_NOT_CARRIED = "follow_not_carried"
    FOLLOW_AMBIGUOUS = "follow_ambiguous"
    NO_PROVIDER_ID = "no_provider_id"
    INVALID_VALUE = "invalid_value"
    UNKNOWN_TRACKER = "unknown_tracker"
    TRACKER_REMOVED = "tracker_removed"
    POLLED_AGAIN = "polled_again"
    DUPLICATE_LINE = "duplicate_line"
    NOT_IN_NEW_INDEX = "not_in_new_index"
    TITLE_AMBIGUOUS = "title_ambiguous"
    NO_DATE = "no_date"


@dataclass(frozen=True)
class Line:
    """One line read and its end.

    Attributes:
        table: Where it was read.
        label: What a person knows it by.
        end: Its end.
        reason: Why, when the end alone does not say.
        differs: v1 (or an earlier line) holds its key with other values, which are kept.
        contested: A debt still owed whose key v0 itself holds with other values too: one only can
            be held.
        write: Its carried write, ``None`` where nothing could be written.
    """

    table: Table
    label: str
    end: End
    reason: Reason | None = None
    differs: bool = False
    contested: bool = False
    write: Write | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Plan:
    """What the reprise would do.

    Attributes:
        source: v0's data folder.
        lines: One line per line read.
        read: Lines read per table, counted apart from the judging.
        left_behind: What is carried nothing of, counted.
        aside: Where v1's stores were copied before they were written, ``None`` for a dry run.
    """

    source: Path
    lines: tuple[Line, ...]
    read: Mapping[Table, int]
    left_behind: Mapping[LeftBehind, int]
    aside: Path | None = None


@dataclass(frozen=True)
class _Follow:
    """Where a v0 follow ends up.

    Attributes:
        row: The v0 row.
        ref: Its ids, ``None`` when it holds none.
        title: Its name, which labels its wanted rows.
        kind: ``show`` or ``movie``.
        target: ``("v1", rowid)`` of the follow v1 holds, ``("v0", rowid)`` of the v0 line that
            creates it, or ``None`` when it cannot be carried.
    """

    row: Row
    ref: MediaRef | None
    title: str
    kind: str
    target: tuple[str, int] | None


def _follows(source: V0Data, target: V1Stores) -> tuple[list[Line], dict[int, _Follow]]:
    """Judge the follows.

    Args:
        source: v0's rows.
        target: v1's stores.

    Returns:
        The lines, and where each v0 follow ends up, by its rowid.
    """
    lines: list[Line] = []
    where: dict[int, _Follow] = {}
    taken: dict[tuple[str, str, object], tuple[str, int]] = {}
    in_v1: dict[tuple[str, str, object], list[HeldFollow]] = {}
    held_in_v1 = target.follows()
    for one in held_in_v1:
        for key in ref_keys(one.kind, one.ref):
            in_v1.setdefault(key, []).append(one)
    for row in source.follows:
        title, kind = str(row["title"]), row["kind"]
        ref, refused = read_ref(row["media_ref_json"])
        end, reason, differs = End.CARRIED, None, False
        found: tuple[str, int] | None = ("v0", int(row["id"]))
        if refused or kind not in ("show", "movie"):
            end, reason = End.CANNOT, Reason.INVALID_VALUE
        elif ref is None:
            end, reason = End.CANNOT, Reason.NO_PROVIDER_ID
        else:
            keys = ref_keys(kind, ref)
            held = {one.followed_id: one for key in keys for one in in_v1.get(key, [])}
            earlier = next((taken[key] for key in keys if key in taken), None)
            if len(held) > 1:
                end, reason = End.CANNOT, Reason.FOLLOW_AMBIGUOUS
            elif held:
                (one,) = held.values()
                end, found = End.ALREADY_THERE, ("v1", one.followed_id)
                differs = one.ref != ref or one.values != (
                    title,
                    bool(row["active"]),
                    row["added_at"],
                    row["year"],
                    row["quality_profile_json"],
                    row["cadence_json"],
                    "follow",
                    None,
                )
            elif earlier is not None:
                end, reason, differs, found = End.ALREADY_THERE, Reason.DUPLICATE_LINE, True, earlier
            elif any(one.ref == ref for one in held_in_v1):
                # v1 holds these very ids under the other kind: writing would turn that row into this
                # one. Its children have no follow of their kind to hang on.
                end, differs, found = End.ALREADY_THERE, True, None
            else:
                taken.update(dict.fromkeys(keys, ("v0", int(row["id"]))))
        named = _named(row, ref)
        lines.append(Line(Table.FOLLOWS, named, end, reason, differs, write=payloads.follow(row, ref)))
        where[int(row["id"])] = _Follow(row, ref, named, str(kind), None if end is End.CANNOT else found)
    return lines, where


def _named(row: Row, ref: MediaRef | None) -> str:
    """Name a v0 follow in the report, as every screen does: its title, else its id at its provider.

    Args:
        row: The follow's row.
        ref: Its ids, if it holds any.

    Returns:
        The name, never blank.
    """
    return str(row["title"] or "").strip() or (ref.name if ref is not None else f"#{row['id']}")


def _requesters(where: Mapping[int, _Follow], target: V1Stores, owner: AccountId) -> list[Line]:
    """Judge each follow's requester, the Plex server's owner.

    Args:
        where: Where each follow ends up.
        target: v1's stores.
        owner: The owner's account.

    Returns:
        One line per follow.
    """
    lines: list[Line] = []
    asked: set[tuple[str, int]] = set()
    for follow in where.values():
        end, reason = End.CARRIED, None
        if follow.target is None:
            end, reason = End.CANNOT, Reason.FOLLOW_NOT_CARRIED
        elif follow.target in asked:
            end, reason = End.ALREADY_THERE, Reason.DUPLICATE_LINE
        elif follow.target[0] == "v1" and target.has_requester(follow.target[1], owner):
            end = End.ALREADY_THERE
        if follow.target is not None:
            asked.add(follow.target)
        write = payloads.requester(follow.row, follow.ref, owner)
        lines.append(Line(Table.REQUESTERS, follow.title, end, reason, write=write))
    return lines


def _coordinates(season: object, episode: object) -> str:
    """Write a season and episode as ``S01E02``.

    Args:
        season: Season number, or ``None``.
        episode: Episode number, or ``None``.

    Returns:
        The suffix with its leading space, empty without a season.
    """
    if not isinstance(season, int):
        return ""
    return f" S{season:02d}E{episode:02d}" if isinstance(episode, int) else f" S{season:02d}"


def _shaped(row: Row, follow_kind: str) -> bool:
    """Whether a wanted row has the values v1 accepts.

    A film's follow holds film rows without numbers; a show's holds seasons (from 1, no episode)
    and episodes.

    Args:
        row: The row.
        follow_kind: Its follow's kind.

    Returns:
        A known status, a kind its follow holds, and the numbers that kind takes.
    """
    if row["status"] not in _CARRIED_STATUSES | _CLOSED_STATUSES:
        return False
    kind, season, episode = row["kind"], row["season"], row["episode"]
    if follow_kind == "movie":
        return kind == "movie" and season is None and episode is None
    if kind == "season":
        return season is not None and season >= 1 and episode is None
    return kind == "episode" and season is not None and season >= 0 and episode is not None and episode >= 0


def owned(row: Row, ref: MediaRef, source: V0Data, target: V1Stores) -> bool:
    """Whether the library holds what a wanted row asks for.

    A season is owned when every episode v0's aired cache lists for it is; with none listed,
    nothing says it is.

    Args:
        row: A well-shaped wanted row.
        ref: Its ids.
        source: v0's rows, for the aired cache.
        target: v1's stores.

    Returns:
        Whether it is owned.
    """
    if row["kind"] == "movie":
        return target.owns(ref, kind="movie")
    if row["kind"] == "episode":
        return target.owns(ref, kind="episode", season=row["season"], episode=row["episode"])
    aired = source.aired.get((row["followed_id"], row["season"]), frozenset())
    held = {episode for season, episode in target.owned_pairs(ref) if season == row["season"]}
    return bool(aired) and aired <= held


def _wanted_label(row: Row, ref: MediaRef | None, follow: _Follow | None) -> str:
    """Name a wanted row by its follow's title, else by an id, with its season and episode.

    Args:
        row: The row.
        ref: Its ids.
        follow: Its follow.

    Returns:
        The label.
    """
    if follow is not None:
        name = follow.title
    elif ref is not None:
        name = ":".join(ref_key(ref))
    else:
        name = f"#{row['id']}"
    return name + _coordinates(row["season"], row["episode"])


def _wanted_verdict(row: Row, follow: _Follow | None, source: V0Data, target: V1Stores) -> tuple[End, Reason | None]:
    """Judge a wanted row on its own values, before its key is looked up.

    Args:
        row: The row.
        follow: Its follow, ``None`` when it has none.
        source: v0's rows.
        target: v1's stores.

    Returns:
        ``(CARRIED, None)`` for a row to write, else why not.
    """
    closed = row["status"] in _CLOSED_STATUSES
    if follow is None:
        return (End.LEFT if closed else End.CANNOT), Reason.NO_FOLLOW
    ref, refused = read_ref(row["media_ref_json"])
    if refused:
        return End.CANNOT, Reason.INVALID_VALUE
    if ref is None:
        return End.CANNOT, Reason.NO_PROVIDER_ID
    if not _shaped(row, follow.kind):
        return End.CANNOT, Reason.INVALID_VALUE
    if closed and owned(row, ref, source, target):
        return End.LEFT, Reason.OWNED
    if follow.target is None:
        return End.CANNOT, Reason.FOLLOW_NOT_CARRIED
    return End.CARRIED, None


def _rank(status: object) -> int:
    """Which of two rows of one key is written: the lower rank.

    Args:
        status: A wanted row's status.

    Returns:
        ``0`` for an open row, ``1`` for an abandoned one, ``2`` for any other.
    """
    if status in OPEN_WANTED_STATUSES:
        return 0
    return 1 if status == "abandoned" else 2


def _tried_together(source: V0Data) -> tuple[Row, ...]:
    """v0's wanted rows, those of one key each holding every release any of them tried.

    v0 may hold a closed row and an open one of the same episode, and v1 holds one row a key: a
    release the closed row tried would be grabbed again if the open one did not know it.

    Args:
        source: v0's rows.

    Returns:
        The rows, in their order; one alone at its key is v0's own.
    """
    by_key: dict[tuple[object, ...], list[Row]] = {}
    for row in source.wanted:
        if row["followed_id"] is not None:
            by_key.setdefault((row["followed_id"], row["kind"], row["season"], row["episode"]), []).append(row)
    together: dict[int, Row] = {}
    for rows in by_key.values():
        tried = [tried_hashes(row["tried_hashes_json"]) for row in rows]
        every = frozenset().union(*tried)
        for row, own in zip(rows, tried, strict=True):
            if own != every:
                together[row["id"]] = {**row, "tried_hashes_json": json.dumps(sorted(every))}
    return tuple(together.get(row["id"], row) for row in source.wanted)


def _wanted(source: V0Data, target: V1Stores, where: Mapping[int, _Follow]) -> list[Line]:
    """Judge the wanted rows, in the order they are written.

    The seasons come first, as their episodes point at them; in each family the open rows come first,
    then the abandoned ones, then the other closed ones: the first of a key holds it, with the
    releases all of them tried.

    Args:
        source: v0's rows.
        target: v1's stores.
        where: Where each follow ends up.

    Returns:
        One line per row.
    """
    lines: list[Line] = []
    taken: dict[tuple[object, ...], tuple[str, frozenset[str]]] = {}
    for row in sorted(_tried_together(source), key=lambda r: (r["kind"] != "season", _rank(r["status"]), r["id"])):
        ref, _refused = read_ref(row["media_ref_json"])
        follow = where.get(row["followed_id"])
        end, reason = _wanted_verdict(row, follow, source, target)
        differs = False
        if end is End.CARRIED and follow is not None and follow.target is not None:
            key = (follow.target, row["kind"], row["season"], row["episode"])
            values = (str(row["status"]), tried_hashes(row["tried_hashes_json"]))
            origin, followed_id = follow.target
            held = target.wanted(followed_id, row["kind"], row["season"], row["episode"]) if origin == "v1" else None
            if held is not None:
                end, differs = End.ALREADY_THERE, held != values
            elif key in taken:
                end, reason, differs = End.ALREADY_THERE, Reason.DUPLICATE_LINE, taken[key] != values
            else:
                taken[key] = values
        write = None if follow is None else payloads.wanted(row, follow.ref, follow.kind)
        lines.append(Line(Table.WANTED, _wanted_label(row, ref, follow), end, reason, differs, write=write))
    return lines


def _torrent_names(source: V0Data) -> dict[str, str]:
    """What each torrent of v0 is known by: its grab's release, else its ingest, else its follow.

    Args:
        source: v0's rows.

    Returns:
        Hash in lower case to the name.
    """
    titles = {row["id"]: _named(row, read_ref(row["media_ref_json"])[0]) for row in source.follows}
    names = {
        str(row["grabbed_hash"]).lower(): titles[row["followed_id"]]
        for row in source.wanted
        if row["grabbed_hash"] and row["followed_id"] in titles
    }
    names |= {
        info_hash.lower(): str(entry["name"])
        for info_hash, entry in source.ingested.items()
        if isinstance(entry, dict) and entry.get("name")
    }
    names |= {str(row["info_hash"]).lower(): str(row["release_name"]) for row in source.journeys if row["release_name"]}
    return names


def filed_folders(source: V0Data) -> dict[str, str]:
    """Where v0 filed each torrent's medium.

    Args:
        source: v0's rows.

    Returns:
        Hash in lower case to the folder its journey ended in.
    """
    return {
        str(row["info_hash"]).lower(): str(row["dispatch_path"])
        for row in source.journeys
        if row["info_hash"] and row["dispatch_path"]
    }


def _with_folders(source: V0Data) -> tuple[Row, ...]:
    """v0's obligations, each naming the folder its medium was filed into.

    v0 leaves nearly every row without a path and knows the folder by the torrent's journey. A filed
    journey is left behind, so without this v1 would find no obligation under a folder that still
    owes its seeding, and would let it be deleted or replaced (``DeleteAuthority``).

    Args:
        source: v0's rows.

    Returns:
        The rows, in their order; a path v0 wrote on the row itself is kept.
    """
    filed = filed_folders(source)
    return tuple(
        {**row, "dispatched_path": row["dispatched_path"] or filed.get(str(row["info_hash"]).lower())}
        for row in source.obligations
    )


def _obligation_values(row: Row) -> tuple[object, ...]:
    """What an obligation holds beside its key.

    Args:
        row: The ``seed_obligation`` row.

    Returns:
        Its floors and dates, in the order v1's are read.
    """
    columns = (
        "min_seed_time_s",
        "min_ratio",
        "added_at",
        "dispatched_path",
        "satisfied_at",
        "breached_at",
        "released_at",
        "absent_since",
    )
    return tuple(row[column] for column in columns)


def _obligations(source: V0Data, target: V1Stores, trackers: Collection[str]) -> list[Line]:
    """Judge the seed obligations: the unreleased ones first, as they are the debts.

    Args:
        source: v0's rows.
        target: v1's stores.
        trackers: The trackers v1's configuration names.

    Returns:
        One line per row.
    """
    lines: list[Line] = []
    taken: dict[tuple[str, str], tuple[object, ...]] = {}
    names = _torrent_names(source)
    rows = _with_folders(source)
    asked: dict[tuple[str, str], set[tuple[object, ...]]] = {}
    for row in rows:
        key = (str(row["info_hash"]).lower(), str(row["source_tracker"]))
        asked.setdefault(key, set()).add(_obligation_values(row))
    for row in sorted(rows, key=lambda r: (r["released_at"] is not None, r["id"])):
        info_hash, tracker = str(row["info_hash"]), str(row["source_tracker"])
        values = _obligation_values(row)
        key = (info_hash.lower(), tracker)
        end, reason, differs = End.CARRIED, None, False
        if not info_hash.strip() or not math.isfinite(row["min_ratio"]):
            end, reason = End.CANNOT, Reason.INVALID_VALUE
        elif tracker not in trackers or tracker not in TRACKER_BASE_URLS:
            end, reason = End.CANNOT, Reason.UNKNOWN_TRACKER
        elif (held := target.obligation(info_hash, tracker)) is not None:
            end, differs = End.ALREADY_THERE, held != values
        elif key in taken:
            end, reason, differs = End.ALREADY_THERE, Reason.DUPLICATE_LINE, taken[key] != values
        else:
            taken[key] = values
        name = names.get(info_hash.lower()) or Path(row["dispatched_path"] or "").name
        label = f"{tracker} {info_hash} ({name})" if name else f"{tracker} {info_hash}"
        write = payloads.obligation(row, trackers)
        contested = len(asked[key]) > 1 and row["released_at"] is None
        lines.append(Line(Table.OBLIGATIONS, label, end, reason, differs, contested, write))
    return lines


def _cross_seeds(source: V0Data, target: V1Stores) -> list[Line]:
    """Judge the cross-seed history: its dates are carried; no line becomes a pair.

    v0's schema records neither an attempt's outcome nor the origin an obligation seeds for, so
    nothing says a pair is active: each reads « not searched yet » once carried.

    Args:
        source: v0's rows.
        target: v1's stores.

    Returns:
        One line per row; a tracker the code no longer knows is named on its line.
    """
    lines: list[Line] = []
    for row in source.cross_seeds:
        info_hash, tracker = str(row["source_hash"]), str(row["tracker"])
        held = target.searched_at(info_hash, tracker)
        end = End.CARRIED if held is None else End.ALREADY_THERE
        reason = None if tracker in TRACKER_BASE_URLS else Reason.TRACKER_REMOVED
        differs = held is not None and held != row["searched_at"]
        write = payloads.cross_seed(row)
        lines.append(Line(Table.CROSS_SEED, f"{tracker} {info_hash}", end, reason, differs, write=write))
    return lines


def _journal(source: V0Data, target: V1Stores) -> list[Line]:
    """Judge the destructive journal, keyed by its date, operation and path.

    Args:
        source: v0's rows.
        target: v1's stores.

    Returns:
        One line per row.
    """
    lines: list[Line] = []
    held = target.journal()
    taken: dict[tuple[float, str, str], tuple[object, ...]] = {}
    for row in source.journal:
        key = (float(row["ts"]), str(row["op"]), str(row["path"]))
        values = (row["actor"], row["detail"], row["run_uid"])
        dated = math.isfinite(key[0]) and key[0] > 0
        end, reason, differs = End.CARRIED, None, False
        if not dated or key[1] not in _JOURNAL_OPERATIONS or not key[2].strip() or not str(row["actor"]).strip():
            end, reason = End.CANNOT, Reason.INVALID_VALUE
        elif key in held:
            end, differs = End.ALREADY_THERE, values not in held[key]
        elif key in taken:
            end, reason, differs = End.ALREADY_THERE, Reason.DUPLICATE_LINE, taken[key] != values
        else:
            taken[key] = values
        lines.append(Line(Table.JOURNAL, key[2], end, reason, differs, write=payloads.journal(row)))
    return lines


def _is_date(value: object) -> bool:
    """Whether a tracker's entry holds a date v1 keeps.

    Args:
        value: Its ``date``.

    Returns:
        Whether it reads as ISO 8601.
    """
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _ingested(source: V0Data, target: V1Stores) -> list[Line]:
    """Judge the torrents already ingested, keyed by their hash.

    Args:
        source: v0's tracker.
        target: v1's.

    Returns:
        One line per entry.
    """
    lines: list[Line] = []
    for info_hash, entry in source.ingested.items():
        end, reason, differs = End.CARRIED, None, False
        label = info_hash
        if not info_hash.strip() or not isinstance(entry, dict) or not _is_date(entry.get("date")):
            end, reason = End.CANNOT, Reason.INVALID_VALUE
        else:
            label = str(entry.get("name") or info_hash)
            if (held := target.ingested.get(info_hash)) is not None:
                carried = {name: entry[name] for name in _INGESTED_FIELDS if name in entry}
                end, differs = End.ALREADY_THERE, held != carried
        lines.append(Line(Table.INGESTED, label, end, reason, differs, write=payloads.ingested(info_hash, entry)))
    return lines


def _journeys(source: V0Data, target: V1Stores, where: Mapping[int, _Follow]) -> list[Line]:
    """Judge the staging journeys: those not filed are the media in flight.

    Args:
        source: v0's rows.
        target: v1's stores.
        where: Where each follow ends up.

    Returns:
        One line per row.
    """
    lines: list[Line] = []
    for row in source.journeys:
        follow = where.get(row["followed_id"])
        info_hash = str(row["info_hash"] or "")
        label = str(row["release_name"] or info_hash)
        end, reason, differs = End.CARRIED, None, False
        values = (row["status"], row["grabbed_at"], row["ingest_path"], row["current_path"])
        if row["status"] in _FILED_STATUSES or row["dispatched_at"] is not None or row["dispatch_path"]:
            end, reason = End.LEFT, Reason.FILED
        elif not info_hash.strip() or row["status"] not in _IN_FLIGHT_STATUSES:
            end, reason = End.CANNOT, Reason.INVALID_VALUE
        elif follow is not None and follow.target is None:
            end, reason = End.CANNOT, Reason.FOLLOW_NOT_CARRIED
        elif (held := target.journey(info_hash)) is not None:
            end, differs = End.ALREADY_THERE, held != values
        write = payloads.journey(row, None, None) if follow is None else payloads.journey(row, follow.ref, follow.kind)
        lines.append(Line(Table.IN_FLIGHT, label, end, reason, differs, write=write))
    return lines


class Titles:
    """v1's titles, found by provider id first, then by folder."""

    def __init__(self, titles: list[IndexTitle]) -> None:
        """Index them both ways.

        Args:
            titles: v1's titles.
        """
        self._by_id: dict[tuple[str, str, str], list[IndexTitle]] = {}
        self._by_folder: dict[tuple[str, str], IndexTitle] = {}
        for title in titles:
            for provider, value in title.ids.items():
                self._by_id.setdefault((title.kind, provider, value), []).append(title)
            if title.folder is not None:
                self._by_folder.setdefault((title.kind, title.folder), title)

    def find(self, row: Row) -> tuple[IndexTitle | None, bool]:
        """The new title a v0 title became.

        Args:
            row: A v0 ``media_item`` with its folder.

        Returns:
            The title (``None`` when the new index has none), and whether several hold its id with
            nothing to choose between them.
        """
        kind, folder = str(row["kind"]), folder_key(row["folder"])
        ids = provider_ids(row["external_ids_json"])
        for provider in ("tvdb", "tmdb", "imdb"):
            matches = self._by_id.get((kind, provider, ids.get(provider, "")), [])
            if len(matches) == 1:
                return matches[0], False
            if matches:
                chosen = next((one for one in matches if folder is not None and one.folder == folder), None)
                return chosen, chosen is None
        held = self._by_folder.get((kind, folder)) if folder is not None else None
        # The folder of a medium replaced by another of its name: a provider naming another id says so.
        if held is not None and any(
            value and held.ids.get(provider, value) != value for provider, value in ids.items()
        ):
            return None, False
        return held, False


def _entry_dates(source: V0Data, target: V1Stores) -> list[Line]:
    """Judge the date each title entered the library.

    A title in the new index later than its v0 date takes v0's; two v0 titles of one new title
    give it the earlier date.

    Args:
        source: v0's titles, the earliest first.
        target: v1's index.

    Returns:
        One line per v0 title.
    """
    titles = Titles(target.titles())
    lines: list[Line] = []
    taken: set[int] = set()
    for row in source.titles:
        date, (found, ambiguous) = row["date_created"], titles.find(row)
        end, reason, differs = End.CARRIED, None, False
        if not date or date <= 0:
            end, reason = End.LEFT, Reason.NO_DATE
        elif ambiguous:
            end, reason = End.CANNOT, Reason.TITLE_AMBIGUOUS
        elif found is None:
            end, reason = End.LEFT, Reason.NOT_IN_NEW_INDEX
        elif found.item_id in taken:
            end, reason, differs = End.ALREADY_THERE, Reason.DUPLICATE_LINE, True
        elif found.date_created <= date:
            end, differs = End.ALREADY_THERE, found.date_created < date
        else:
            taken.add(found.item_id)
        # Which title it is, the write says: it reads a folder as the volumes do, whatever its case.
        # With no id and no folder, nothing names it to the write.
        named = bool(row["folder"]) or bool(provider_ids(row["external_ids_json"]))
        write = payloads.entry_date(row) if named and reason is not Reason.NO_DATE else None
        lines.append(Line(Table.ENTRY_DATES, str(row["title"]), end, reason, differs, write=write))
    return lines


def check_environment(config: Config) -> None:
    """Refuse a data folder that does not name this process's environment.

    An unmarked folder names none: v0's own is unmarked, and is never v1's.

    Args:
        config: v1's configuration.

    Raises:
        RepriseRefused: The marker is absent, unreadable or names another environment.
    """
    environment = current_environment()
    try:
        marker = read_marker(config.paths.data_dir)
    except EnvironmentIsolationError:
        marker = None
    if marker is not environment:
        raise RepriseRefused(
            Refusal.WRONG_ENVIRONMENT,
            path=str(config.paths.data_dir / ENVIRONMENT_MARKER),
            environment=environment.value,
        )


def _pm2_listing() -> str:
    """Ask PM2 for what it holds: the reading ``scripts/deploy.sh`` makes of it.

    Returns:
        The JSON ``pm2 jlist`` printed; empty when PM2 does not answer.
    """
    try:
        done = subprocess.run(["pm2", "jlist"], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout


def _v0_apps_held() -> list[str]:
    """Name the apps of v0 that PM2 runs or will run: a ``stopped`` app with a ``cron_restart`` is not stopped.

    Returns:
        Their names, empty when PM2 holds none.

    Raises:
        RepriseRefused: PM2 cannot be read: a v0 that cannot be seen is not taken as stopped.
    """
    try:
        held = json.loads(_pm2_listing())
        return [
            str(entry["name"])
            for entry in held
            if entry.get("name") in V0_PM2_APPS
            and (
                (entry.get("pm2_env") or {}).get("status") in _PM2_RUNNING
                or (entry.get("pm2_env") or {}).get("cron_restart")
            )
        ]
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        raise RepriseRefused(Refusal.PM2_UNREADABLE) from exc


def check_pipeline_stopped(source_dir: Path, *, writes_source: bool = False) -> None:
    """Refuse while a process of v0 runs.

    A sandbox (dev, preprod) reads v0's files only through a private copy and writes its own
    stores, so v0 running in PM2 does not stand in its way; only the lock on the folder it
    copies does. The day's reprise runs in prod and keeps the PM2 refusal, as does any run that
    writes v0's own files (``--back``).

    Args:
        source_dir: v0's data folder.
        writes_source: The run writes v0's files, so the PM2 refusal holds in every environment.

    Raises:
        RepriseRefused: A live process holds v0's ``pipeline.lock``; or, in prod or when the run
            writes v0's files, PM2 holds an app of v0 running or with a ``cron_restart`` (they
            write its stores outside that lock), or PM2 cannot be read.
    """
    if is_lock_held(source_dir / "pipeline.lock"):
        raise RepriseRefused(Refusal.PIPELINE_RUNNING, path=str(source_dir / "pipeline.lock"))
    if (writes_source or current_environment() is Environment.PROD) and (held := _v0_apps_held()):
        raise RepriseRefused(Refusal.V0_ONLINE, apps=", ".join(held))


def check_supervisor_stopped(target: V1Stores, now: float) -> None:
    """Refuse while v1's supervisor runs.

    Args:
        target: v1's stores.
        now: The instant the lease is judged at.

    Raises:
        RepriseRefused: It holds its lease.
    """
    lease = target.lease()
    if lease is not None and not lease.claimable(now, pid_alive, socket.gethostname()):
        raise RepriseRefused(Refusal.SUPERVISOR_RUNNING, pid=lease.holder_pid)


def check_workers_stopped(data_dir: Path, target: V1Stores, now: float) -> None:
    """Refuse while a worker of v1 may still ingest: it outlives the supervisor that started it.

    Args:
        data_dir: v1's data folder, which holds its locks.
        target: v1's stores.
        now: The instant a request's last sign of life is judged at.

    Raises:
        RepriseRefused: A writer lives (a pipeline-lane request the supervisor admitted, even one
            whose worker has not started; a hand command holding the lease), a tunnel holds its
            lock, or a tunnel was admitted and its worker is not gone.
    """
    found = hold.writer_of(
        target.running_pipeline(),
        target.lease(),
        now,
        pid_alive=pid_alive,
        this_host=socket.gethostname(),
    )
    # One whose process and child are gone ingests nothing more, and nothing settles its request while v1
    # is stopped: refusing on it would close the way back. A silent process that still runs refuses.
    if found is not None and (found.alive or (found.pid is not None and pid_alive(found.pid))):
        raise RepriseRefused(Refusal.WORKER_RUNNING, what=str(found.uid or found.command or data_dir))
    if any_tunnel_active(tunnel_locks_dir_for(data_dir)):
        raise RepriseRefused(Refusal.WORKER_RUNNING, what=str(tunnel_locks_dir_for(data_dir)))
    # A worker holds no folder lock yet at its start; one that is gone left its request running.
    for request in target.running_tunnels():
        pid = request.worker_pid
        if (pid is None and not request.stale(now)) or (pid is not None and pid_alive(pid)):
            raise RepriseRefused(Refusal.WORKER_RUNNING, what=str(request.uid))


def _check_ready(target: V1Stores, now: float) -> AccountId:
    """Refuse a v1 that is running, has no owner or whose index does not own what it holds.

    Args:
        target: v1's stores.
        now: The instant the lease is judged at.

    Returns:
        The Plex server's owner.

    Raises:
        RepriseRefused: One of them.
    """
    check_supervisor_stopped(target, now)
    owners = target.owner_ids()
    if not owners:
        raise RepriseRefused(Refusal.NO_OWNER)
    if len(owners) > 1:
        raise RepriseRefused(Refusal.SEVERAL_OWNERS, total=len(owners))
    live, linked = target.link_counts()
    if not live:
        raise RepriseRefused(Refusal.INDEX_EMPTY)
    if linked * 100 < live * _LINKED_PERCENT:
        raise RepriseRefused(Refusal.INDEX_NOT_LINKED, linked=linked, live=live, percent=_LINKED_PERCENT)
    return owners[0]


def check_start(config: Config, source_dir: Path) -> None:
    """Meet the refusals to start on v1's stores as they are, before any is made or copied.

    Args:
        config: v1's configuration.
        source_dir: v0's data folder.

    Raises:
        RepriseRefused: The reprise does not start.
    """
    check_environment(config)
    check_pipeline_stopped(source_dir)
    with open_target(StorePaths.of(config)) as target:
        _check_ready(target, time.time())


def plan_reprise(config: Config, source_dir: Path, *, stores: StorePaths | None = None) -> Plan:
    """Read v0, and say what would become of each of its lines. Nothing is written.

    Args:
        config: v1's configuration.
        source_dir: v0's data folder.
        stores: Where the keys are looked up, ``None`` for v1's own stores.

    Returns:
        The plan.

    Raises:
        RepriseRefused: The reprise does not start, or v0's files are not readable.
    """
    check_environment(config)
    check_pipeline_stopped(source_dir)
    with open_target(stores or StorePaths.of(config)) as target:
        owner = _check_ready(target, time.time())
        source = read_source(source_dir)
        follow_lines, where = _follows(source, target)
        lines = [
            *follow_lines,
            *_requesters(where, target, owner),
            *_wanted(source, target, where),
            *_obligations(source, target, config.tracker.providers),
            *(Line(Table.RATIO, str(r["tracker_name"]), End.LEFT, Reason.POLLED_AGAIN) for r in source.ratio_states),
            *_cross_seeds(source, target),
            *_journal(source, target),
            *_ingested(source, target),
            *_journeys(source, target, where),
            *_entry_dates(source, target),
        ]
    # The requesters are made by the reprise: one per follow read.
    read = {table: source.read["followed_series" if table is Table.REQUESTERS else table.value] for table in Table}
    log.info("app.reprise.planned", lines=len(lines))
    return Plan(source=source_dir, lines=tuple(lines), read=read, left_behind=source.left_behind)


__all__ = [
    "End",
    "LeftBehind",
    "Line",
    "Plan",
    "Reason",
    "Table",
    "Titles",
    "check_environment",
    "check_pipeline_stopped",
    "check_start",
    "check_supervisor_stopped",
    "check_workers_stopped",
    "filed_folders",
    "owned",
    "plan_reprise",
]
