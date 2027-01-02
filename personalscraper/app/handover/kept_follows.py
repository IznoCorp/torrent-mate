"""« Garder »: the shows somebody keeps although nothing has come of them for two years, told to production.

Such a show is as a rule followed for years: it stays out of the follows carried since the operator's cut, production
holding it from v0. Its answer is carried on production's own follow of the same medium, or the person would be asked
twice.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import closing

from personalscraper.app.handover.selection import Row, Side, rows
from personalscraper.app.reprise.target import read_ref, ref_keys
from personalscraper.core.sqlite import connect_read_only, open_db

_KEPT = (
    "SELECT k.*, f.media_ref_json, f.kind, f.title FROM long_wait_kept k JOIN followed_series f ON f.id = k.followed_id"
    " WHERE f.removed_at IS NULL ORDER BY k.followed_id, k.account_id"
)


def held_follow(conn: sqlite3.Connection, row: Row) -> tuple[int, bool] | None:
    """Production's follow of the same medium.

    Args:
        conn: Production's store.
        row: The preprod's follow.

    Returns:
        Its row id and whether it was removed, a standing one first; ``None`` without one.
    """
    ref, _refused = read_ref(row["media_ref_json"])
    if ref is None:
        return None
    keys = set(ref_keys(row["kind"], ref))
    found: list[tuple[bool, int]] = []
    for followed_id, ref_json, kind, removed_at in conn.execute(
        "SELECT id, media_ref_json, kind, removed_at FROM followed_series ORDER BY id"
    ):
        other, _refused = read_ref(ref_json)
        if other is not None and keys & set(ref_keys(kind, other)):
            found.append((removed_at is not None, followed_id))
    if not found:
        return None
    removed, followed_id = min(found)
    return followed_id, removed


def kept_in_preprod(preprod: Side, accounts: Mapping[str, str]) -> list[Row]:
    """The preprod's answers of the people who have a production account, said as production's.

    Args:
        preprod: The preprod.
        accounts: Preprod account to production's, for those matched.

    Returns:
        The rows, each with its follow's medium.
    """
    found = rows(preprod.stores.acquire_db, _KEPT)
    return [{**row, "account_id": accounts[row["account_id"]]} for row in found if row["account_id"] in accounts]


def _by_production_follow(
    conn: sqlite3.Connection, preprod: Side, accounts: Mapping[str, str]
) -> Iterator[tuple[int, Row]]:
    """The answers on a follow that stands in production.

    Args:
        conn: Production's store.
        preprod: The preprod.
        accounts: Preprod account to production's, for those matched.

    Yields:
        Production's follow and the answer.
    """
    for row in kept_in_preprod(preprod, accounts):
        held = held_follow(conn, row)
        if held is not None and not held[1]:
            yield held[0], row


def carry_kept(preprod: Side, prod: Side, accounts: Mapping[str, str]) -> None:
    """Write the answers in production, after its follows: one given there on a later episode stays.

    Args:
        preprod: The preprod.
        prod: Production.
        accounts: Preprod account to production's, for those matched.
    """
    with closing(open_db(prod.stores.acquire_db)) as conn:
        for followed_id, row in list(_by_production_follow(conn, preprod, accounts)):
            conn.execute(
                "INSERT INTO long_wait_kept (followed_id, account_id, last_aired, kept_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (followed_id, account_id) DO UPDATE"
                " SET last_aired = excluded.last_aired, kept_at = excluded.kept_at"
                " WHERE excluded.last_aired > long_wait_kept.last_aired",
                (followed_id, row["account_id"], row["last_aired"], row["kept_at"]),
            )


def missing_kept(preprod: Side, prod: Side, accounts: Mapping[str, str]) -> Iterator[str]:
    """Name the answers production does not hold. Writes nothing.

    Args:
        preprod: The preprod.
        prod: Production.
        accounts: Preprod account to production's, as matched now.

    Yields:
        One sentence per answer.
    """
    sql = "SELECT 1 FROM long_wait_kept WHERE followed_id = ? AND account_id = ? AND last_aired >= ?"
    with closing(connect_read_only(prod.stores.acquire_db, isolation_level=None)) as conn:
        for followed_id, row in _by_production_follow(conn, preprod, accounts):
            if conn.execute(sql, (followed_id, row["account_id"], row["last_aired"])).fetchone() is None:
                yield f"follow {row['title'] or row['media_ref_json']}: kept in the preprod, and not in production"
