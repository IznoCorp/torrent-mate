"""A follow for a wanted row, in the tests (k9 P17b: every wanted row belongs to one).

``wanted.followed_id`` is NOT NULL with a foreign key to ``followed_series``: a test that stores a wanted
row first stores the follow it belongs to. :func:`follow_of` is that follow, found by its ids when it is
already there, so two rows of one medium share it.
"""

from __future__ import annotations

from personalscraper.acquire.domain import FollowedSeries
from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.core.identity import MediaRef


def follow_of(
    store: ConcreteAcquireStore,
    ref: MediaRef,
    kind: str = "episode",
    title: str = "Test follow",
    year: int | None = None,
) -> int:
    """Return the id of the follow that holds *ref*, adding it when none does.

    Args:
        store: The acquire store.
        ref: The medium's ids.
        kind: The kind of the wanted row the follow is for: ``movie`` makes a film's follow, any other a show's.
        title: The follow's title (the dry-run previews match candidates on it).
        year: The follow's year, ``None`` for none.

    Returns:
        The follow's rowid.
    """
    return store.follow.add(
        FollowedSeries(media_ref=ref, title=title, added_at=1, kind="movie" if kind == "movie" else "show", year=year)
    )


def seeded(store: ConcreteAcquireStore, title: str = "Test follow", year: int | None = None) -> ConcreteAcquireStore:
    """Give a fresh store the follow that rows built with ``followed_id=1`` belong to.

    Args:
        store: A store with no follow yet.
        title: The follow's title.
        year: The follow's year.

    Returns:
        *store*, whose follow ``1`` now exists (a film, ``tvdb 99``).
    """
    assert follow_of(store, MediaRef(tvdb_id=99), "movie", title, year) == 1
    return store
