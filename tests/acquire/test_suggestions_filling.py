"""What keeps both kinds in the deck: the seeds never asked, and the titles popular now (2027-01-01).

A household member saw shows alone: the deck had been built when one show was the only title held. A daily run on a
fresh deck now asks the titles held or followed since, and a kind left short is completed with what is popular now.
"""

from __future__ import annotations

from dataclasses import replace

from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.acquire.suggestions_refresh import DEFAULT_MIN_INTERVAL_S
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._base import Recommendation
from tests.commands.test_suggestions_refresh import (
    _NOW,
    _deck,
    _FakeIndex,
    _item,
    _Provider,
    _rec,
    refresh_suggestions,
    store,
)

__all__ = ["store"]

_DAY = 86400


class _Popular:
    """A fake TMDB popular list: twenty titles a page, numbered by kind and page; it records every page asked."""

    provider_name = "tmdb"

    def __init__(self, *, down: bool = False, first: int = 0) -> None:
        self.down = down
        self.first = first
        self.calls: list[tuple[str, int]] = []

    def get_popular(self, media_type: MediaType, page: int) -> list[Recommendation]:
        """Record the ask, then fail or answer the page."""
        self.calls.append((str(media_type), page))
        if self.down:
            raise ApiError(provider="tmdb", http_status=503, message="unavailable")
        base = self.first + (1000 if media_type == MediaType.MOVIE else 2000) + (page - 1) * 20
        return [_rec(str(base + n), f"Popular {base + n}", media_type, provider="tmdb") for n in range(20)]

    def get_external_ids(self, tv_id: str) -> dict[str, str]:
        """Answer a show's TVDB id."""
        return {"tvdb": str(int(tv_id) + 50000)}


def _kinds(store: ConcreteAcquireStore, reason: str | None = None) -> tuple[int, int]:
    """Count the deck's films and shows, of one reason when given."""
    rows = [row for row in _deck(store) if reason is None or row.reason == reason]
    return (sum(row.kind == "movie" for row in rows), sum(row.kind == "show" for row in rows))


def _show(number: int):  # noqa: ANN202
    return _item("show", f"Show {'x' * number}", imdb=f"tt{number:07d}")


def _film(number: int):  # noqa: ANN202
    return _item("movie", f"Film number {'y' * number}", imdb=f"tt{900000 + number:07d}")


class TestSeedsNeverAsked:
    """A fresh deck takes in what titles held since bring, and loses nothing."""

    def test_a_film_held_since_is_asked_and_added_without_replacing(self, store: ConcreteAcquireStore) -> None:
        provider = _Provider(answers={"tt0000001": [_rec("a", "From the show")]})
        refresh_suggestions(store, _FakeIndex([_show(1)]), [provider], now=_NOW, max_seeds=10)
        provider.answers["tt0900001"] = [_rec("b", "From the film", MediaType.MOVIE)]
        provider.calls.clear()

        report = refresh_suggestions(store, _FakeIndex([_show(1), _film(1)]), [provider], now=_NOW + _DAY, max_seeds=10)

        assert provider.calls == [("tt0900001", MediaType.MOVIE)]
        assert [row.title for row in _deck(store)] == ["From the show", "From the film"]
        assert report.stored == 1
        # The six days are still counted from the deck's own build.
        assert store.suggestions.refreshed_at() == _NOW

    def test_nothing_new_asks_nobody(self, store: ConcreteAcquireStore) -> None:
        provider = _Provider(answers={"tt0000001": [_rec("a", "From the show")]})
        refresh_suggestions(store, _FakeIndex([_show(1)]), [provider], now=_NOW, max_seeds=10)
        provider.calls.clear()

        report = refresh_suggestions(store, _FakeIndex([_show(1)]), [provider], now=_NOW + _DAY, max_seeds=10)

        assert (provider.calls, report.fresh) == ([], True)

    def test_both_kinds_share_a_bounded_run(self, store: ConcreteAcquireStore) -> None:
        index = _FakeIndex([_show(n) for n in range(1, 6)] + [_film(1), _film(2)])
        provider = _Provider()

        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=4)

        assert [kind for _, kind in provider.calls] == [MediaType.TV, MediaType.MOVIE] * 2


class TestPopular:
    """A kind the titles held leave short is completed with what is popular now."""

    def test_both_kinds_reach_the_floor_and_personal_ones_stay(self, store: ConcreteAcquireStore) -> None:
        provider = _Provider(answers={"tt0000001": [_rec("a", "From the show")]})
        popular = _Popular()

        refresh_suggestions(
            store, _FakeIndex([_show(1)]), [provider], now=_NOW, max_seeds=10, popular=popular, floor=20
        )

        assert _kinds(store, "popular_now") == (20, 20)
        assert _kinds(store, "similar_to_owned") == (0, 1)
        assert _deck(store)[0].title == "From the show"

    def test_an_empty_library_is_not_left_empty(self, store: ConcreteAcquireStore) -> None:
        popular = _Popular()

        refresh_suggestions(store, _FakeIndex([]), [], now=_NOW, max_seeds=10, popular=popular, floor=20)

        assert _kinds(store) == (20, 20)
        assert popular.calls == [("movie", 1), ("tv", 1)]

    def test_a_title_held_is_not_offered_as_popular(self, store: ConcreteAcquireStore) -> None:
        index = _FakeIndex([_item("movie", "Held", tmdb=1000)])

        refresh_suggestions(store, index, [], now=_NOW, max_seeds=10, popular=_Popular(), floor=20)

        assert "1000" not in {row.provider_id for row in _deck(store)}
        assert _kinds(store)[0] >= 20

    def test_a_reader_who_rejected_everything_gets_the_next_ones(self, store: ConcreteAcquireStore) -> None:
        popular = _Popular()
        refresh_suggestions(store, _FakeIndex([]), [], now=_NOW, max_seeds=10, popular=popular, floor=20)
        refused = {("tmdb", str(1000 + n), "movie") for n in range(20)}
        popular.calls.clear()

        refresh_suggestions(
            store, _FakeIndex([]), [], now=_NOW + _DAY, max_seeds=10, popular=popular, floor=20, rejected=[refused]
        )

        assert popular.calls == [("movie", 1), ("movie", 2)]
        assert _kinds(store) == (40, 20)

    def test_the_pages_of_one_run_are_bounded(self, store: ConcreteAcquireStore) -> None:
        popular = _Popular()

        refresh_suggestions(store, _FakeIndex([]), [], now=_NOW, max_seeds=10, popular=popular, floor=10_000)

        assert len(popular.calls) == 10

    def test_a_fresh_deck_with_enough_of_each_asks_no_page(self, store: ConcreteAcquireStore) -> None:
        popular = _Popular()
        refresh_suggestions(store, _FakeIndex([]), [], now=_NOW, max_seeds=10, popular=popular, floor=20)
        popular.calls.clear()

        refresh_suggestions(store, _FakeIndex([]), [], now=_NOW + _DAY, max_seeds=10, popular=popular, floor=20)

        assert popular.calls == []

    def test_they_are_taken_again_on_the_decks_own_schedule(self, store: ConcreteAcquireStore) -> None:
        refresh_suggestions(store, _FakeIndex([]), [], now=_NOW, max_seeds=10, popular=_Popular(), floor=20)
        later = _Popular(first=500)

        refresh_suggestions(
            store, _FakeIndex([]), [], now=_NOW + DEFAULT_MIN_INTERVAL_S, max_seeds=10, popular=later, floor=20
        )

        assert {row.provider_id for row in _deck(store)} >= {"1500", "2500"}
        assert "1000" not in {row.provider_id for row in _deck(store)}
        assert _kinds(store) == (20, 20)

    def test_a_silent_provider_leaves_the_previous_ones(self, store: ConcreteAcquireStore) -> None:
        refresh_suggestions(store, _FakeIndex([]), [], now=_NOW, max_seeds=10, popular=_Popular(), floor=20)
        before = [row.provider_id for row in _deck(store)]

        refresh_suggestions(
            store,
            _FakeIndex([]),
            [],
            now=_NOW + DEFAULT_MIN_INTERVAL_S,
            max_seeds=10,
            popular=_Popular(down=True),
            floor=20,
        )

        assert [row.provider_id for row in _deck(store)] == before

    def test_a_title_a_seed_then_recommends_becomes_personal(self, store: ConcreteAcquireStore) -> None:
        refresh_suggestions(store, _FakeIndex([]), [], now=_NOW, max_seeds=10, popular=_Popular(), floor=20)
        provider = _Provider(
            name="tmdb", answers={"7": [_rec("1000", "Popular 1000", MediaType.MOVIE, provider="tmdb")]}
        )

        refresh_suggestions(
            store,
            _FakeIndex([_item("movie", "Seed", tmdb=7)]),
            [provider],
            now=_NOW + _DAY,
            max_seeds=10,
            popular=_Popular(),
            floor=20,
        )

        (row,) = [row for row in _deck(store) if row.provider_id == "1000"]
        assert row.reason == "similar_to_owned"

    def test_a_title_named_by_another_provider_is_not_offered_twice(self, store: ConcreteAcquireStore) -> None:
        """Trakt names a film the deck holds under its TMDB id: one card, now personal."""
        refresh_suggestions(store, _FakeIndex([]), [], now=_NOW, max_seeds=10, popular=_Popular(), floor=20)
        named = replace(_rec("t9", "Popular 1000", MediaType.MOVIE), external_ids={"tmdb": "1000"})
        provider = _Provider(answers={"tt0900001": [named]})

        refresh_suggestions(
            store, _FakeIndex([_film(1)]), [provider], now=_NOW + _DAY, max_seeds=10, popular=_Popular(), floor=20
        )

        assert [row.reason for row in _deck(store) if row.title == "Popular 1000"] == ["similar_to_owned"]
