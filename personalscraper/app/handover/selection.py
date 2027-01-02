"""What leaves the preprod for production, read from the preprod's stores and disks. Nothing is written.

The cut is the operator's, and is given: what was asked from it on leaves, what was asked before never does.
MEDIA and FOLLOWS leave by two different rules. A folder of the preprod's library leaves when what it holds was
asked since the cut, whatever became of the follow since (removed, retired, or none for a torrent added by hand).
A follow is carried only while it stands, with the accounts that ask for it, each matched to production's by a
certain identity: its Plex id, else its e-mail. A doubt is named and holds the follow back, never its media.
"""

from __future__ import annotations

import json
import os
import sqlite3
import unicodedata
from collections.abc import Collection, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from personalscraper.app.accounts.account_repository import AccountRepository
from personalscraper.app.accounts.model import Account
from personalscraper.app.reprise.target import StorePaths, open_target, read_ref, ref_keys
from personalscraper.conf.ids import BUILTIN_CATEGORY_IDS
from personalscraper.conf.models.config import Config
from personalscraper.core.sqlite import connect_read_only

#: The wanted statuses still asked for; every other row is the preprod's history. A season split into its episodes
#: (``fallback_episodes``) goes on through them: its row holds what was tried and whether a pack may be asked again.
STILL_WANTED: Final = ("pending", "searching", "available", "grabbed", "abandoned", "fallback_episodes")

#: The states of a journey that is over.
_JOURNEY_OVER: Final = ("done", "closed")

Row = dict[str, Any]


class HandoverRefused(Exception):
    """The handover cannot start, or cannot tell what to carry."""


@dataclass(frozen=True)
class Side:
    """One environment as the handover sees it.

    Attributes:
        config: Its configuration.
        stores: Its stores, resolved while its own environment was named.
    """

    config: Config
    stores: StorePaths


@dataclass(frozen=True)
class Title:
    """One folder of the preprod's library that leaves.

    Attributes:
        source: The folder.
        category: Its category id.
        media_type: ``movie`` or ``tvshow``.
        with_follow: Whether a follow carried along asks for it.
        follow_ids: The preprod's follows that ask for it, standing or not.
    """

    source: Path
    category: str
    media_type: str
    with_follow: bool
    follow_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class Follow:
    """One standing follow that leaves.

    Attributes:
        row: The preprod's ``followed_series`` row.
        requesters: Its ``acquisition_requester`` rows, each with production's account.
        wanted: Its ``wanted`` rows still asked for.
        doubts: The accounts that could not be matched; any holds the follow back.
        marks: Its ``episode_set_aside`` rows, each with production's account, or none where there is none.
    """

    row: Row
    requesters: tuple[Row, ...]
    wanted: tuple[Row, ...]
    doubts: tuple[str, ...] = ()
    marks: tuple[Row, ...] = ()


@dataclass(frozen=True)
class Selection:
    """What the handover would carry, and what it would not.

    Attributes:
        cut: Epoch seconds: what was asked from then on leaves.
        titles: The folders that leave.
        left_media: ``(folder, why)`` of those that stay.
        follows: The standing follows to carry.
        held: The follows held back for an account that is not matched.
        left_follows: ``(title, why)`` of the standing follows that stay.
        hashes: The torrents that leave with those folders.
        running: The journeys still running in the preprod.
        accounts: Preprod account to production's, for those matched.
    """

    cut: int
    titles: tuple[Title, ...]
    left_media: tuple[tuple[Path, str], ...]
    follows: tuple[Follow, ...]
    held: tuple[Follow, ...]
    left_follows: tuple[tuple[str, str], ...]
    hashes: frozenset[str]
    running: tuple[str, ...] = field(default=())
    accounts: Mapping[str, str] = field(default_factory=dict)


def rows(path: Path, sql: str, *params: object) -> list[Row]:
    """Read a store's rows, read-only.

    Args:
        path: The store.
        sql: The query.
        *params: Its values.

    Returns:
        One dict per row.
    """
    with closing(connect_read_only(path, isolation_level=None)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, params)]


def nfc(path: object) -> str:
    """A path as two records can be compared on it.

    Args:
        path: The path.

    Returns:
        Its NFC form.
    """
    return unicodedata.normalize("NFC", str(path))


def is_under(path: object, folder: object) -> bool:
    """Whether a recorded path is a folder or lies in it.

    Args:
        path: The recorded path, or ``None``.
        folder: The folder.

    Returns:
        Whether it does.
    """
    if not path:
        return False
    one, root = nfc(path), nfc(folder)
    return one == root or one.startswith(root + os.sep)


def resolve_cut(since: str, follows: Collection[Row]) -> int:
    """Read the operator's cut: a follow's id in the preprod, or an instant.

    Args:
        since: The id, or an ISO 8601 date and hour, local time unless it names its zone.
        follows: The preprod's follow rows.

    Returns:
        Epoch seconds.

    Raises:
        HandoverRefused: No follow bears that id, or it is neither an id nor a date.
    """
    if since.isdigit():
        for row in follows:
            if row["id"] == int(since):
                return int(row["added_at"])
        raise HandoverRefused(f"--since {since}: the preprod holds no follow of that id")
    try:
        return int(datetime.fromisoformat(since).timestamp())
    except ValueError:
        raise HandoverRefused(f"--since {since}: neither a follow's id nor an ISO 8601 date") from None


def match_account(account: Account, production: Collection[Account]) -> tuple[str | None, str]:
    """Find production's account that is certainly the same person as a preprod one.

    Args:
        account: The preprod's account.
        production: Production's accounts.

    Returns:
        Production's account id and ``""``, else ``None`` and why it is not certain.
    """
    plex_id = account.plex_link.plex_id if account.plex_link else None
    by_plex = [one for one in production if plex_id and one.plex_link and one.plex_link.plex_id == plex_id]
    by_mail = [one for one in production if account.email and one.email.lower() == account.email.lower()]
    name = account.name
    if by_plex:
        if by_mail and by_mail[0].id != by_plex[0].id:
            return None, f"{name}: the Plex id and the e-mail name two different production accounts"
        return by_plex[0].id, ""
    if not by_mail:
        return None, f"{name}: no production account yet (not signed in)"
    other = by_mail[0].plex_link
    if plex_id and other and other.plex_id != plex_id:
        return None, f"{name}: the production account with this e-mail has another Plex id"
    return by_mail[0].id, ""


def library_folders(config: Config) -> list[tuple[Path, str]]:
    """List the media folders of an environment's library disks.

    Args:
        config: Its configuration.

    Returns:
        ``(folder, category id)``, in path order.

    Raises:
        HandoverRefused: A disk cannot be listed, so what it holds is unknown.
    """
    categories = [*BUILTIN_CATEGORY_IDS, *config.categories]
    names = {config.category(one).folder_name: one for one in categories}
    found: list[tuple[Path, str]] = []
    for disk in config.disks:
        try:
            for category_dir in disk.path.iterdir():
                if category_dir.name not in names or not category_dir.is_dir():
                    continue
                found.extend(
                    (folder, names[category_dir.name])
                    for folder in category_dir.iterdir()
                    if folder.is_dir() and not folder.name.startswith(".")
                )
        except OSError as exc:
            raise HandoverRefused(f"the preprod disk {disk.path} cannot be listed: {exc}") from exc
    return sorted(found)


def _refs(kind: str, ids: Mapping[str, str]) -> set[tuple[str, str, object]]:
    """The keys a title of the index is found by, as a follow's are.

    Args:
        kind: ``show`` or ``movie``.
        ids: Provider name to id.

    Returns:
        The keys.
    """
    ref, _refused = read_ref(json.dumps({f"{name}_id": value for name, value in ids.items()}))
    return set() if ref is None else set(ref_keys(kind, ref))


def _follow_keys(row: Row) -> set[tuple[str, str, object]]:
    """The keys a follow row is found by.

    Args:
        row: The follow.

    Returns:
        The keys, none for unreadable ids.
    """
    ref, _refused = read_ref(row["media_ref_json"])
    return set() if ref is None else set(ref_keys(row["kind"], ref))


def _matched_accounts(preprod: Side, prod: Side) -> tuple[dict[str, str], dict[str, str]]:
    """Match every preprod account to production's.

    Args:
        preprod: The preprod.
        prod: Production.

    Returns:
        Preprod account to production's for those matched, and to why for those not.
    """
    production = _accounts(prod)
    matched: dict[str, str] = {}
    doubts: dict[str, str] = {}
    for account in _accounts(preprod):
        found, doubt = match_account(account, production)
        if found is None:
            doubts[account.id] = doubt
        else:
            matched[account.id] = found
    return matched, doubts


def _follows(
    preprod: Side, follows: list[Row], cut: int, accounts: Mapping[str, str], unmatched: Mapping[str, str]
) -> tuple[list[Follow], list[Follow], list[tuple[str, str]]]:
    """Judge the standing follows.

    Args:
        preprod: The preprod.
        follows: The preprod's follow rows.
        cut: The operator's cut.
        accounts: Preprod account to production's.
        unmatched: Preprod account to why it has none.

    Returns:
        Those carried, those held, and ``(title, why)`` of those that stay.
    """
    acquire = preprod.stores.acquire_db
    requesters = rows(acquire, "SELECT * FROM acquisition_requester")
    marks = ",".join("?" * len(STILL_WANTED))
    wanted = rows(acquire, f"SELECT * FROM wanted WHERE status IN ({marks}) ORDER BY id", *STILL_WANTED)  # noqa: S608
    set_aside = rows(acquire, "SELECT * FROM episode_set_aside")
    carried: list[Follow] = []
    held: list[Follow] = []
    left: list[tuple[str, str]] = []
    for row in follows:
        if row["removed_at"] is not None:
            continue
        label = str(row["title"] or row["media_ref_json"])
        asks = [one for one in requesters if one["followed_id"] == row["id"]]
        if row["added_at"] < cut or not asks:
            left.append((label, "asked before the cut" if row["added_at"] < cut else "nobody asks for it"))
            continue
        matched: list[Row] = []
        doubts: list[str] = []
        for ask in asks:
            found = accounts.get(ask["account_id"])
            if found is None:
                doubts.append(unmatched.get(ask["account_id"], f"{ask['account_id']}: unknown account"))
            else:
                matched.append({**ask, "account_id": found})
        still = tuple(one for one in wanted if one["followed_id"] == row["id"])
        refused = tuple(
            {**one, "account_id": accounts.get(one["account_id"])}
            for one in set_aside
            if one["followed_id"] == row["id"]
        )
        (held if doubts else carried).append(Follow(row, tuple(matched), still, tuple(doubts), refused))
    return carried, held, left


def _accounts(side: Side) -> list[Account]:
    """An environment's accounts.

    Args:
        side: The environment.

    Returns:
        Them.
    """
    with closing(connect_read_only(side.stores.app_db, isolation_level=None)) as conn:
        return AccountRepository(conn).accounts()


def _why_left(asking: set[int], dates: list[int], by_id: Mapping[int, Row], cut: int) -> str:
    """Say why a folder stays, ``""`` when it leaves.

    Args:
        asking: The follows that asked for it.
        dates: When it was taken or filed.
        by_id: The follow rows.
        cut: The operator's cut.

    Returns:
        The reason.
    """
    if asking:
        return "" if any(by_id[one]["added_at"] >= cut for one in asking) else "asked before the cut"
    if dates:
        return "" if min(dates) >= cut else "no follow, and filed before the cut"
    return "no record of who asked nor when (--include takes it)"


def _media(
    preprod: Side,
    follows: list[Row],
    journeys: list[Row],
    loose: list[Row],
    cut: int,
    carried: list[Follow],
    include: Collection[str],
) -> tuple[list[Title], list[tuple[Path, str]]]:
    """Judge the folders of the preprod's library.

    Args:
        preprod: The preprod.
        follows: Its follow rows.
        journeys: Its ``staging_provenance`` rows.
        loose: Its filed ``loose_filing`` rows: folders a torrent's files also went to.
        cut: The operator's cut.
        carried: The follows carried.
        include: Folder names that leave whatever their date.

    Returns:
        The folders that leave, and ``(folder, why)`` of those that stay.

    Raises:
        HandoverRefused: A disk cannot be listed, or an ``include`` names no folder.
    """
    with open_target(preprod.stores) as target:
        index = {one.folder: one for one in target.titles() if one.folder}
    carried_keys = {key for one in carried for key in _follow_keys(one.row)}
    carried_ids = {one.row["id"] for one in carried}
    by_id = {row["id"]: row for row in follows}
    titles: list[Title] = []
    left: list[tuple[Path, str]] = []
    named = {nfc(name) for name in include}
    for folder, category in library_folders(preprod.config):
        item = index.get(nfc(folder))
        here = {one["info_hash"].lower() for one in loose if is_under(one["dispatch_path"], folder)}
        records = [
            one for one in journeys if is_under(one["dispatch_path"], folder) or one["info_hash"].lower() in here
        ]
        keys = set() if item is None else _refs(item.kind, item.ids)
        asking = {one["followed_id"] for one in records if one["followed_id"] in by_id}
        asking |= {row["id"] for row in follows if keys & _follow_keys(row)}
        dates = [
            one[column]
            for one in records
            for column in ("grabbed_at", "ingested_at", "dispatched_at")
            if one[column] is not None
        ] or ([item.date_created] if item is not None else [])
        why = "" if nfc(folder.name) in named else _why_left(asking, dates, by_id, cut)
        named.discard(nfc(folder.name))
        if why:
            left.append((folder, why))
            continue
        show = item.kind == "show" if item is not None else (folder / "tvshow.nfo").is_file()
        followed = bool(keys & carried_keys or asking & carried_ids)
        titles.append(Title(folder, category, "tvshow" if show else "movie", followed, tuple(sorted(asking))))
    if named:
        raise HandoverRefused(f"--include names no folder of the preprod's library: {', '.join(sorted(named))}")
    return titles, left


def select(
    preprod: Side, prod: Side, *, since: str, include: Collection[str] = (), moved: Collection[str] = ()
) -> Selection:
    """Say what leaves the preprod for production.

    Args:
        preprod: The preprod.
        prod: Production.
        since: The operator's cut (:func:`resolve_cut`).
        include: Folder names that leave whatever their date.
        moved: Folders an earlier run already filed, by their preprod path.

    Returns:
        The selection.

    Raises:
        HandoverRefused: The cut is not readable, a disk cannot be listed, or an ``include`` names no folder.
    """
    acquire = preprod.stores.acquire_db
    follows = rows(acquire, "SELECT * FROM followed_series ORDER BY id")
    cut = resolve_cut(since, follows)
    journeys = rows(acquire, "SELECT * FROM staging_provenance")
    obligations = rows(acquire, "SELECT * FROM seed_obligation")
    pairs = rows(acquire, "SELECT source_hash, entry_hash FROM cross_seed_pair")
    loose = rows(acquire, "SELECT * FROM loose_filing WHERE dispatch_path IS NOT NULL")
    accounts, unmatched = _matched_accounts(preprod, prod)
    carried, held, left_follows = _follows(preprod, follows, cut, accounts, unmatched)
    # A folder an earlier run filed is gone from the library, and its name may still be asked by --include.
    present = {name for name in include if not any(Path(one).name == name for one in moved)}
    titles, left_media = _media(preprod, follows, journeys, loose, cut, carried, present)

    folders = [str(one.source) for one in titles] + list(moved)
    hashes = {
        one["info_hash"].lower()
        for one in [*journeys, *obligations, *loose]
        for folder in folders
        if is_under(one.get("dispatch_path") or one.get("dispatched_path"), folder)
    }
    carried_ids = {one.row["id"] for one in carried}
    hashes |= {one["info_hash"].lower() for one in journeys if one["followed_id"] in carried_ids}
    hashes |= {one["entry_hash"].lower() for one in pairs if one["entry_hash"] and one["source_hash"].lower() in hashes}

    marks = ",".join("?" * len(_JOURNEY_OVER))
    sql = f"SELECT id, release_name FROM tunnel WHERE state NOT IN ({marks})"  # noqa: S608
    running = [str(one["release_name"] or one["id"]) for one in rows(preprod.stores.app_db, sql, *_JOURNEY_OVER)]
    return Selection(
        cut=cut,
        titles=tuple(titles),
        left_media=tuple(left_media),
        follows=tuple(carried),
        held=tuple(held),
        left_follows=tuple(left_follows),
        hashes=frozenset(hashes),
        running=tuple(running),
        accounts=accounts,
    )
