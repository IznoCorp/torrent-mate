"""The ask a removed follow keeps (migration 048) belongs to ONE removal.

``save_follow`` keeps the last leaver's ask on the row its removal leaves, and « Annuler » hands it
back. Every other writer of ``removed_at`` must leave the column true: a row made to stand again holds
no ask, and a row removed without an ask to keep holds none from an earlier life.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, FollowRequester, WantedItem
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef

_REF = MediaRef(tmdb_id=438631)
_STALE = '{"account_id": "alice", "via": "follow", "floor": 2160, "paused": true, "since": 5}'


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        A migrated :class:`ConcreteAcquireStore`.
    """
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _removed_with_ask(store: ConcreteAcquireStore) -> int:
    """Add a film's follow, then remove it the way the web does: the leaver's ask kept on the row.

    Args:
        store: The store.

    Returns:
        The rowid of the removed follow.
    """
    followed_id = store.follow.add(FollowedSeries(media_ref=_REF, title="Dune", added_at=1, kind="movie"))
    leaver = FollowRequester(
        followed_id=followed_id, account_id="alice", via="follow", floor=2160, paused=True, since=5
    )
    store.requesters.save_follow(followed_id, [], removed_at=10, min_resolution=None, active=False, left_ask=leaver)
    assert store.requesters.left_ask(followed_id) == leaver
    return followed_id


def _standing_with_stale_ask(store: ConcreteAcquireStore) -> int:
    """Seed a STANDING follow whose row still carries an ask of an earlier life.

    Args:
        store: The store.

    Returns:
        The rowid of the standing follow.
    """
    followed_id = store.follow.add(FollowedSeries(media_ref=_REF, title="Dune", added_at=1, kind="movie"))
    store._conn.execute("UPDATE followed_series SET left_ask_json = ? WHERE id = ?", (_STALE, followed_id))
    store._conn.commit()
    return followed_id


def _removed_at(store: ConcreteAcquireStore, followed_id: int) -> int | None:
    """Return a row's ``removed_at``.

    Args:
        store: The store.
        followed_id: The row.

    Returns:
        The stamp, ``None`` while the row stands.
    """
    return store._conn.execute("SELECT removed_at FROM followed_series WHERE id = ?", (followed_id,)).fetchone()[0]


def test_refollow_makes_the_row_stand_with_no_kept_ask(store: ConcreteAcquireStore) -> None:
    """``follow add`` on a removed medium: the row stands again, the first life's ask is gone."""
    followed_id = _removed_with_ask(store)
    store.follow.refollow(followed_id)
    assert _removed_at(store, followed_id) is None
    assert store.requesters.left_ask(followed_id) is None


def test_adding_the_medium_again_makes_the_row_stand_with_no_kept_ask(store: ConcreteAcquireStore) -> None:
    """``add`` merging into the removed row: the row stands again, the first life's ask is gone."""
    followed_id = _removed_with_ask(store)
    again = store.follow.add(FollowedSeries(media_ref=_REF, title="Dune", added_at=20, kind="movie"))
    assert again == followed_id
    assert _removed_at(store, followed_id) is None
    assert store.requesters.left_ask(followed_id) is None


def test_mark_removed_leaves_no_ask_of_an_earlier_life(store: ConcreteAcquireStore) -> None:
    """A standing row removed with no ask to keep holds none."""
    followed_id = _standing_with_stale_ask(store)
    assert store.follow.mark_removed(followed_id, now=30) is True
    assert store.requesters.left_ask(followed_id) is None


def test_ending_a_request_leaves_no_ask_of_an_earlier_life(store: ConcreteAcquireStore) -> None:
    """A one-off request ended with its season holds no ask."""
    followed_id = _standing_with_stale_ask(store)
    store._conn.execute("UPDATE followed_series SET scope = 'request' WHERE id = ?", (followed_id,))
    store._conn.commit()
    wanted_id = store.wanted.add(
        WantedItem(followed_id=followed_id, media_ref=_REF, kind="season", status="pending", season=1, enqueued_at=1)
    )
    store._conn.execute("UPDATE wanted SET status = 'done' WHERE id = ?", (wanted_id,))
    store._conn.commit()
    assert store.follow.end_request(followed_id, now=30) is True
    assert store.requesters.left_ask(followed_id) is None


def _closed_row(store: ConcreteAcquireStore, followed_id: int) -> None:
    """Give a follow one closed wanted row, so that ``delete`` marks it removed instead of deleting it.

    Args:
        store: The store.
        followed_id: The follow.
    """
    wanted_id = store.wanted.add(
        WantedItem(followed_id=followed_id, media_ref=_REF, kind="movie", status="pending", enqueued_at=1)
    )
    store._conn.execute("UPDATE wanted SET status = 'done' WHERE id = ?", (wanted_id,))
    store._conn.commit()


def test_delete_of_a_standing_row_leaves_no_ask_of_an_earlier_life(store: ConcreteAcquireStore) -> None:
    """``follow remove`` (or the film arriving) removes a standing row: no earlier ask stays on it."""
    followed_id = _standing_with_stale_ask(store)
    _closed_row(store, followed_id)
    store.follow.delete(followed_id)
    assert _removed_at(store, followed_id) is not None
    assert store.requesters.left_ask(followed_id) is None


def test_delete_of_an_already_removed_row_keeps_the_ask_its_removal_kept(store: ConcreteAcquireStore) -> None:
    """The film arriving after the web removal removes nothing: « Annuler » still hands the ask back."""
    followed_id = _removed_with_ask(store)
    _closed_row(store, followed_id)
    store.follow.delete(followed_id)
    assert _removed_at(store, followed_id) == 10
    kept = store.requesters.left_ask(followed_id)
    assert kept is not None and kept.floor == 2160
