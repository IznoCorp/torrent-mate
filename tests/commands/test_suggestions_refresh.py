"""``personalscraper acquisition-suggestions-refresh`` and the refresh it drives (K3 P11c, DESIGN § 2.11).

The provider is a fake ``RecommendationProvider`` that records what it was asked; the library is
a fake index whose reader serves ``IndexItem`` rows — no ``library.db`` is opened, by SQL or
otherwise. The acquire store is a real one on ``tmp_path``.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import MagicMock, patch

import pytest
import requests
import responses
from typer.testing import CliRunner

from personalscraper.acquire.domain import FollowedSeries, SourceOutcomeRow, SuggestionRow
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.suggestions_refresh import DEFAULT_MIN_INTERVAL_S, SuggestionsRefreshReport
from personalscraper.acquire.suggestions_refresh import refresh_suggestions as _refresh
from personalscraper.api._contracts import ApiError, CircuitOpenError, MediaType
from personalscraper.api.metadata._base import MediaDetails, Recommendation, TitleCard
from personalscraper.api.metadata.registry import UnknownProviderError
from personalscraper.api.metadata.trakt import TraktClient
from personalscraper.api.transport._http import HttpTransport
from personalscraper.app.acquisition.held_titles import held_titles
from personalscraper.cli import app
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import IndexItem, IndexUnavailable
from tests.acquire.test_follow_rules import rule as follow_rule

runner = CliRunner()
_MODULE = "personalscraper.commands.suggestions_refresh"
_NOW = 1_800_000_000


class _Provider:
    """A fake ``RecommendationProvider``: answers canned recommendations and records every ask."""

    def __init__(
        self,
        name: str = "trakt",
        answers: dict[str, list[Recommendation]] | None = None,
        failing: set[str] | None = None,
    ) -> None:
        self.provider_name = name
        self.answers = answers or {}
        self.failing = failing or set()
        self.calls: list[tuple[str, MediaType]] = []

    def get_recommendations(self, media_id: str, media_type: MediaType = MediaType.MOVIE) -> list[Recommendation]:
        """Record the ask, then fail or answer for the seed."""
        self.calls.append((media_id, media_type))
        if media_id in self.failing:
            raise RuntimeError("provider down")
        return self.answers.get(media_id, [])


class _TmdbProvider(_Provider):
    """A fake TMDB source: recommends by TMDB id and gives a show's ids, recording every ids ask."""

    def __init__(
        self,
        answers: dict[str, list[Recommendation]] | None = None,
        ids: dict[str, dict[str, str]] | None = None,
        ids_failing: set[str] | None = None,
        ids_raising: dict[str, Exception] | None = None,
    ) -> None:
        super().__init__("tmdb", answers)
        self.ids = ids or {}
        self.ids_failing = ids_failing or set()
        self.ids_raising = ids_raising or {}
        self.ids_calls: list[str] = []

    def get_external_ids(self, tv_id: int | str) -> dict[str, str]:
        """Record the ask, then raise what the show is told to, fail, or answer the show's ids."""
        self.ids_calls.append(str(tv_id))
        if str(tv_id) in self.ids_raising:
            raise self.ids_raising[str(tv_id)]
        if str(tv_id) in self.ids_failing:
            raise ApiError(provider="tmdb", http_status=503, message="unavailable")
        return self.ids.get(str(tv_id), {})


class _Refusing(_Provider):
    """A source that refuses our key on every ask."""

    def get_recommendations(self, media_id: str, media_type: MediaType = MediaType.MOVIE) -> list[Recommendation]:
        """Record the ask, then refuse it."""
        self.calls.append((media_id, media_type))
        raise ApiError(provider=self.provider_name, http_status=403, message="refused")


class _Cards:
    """A fake TMDB card reader: answers canned cards, fails or knows no id, recording every ask."""

    def __init__(
        self,
        cards: dict[str, TitleCard] | None = None,
        failing: set[str] | None = None,
        unknown: set[str] | None = None,
        raises: dict[str, Exception] | None = None,
    ) -> None:
        self.cards = cards or {}
        self.failing = failing or set()
        self.unknown = unknown or set()
        self.raises = raises or {}
        self.calls: list[tuple[str, MediaType]] = []

    def get_title_card(self, tmdb_id: str, media_type: MediaType) -> TitleCard:
        """Record the ask, then raise what the id is told to, fail, refuse as unknown (404), or answer the card."""
        self.calls.append((tmdb_id, media_type))
        if tmdb_id in self.raises:
            raise self.raises[tmdb_id]
        if tmdb_id in self.failing:
            raise ApiError(provider="tmdb", http_status=503, message="unavailable")
        if tmdb_id in self.unknown:
            raise ApiError(provider="tmdb", http_status=404, message="not found")
        return self.cards.get(tmdb_id, TitleCard(title=f"Localized {tmdb_id}"))


class _Sheets:
    """A fake TVDB: the title each show's sheet carries; a show it was not given fails as an outage."""

    def __init__(self, titles: dict[int, str]) -> None:
        """Hold the titles."""
        self.titles = titles
        self.calls: list[int] = []

    def get_series(self, series_id: int) -> MediaDetails:
        """Answer the show, or fail."""
        self.calls.append(series_id)
        if series_id not in self.titles:
            raise ApiError(provider="tvdb", http_status=503, message="unavailable")
        return MediaDetails(provider="tvdb", provider_id=str(series_id), title=self.titles[series_id], year=1957)


class _FakeIndex:
    """A fake ``LibraryIndex``: its reader serves rows, and counts its opens."""

    def __init__(self, items: list[IndexItem] | Exception) -> None:
        self.items = items
        self.opened = 0

    def reader(self):  # noqa: ANN201 — a context manager, as the real index's
        """Open a reader over the rows, or raise what an absent index raises."""
        self.opened += 1
        if isinstance(self.items, Exception):
            raise self.items
        return nullcontext(SimpleNamespace(live_items=lambda: list(self.items)))


def refresh_suggestions(store: ConcreteAcquireStore, index: _FakeIndex, providers: list[_Provider], **kwargs: object):  # noqa: ANN201
    """Run the refresh with the library read through ``index``, as the command wires it."""
    return _refresh(store, lambda: held_titles(index), providers, **kwargs)  # type: ignore[arg-type]


def _item(kind: Literal["movie", "show"], title: str, **ids: int | str) -> IndexItem:
    """A library row holding ``ids`` (``tvdb`` / ``tmdb`` ints, ``imdb`` text)."""
    return IndexItem(
        item_id=len(title),  # type: ignore[arg-type]
        kind=kind,
        title=title,
        title_sort=title,
        original_title=None,
        year=2000,
        category_id="movies" if kind == "movie" else "tv_shows",
        overview=None,
        ids=ids,
        canonical_provider=None,
        poster_url=None,
        has_local_poster=False,
        date_created=1,
        date_provider_read=None,
    )


def _rec(provider_id: str, title: str, media_type: MediaType = MediaType.TV, provider: str = "trakt") -> Recommendation:
    """A recommendation as a provider answers it."""
    return Recommendation(provider=provider, provider_id=provider_id, title=title, year=2019, media_type=media_type)


@pytest.fixture(autouse=True)
def no_sql_on_the_library(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any ``sqlite3.connect`` on a ``library.db`` fail: the library is read through the index.

    PLAN P11c asks the refresh tested "with the library read through a fake index — no
    ``library.db`` opened by SQL". The fakes alone do not enforce that: code that opened the file
    itself, beside the fake index, would pass. This refuses the open.
    """
    real_connect = sqlite3.connect

    def guarded(database: object, *args: object, **kwargs: object) -> sqlite3.Connection:
        if "library.db" in str(database):
            raise AssertionError(f"the library was opened by SQL, not through the index: {database}")
        return real_connect(database, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(sqlite3, "connect", guarded)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _deck(store: ConcreteAcquireStore) -> list[SuggestionRow]:
    """The stored deck, whole."""
    return store.suggestions.after(None, 1000)


class TestSeeds:
    """The deck is built from the follows' and the library's ids."""

    def test_follows_seed_first_then_the_library_through_the_index(self, store: ConcreteAcquireStore) -> None:
        """The provider is asked by IMDb id (Trakt's), a film as a film and a show as a show."""
        store.follow.add(
            FollowedSeries(media_ref=MediaRef(tvdb_id=1, imdb_id="tt0000001"), title="Followed", added_at=1)
        )
        index = _FakeIndex(
            [
                _item("movie", "Held film", tmdb=2, imdb="tt0000002"),
                _item("show", "Held show", tvdb=3, imdb="tt0000003"),
            ]
        )
        provider = _Provider()

        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        assert provider.calls == [
            ("tt0000001", MediaType.TV),
            ("tt0000002", MediaType.MOVIE),
            ("tt0000003", MediaType.TV),
        ]
        assert index.opened == 1

    def test_a_title_followed_and_held_seeds_once_as_followed(self, store: ConcreteAcquireStore) -> None:
        """The same ids from both sources are one seed, and the follow names it."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(imdb_id="tt0000001"), title="Both", added_at=1))
        index = _FakeIndex([_item("show", "Both", imdb="tt0000001")])
        provider = _Provider(answers={"tt0000001": [_rec("sugg", "Suggested")]})

        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        assert len(provider.calls) == 1
        (row,) = _deck(store)
        assert (row.reason, row.seed_key) == ("similar_to_followed", "imdb:tt0000001")

    def test_a_seed_the_provider_cannot_be_asked_by_is_not_asked(self, store: ConcreteAcquireStore) -> None:
        """Trakt takes an IMDb id: a library row holding only a TMDB id is no seed for it, and costs no slot."""
        index = _FakeIndex([_item("show", "TMDB only", tmdb=5), _item("show", "Has IMDb", imdb="tt0000009")])
        provider = _Provider()

        report = refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=1)

        assert provider.calls == [("tt0000009", MediaType.TV)]
        assert report.remaining == 0

    def test_a_tmdb_provider_is_asked_by_the_tmdb_id(self, store: ConcreteAcquireStore) -> None:
        """Each provider is asked by the id it numbers titles with."""
        index = _FakeIndex([_item("movie", "Film", tmdb=603, imdb="tt0133093")])
        provider = _Provider("tmdb")

        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        assert provider.calls == [("603", MediaType.MOVIE)]

    def test_a_removed_or_paused_follow_is_no_seed(self, store: ConcreteAcquireStore) -> None:
        """Only standing, active follows seed."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(imdb_id="tt0000001"), title="Active", added_at=1))
        paused = store.follow.add(FollowedSeries(media_ref=MediaRef(imdb_id="tt0000002"), title="Paused", added_at=1))
        store.follow.set_active(paused, False)
        provider = _Provider()

        refresh_suggestions(store, _FakeIndex([]), [provider], now=_NOW, max_seeds=10)

        assert provider.calls == [("tt0000001", MediaType.TV)]

    def test_an_unreadable_index_fails_the_run_before_any_seed_is_asked(self, store: ConcreteAcquireStore) -> None:
        """The library cannot be read: the run raises, it does not seed from the follows alone (audit J-12)."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(imdb_id="tt0000001"), title="Active", added_at=1))
        provider = _Provider()

        with pytest.raises(IndexUnavailable):
            refresh_suggestions(store, _FakeIndex(IndexUnavailable("absent")), [provider], now=_NOW, max_seeds=10)

        assert provider.calls == []


class TestDeck:
    """What a refresh stores."""

    def test_the_rows_carry_their_reason_and_seed(self, store: ConcreteAcquireStore) -> None:
        """A recommendation becomes a row: provider, id, kind, title, year, the reason code and the seed key."""
        index = _FakeIndex([_item("movie", "Held", tmdb=603, imdb="tt0133093")])
        provider = _Provider(answers={"tt0133093": [_rec("the-matrix-reloaded", "Reloaded", MediaType.MOVIE)]})

        report = refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        (row,) = _deck(store)
        assert (row.provider, row.provider_id, row.kind, row.title, row.year) == (
            "trakt",
            "the-matrix-reloaded",
            "movie",
            "Reloaded",
            2019,
        )
        assert (row.reason, row.seed_key, row.refreshed_at) == ("similar_to_owned", "tmdb:603", _NOW)
        assert (row.rating, row.poster) == (None, None)
        assert report.stored == 1 and report.asked == 1 and report.failed == 0

    def test_the_ids_a_provider_gives_beside_the_slug_are_stored(self, store: ConcreteAcquireStore) -> None:
        """A Trakt-shaped recommendation (slug as the id, imdb / tmdb / tvdb alongside) keeps them all."""
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        recommendation = Recommendation(
            provider="trakt",
            provider_id="breaking-bad",
            title="Breaking Bad",
            year=2008,
            media_type=MediaType.TV,
            external_ids={"imdb": "tt0903747", "tmdb": "1396", "tvdb": "81189"},
        )
        provider = _Provider(answers={"tt1": [recommendation]})

        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        (row,) = _deck(store)
        assert (row.provider_id, row.external_ids) == (
            "breaking-bad",
            {"imdb": "tt0903747", "tmdb": "1396", "tvdb": "81189"},
        )

    def test_a_title_two_seeds_recommend_is_stored_once_for_the_first(self, store: ConcreteAcquireStore) -> None:
        """One row per (provider, id, kind); the first seed's reason stands."""
        index = _FakeIndex([_item("show", "A", imdb="tt1"), _item("show", "B", imdb="tt2")])
        provider = _Provider(answers={"tt1": [_rec("x", "X")], "tt2": [_rec("x", "X"), _rec("y", "Y")]})

        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        assert [(r.provider_id, r.seed_key) for r in _deck(store)] == [("x", "imdb:tt1"), ("y", "imdb:tt2")]

    def test_the_deck_interleaves_the_seeds_one_card_each_per_round_film_and_show_alternating(
        self, store: ConcreteAcquireStore
    ) -> None:
        """Rows 939: no page is one seed's block. Seeds of uneven sizes, asked A (film), B (film), C (show).

        The rounds walk A, C, B (film, show, film): a card from each seed per round, while it has one.
        A card two seeds answer is kept once, under the first seed that reaches it in that order: ``a2`` is
        B's (its first card, round one), not A's (its second, round two); A's turn then takes ``a3``.
        """
        index = _FakeIndex(
            [_item("movie", "A", imdb="tt1"), _item("movie", "BB", imdb="tt2"), _item("show", "CCC", imdb="tt3")]
        )
        film = MediaType.MOVIE
        provider = _Provider(
            answers={
                "tt1": [_rec("a1", "A1", film), _rec("a2", "A2", film), _rec("a3", "A3", film)],
                "tt2": [_rec("a2", "A2", film), _rec("b1", "B1", film)],
                "tt3": [_rec("c1", "C1"), _rec("c2", "C2")],
            }
        )

        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        assert [(r.provider_id, r.seed_key) for r in _deck(store)] == [
            ("a1", "imdb:tt1"),
            ("c1", "imdb:tt3"),
            ("a2", "imdb:tt2"),
            ("a3", "imdb:tt1"),
            ("c2", "imdb:tt3"),
            ("b1", "imdb:tt2"),
        ]
        assert [call[0] for call in provider.calls] == ["tt1", "tt3", "tt2"], "a film and a show are asked in turn"

    def test_a_refresh_replaces_the_previous_deck(self, store: ConcreteAcquireStore) -> None:
        """The deck is the last refresh's, whole."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        provider = _Provider(answers={"tt1": [_rec("old", "Old")]})
        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)
        provider.answers = {"tt1": [_rec("new", "New")]}

        refresh_suggestions(store, index, [provider], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10)

        assert [r.provider_id for r in _deck(store)] == ["new"]

    def test_a_recommendation_without_an_id_or_a_title_is_dropped(self, store: ConcreteAcquireStore) -> None:
        """A provider's half-empty row is no suggestion."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        provider = _Provider(answers={"tt1": [_rec("", "No id"), _rec("noname", ""), _rec("ok", "Fine")]})

        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        assert [r.provider_id for r in _deck(store)] == ["ok"]


class TestDepartedTitles:
    """A title neither held nor followed any more is no source: what it alone brought leaves, whatever answers."""

    def test_an_emptied_library_empties_the_deck_and_forgets_its_seeds(self, store: ConcreteAcquireStore) -> None:
        """The preprod's case: every title deleted, nothing to ask, and 277 cards stood."""
        index = _FakeIndex([_item("show", "A", imdb="tt1"), _item("movie", "Bb", imdb="tt2")])
        answers = {"tt1": [_rec("x", "X")], "tt2": [_rec("y", "Y", MediaType.MOVIE)]}
        refresh_suggestions(store, index, [_Provider(answers=answers)], now=_NOW, max_seeds=10)
        index.items = []

        report = refresh_suggestions(store, index, [_Provider()], now=_NOW + 60, max_seeds=10, force=True)

        assert (report.asked, report.stored, report.withdrawn) == (0, 0, 2)
        assert _deck(store) == []
        assert store.suggestions.seeds_asked_at() == {}

    def test_a_card_another_title_recommends_stays_in_its_place_under_that_title(
        self, store: ConcreteAcquireStore
    ) -> None:
        """No source answers at the second run: what is stored alone says the card has another title."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(imdb_id="tt2"), title="Bb", added_at=1, kind="show"))
        gone, both = _rec("gone", "Gone"), _rec("both", "Both")
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        answers = {"tt2": [both, _rec("own", "Own")], "tt1": [both, gone]}
        refresh_suggestions(store, index, [_Provider(answers=answers)], now=_NOW, max_seeds=10)
        before = {row.provider_id: row.id for row in _deck(store)}
        index.items = []

        report = refresh_suggestions(store, index, [], now=_NOW + 60, max_seeds=10, force=True)

        assert report.withdrawn == 1
        assert {row.provider_id: row.id for row in _deck(store)} == {k: v for k, v in before.items() if k != "gone"}
        assert {(row.seed_key, row.also_seeds) for row in _deck(store)} == {("imdb:tt2", ())}

    def test_a_card_whose_first_title_left_takes_the_other_s_reason(self, store: ConcreteAcquireStore) -> None:
        """Shown because of a follow, then only because of a held title: the reason follows."""
        follow = store.follow.add(
            FollowedSeries(media_ref=MediaRef(imdb_id="tt2"), title="Bb", added_at=1, kind="show")
        )
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        answers = {"tt2": [_rec("both", "Both")], "tt1": [_rec("both", "Both")]}
        refresh_suggestions(store, index, [_Provider(answers=answers)], now=_NOW, max_seeds=10)
        assert _deck(store)[0].reason == "similar_to_followed"
        store.follow.set_active(follow, False)

        refresh_suggestions(store, index, [], now=_NOW + 60, max_seeds=10, force=True)

        (card,) = _deck(store)
        assert (card.reason, card.seed_key) == ("similar_to_owned", "imdb:tt1")

    def test_a_fresh_deck_is_cleaned_too(self, store: ConcreteAcquireStore) -> None:
        """The interval spares the providers' calls, it does not keep a departed title's cards."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        refresh_suggestions(store, index, [_Provider(answers={"tt1": [_rec("x", "X")]})], now=_NOW, max_seeds=10)
        index.items = []

        refresh_suggestions(store, index, [_Provider()], now=_NOW + 60, max_seeds=10)

        assert _deck(store) == []

    def test_a_title_known_by_a_new_id_has_not_left(self, store: ConcreteAcquireStore) -> None:
        """A show that gained its TVDB id is keyed by it: the cards kept under the old id stand."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        refresh_suggestions(store, index, [_Provider(answers={"tt1": [_rec("x", "X")]})], now=_NOW, max_seeds=10)
        index.items = [_item("show", "A", imdb="tt1", tvdb=7)]

        report = refresh_suggestions(store, index, [], now=_NOW + 60, max_seeds=10, force=True)

        assert (report.withdrawn, len(_deck(store))) == (0, 1)

    def test_an_unreadable_library_removes_nothing(self, store: ConcreteAcquireStore) -> None:
        """An index that cannot be read says nothing of what left."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        refresh_suggestions(store, index, [_Provider(answers={"tt1": [_rec("x", "X")]})], now=_NOW, max_seeds=10)
        index.items = IndexUnavailable("no index")

        with pytest.raises(IndexUnavailable):
            refresh_suggestions(store, index, [], now=_NOW + 60, max_seeds=10, force=True)

        assert len(_deck(store)) == 1
        assert store.suggestions.seeds_asked_at() == {"imdb:tt1": _NOW}


class TestPoliteness:
    """The refresh costs the providers little, as the catalogue's does."""

    def test_max_bounds_the_seeds_asked_and_counts_the_rest(self, store: ConcreteAcquireStore) -> None:
        """At most ``max_seeds`` seeds are asked in one run; the report says how many wait."""
        index = _FakeIndex([_item("show", f"S{i}", imdb=f"tt{i}") for i in range(5)])
        provider = _Provider()

        report = refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=2)

        assert len(provider.calls) == 2
        assert report.asked == 2 and report.remaining == 3

    def test_the_seeds_left_over_are_the_next_runs_first(self, store: ConcreteAcquireStore) -> None:
        """With more seeds than ``max_seeds`` every seed is asked within a few runs, not the same head each time."""
        index = _FakeIndex([_item("show", f"S{i}", imdb=f"tt{i}") for i in (1, 2, 3)])
        provider = _Provider()

        first = refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=2, force=True)
        second = refresh_suggestions(store, index, [provider], now=_NOW + 10, max_seeds=2, force=True)
        third = refresh_suggestions(store, index, [provider], now=_NOW + 20, max_seeds=2, force=True)

        asked = [c[0] for c in provider.calls]
        assert asked[:2] == ["tt1", "tt2"]
        assert asked[2] == "tt3"  # the seed left over by the first run goes first in the second
        assert asked[4] == "tt2"  # and the one asked longest ago, in the third
        assert (first.remaining, second.remaining, third.remaining) == (1, 1, 1)

    def test_a_follow_goes_before_the_library_among_seeds_never_asked(self, store: ConcreteAcquireStore) -> None:
        """No run has asked anyone yet: the follows go first, the library after, as before."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(imdb_id="tt9"), title="Followed", added_at=1))
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = _Provider()

        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=1)

        assert [c[0] for c in provider.calls] == ["tt9"]

    def test_a_seed_that_failed_is_not_marked_asked_and_is_retried_first(self, store: ConcreteAcquireStore) -> None:
        """Only a seed a provider answered for moves to the back of the line."""
        index = _FakeIndex([_item("show", f"S{i}", imdb=f"tt{i}") for i in (1, 2, 3)])
        provider = _Provider(failing={"tt1"})
        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=2, force=True)
        provider.calls.clear()
        provider.failing = set()

        refresh_suggestions(store, index, [provider], now=_NOW + 10, max_seeds=2, force=True)

        assert [c[0] for c in provider.calls] == ["tt1", "tt3"]

    def test_a_weekly_cron_is_not_skipped_by_the_gate(self, store: ConcreteAcquireStore) -> None:
        """The cron fires a week apart, give or take the start-up time: a run a few seconds early still asks."""
        week = 7 * 86400
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        provider = _Provider(answers={"tt1": [_rec("x", "X")]})
        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)
        provider.calls.clear()

        report = refresh_suggestions(store, index, [provider], now=_NOW + week - 5, max_seeds=10)

        assert not report.fresh
        assert provider.calls == [("tt1", MediaType.TV)]

    def test_a_deck_refreshed_within_the_interval_asks_nobody(self, store: ConcreteAcquireStore) -> None:
        """A second run inside the period makes no provider call and leaves the deck as it is."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        provider = _Provider(answers={"tt1": [_rec("x", "X")]})
        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)
        provider.calls.clear()

        report = refresh_suggestions(store, index, [provider], now=_NOW + DEFAULT_MIN_INTERVAL_S - 1, max_seeds=10)

        assert provider.calls == []
        assert report.fresh and report.asked == 0
        assert [r.provider_id for r in _deck(store)] == ["x"]

    def test_the_interval_elapsed_or_forced_asks_again(self, store: ConcreteAcquireStore) -> None:
        """Past the period, or with ``force``, the providers are asked."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        provider = _Provider(answers={"tt1": [_rec("x", "X")]})
        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        refresh_suggestions(store, index, [provider], now=_NOW + DEFAULT_MIN_INTERVAL_S, max_seeds=10)
        refresh_suggestions(store, index, [provider], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10, force=True)

        assert len(provider.calls) == 3


class TestFailures:
    """A provider that fails does not cost the deck."""

    def test_one_failing_seed_is_counted_and_the_run_goes_on(self, store: ConcreteAcquireStore) -> None:
        """The other seeds' recommendations are stored."""
        index = _FakeIndex([_item("show", "Bad", imdb="tt1"), _item("show", "Good", imdb="tt2")])
        provider = _Provider(answers={"tt2": [_rec("x", "X")]}, failing={"tt1"})

        report = refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        assert (report.asked, report.failed, report.stored) == (1, 1, 1)
        assert [r.provider_id for r in _deck(store)] == ["x"]

    def test_when_every_ask_fails_the_previous_deck_and_its_date_stand(self, store: ConcreteAcquireStore) -> None:
        """A provider outage does not empty the deck nor make it look fresh."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        provider = _Provider(answers={"tt1": [_rec("x", "X")]})
        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)
        provider.failing = {"tt1"}

        report = refresh_suggestions(store, index, [provider], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10)

        assert (report.asked, report.failed) == (0, 1)
        assert [r.provider_id for r in _deck(store)] == ["x"]
        assert store.suggestions.refreshed_at() == _NOW

    def _two_follows(self, store: ConcreteAcquireStore) -> _Provider:
        """Follow A and B, refresh once with both answering, and return the provider.

        Args:
            store: The store.

        Returns:
            The provider, whose first refresh gave the deck ``{from-a, from-b}``.
        """
        for tvdb, imdb, title in ((1, "tt0000001", "A"), (2, "tt0000002", "B")):
            store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=tvdb, imdb_id=imdb), title=title, added_at=1))
        provider = _Provider(answers={"tt0000001": [_rec("from-a", "From A")], "tt0000002": [_rec("from-b", "From B")]})
        refresh_suggestions(store, _FakeIndex([]), [provider], now=_NOW, max_seeds=10)
        assert {r.provider_id for r in _deck(store)} == {"from-a", "from-b"}
        return provider

    def test_a_seed_whose_ask_failed_keeps_the_cards_it_had(self, store: ConcreteAcquireStore) -> None:
        """B's ask fails on a forced refresh where A answers: B's card stays (failed is unknown, row 676)."""
        provider = self._two_follows(store)
        provider.failing = {"tt0000002"}

        report = refresh_suggestions(store, _FakeIndex([]), [provider], now=_NOW + 1, max_seeds=10, force=True)

        assert (report.asked, report.failed) == (1, 1)
        assert {r.provider_id for r in _deck(store)} == {"from-a", "from-b"}

    def test_a_kept_card_another_seed_recommends_again_is_stored_once(self, store: ConcreteAcquireStore) -> None:
        """B fails while A now recommends B's card too: the card is stored once, A's."""
        provider = self._two_follows(store)
        provider.failing = {"tt0000002"}
        provider.answers["tt0000001"] = [_rec("from-a", "From A"), _rec("from-b", "From B")]

        refresh_suggestions(store, _FakeIndex([]), [provider], now=_NOW + 1, max_seeds=10, force=True)

        assert [(r.provider_id, r.seed_key) for r in _deck(store)] == [("from-a", "tvdb:1"), ("from-b", "tvdb:1")]

    def test_a_seed_that_answered_with_nothing_loses_its_cards(self, store: ConcreteAcquireStore) -> None:
        """B answers an empty list on a forced refresh where A answers: B's card goes (answered-empty is a fact)."""
        provider = self._two_follows(store)
        provider.answers["tt0000002"] = []

        report = refresh_suggestions(store, _FakeIndex([]), [provider], now=_NOW + 1, max_seeds=10, force=True)

        assert (report.asked, report.failed) == (2, 0)
        assert {r.provider_id for r in _deck(store)} == {"from-a"}

    def test_no_provider_configured_asks_nobody_and_keeps_the_deck(self, store: ConcreteAcquireStore) -> None:
        """No recommendation provider is an unconfigured option, not an error."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])

        report = refresh_suggestions(store, index, [], now=_NOW, max_seeds=10)

        assert (report.asked, report.failed, report.stored) == (0, 0, 0)


def _tmdb_rec(provider_id: str, title: str, media_type: MediaType = MediaType.TV) -> Recommendation:
    """A recommendation as TMDB answers it: its own id, its poster, in the configured language."""
    return Recommendation(
        provider="tmdb",
        provider_id=provider_id,
        title=title,
        year=2019,
        media_type=media_type,
        poster=f"https://img/{provider_id}.jpg",
    )


class TestSources:
    """The deck is fed by the FIRST source that answers with a title it can show (row 924)."""

    def test_the_first_source_that_answers_feeds_the_deck_and_the_next_is_not_asked(
        self, store: ConcreteAcquireStore
    ) -> None:
        """Trakt answers: the deck is Trakt's, TMDB costs no call."""
        index = _FakeIndex([_item("show", "Held", tvdb=3, tmdb=30, imdb="tt3")])
        trakt = _Provider(answers={"tt3": [_rec("x", "X")]})
        tmdb = _TmdbProvider(answers={"30": [_tmdb_rec("9", "Nine")]})

        report = refresh_suggestions(store, index, [trakt, tmdb], now=_NOW, max_seeds=10)

        assert [(r.provider, r.provider_id) for r in _deck(store)] == [("trakt", "x")]
        assert tmdb.calls == []
        assert report.stored == 1

    def test_a_refused_source_is_asked_once_and_the_next_feeds_the_deck(self, store: ConcreteAcquireStore) -> None:
        """Trakt refuses the key (403) on its first seed: it is not asked the others, TMDB feeds the deck."""
        index = _FakeIndex([_item("movie", f"F{i}", tmdb=i, imdb=f"tt{i}") for i in (1, 2, 3)])
        trakt = _Refusing()
        tmdb = _TmdbProvider(answers={"1": [_tmdb_rec("9", "Nine", MediaType.MOVIE)]})

        report = refresh_suggestions(store, index, [trakt, tmdb], now=_NOW, max_seeds=10)

        assert len(trakt.calls) == 1
        assert [c[0] for c in tmdb.calls] == ["1", "2", "3"]
        assert [(r.provider, r.provider_id) for r in _deck(store)] == [("tmdb", "9")]
        assert (report.failed, report.asked, report.stored) == (1, 3, 1)

    def test_a_source_answering_nothing_lets_the_next_one_feed_the_deck(self, store: ConcreteAcquireStore) -> None:
        """Trakt answers with no title: TMDB is asked and feeds the deck."""
        index = _FakeIndex([_item("movie", "F", tmdb=1, imdb="tt1")])
        trakt = _Provider()
        tmdb = _TmdbProvider(answers={"1": [_tmdb_rec("9", "Nine", MediaType.MOVIE)]})

        refresh_suggestions(store, index, [trakt, tmdb], now=_NOW, max_seeds=10)

        assert [r.provider for r in _deck(store)] == ["tmdb"]

    def test_no_source_with_a_title_leaves_the_previous_deck_and_its_date(self, store: ConcreteAcquireStore) -> None:
        """Every source answers empty: the previous deck stands, never emptied."""
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        provider = _Provider(answers={"tt1": [_rec("x", "X")]})
        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)
        provider.answers = {}

        report = refresh_suggestions(store, index, [provider], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10)

        assert [r.provider_id for r in _deck(store)] == ["x"]
        assert store.suggestions.refreshed_at() == _NOW
        assert (report.asked, report.stored) == (1, 0)

    def test_seeds_answered_with_nothing_still_move_to_the_back_of_the_line(self, store: ConcreteAcquireStore) -> None:
        """The deck stands, but the seeds answered for are remembered: the next run asks the others first."""
        index = _FakeIndex([_item("show", f"S{i}", imdb=f"tt{i}") for i in (1, 2, 3)])
        provider = _Provider()
        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=2)
        provider.calls.clear()

        refresh_suggestions(store, index, [provider], now=_NOW + 10, max_seeds=2, force=True)

        assert [c[0] for c in provider.calls] == ["tt3", "tt1"]

    def test_a_refusal_after_an_answer_still_stops_the_source(self, store: ConcreteAcquireStore) -> None:
        """A answers, B is refused: C is never asked, an answer before the refusal does not lift the stop (row 924)."""
        index = _FakeIndex([_item("show", f"S{i}", imdb=f"tt{i}") for i in (1, 2, 3)])
        provider = _Raising({"tt2": _refused(403)}, answers={"tt1": [_rec("x", "X")], "tt3": [_rec("y", "Y")]})

        report = refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10)

        assert [r.provider_id for r in _deck(store)] == ["x"]
        assert (report.asked, report.failed) == (1, 1)

    def test_a_failed_seed_keeps_only_the_cards_the_feeding_source_gave_it(self, store: ConcreteAcquireStore) -> None:
        """Trakt fed A's card; now Trakt refuses and TMDB fails on A, answers B: no Trakt card in TMDB's deck (row 676).

        Kept beside TMDB's cards, Trakt's would make ``source()`` name one feeder for a deck fed by two.
        """
        index = _FakeIndex([_item("movie", "A", tmdb=1, imdb="tt1"), _item("movie", "B", tmdb=2, imdb="tt2")])
        refresh_suggestions(store, index, [_Provider(answers={"tt1": [_rec("x", "X")]})], now=_NOW, max_seeds=10)
        tmdb = _TmdbProvider(answers={"2": [_tmdb_rec("9", "Nine", MediaType.MOVIE)]})
        tmdb.failing = {"1"}

        refresh_suggestions(store, index, [_Refusing(), tmdb], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10)

        assert [(r.provider, r.provider_id) for r in _deck(store)] == [("tmdb", "9")]
        assert store.suggestions.source() == "tmdb"

    @pytest.mark.parametrize("trakt", [_Refusing, _Provider], ids=["refused", "answering-nothing"])
    def test_the_next_source_s_deck_interleaves_its_seeds_as_the_first_s_would(
        self, store: ConcreteAcquireStore, trakt: type[_Provider]
    ) -> None:
        """Rows 939 and 924: the source that feeds the deck lays it out round by round, whichever it is.

        Trakt refuses the key, or answers every seed with nothing: TMDB feeds the deck, one queue per seed it
        answered, in the same walk as the first source's (film A, show C, film B) and with the same dedupe (``2``,
        which A and B both answer, is B's: its first card, round one). Trakt's empty answer changes nothing of it.
        """
        index = _FakeIndex(
            [
                _item("movie", "A", tmdb=1, imdb="tt1"),
                _item("movie", "BB", tmdb=2, imdb="tt2"),
                _item("show", "CCC", tmdb=3, imdb="tt3"),
            ]
        )
        film = MediaType.MOVIE
        tmdb = _TmdbProvider(
            answers={
                "1": [_tmdb_rec("1", "A1", film), _tmdb_rec("2", "A2", film), _tmdb_rec("3", "A3", film)],
                "2": [_tmdb_rec("2", "A2", film), _tmdb_rec("4", "B1", film)],
                "3": [_tmdb_rec("5", "C1"), _tmdb_rec("6", "C2")],
            }
        )

        refresh_suggestions(store, index, [trakt(), tmdb], now=_NOW, max_seeds=10)

        assert [(r.provider, r.provider_id, r.seed_key) for r in _deck(store)] == [
            ("tmdb", "1", "tmdb:1"),
            ("tmdb", "5", "tmdb:3"),
            ("tmdb", "2", "tmdb:2"),
            ("tmdb", "3", "tmdb:1"),
            ("tmdb", "6", "tmdb:3"),
            ("tmdb", "4", "tmdb:2"),
        ]
        assert store.suggestions.source() == "tmdb"

    def test_a_title_both_sources_answer_is_kept_once_under_the_source_that_feeds_the_deck(
        self, store: ConcreteAcquireStore
    ) -> None:
        """Trakt answers: its deck is interleaved and alone; TMDB, which answers the same titles, is not asked.

        The deck never mixes two sources' answers (row 924: one feeder, the one ``source()`` names), so a title
        both recommend is Trakt's card, once. The show seed is asked first, so the walk starts with a show.
        """
        index = _FakeIndex([_item("show", "CC", tmdb=2, imdb="tt2"), _item("movie", "A", tmdb=1, imdb="tt1")])
        film = MediaType.MOVIE
        trakt = _Provider(
            answers={"tt1": [_rec("x", "X", film), _rec("y", "Y", film)], "tt2": [_rec("s", "S"), _rec("t", "T")]}
        )
        tmdb = _TmdbProvider(answers={"1": [_tmdb_rec("9", "X", film)], "2": [_tmdb_rec("8", "S")]})

        refresh_suggestions(store, index, [trakt, tmdb], now=_NOW, max_seeds=10)

        assert [(r.provider, r.provider_id) for r in _deck(store)] == [
            ("trakt", "s"),
            ("trakt", "x"),
            ("trakt", "t"),
            ("trakt", "y"),
        ]
        assert tmdb.calls == []


class TestShowIds:
    """A TMDB show card's ids are completed before the owned check; a card whose completion fails is not stored."""

    def test_a_tmdb_show_card_takes_its_tvdb_id(self, store: ConcreteAcquireStore) -> None:
        """TMDB recommends by its id alone: the show's TVDB id is asked once and stored."""
        index = _FakeIndex([_item("show", "Held", tmdb=30)])
        tmdb = _TmdbProvider(answers={"30": [_tmdb_rec("9", "Nine")]}, ids={"9": {"tvdb": "70009"}})

        refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10)

        assert tmdb.ids_calls == ["9"]
        (row,) = _deck(store)
        assert row.external_ids == {"tvdb": "70009"}

    def test_a_card_whose_ids_cannot_be_read_is_dropped_alone(self, store: ConcreteAcquireStore) -> None:
        """One failed completion leaves that card out; the others stand and feed the deck."""
        index = _FakeIndex([_item("show", "Held", tmdb=30)])
        tmdb = _TmdbProvider(
            answers={"30": [_tmdb_rec("8", "Eight"), _tmdb_rec("9", "Nine")]},
            ids={"9": {"tvdb": "70009"}},
            ids_failing={"8"},
        )

        report = refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10)

        assert [r.provider_id for r in _deck(store)] == ["9"]
        assert report.stored == 1

    @pytest.mark.parametrize(
        "raised",
        [
            requests.exceptions.Timeout("read timed out"),
            requests.exceptions.ConnectionError("connection lost"),
            CircuitOpenError("tmdb", 60.0),
        ],
        ids=["timeout", "outage", "circuit"],
    )
    def test_a_transport_failure_on_the_ids_is_no_defect_the_run_settles_and_the_card_is_left_out(
        self, store: ConcreteAcquireStore, raised: Exception
    ) -> None:
        """A timeout, a lost connection or an open circuit is an outage: that card is left out, no run in error."""
        index = _FakeIndex([_item("show", "Held", tmdb=30)])
        tmdb = _TmdbProvider(
            answers={"30": [_tmdb_rec("8", "Eight"), _tmdb_rec("9", "Nine")]},
            ids={"9": {"tvdb": "70009"}},
            ids_raising={"8": raised},
        )

        report = refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10)

        assert tmdb.ids_calls == ["8", "9"]  # no 429: the run goes on asking
        assert [r.provider_id for r in _deck(store)] == ["9"]
        assert report.stored == 1
        assert store.suggestions.refreshed_at() == _NOW

    @pytest.mark.parametrize(
        "raised",
        [
            requests.exceptions.Timeout("read timed out"),
            requests.exceptions.ConnectionError("connection lost"),
            CircuitOpenError("tmdb", 60.0),
        ],
        ids=["timeout", "outage", "circuit"],
    )
    def test_every_ids_read_failing_on_transport_leaves_the_previous_deck_without_raising(
        self, store: ConcreteAcquireStore, raised: Exception
    ) -> None:
        """TMDB down for every show's ids: the run returns, the previous deck stands as it was."""
        index = _FakeIndex([_item("show", "Held", tmdb=30)])
        tmdb = _TmdbProvider(answers={"30": [_tmdb_rec("9", "Nine")]}, ids={"9": {"tvdb": "70009"}})
        refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10)
        tmdb.answers = {"30": [_tmdb_rec("8", "Eight")]}
        tmdb.ids_raising = {"8": raised}

        refresh_suggestions(store, index, [tmdb], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10)

        assert tmdb.ids_calls[-1] == "8"
        assert [r.provider_id for r in _deck(store)] == ["9"]

    def test_a_429_on_the_ids_asks_tmdb_nothing_more_this_run(self, store: ConcreteAcquireStore) -> None:
        """« Too many requests » on the first show's ids: the next show's ids are not asked (no hammering)."""
        index = _FakeIndex([_item("show", "Held", tmdb=30)])
        tmdb = _TmdbProvider(answers={"30": [_tmdb_rec("8", "Eight"), _tmdb_rec("9", "Nine")]})

        def too_many(tv_id: int | str) -> dict[str, str]:
            tmdb.ids_calls.append(str(tv_id))
            raise ApiError(provider="tmdb", http_status=429, message="too many requests")

        tmdb.get_external_ids = too_many  # type: ignore[method-assign]

        refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10)

        assert tmdb.ids_calls == ["8"]

    def test_every_completion_failing_leaves_the_previous_deck(self, store: ConcreteAcquireStore) -> None:
        """A source whose every card fails its completion feeds nothing: the previous deck stands."""
        index = _FakeIndex([_item("show", "Held", tmdb=30)])
        tmdb = _TmdbProvider(answers={"30": [_tmdb_rec("9", "Nine")]}, ids={"9": {"tvdb": "70009"}})
        refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10)
        tmdb.answers = {"30": [_tmdb_rec("8", "Eight")]}
        tmdb.ids_failing = {"8"}

        refresh_suggestions(store, index, [tmdb], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10)

        assert [r.provider_id for r in _deck(store)] == ["9"]

    def test_a_card_the_previous_deck_completed_costs_no_call(self, store: ConcreteAcquireStore) -> None:
        """The previous deck's ids are reused: a weekly refresh pays only for the new cards."""
        index = _FakeIndex([_item("show", "Held", tmdb=30)])
        tmdb = _TmdbProvider(answers={"30": [_tmdb_rec("9", "Nine")]}, ids={"9": {"tvdb": "70009"}})
        refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10)
        tmdb.ids_calls.clear()

        refresh_suggestions(store, index, [tmdb], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10)

        assert tmdb.ids_calls == []
        assert _deck(store)[0].external_ids == {"tvdb": "70009"}

    def test_a_film_card_and_a_trakt_card_ask_no_ids(self, store: ConcreteAcquireStore) -> None:
        """A TMDB film is owned by its TMDB id; Trakt gives the ids with its titles."""
        index = _FakeIndex([_item("movie", "Held", tmdb=1, imdb="tt1")])
        tmdb = _TmdbProvider(answers={"1": [_tmdb_rec("9", "Nine", MediaType.MOVIE)]})

        refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10)

        assert tmdb.ids_calls == []
        assert [r.provider_id for r in _deck(store)] == ["9"]

    def test_the_bound_left_out_cards_are_not_stored(self, store: ConcreteAcquireStore) -> None:
        """With no TMDB call left, a show card nobody could check is left out, never stored as « not owned »."""
        index = _FakeIndex([_item("show", "Held", tmdb=30)])
        tmdb = _TmdbProvider(
            answers={"30": [_tmdb_rec("8", "Eight"), _tmdb_rec("9", "Nine")]},
            ids={"8": {"tvdb": "70008"}, "9": {"tvdb": "70009"}},
        )

        refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10, max_details=1)

        assert tmdb.ids_calls == ["8"]
        assert [r.provider_id for r in _deck(store)] == ["8"]

    def test_a_defect_in_the_ids_completion_is_raised_with_its_traceback_and_the_previous_deck_stands(
        self, store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A parser bug is no outage: logged with its traceback, raised after one call; deck and outcomes stand."""
        index = _FakeIndex([_item("show", "Held", tmdb=30)])
        tmdb = _TmdbProvider(answers={"30": [_tmdb_rec("9", "Nine")]}, ids={"9": {"tvdb": "70009"}})
        refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10)
        outcomes = store.suggestions.outcomes()
        tmdb.answers = {"30": [_tmdb_rec("7", "Seven"), _tmdb_rec("8", "Eight")]}

        def defect(tv_id: int | str) -> dict[str, str]:
            tmdb.ids_calls.append(str(tv_id))
            raise TypeError("'NoneType' object is not subscriptable")

        tmdb.get_external_ids = defect  # type: ignore[method-assign]
        tmdb.ids_calls.clear()

        with caplog.at_level("ERROR"), pytest.raises(TypeError):
            refresh_suggestions(store, index, [tmdb], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10)

        assert tmdb.ids_calls == ["7"]
        assert [r.provider_id for r in _deck(store)] == ["9"]
        assert store.suggestions.refreshed_at() == _NOW
        assert store.suggestions.outcomes() == outcomes
        assert "acquire.suggestions_refresh.ids_defect" in caplog.text
        assert "'exc_info': True" in caplog.text


class TestDetails:
    """Each card's localized title and poster come from TMDB by its id, at refresh time (rows 941, 942)."""

    def _trakt_deck(self, store: ConcreteAcquireStore, count: int, **kwargs: object) -> _Provider:
        """Store a Trakt deck of ``count`` shows bearing TMDB ids 1..count, completing them as ``kwargs`` say."""
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        recs = [
            Recommendation(
                provider="trakt",
                provider_id=f"slug-{i}",
                title=f"Original {i}",
                year=2019,
                media_type=MediaType.TV,
                external_ids={"tmdb": str(i), "tvdb": str(70000 + i)},
            )
            for i in range(1, count + 1)
        ]
        provider = _Provider(answers={"tt1": recs})
        refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10, **kwargs)  # type: ignore[arg-type]
        return provider

    def test_a_trakt_card_takes_tmdb_title_and_poster(self, store: ConcreteAcquireStore) -> None:
        """The card is asked by its TMDB id as a show; title, poster, the instant are stored."""
        cards = _Cards(cards={"1": TitleCard(title="Localized One", poster="https://img/1.jpg")})

        self._trakt_deck(store, 1, cards=cards)

        (row,) = _deck(store)
        assert cards.calls == [("1", MediaType.TV)]
        assert (row.title, row.poster, row.details_at) == ("Localized One", "https://img/1.jpg", _NOW)

    def test_the_bound_takes_the_first_cards_and_the_next_run_resumes(self, store: ConcreteAcquireStore) -> None:
        """Bound 2 over 3 cards: 2 calls, 1 left and said; the next run (even on a fresh deck) takes it."""
        cards = _Cards()
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 3, cards=cards, max_details=2)
        assert [c[0] for c in cards.calls] == ["1", "2"]
        assert [r.details_at for r in _deck(store)] == [_NOW, _NOW, None]

        report = refresh_suggestions(store, index, [provider], now=_NOW + 60, max_seeds=10, cards=cards)

        assert report.fresh
        assert [c[0] for c in cards.calls] == ["1", "2", "3"]
        assert report.details_remaining == 0
        assert _deck(store)[2].title == "Localized 3"

    def test_the_report_says_how_many_cards_wait(self, store: ConcreteAcquireStore) -> None:
        """``details_remaining`` counts the cards holding a TMDB id not answered for."""
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 3)

        report = refresh_suggestions(
            store, index, [provider], now=_NOW + 60, max_seeds=10, cards=_Cards(), max_details=1
        )

        assert report.details_remaining == 2

    def test_a_failure_leaves_the_card_to_the_next_run(self, store: ConcreteAcquireStore) -> None:
        """An outage: the provider's title, no poster, no instant; asked again next run."""
        cards = _Cards(failing={"1"})
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 1, cards=cards)
        (row,) = _deck(store)
        assert (row.title, row.poster, row.details_at) == ("Original 1", None, None)
        cards.failing = set()

        refresh_suggestions(store, index, [provider], now=_NOW + 60, max_seeds=10, cards=cards)

        assert len(cards.calls) == 2
        assert _deck(store)[0].title == "Localized 1"

    @pytest.mark.parametrize(
        "raised",
        [
            ApiError(provider="tmdb", http_status=502, message="bad gateway"),
            requests.exceptions.Timeout("read timed out"),
            requests.exceptions.ConnectionError("connection lost"),
            CircuitOpenError("tmdb", 60.0),
        ],
        ids=["5xx", "timeout", "outage", "circuit"],
    )
    def test_a_failed_read_leaves_details_at_null_and_a_later_refresh_retakes_it(
        self, store: ConcreteAcquireStore, raised: Exception
    ) -> None:
        """A 5xx, a timeout, a lost connection or an open circuit: no instant stored, the next run asks again."""
        cards = _Cards(raises={"1": raised})
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 1, cards=cards)
        assert [r.details_at for r in _deck(store)] == [None]
        cards.raises = {}

        refresh_suggestions(store, index, [provider], now=_NOW + 60, max_seeds=10, cards=cards)

        assert [r.details_at for r in _deck(store)] == [_NOW + 60]

    def test_a_429_stops_the_run_s_detail_calls_and_a_later_refresh_retakes_them(
        self, store: ConcreteAcquireStore
    ) -> None:
        """TMDB says « too many requests » on the first card: no further card is asked this run, all wait."""
        cards = _Cards(raises={"1": ApiError(provider="tmdb", http_status=429, message="too many requests")})
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 3, cards=cards)
        assert [c[0] for c in cards.calls] == ["1"]
        assert [r.details_at for r in _deck(store)] == [None, None, None]
        cards.raises = {}

        report = refresh_suggestions(store, index, [provider], now=_NOW + 60, max_seeds=10, cards=cards)

        assert [c[0] for c in cards.calls] == ["1", "1", "2", "3"]
        assert report.details_remaining == 0

    def test_a_429_reports_every_card_left(self, store: ConcreteAcquireStore) -> None:
        """The run stopped by a 429 says how many cards still wait: all three."""
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 3)
        cards = _Cards(raises={"1": ApiError(provider="tmdb", http_status=429, message="too many requests")})

        report = refresh_suggestions(store, index, [provider], now=_NOW + 60, max_seeds=10, cards=cards)

        assert report.details_remaining == 3

    def test_a_404_is_an_answer_the_provider_title_stays_and_is_not_asked_again(
        self, store: ConcreteAcquireStore
    ) -> None:
        """TMDB knows no such id: ``details_at`` is set, the provider's title kept, no second call."""
        cards = _Cards(unknown={"1"})
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 1, cards=cards)

        refresh_suggestions(store, index, [provider], now=_NOW + 60, max_seeds=10, cards=cards)

        (row,) = _deck(store)
        assert (row.title, row.details_at) == ("Original 1", _NOW)
        assert len(cards.calls) == 1

    def test_a_show_card_carries_the_title_of_the_sheet_it_opens(self, store: ConcreteAcquireStore) -> None:
        """TVDB answers the sheet, so TVDB names the card; read once, though TMDB itself recommended the show."""
        tvdb = _Sheets({71575: "Localized By TVDB"})
        tmdb = _TmdbProvider({"5": [_tmdb_rec("10", "Leave It to Beaver")]}, ids={"10": {"tvdb": "71575"}})
        index = _FakeIndex([_item("show", "Held", tmdb=5)])

        for later in (0, 60):
            refresh_suggestions(store, index, [tmdb], now=_NOW + later, max_seeds=10, cards=_Cards(), show_titles=tvdb)

        assert [row.title for row in _deck(store)] == ["Localized By TVDB"]
        assert tvdb.calls == [71575]

    def test_tvdb_failing_leaves_the_card_to_the_next_run(self, store: ConcreteAcquireStore) -> None:
        """An outage names nothing: the card keeps its title and is taken again."""
        tvdb = _Sheets({})
        tmdb = _TmdbProvider({"5": [_tmdb_rec("10", "Served")]}, ids={"10": {"tvdb": "71575"}})
        index = _FakeIndex([_item("show", "Held", tmdb=5)])

        report = refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10, cards=_Cards(), show_titles=tvdb)

        assert report.details_remaining == 1
        assert [(row.title, row.details_at) for row in _deck(store)] == [("Served", None)]

    def test_answered_without_a_poster_is_not_asked_again(self, store: ConcreteAcquireStore) -> None:
        """A card TMDB has no poster for is answered: the mark, not the poster, says « done »."""
        cards = _Cards(cards={"1": TitleCard(title="Localized One")})
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 1, cards=cards)

        refresh_suggestions(store, index, [provider], now=_NOW + 60, max_seeds=10, cards=cards)

        assert len(cards.calls) == 1
        assert _deck(store)[0].poster is None

    def test_a_tmdb_fed_deck_costs_no_details_call(self, store: ConcreteAcquireStore) -> None:
        """TMDB's recommendations come localized with their poster: marked at insert, never asked."""
        index = _FakeIndex([_item("movie", "F", tmdb=1)])
        tmdb = _TmdbProvider(answers={"1": [_tmdb_rec("9", "Nine", MediaType.MOVIE)]})
        cards = _Cards()

        refresh_suggestions(store, index, [tmdb], now=_NOW, max_seeds=10, cards=cards)

        (row,) = _deck(store)
        assert cards.calls == []
        assert (row.poster, row.details_at) == ("https://img/9.jpg", _NOW)

    def test_a_card_with_no_tmdb_id_is_not_asked_nor_counted(self, store: ConcreteAcquireStore) -> None:
        """A Trakt card with no TMDB id cannot be read: no call, not counted as waiting."""
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = _Provider(answers={"tt1": [_rec("x", "X")]})
        cards = _Cards()

        report = refresh_suggestions(store, index, [provider], now=_NOW, max_seeds=10, cards=cards)

        assert cards.calls == []
        assert report.details_remaining == 0

    def test_a_replaced_deck_carries_what_tmdb_answered(self, store: ConcreteAcquireStore) -> None:
        """A title the previous deck held completed keeps its title, poster and instant, at no call."""
        cards = _Cards(cards={"1": TitleCard(title="Localized One", poster="https://img/1.jpg")})
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 1, cards=cards)

        refresh_suggestions(store, index, [provider], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10, cards=cards)

        (row,) = _deck(store)
        assert len(cards.calls) == 1
        assert (row.title, row.poster, row.details_at, row.refreshed_at) == (
            "Localized One",
            "https://img/1.jpg",
            _NOW,
            _NOW + DEFAULT_MIN_INTERVAL_S + 1,
        )

    def test_a_timeout_is_counted_among_the_cards_left(self, store: ConcreteAcquireStore) -> None:
        """A card whose read timed out is still to complete, and the report says so."""
        cards = _Cards(raises={"1": requests.exceptions.Timeout("read timed out")})

        self._trakt_deck(store, 1, cards=cards)
        report = refresh_suggestions(
            store, _FakeIndex([_item("show", "Held", imdb="tt1")]), [], now=_NOW + 1, max_seeds=10, cards=cards
        )

        assert report.details_remaining == 1
        assert len(cards.calls) == 2

    def test_a_title_is_carried_onto_the_same_identity_only(self, store: ConcreteAcquireStore) -> None:
        """The same Trakt id now names a film: the show's localized title is not carried onto it."""
        cards = _Cards(cards={"1": TitleCard(title="Localized Show", poster="https://img/1.jpg")})
        index = _FakeIndex([_item("show", "Held", imdb="tt1")])
        provider = self._trakt_deck(store, 1, cards=cards)
        provider.answers = {
            "tt1": [_rec("slug-1", "Film Original", MediaType.MOVIE)],
        }

        refresh_suggestions(store, index, [provider], now=_NOW + DEFAULT_MIN_INTERVAL_S + 1, max_seeds=10, cards=cards)

        (row,) = _deck(store)
        assert (row.kind, row.title, row.poster, row.details_at) == ("movie", "Film Original", None, None)

    def test_a_defect_in_the_details_completion_is_raised_with_its_traceback_after_the_deck_is_replaced(
        self, store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A parser bug is no outage: logged with its traceback and raised; the new deck stands, its cards wait.

        The card before the defect keeps TMDB's answer; the faulty card and every one after it are asked no more
        this run and stay to complete (``details_at`` NULL), so a later run takes them again.
        """
        cards = _Cards(raises={"2": KeyError("name")})

        with caplog.at_level("ERROR"), pytest.raises(KeyError):
            self._trakt_deck(store, 3, cards=cards)

        assert [c[0] for c in cards.calls] == ["1", "2"]
        assert [(r.provider_id, r.details_at) for r in _deck(store)] == [
            ("slug-1", _NOW),
            ("slug-2", None),
            ("slug-3", None),
        ]
        assert store.suggestions.refreshed_at() == _NOW
        assert "acquire.suggestions_refresh.details_defect" in caplog.text
        assert "'exc_info': True" in caplog.text


class _Raising:
    """A fake ``RecommendationProvider`` that raises, for each seed, the exception named for it."""

    def __init__(self, raises: dict[str, Exception], answers: dict[str, list[Recommendation]] | None = None) -> None:
        self.provider_name = "trakt"
        self.raises = raises
        self.answers = answers or {}

    def get_recommendations(self, media_id: str, media_type: MediaType = MediaType.MOVIE) -> list[Recommendation]:
        """Raise what the seed is told to raise, else answer."""
        if media_id in self.raises:
            raise self.raises[media_id]
        return self.answers.get(media_id, [])


def _refused(status: int) -> ApiError:
    """What the transport raises on a refused or failed HTTP answer."""
    return ApiError(provider="trakt", http_status=status, message="Forbidden")


def _two_seeds() -> _FakeIndex:
    """Two library titles, each asked by IMDb id."""
    return _FakeIndex([_item("show", "A", imdb="tt1"), _item("show", "B", imdb="tt2")])


class TestSourceOutcomes:
    """How the run's ask of each source ended is stored, derived here and only here (row 916)."""

    def test_a_call_that_answers_makes_the_source_answered(self, store: ConcreteAcquireStore) -> None:
        """One answer is enough, whatever else was refused after it (a refusal stops the source, row 924)."""
        provider = _Raising({"tt2": _refused(403)}, answers={"tt1": [_rec("x", "X")]})

        refresh_suggestions(store, _two_seeds(), [provider], now=_NOW, max_seeds=10)

        assert store.suggestions.outcomes() == {"trakt": SourceOutcomeRow("trakt", "answered", None, _NOW)}

    @pytest.mark.parametrize("status", [401, 403])
    def test_every_call_refused_makes_the_source_refused_with_its_status(
        self, store: ConcreteAcquireStore, status: int
    ) -> None:
        """A 401 or a 403: the source refuses our key, is asked no further seed (row 924), the deck stays as it was."""
        provider = _Raising({"tt1": _refused(status), "tt2": _refused(status)})

        report = refresh_suggestions(store, _two_seeds(), [provider], now=_NOW, max_seeds=10)

        assert (report.asked, report.failed, report.stored) == (0, 1, 0)
        assert store.suggestions.outcomes()["trakt"] == SourceOutcomeRow("trakt", "refused", status, _NOW)

    def test_a_refusal_mixed_with_timeouts_is_a_refusal(self, store: ConcreteAcquireStore) -> None:
        """A timeout before a 403 does not turn the refusal into an outage."""
        provider = _Raising({"tt1": requests.exceptions.Timeout("read timed out"), "tt2": _refused(403)})

        refresh_suggestions(store, _two_seeds(), [provider], now=_NOW, max_seeds=10)

        assert store.suggestions.outcomes()["trakt"] == SourceOutcomeRow("trakt", "refused", 403, _NOW)

    @pytest.mark.parametrize(
        ("raised", "status"),
        [
            (_refused(429), 429),
            (_refused(503), 503),
            (requests.exceptions.Timeout("read timed out"), None),
            (CircuitOpenError("trakt", 60.0), None),
        ],
        ids=["429", "5xx", "timeout", "circuit"],
    )
    def test_a_source_that_never_answers_nor_refuses_is_unreachable(
        self, store: ConcreteAcquireStore, raised: Exception, status: int | None
    ) -> None:
        """A 429, a 5xx, a timeout or an open circuit is an outage, not a refusal: its last status kept."""
        provider = _Raising({"tt1": raised, "tt2": raised})

        refresh_suggestions(store, _two_seeds(), [provider], now=_NOW, max_seeds=10)

        assert store.suggestions.outcomes()["trakt"] == SourceOutcomeRow("trakt", "unreachable", status, _NOW)

    def test_an_answer_that_came_with_no_status_stores_none(self, store: ConcreteAcquireStore) -> None:
        """Trakt's « Expected JSON » ApiError carries status 0: no status came, so none is stored, never a 0."""
        no_status = ApiError(provider="trakt", http_status=0, message="Expected JSON")
        provider = _Raising({"tt1": no_status, "tt2": no_status})

        refresh_suggestions(store, _two_seeds(), [provider], now=_NOW, max_seeds=10)

        assert store.suggestions.outcomes()["trakt"] == SourceOutcomeRow("trakt", "unreachable", None, _NOW)

    def test_a_source_no_seed_could_be_asked_of_is_not_written(self, store: ConcreteAcquireStore) -> None:
        """No call, no outcome: the source stays never asked."""
        provider = _Raising({})

        refresh_suggestions(store, _FakeIndex([_item("show", "A", tvdb=1)]), [provider], now=_NOW, max_seeds=10)

        assert store.suggestions.outcomes() == {}

    def test_the_next_refresh_that_answers_replaces_a_refusal(self, store: ConcreteAcquireStore) -> None:
        """The refusal is the last refresh's, not a mark that stays: an answer takes its place."""
        provider = _Raising({"tt1": _refused(403), "tt2": _refused(403)})
        refresh_suggestions(store, _two_seeds(), [provider], now=_NOW, max_seeds=10)
        provider.raises = {}
        provider.answers = {"tt1": [_rec("x", "X")]}

        refresh_suggestions(store, _two_seeds(), [provider], now=_NOW + 1, max_seeds=10)

        assert store.suggestions.outcomes()["trakt"] == SourceOutcomeRow("trakt", "answered", None, _NOW + 1)

    def test_a_failed_write_of_the_outcome_neither_fails_the_run_nor_hides_its_counts(
        self, store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The outcome is lost and logged; the deck and the counts are the run's."""

        def broken(rows: object) -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(store.suggestions, "record_outcomes", broken)
        provider = _Raising({"tt2": _refused(403)}, answers={"tt1": [_rec("x", "X")]})

        with caplog.at_level("WARNING"):
            report = refresh_suggestions(store, _two_seeds(), [provider], now=_NOW, max_seeds=10)

        assert (report.asked, report.failed, report.stored) == (1, 1, 1)
        assert [r.provider_id for r in _deck(store)] == ["x"]
        assert "acquire.suggestions_refresh.outcome_write_failed" in caplog.text

    def test_every_source_reached_is_written_tmdb_included(self, store: ConcreteAcquireStore) -> None:
        """Trakt refuses, TMDB answers and feeds the deck: both outcomes are stored (rows 916, 924)."""
        index = _FakeIndex([_item("movie", "F", tmdb=1, imdb="tt1")])
        tmdb = _TmdbProvider(answers={"1": [_tmdb_rec("9", "Nine", MediaType.MOVIE)]})

        refresh_suggestions(store, index, [_Refusing(), tmdb], now=_NOW, max_seeds=10)

        assert store.suggestions.outcomes() == {
            "trakt": SourceOutcomeRow("trakt", "refused", 403, _NOW),
            "tmdb": SourceOutcomeRow("tmdb", "answered", None, _NOW),
        }
        assert [(r.provider, r.provider_id) for r in _deck(store)] == [("tmdb", "9")]

    def test_two_sources_failing_are_both_written_and_the_deck_stands(self, store: ConcreteAcquireStore) -> None:
        """Trakt refuses, TMDB is unreachable: both outcomes stored, the previous deck kept (rows 916, 924)."""
        index = _FakeIndex([_item("movie", "F", tmdb=1, imdb="tt1")])
        refresh_suggestions(
            store, index, [_Provider(answers={"tt1": [_rec("x", "X", MediaType.MOVIE)]})], now=_NOW, max_seeds=10
        )
        tmdb = _TmdbProvider()
        tmdb.failing = {"1"}
        later = _NOW + DEFAULT_MIN_INTERVAL_S + 1

        refresh_suggestions(store, index, [_Refusing(), tmdb], now=later, max_seeds=10)

        assert store.suggestions.outcomes() == {
            "trakt": SourceOutcomeRow("trakt", "refused", 403, later),
            "tmdb": SourceOutcomeRow("tmdb", "unreachable", None, later),
        }
        assert [r.provider_id for r in _deck(store)] == ["x"]

    def test_a_source_never_reached_keeps_its_last_outcome(self, store: ConcreteAcquireStore) -> None:
        """Trakt feeds the deck: TMDB, not asked, keeps the row of the last run that asked it."""
        index = _FakeIndex([_item("movie", "F", tmdb=1, imdb="tt1")])
        earlier = SourceOutcomeRow("tmdb", "refused", 401, _NOW - 1)
        store.suggestions.record_outcomes([earlier])

        refresh_suggestions(
            store, index, [_Provider(answers={"tt1": [_rec("x", "X")]}), _TmdbProvider()], now=_NOW, max_seeds=10
        )

        assert store.suggestions.outcomes() == {
            "trakt": SourceOutcomeRow("trakt", "answered", None, _NOW),
            "tmdb": earlier,
        }

    def test_the_outcomes_are_written_before_the_deck_is_replaced(
        self, store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The deck's write fails: the outcomes are already stored, the screens still learn how each source ended."""

        def broken(rows: object, *, asked_seeds: object) -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(store.suggestions, "replace_deck", broken)
        index = _FakeIndex([_item("movie", "F", tmdb=1, imdb="tt1")])
        tmdb = _TmdbProvider(answers={"1": [_tmdb_rec("9", "Nine", MediaType.MOVIE)]})

        with pytest.raises(sqlite3.OperationalError):
            refresh_suggestions(store, index, [_Refusing(), tmdb], now=_NOW, max_seeds=10)

        assert store.suggestions.outcomes() == {
            "trakt": SourceOutcomeRow("trakt", "refused", 403, _NOW),
            "tmdb": SourceOutcomeRow("tmdb", "answered", None, _NOW),
        }

    def test_a_source_answering_nothing_showable_after_a_refusal_leaves_the_deck_to_its_feeder(
        self, store: ConcreteAcquireStore
    ) -> None:
        """Trakt refuses, TMDB answers nothing to show: TMDB is « answered », the deck and its feeder stay Trakt's.

        The screens read the deck's feeder (``source()``), not « answered », to say where the suggestions come from.
        """
        index = _FakeIndex([_item("movie", "F", tmdb=1, imdb="tt1")])
        refresh_suggestions(
            store, index, [_Provider(answers={"tt1": [_rec("x", "X", MediaType.MOVIE)]})], now=_NOW, max_seeds=10
        )
        later = _NOW + DEFAULT_MIN_INTERVAL_S + 1

        refresh_suggestions(store, index, [_Refusing(), _TmdbProvider()], now=later, max_seeds=10)

        assert store.suggestions.outcomes() == {
            "trakt": SourceOutcomeRow("trakt", "refused", 403, later),
            "tmdb": SourceOutcomeRow("tmdb", "answered", None, later),
        }
        assert [(r.provider, r.provider_id) for r in _deck(store)] == [("trakt", "x")]
        assert store.suggestions.source() == "trakt"

    @responses.activate
    def test_trakt_refusing_the_key_through_the_real_transport_is_stored_refused(
        self, store: ConcreteAcquireStore
    ) -> None:
        """The real client over a fake HTTP answer: Trakt's 403 (an HTML page, not JSON) reaches the store as such."""
        responses.get("https://api.trakt.tv/shows/tt1/related", body="<html>Forbidden</html>", status=403)
        transport = HttpTransport(TraktClient.policy("made-up-key"), event_bus=EventBus())

        refresh_suggestions(
            store, _FakeIndex([_item("show", "A", imdb="tt1")]), [TraktClient(transport)], now=_NOW, max_seeds=10
        )

        assert store.suggestions.outcomes()["trakt"] == SourceOutcomeRow("trakt", "refused", 403, _NOW)


@pytest.fixture
def configured(tmp_path: Path, test_config) -> Path:
    """The test config pointed at tmp paths; returns the acquire db's path."""
    test_config.acquire.db_path = tmp_path / "acquire.db"
    test_config.indexer.db_path = tmp_path / "library.db"
    return tmp_path / "acquire.db"


def _invoke(
    provider: object,
    index: _FakeIndex,
    *args: str,
    test_config,
    recorded: list[str] | None = None,
    row_ended_by: list[BaseException] | None = None,
) -> object:
    """Run the command with a registry serving ``provider`` and the fake ``index``.

    ``recorded`` collects the command name the run's ``pipeline_run`` row is written under;
    ``row_ended_by`` collects what leaves the row's context (the real one closes the row ``error``
    on any exception, ``success`` on none).
    """
    registry = MagicMock()
    registry.providers_for.return_value = [provider]
    # NO TMDB TO READ THE CARDS: the command's figures, not TMDB's, are under test here.
    registry.get.side_effect = UnknownProviderError("tmdb")

    @contextmanager
    def fake_boundary(*_a, **_k):
        yield SimpleNamespace(provider_registry=registry, event_bus=EventBus())

    @contextmanager
    def fake_run_row(_config, name, *_a, **_k):
        if recorded is not None:
            recorded.append(name)
        try:
            yield MagicMock()
        except BaseException as exc:
            if row_ended_by is not None:
                row_ended_by.append(exc)
            raise

    with (
        patch(f"{_MODULE}.per_step_boundary", fake_boundary),
        patch(f"{_MODULE}.cli_run_row", fake_run_row),
        patch(f"{_MODULE}.LibraryIndex", return_value=index),
        patch("personalscraper.cli_helpers.get_settings"),
        patch("personalscraper.cli.load_config", return_value=test_config, create=True),
    ):
        return runner.invoke(app, ["acquisition-suggestions-refresh", *args])


class TestCommand:
    """The Typer command: help, report, politeness through the CLI."""

    def test_help_lists_max_and_force(self) -> None:
        """The command is registered, documents its two options, and its help comes through ``t()``."""
        result = runner.invoke(app, ["acquisition-suggestions-refresh", "--help"])
        assert result.exit_code == 0, result.output
        assert "--max" in result.output and "--force" in result.output and "--max-details" in result.output
        assert "cli_acquisition." not in result.output  # a missing catalogue key would print as itself

    def test_a_run_stores_the_deck_and_prints_the_report(self, configured: Path, test_config) -> None:
        """The report is one JSON line; the deck is in ``acquire.db``."""
        provider = _Provider(answers={"tt1": [_rec("x", "X")]})
        index = _FakeIndex([_item("show", "A", imdb="tt1")])

        result = _invoke(provider, index, "--max", "7", test_config=test_config)

        assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
        line = next(ln for ln in result.output.splitlines() if ln.startswith("{"))  # type: ignore[attr-defined]
        assert json.loads(line) == {
            "asked": 1,
            "failed": 0,
            "stored": 1,
            "remaining": 0,
            "fresh": False,
            "withdrawn": 0,
            "details_remaining": 0,
            "viewed_asked": 0,
            "viewed_failed": 0,
            "viewed_stored": 0,
            "viewed_remaining": 0,
            "synopses_stored": 0,
            "synopses_remaining": 0,
        }
        assert not test_config.indexer.db_path.exists()  # the library went through the index, never opened by SQL
        store = build_acquire_store(AcquireConfig(db_path=configured))
        try:
            assert [r.provider_id for r in _deck(store)] == ["x"]
        finally:
            store.close()

    def test_max_reaches_the_engine(self, configured: Path, test_config) -> None:
        """``--max 2`` over three seeds asks two and leaves one: the option is not ignored by the command."""
        provider = _Provider()
        index = _FakeIndex([_item("show", f"S{i}", imdb=f"tt{i}") for i in (1, 2, 3)])

        result = _invoke(provider, index, "--max", "2", test_config=test_config)

        assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
        line = next(ln for ln in result.output.splitlines() if ln.startswith("{"))  # type: ignore[attr-defined]
        summary = json.loads(line)
        assert (summary["asked"], summary["remaining"]) == (2, 1)
        assert len(provider.calls) == 2

    def test_a_second_run_inside_the_period_is_fresh(self, configured: Path, test_config) -> None:
        """The politeness gate holds through the CLI; ``--force`` lifts it."""
        provider = _Provider(answers={"tt1": [_rec("x", "X")]})
        index = _FakeIndex([_item("show", "A", imdb="tt1")])
        _invoke(provider, index, test_config=test_config)
        provider.calls.clear()

        again = _invoke(provider, index, test_config=test_config)
        forced = _invoke(provider, index, "--force", test_config=test_config)

        assert '"fresh": true' in again.output  # type: ignore[attr-defined]
        assert provider.calls == [("tt1", MediaType.TV)]
        assert forced.exit_code == 0  # type: ignore[attr-defined]

    def test_a_run_in_which_no_call_answered_exits_one_and_closes_its_row_in_error(
        self, configured: Path, test_config
    ) -> None:
        """A hand run of an all-refused refresh ends as the scheduler's does: code 1, the row closed ``error``.

        The job returns ``JobResult(1, …)`` when calls were made and none answered; the command must carry
        that code out from inside the row's context, or the row closes ``success`` and the shell reads 0.
        """
        provider = _Raising({"tt1": _refused(403), "tt2": _refused(403)})
        row_ended_by: list[BaseException] = []

        result = _invoke(provider, _two_seeds(), test_config=test_config, row_ended_by=row_ended_by)

        assert result.exit_code == 1, result.output  # type: ignore[attr-defined]
        line = next(ln for ln in result.output.splitlines() if ln.startswith("{"))  # type: ignore[attr-defined]
        # The counts are still printed; the first refusal stops the source (row 924), so one call failed.
        assert (json.loads(line)["asked"], json.loads(line)["failed"]) == (0, 1)
        assert [type(exc).__name__ for exc in row_ended_by] == ["Exit"]

    def test_a_run_in_which_a_call_answered_exits_zero(self, configured: Path, test_config) -> None:
        """One answer among refusals is a success: the code stays 0 and the row ends with no exception.

        The answer comes before the refusal: a refusal stops the source for the run (row 924).
        """
        provider = _Raising({"tt2": _refused(403)}, answers={"tt1": [_rec("x", "X")]})
        row_ended_by: list[BaseException] = []

        result = _invoke(provider, _two_seeds(), test_config=test_config, row_ended_by=row_ended_by)

        assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
        assert row_ended_by == []

    def test_a_defect_in_the_completion_closes_the_row_in_error(self, configured: Path, test_config) -> None:
        """A TMDB completion that raises a defect ends the run in error: the row closes on it, the shell reads non-0."""
        recommendation = Recommendation(
            provider="trakt",
            provider_id="slug",
            title="Original",
            year=2019,
            media_type=MediaType.TV,
            external_ids={"tmdb": "1", "tvdb": "70001"},
        )
        provider = _Provider(answers={"tt1": [recommendation]})
        cards = _Cards(raises={"1": TypeError("unexpected body")})
        row_ended_by: list[BaseException] = []

        with patch("personalscraper.app.jobs.suggestions.card_reader", return_value=cards):
            index = _FakeIndex([_item("show", "A", imdb="tt1")])
            result = _invoke(provider, index, test_config=test_config, row_ended_by=row_ended_by)

        assert result.exit_code != 0  # type: ignore[attr-defined]
        assert [type(exc).__name__ for exc in row_ended_by] == ["TypeError"]

    def test_unconfigured_databases_exit_one(self, test_config) -> None:
        """No ``acquire.db_path`` / ``indexer.db_path``: a message and exit 1, as the catalogue's."""
        test_config.acquire.db_path = None
        result = _invoke(_Provider(), _FakeIndex([]), test_config=test_config)
        assert result.exit_code == 1  # type: ignore[attr-defined]


def test_max_details_reaches_the_engine(configured: Path, test_config) -> None:
    """``--max-details 0`` spends no TMDB call: the option is passed through, its waiting cards said."""
    recommendation = Recommendation(
        provider="trakt",
        provider_id="slug",
        title="Original",
        year=2019,
        media_type=MediaType.TV,
        external_ids={"tmdb": "1", "tvdb": "70001"},
    )
    provider = _Provider(answers={"tt1": [recommendation]})
    index = _FakeIndex([_item("show", "A", imdb="tt1")])
    cards = _Cards()
    registry_get = patch("personalscraper.app.jobs.suggestions.card_reader", return_value=cards)

    with registry_get:
        result = _invoke(provider, index, "--max-details", "0", test_config=test_config)

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    line = next(ln for ln in result.output.splitlines() if ln.startswith("{"))  # type: ignore[attr-defined]
    assert json.loads(line)["details_remaining"] == 1
    assert cards.calls == []


def test_the_calls_the_cards_leave_fill_the_librarys_synopses(configured: Path, test_config) -> None:
    """One bound for both: the deck's card first, the library with the rest; a run on a fresh deck goes on with it."""
    provider = _Provider(answers={"tt1": [replace(_rec("x", "X"), external_ids={"tmdb": "9", "tvdb": "90"})]})
    index = _FakeIndex(
        [_item("show", "A", imdb="tt1", tvdb=1), _item("movie", "B", tmdb=2), _item("movie", "C", tmdb=3)]
    )
    asked: list[str] = []

    def answer(provider_id: str, _media_type: MediaType) -> str:
        asked.append(provider_id)
        return f"Synopsis {provider_id}"

    client = SimpleNamespace(get_synopsis=answer)
    figures = []
    for _ in range(2):
        with (
            patch("personalscraper.app.jobs.suggestions.card_reader", return_value=_Cards()),
            patch(
                "personalscraper.app.jobs.suggestions._synopsis_clients", return_value={"tvdb": client, "tmdb": client}
            ),
        ):
            result = _invoke(provider, index, "--max-details", "3", test_config=test_config)
        assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
        report = json.loads(next(ln for ln in result.output.splitlines() if ln.startswith("{")))  # type: ignore[attr-defined]
        figures.append((report["fresh"], report["synopses_stored"], report["synopses_remaining"]))

    assert figures == [(False, 2, 1), (True, 1, 0)]
    assert asked == ["1", "2", "3"]


def test_the_job_completes_the_deck_for_the_accounts_that_rejected(configured: Path, test_config) -> None:
    """The job hands the refresh what is popular and what each account rejected."""
    with (
        patch("personalscraper.app.jobs.suggestions.popular_titles", return_value="popular"),
        patch("personalscraper.app.jobs.suggestions._rejections", return_value=[{("tmdb", "1", "movie")}]),
        patch(
            "personalscraper.app.jobs.suggestions.refresh_suggestions", return_value=SuggestionsRefreshReport()
        ) as run,
    ):
        result = _invoke(_Provider(), _FakeIndex([]), test_config=test_config)

    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert run.call_args.kwargs["popular"] == "popular"
    assert run.call_args.kwargs["rejected"] == [{("tmdb", "1", "movie")}]


def test_a_card_whose_title_waits_has_the_job_asked_after_a_start(configured: Path, test_config) -> None:
    """Migration 056 leaves the shows to be read again: the job is asked at the start, not at 06:00.

    A card with no TMDB id is read by nobody: no start asks for it.
    """
    from personalscraper.app.jobs.suggestions import lacks_first_fill

    def row(provider_id: str, **ids: str) -> SuggestionRow:
        return SuggestionRow(
            provider="trakt",
            provider_id=provider_id,
            kind="show",
            title="Leave It to Beaver",
            year=1957,
            rating=None,
            poster=None,
            reason="similar_to_owned",
            seed_key="tmdb:603",
            refreshed_at=_NOW,
            external_ids=ids,
        )

    with patch("personalscraper.app.jobs.suggestions.held_titles", return_value=[]):
        store = build_acquire_store(AcquireConfig(db_path=Path(test_config.acquire.db_path)))
        try:
            store.suggestions.replace_deck([row("slug")])
            assert not lacks_first_fill(test_config)
            store.suggestions.replace_deck([row("slug", tmdb="1"), row("other")])
            assert lacks_first_fill(test_config)
            (waiting,) = [one for one in store.suggestions.undetailed() if one.external_ids]
            assert waiting.id is not None
            store.suggestions.set_details(
                waiting.id, title="Localized", poster=None, external_ids={"tmdb": "1"}, details_at=_NOW
            )
            assert not lacks_first_fill(test_config)
        finally:
            store.close()


class TestFollowRules:
    """The daily job matches the follow rules due, after the deck (torrent-mate#193)."""

    def test_no_rule_due_builds_nothing_and_reports_nothing(self, configured: Path, test_config) -> None:
        """An instance without a rule pays nothing for them."""
        with patch("personalscraper.app.composition.build_app_services") as build:
            result = _invoke(_Provider(), _FakeIndex([]), test_config=test_config)

        assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
        assert "rules_" not in result.output  # type: ignore[attr-defined]
        build.assert_not_called()

    def test_a_rule_due_is_matched_and_its_figures_reported(self, configured: Path, test_config) -> None:
        """The figures reach the report, and the services opened for it are closed."""
        store = build_acquire_store(AcquireConfig(db_path=configured))
        try:
            store.rules.add(follow_rule())
        finally:
            store.close()
        with patch("personalscraper.app.composition.build_app_services") as build:
            build.return_value.acquisition.rules.refresh.return_value = SimpleNamespace(
                matched=1, failed=0, requested=2, unread=3
            )
            result = _invoke(_Provider(), _FakeIndex([]), test_config=test_config)

        line = next(ln for ln in result.output.splitlines() if ln.startswith("{"))  # type: ignore[attr-defined]
        report = json.loads(line)
        assert (report["rules_matched"], report["rules_failed"], report["rules_requested"]) == (1, 0, 2)
        assert report["rules_unread"] == 3
        build.return_value.close.assert_called_once_with()
