"""``askers_of``: who asked for a medium the dispatch filed, read from ``acquire.db``.

The titles and provider ids below are invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, FollowKind, FollowRequester
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.notifications.askers import askers_of
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An empty acquire store.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _asked(store: ConcreteAcquireStore, ref: MediaRef, *accounts: str, kind: FollowKind = "show") -> int:
    """Store a follow of a medium and the accounts that asked for it.

    Args:
        store: The acquire store.
        ref: The medium.
        *accounts: Who asked.
        kind: The medium's kind.

    Returns:
        The follow's row.
    """
    row = store.follow.add(FollowedSeries(media_ref=ref, title="The Forgotten Lighthouse", added_at=1, kind=kind))
    for account in accounts:
        store.requesters.upsert(
            FollowRequester(followed_id=row, account_id=account, via="follow", floor=None, paused=False, since=2)
        )
    return row


def _askers(tmp_path: Path, ref: MediaRef | None, kind: str | None) -> set[str]:
    """Ask who asked, through a store of the call's own.

    Args:
        tmp_path: Where the store is.
        ref: The medium.
        kind: Its kind.

    Returns:
        The accounts.
    """
    return set(askers_of(lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")), ref, kind))


def test_every_requester_of_the_medium_asked_for_it(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Both accounts of one follow, found by any id the filing carries, and nobody of another medium."""
    _asked(store, MediaRef(tvdb_id=800001), "account-a", "account-b")
    _asked(store, MediaRef(tvdb_id=800002), "account-c")

    assert _askers(tmp_path, MediaRef(tvdb_id=800001, tmdb_id=5), "show") == {"account-a", "account-b"}


def test_a_film_and_a_show_of_one_number_are_two_media(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """TMDB numbers the two apart: the film's filing is not the show's."""
    _asked(store, MediaRef(tmdb_id=7), "account-a")
    _asked(store, MediaRef(tmdb_id=7), "account-b", kind="movie")

    assert _askers(tmp_path, MediaRef(tmdb_id=7), "movie") == {"account-b"}


def test_the_ask_a_filed_film_closed_is_still_who_asked(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The follow of an acquired film is removed with its requesters kept: its filing is theirs to be told."""
    row = _asked(store, MediaRef(tmdb_id=9), "account-a", kind="movie")
    store._ensure_open().execute("UPDATE followed_series SET removed_at = 777 WHERE id = ?", (row,))

    assert _askers(tmp_path, MediaRef(tmdb_id=9), "movie") == {"account-a"}


def test_nobody_asked_for_a_medium_with_no_id_nor_when_the_store_does_not_open(tmp_path: Path) -> None:
    """No id, no store: nobody, never everybody."""

    def broken() -> ConcreteAcquireStore:
        """Fail to open."""
        raise OSError("unreadable")

    assert _askers(tmp_path, None, "movie") == set()
    assert set(askers_of(broken, MediaRef(tmdb_id=9), "movie")) == set()
