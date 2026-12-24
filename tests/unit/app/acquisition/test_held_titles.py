"""``held_titles``: an unreadable library index is unknown, never an empty library (audit J-12).

Read as empty, the index left the suggestions refresh seeding from the follows alone, and the run
then replaced the whole deck by what those seeds gave, ending ``success``: the deck lost every
« similar to owned » row to a locked or absent ``library.db``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.domain import FollowedSeries
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.suggestions_refresh import refresh_suggestions
from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import Recommendation
from personalscraper.app.acquisition.held_titles import held_titles
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import IndexItem, IndexUnavailable

_NOW = 1_800_000_000


class _Index:
    """A library index whose reader serves *items*, or raises *items* when it is an exception."""

    def __init__(self, items: list[IndexItem] | Exception) -> None:
        self.items = items

    def reader(self):  # noqa: ANN201 — a context manager, as the real index's
        """Open a reader over the rows, or raise what an absent index raises."""
        if isinstance(self.items, Exception):
            raise self.items
        return nullcontext(SimpleNamespace(live_items=lambda: list(self.items)))


class _Provider:
    """A recommending provider that answers one canned title for every seed and counts its asks."""

    provider_name = "trakt"

    def __init__(self) -> None:
        self.asked = 0

    def get_recommendations(self, media_id: str, media_type: MediaType = MediaType.MOVIE) -> list[Recommendation]:
        """Answer one recommendation."""
        self.asked += 1
        return [Recommendation(provider="trakt", provider_id="new", title="New", year=2020, media_type=media_type)]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def test_an_unreadable_index_is_unknown_not_an_empty_library() -> None:
    """The refusal reaches the caller, who alone knows what to do without the library."""
    with pytest.raises(IndexUnavailable):
        held_titles(_Index(IndexUnavailable("database is locked")))  # type: ignore[arg-type]


def test_a_library_with_no_title_is_an_empty_list() -> None:
    """A readable index that holds nothing is still the empty library: unknown is not over-read."""
    assert held_titles(_Index([])) == []  # type: ignore[arg-type]


def test_a_refresh_over_an_unreadable_index_asks_nobody_and_leaves_the_deck(store: ConcreteAcquireStore) -> None:
    """No seed is asked and the deck is not replaced while the library cannot be read."""
    store.follow.add(FollowedSeries(media_ref=MediaRef(imdb_id="tt0000001"), title="A", added_at=1))
    provider = _Provider()
    index = _Index(IndexUnavailable("database is locked"))

    with pytest.raises(IndexUnavailable):
        refresh_suggestions(
            store,
            lambda: held_titles(index),  # type: ignore[arg-type]
            [provider],  # type: ignore[list-item]
            now=_NOW,
            max_seeds=10,
        )

    assert provider.asked == 0
    assert store.suggestions.after(None, 1000) == []
    assert store.suggestions.refreshed_at() is None
