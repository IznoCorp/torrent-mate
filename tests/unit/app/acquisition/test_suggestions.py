"""``Suggestions.read``: the deck a refresh stored, minus what the reader already holds (K3 P11c).

The deck is built over a real acquire store on ``tmp_path``; the library is a fake ownership
reader (no ``library.db`` is opened). Owned and followed are told by provider id, never by
title. The per-account rejection store has its own tests (``test_suggestion_rejections``): what is
tested here is how a read leaves out what the seam tells it, with a fake filter standing for it.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Literal

import pytest

from personalscraper.acquire.domain import FollowedSeries, SuggestionRow
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.suggestions import SuggestionKey, Suggestions
from personalscraper.app.errors import AppBadRequest, AppForbidden, RefusalCode
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import IndexUnavailable

_CEILING = InstanceCeiling(forbidden=frozenset(), read_only=False)


def _actor(
    account: str = "account-requester", rights: frozenset[Right] = frozenset({Right.ACQUISITION_REQUEST})
) -> Actor:
    """An actor of an account holding ``rights``."""
    return Actor(
        account_id=account,
        name=account,
        role_id="requester",
        role_kind=RoleKind.ORDINARY,
        role_rights=rights,
        ceiling=_CEILING,
    )


class _Library:
    """A fake ownership reader: the library holds the ids it is built with, live files only."""

    def __init__(
        self,
        *,
        movie_tmdb: Collection[int] = (),
        show_tmdb: Collection[int] = (),
        imdb: Collection[str] = (),
    ) -> None:
        self.movie_tmdb = set(movie_tmdb)
        self.show_tmdb = set(show_tmdb)
        self.imdb = set(imdb)
        self.closed = False

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Whether a film is held."""
        return media_ref.tmdb_id in self.movie_tmdb or media_ref.imdb_id in self.imdb

    def owned_pairs(self, media_ref: MediaRef) -> set[tuple[int, int]]:
        """One episode pair when the show is held."""
        return {(1, 1)} if media_ref.tmdb_id in self.show_tmdb or media_ref.imdb_id in self.imdb else set()

    def holds_show(self, media_ref: MediaRef) -> bool:
        """Whether a show is held."""
        return bool(self.owned_pairs(media_ref))

    def close(self) -> None:
        """Record the release."""
        self.closed = True


class _NoTitles:
    """A fake index reader that holds no row, so a reason names no title."""

    def holders(self, provider: str, provider_id: str, kind: str | None = None) -> list[object]:
        """No row bears any id."""
        return []

    def live_folders(self, item_ids: Sequence[int]) -> dict[int, set[str]]:
        """No row holds a file."""
        return {}


class _Rejections:
    """A fake rejection filter, per account: what an account rejected, by key."""

    def __init__(self, by_account: dict[str, set[SuggestionKey]]) -> None:
        self.by_account = by_account
        self.asked_by: list[str] = []

    def rejected(self, actor: Actor, keys: Sequence[SuggestionKey]) -> Collection[SuggestionKey]:
        """The keys among ``keys`` the actor's own account rejected."""
        self.asked_by.append(actor.account_id)
        return {k for k in keys if k in self.by_account.get(actor.account_id, set())}


def _row(provider: str, provider_id: str, kind: Literal["movie", "show"] = "show", **extra: object) -> SuggestionRow:
    """A deck row."""
    fields: dict[str, object] = {
        "provider": provider,
        "provider_id": provider_id,
        "kind": kind,
        "title": f"Title {provider_id}",
        "year": 2021,
        "rating": 8.1,
        "poster": "https://img/p.jpg",
        "reason": "similar_to_owned",
        "seed_key": "tmdb:603",
        "refreshed_at": 1_800_000_000,
    }
    fields.update(extra)
    return SuggestionRow(**fields)  # type: ignore[arg-type]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store the test seeds the deck and the follows in."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _service(
    tmp_path: Path,
    library: _Library | None = None,
    rejections: _Rejections | None = None,
    key: bytes = b"k" * 32,
    watchlist: Sequence[SuggestionRow] | None = None,
) -> tuple[Suggestions, _Library]:
    """The service over the test's acquire store path and a fake library."""
    held = library if library is not None else _Library()
    service = Suggestions(
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
        open_ownership=lambda: held,
        open_index=lambda: nullcontext(_NoTitles()),
        cursor_key=lambda: key,
        rejections=rejections if rejections is not None else _Rejections({}),
        owner=lambda: "account-owner",
        bus=EventBus(),
        watchlist=None if watchlist is None else lambda actor: watchlist,
    )
    return service, held


def _titles(page_items: Sequence[object]) -> list[str]:
    """The provider ids of a page, in order."""
    return [item.provider_id for item in page_items]  # type: ignore[attr-defined]


class TestRead:
    """What the deck shows its reader."""

    def test_an_empty_deck_is_an_empty_page(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """No refresh ever ran: nothing to show, nothing after."""
        service, _ = _service(tmp_path)
        page = service.read(_actor(), None)
        assert page.items == () and page.after is None

    def test_a_card_carries_the_rows_columns(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The reader sees the stored title, year, rating, poster, reason code and seed."""
        store.suggestions.replace_deck(
            [_row("tmdb", "42", "movie", reason="similar_to_followed", seed_key="tmdb:81189")]
        )
        store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=81189), title="Mine", added_at=1, kind="movie"))
        service, _ = _service(tmp_path)

        (card,) = service.read(_actor("account-owner"), None).items

        assert (card.provider, card.provider_id, card.kind, card.title, card.year) == (
            "tmdb",
            "42",
            "movie",
            "Title 42",
            2021,
        )
        assert (card.rating, card.poster, card.reason, card.seed_key) == (
            8.1,
            "https://img/p.jpg",
            "similar_to_followed",
            "tmdb:81189",
        )

    def test_the_library_is_released_after_a_read(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The ownership reader is opened for the call and closed with it."""
        store.suggestions.replace_deck([_row("tmdb", "1")])
        service, library = _service(tmp_path)
        service.read(_actor(), None)
        assert library.closed

    def test_an_owned_film_and_an_owned_show_are_excluded(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """By provider id: a film a live file holds, a show with any live episode file."""
        store.suggestions.replace_deck(
            [_row("tmdb", "603", "movie"), _row("tmdb", "1399"), _row("tmdb", "9999"), _row("tmdb", "9998", "movie")]
        )
        service, _ = _service(tmp_path, _Library(movie_tmdb={603}, show_tmdb={1399}))

        assert _titles(service.read(_actor(), None).items) == ["9999", "9998"]

    def test_an_imdb_id_from_a_slug_provider_is_matched_to_the_library(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Trakt answers an IMDb id (``tt…``) when it has no slug: it is the library's by that id."""
        store.suggestions.replace_deck([_row("trakt", "tt0903747"), _row("trakt", "tt0000001")])
        service, _ = _service(tmp_path, _Library(imdb={"tt0903747"}))

        assert _titles(service.read(_actor(), None).items) == ["tt0000001"]

    def test_an_id_the_library_cannot_be_asked_by_is_never_excluded(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """A Trakt slug or Trakt numeric id names no TVDB, TMDB or IMDb id: no title guess, it stays."""
        store.suggestions.replace_deck([_row("trakt", "breaking-bad"), _row("trakt", "1388")])
        service, _ = _service(tmp_path, _Library(movie_tmdb={1388}, show_tmdb={1388}, imdb={"breaking-bad"}))

        assert _titles(service.read(_actor(), None).items) == ["breaking-bad", "1388"]

    def test_a_trakt_card_is_excluded_by_the_ids_beside_its_slug(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Trakt's ``provider_id`` is a slug: the owned film and the followed show leave by their other ids."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=81189), title="Breaking Bad", added_at=1))
        store.suggestions.replace_deck(
            [
                _row("trakt", "inception-2010", "movie", external_ids={"imdb": "tt1375666", "tmdb": "27205"}),
                _row("trakt", "breaking-bad", external_ids={"imdb": "tt0903747", "tvdb": "81189"}),
                _row("trakt", "the-wire", external_ids={"imdb": "tt0306414", "tvdb": "79126"}),
                _row("trakt", "no-ids"),
            ]
        )
        service, _ = _service(tmp_path, _Library(movie_tmdb={27205}))

        assert _titles(service.read(_actor("account-owner"), None).items) == ["the-wire", "no-ids"]

    def test_a_followed_show_and_a_followed_film_are_excluded(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """A standing follow of the reader's holds the id: by TVDB for a show, by TMDB for a film."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=81189), title="Breaking Bad", added_at=1))
        store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=27205), title="Inception", added_at=1, kind="movie"))
        store.suggestions.replace_deck(
            [_row("tvdb", "81189"), _row("tmdb", "27205", "movie"), _row("tmdb", "27205"), _row("tvdb", "5")]
        )
        service, _ = _service(tmp_path)

        # The show row of TMDB 27205 is another medium than the followed film of that number.
        assert _titles(service.read(_actor("account-owner"), None).items) == ["27205", "5"]

    def test_a_follow_that_is_not_the_readers_own_leaves_the_title_suggested(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Another account's follow hides nothing, total included: the title is offered to be followed too."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=81189), title="Breaking Bad", added_at=1))
        store.suggestions.replace_deck([_row("tvdb", "81189"), _row("tvdb", "5")])
        service, _ = _service(tmp_path)

        page = service.read(_actor(), None)
        assert _titles(page.items) == ["81189", "5"]
        assert page.totals is not None and page.totals["show"] == 2
        everyone = _actor("account-admin", frozenset({Right.ACQUISITION_REQUEST, Right.ACQUISITION_SEE_OTHERS}))
        assert _titles(service.read(everyone, None).items) == ["81189", "5"]

    def test_a_removed_follow_and_a_request_row_do_not_exclude(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Only a standing follow does: a removed one and a one-off request leave the title suggested."""
        removed = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title="Removed", added_at=1))
        request = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=2), title="Request", added_at=1))
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=3), title="Paused", added_at=1))
        conn = store._ensure_open()
        conn.execute("UPDATE followed_series SET removed_at = 777 WHERE id = ?", (removed,))
        conn.execute("UPDATE followed_series SET scope = 'request' WHERE id = ?", (request,))
        store.follow.set_active(3, False)
        store.suggestions.replace_deck([_row("tvdb", "1"), _row("tvdb", "2"), _row("tvdb", "3")])
        service, _ = _service(tmp_path)

        assert _titles(service.read(_actor("account-owner"), None).items) == ["1", "2"]


class TestTotals:
    """What there is to discover, by kind, beside the first page (row 939)."""

    def test_the_first_page_counts_the_whole_deck_left_to_discover_by_kind(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Not the page's cards: every row of the deck the reader neither owns, follows nor rejected."""
        store.suggestions.replace_deck(
            [_row("tmdb", str(i), "movie") for i in range(30)] + [_row("tmdb", str(100 + i)) for i in range(7)]
        )
        rejections = _Rejections({"account-requester": {("tmdb", "100", "show")}})
        service, _ = _service(tmp_path, _Library(movie_tmdb={0, 1}), rejections=rejections)

        page = service.read(_actor(), None, limit=5)

        assert len(page.items) == 5
        assert page.totals == {"movie": 28, "show": 6}

    def test_the_totals_are_what_paging_to_the_end_serves(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Same filters as the cards, by kind: owned, followed and rejected rows left out of both alike."""
        store.suggestions.replace_deck([_row("tmdb", str(i), "movie" if i % 3 else "show") for i in range(130)])
        store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=4), title="Followed", added_at=1, kind="movie"))
        rejections = _Rejections({"account-owner": {("tmdb", "9", "show"), ("tmdb", "10", "movie")}})
        service, _ = _service(tmp_path, _Library(movie_tmdb={1, 2}, show_tmdb={3}), rejections=rejections)
        reader = _actor("account-owner")

        page = service.read(reader, None, limit=7)
        served = list(page.items)
        while page.after is not None:
            page = service.read(reader, page.after, limit=7)
            served.extend(page.items)

        first = service.read(reader, None, limit=7)
        assert first.totals == {
            "movie": sum(1 for card in served if card.kind == "movie"),
            "show": sum(1 for card in served if card.kind == "show"),
        }
        assert sum(first.totals.values()) == 130 - 6

    def test_a_first_page_asks_the_rejections_once(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Its cards and its totals read the same rejections: one ask, not two that could disagree."""
        store.suggestions.replace_deck([_row("tmdb", str(i)) for i in range(130)])
        rejections = _Rejections({})
        service, _ = _service(tmp_path, rejections=rejections)

        service.read(_actor(), None, limit=5)

        assert rejections.asked_by == ["account-requester"]

    def test_a_later_page_carries_no_totals(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The first page's totals stand for the reading; a later one would count the rejections made since twice."""
        store.suggestions.replace_deck([_row("tmdb", str(i)) for i in range(6)])
        service, _ = _service(tmp_path)
        first = service.read(_actor(), None, limit=3)

        assert service.read(_actor(), first.after, limit=3).totals is None

    def test_a_deck_holding_both_sources_rows_is_counted_whole_once(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Rows 939 and 924: every row is counted once, whichever source gave it, never the feeder's alone.

        Trakt's rows (slugs, the ids beside) and TMDB's alternate, films and shows; an owned Trakt film leaves by its
        ids, a rejected TMDB show by its key. The totals are what paging to the end serves.
        """
        rows: list[SuggestionRow] = []
        for i in range(30):
            kind: Literal["movie", "show"] = "movie" if i % 2 else "show"
            rows.append(_row("trakt", f"slug-{i}", kind, external_ids={"tmdb": str(500 + i)}))
            rows.append(_row("tmdb", str(i), kind))
        store.suggestions.replace_deck(rows)
        rejections = _Rejections({"account-requester": {("tmdb", "0", "show")}})
        service, _ = _service(tmp_path, _Library(movie_tmdb={501}), rejections=rejections)

        page = service.read(_actor(), None, limit=7)
        served = list(page.items)
        while page.after is not None:
            page = service.read(_actor(), page.after, limit=7)
            served.extend(page.items)

        first = service.read(_actor(), None, limit=7)
        assert first.totals == {"movie": 29, "show": 29}
        assert first.totals == {
            "movie": sum(1 for card in served if card.kind == "movie"),
            "show": sum(1 for card in served if card.kind == "show"),
        }

    def test_an_empty_deck_counts_nothing(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """No refresh ever ran: both kinds at zero."""
        service, _ = _service(tmp_path)

        assert service.read(_actor(), None).totals == {"movie": 0, "show": 0}


class TestRejectionSeam:
    """The seam the rejection store plugs into once O-9 is ruled."""

    def test_without_a_filter_nothing_is_rejected(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """No rejection store wired: owned and followed are the only exclusions."""
        store.suggestions.replace_deck([_row("tmdb", "1"), _row("tmdb", "2")])
        service, _ = _service(tmp_path)
        assert _titles(service.read(_actor(), None).items) == ["1", "2"]

    def test_what_the_filter_names_is_excluded_for_its_reader_only(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """The filter is asked with the reader's actor: another account's rejection leaves the title in."""
        store.suggestions.replace_deck([_row("tmdb", "1"), _row("tmdb", "2", "movie"), _row("tmdb", "3")])
        rejections = _Rejections(
            {
                "account-requester": {("tmdb", "1", "show")},
                "account-other": {("tmdb", "3", "show"), ("tmdb", "2", "movie")},
            }
        )
        service, _ = _service(tmp_path, rejections=rejections)

        assert _titles(service.read(_actor("account-requester"), None).items) == ["2", "3"]
        assert _titles(service.read(_actor("account-other"), None).items) == ["1"]
        assert rejections.asked_by == ["account-requester", "account-other"]

    def test_a_rejected_title_does_not_cost_the_page_a_row(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The page is filled from the rows that survive, not cut from the deck then thinned."""
        store.suggestions.replace_deck([_row("tmdb", str(i)) for i in range(6)])
        rejections = _Rejections({"account-requester": {("tmdb", "0", "show"), ("tmdb", "1", "show")}})
        service, _ = _service(tmp_path, rejections=rejections)

        assert _titles(service.read(_actor(), None, limit=3).items) == ["2", "3", "4"]


class TestPaging:
    """The deck is read a page at a time, continued by ``after``."""

    def test_after_continues_the_deck_without_overlap_to_its_end(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Pages of 2 over 5 titles: 2, 2, 1, and the last page names no continuation."""
        store.suggestions.replace_deck([_row("tmdb", str(i)) for i in range(5)])
        service, _ = _service(tmp_path)

        first = service.read(_actor(), None, limit=2)
        second = service.read(_actor(), first.after, limit=2)
        third = service.read(_actor(), second.after, limit=2)

        assert (_titles(first.items), _titles(second.items), _titles(third.items)) == (["0", "1"], ["2", "3"], ["4"])
        assert first.after is not None and second.after is not None
        assert third.after is None

    def test_a_page_skips_owned_titles_and_still_fills(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Owned rows between two kept ones do not shorten the page nor break the cursor."""
        store.suggestions.replace_deck([_row("tmdb", str(i)) for i in range(6)])
        service, _ = _service(tmp_path, _Library(show_tmdb={1, 2}))

        first = service.read(_actor(), None, limit=2)
        second = service.read(_actor(), first.after, limit=2)

        assert (_titles(first.items), _titles(second.items)) == (["0", "3"], ["4", "5"])

    def test_a_card_names_the_cursor_that_continues_after_it(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """``after`` is the cursor of the page's last card, so a client may continue from any card."""
        store.suggestions.replace_deck([_row("tmdb", str(i)) for i in range(3)])
        service, _ = _service(tmp_path)

        page = service.read(_actor(), None, limit=2)
        from_the_first_card = service.read(_actor(), page.items[0].cursor, limit=5)

        assert page.after == page.items[-1].cursor
        assert _titles(from_the_first_card.items) == ["1", "2"]

    def test_a_cursor_from_an_older_deck_restarts_the_new_one(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """A refresh between two pages never makes the reader skip a title of the new deck."""
        store.suggestions.replace_deck([_row("tmdb", "old1"), _row("tmdb", "old2")])
        service, _ = _service(tmp_path)
        stale = service.read(_actor(), None, limit=1).after
        store.suggestions.replace_deck([_row("tmdb", "new1"), _row("tmdb", "new2")])

        assert _titles(service.read(_actor(), stale).items) == ["new1", "new2"]

    def test_a_cursor_is_read_under_the_key_it_was_issued_under_and_no_other(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Another service holding the same key (a restart) continues the deck; one holding another refuses."""
        store.suggestions.replace_deck([_row("tmdb", str(i)) for i in range(3)])
        cursor = _service(tmp_path)[0].read(_actor(), None, limit=1).after

        assert _titles(_service(tmp_path)[0].read(_actor(), cursor).items) == ["1", "2"]
        with pytest.raises(AppBadRequest):
            _service(tmp_path, key=b"o" * 32)[0].read(_actor(), cursor)

    @pytest.mark.parametrize("after", ["", "abc", "-1", "1.5"])
    def test_a_cursor_that_is_not_one_is_a_bad_request(
        self, store: ConcreteAcquireStore, tmp_path: Path, after: str
    ) -> None:
        """The deck's cursors are what ``read`` gave: anything else is refused, not guessed."""
        service, _ = _service(tmp_path)
        with pytest.raises(AppBadRequest) as refusal:
            service.read(_actor(), after)
        assert refusal.value.code == RefusalCode.REQUEST_INVALID


class TestAuthorisation:
    """``readSuggestions`` asks the right to request."""

    def test_an_actor_without_the_right_is_refused_before_anything_is_read(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """No acquisition right, no deck."""
        store.suggestions.replace_deck([_row("tmdb", "1")])
        service, library = _service(tmp_path)

        with pytest.raises(AppForbidden):
            service.read(_actor(rights=frozenset()), None)
        assert not library.closed


class TestRefresh:
    """How often the deck is rebuilt, as its schedule says it."""

    @pytest.mark.parametrize("cron", ["0 6 * * *", None])
    def test_the_first_page_alone_tells_the_schedule(
        self, store: ConcreteAcquireStore, tmp_path: Path, cron: str | None
    ) -> None:
        """Read at each call; ``None`` says nothing rebuilds it by itself, which is told too."""
        store.suggestions.replace_deck([_row("tmdb", str(i)) for i in range(6)])
        service = Suggestions(
            open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
            open_ownership=_Library,
            open_index=lambda: nullcontext(_NoTitles()),
            cursor_key=lambda: b"k" * 32,
            rejections=_Rejections({}),
            owner=lambda: "account-owner",
            bus=EventBus(),
            refresh_cron=lambda: cron,
        )

        first = service.read(_actor(), None, limit=5)
        second = service.read(_actor(), first.after, limit=5)

        assert (first.refresh_told, first.refresh_cron) == (True, cron)
        assert (second.refresh_told, second.refresh_cron) == (False, None)

    def test_a_service_not_told_the_schedule_says_nothing_of_it(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Unknown is not « never »."""
        store.suggestions.replace_deck([_row("tmdb", "1")])
        assert _service(tmp_path)[0].read(_actor(), None).refresh_told is False


def _unreadable() -> list[object]:
    """A library whose index cannot be read."""
    raise IndexUnavailable("no index")


class TestNothingToResemble:
    """An empty deck says when nothing is held nor followed: no refresh can fill it."""

    @pytest.mark.parametrize(
        ("held", "follows", "cards", "told"),
        [
            (list, (), 0, True),
            (lambda: ["a film"], (), 0, False),
            (list, (True,), 0, False),
            (list, (False,), 0, False),
            (_unreadable, (), 0, False),
            (list, (), 1, False),
        ],
        ids=["empty", "a title held", "a follow", "a paused follow", "unreadable library", "a card left"],
    )
    def test_it_is_told_only_when_both_are_empty(
        self,
        store: ConcreteAcquireStore,
        tmp_path: Path,
        held: Callable[[], Collection[object]],
        follows: tuple[bool, ...],
        cards: int,
        told: bool,
    ) -> None:
        """A paused follow is still followed, and an unreadable library proves nothing."""
        for active in follows:
            follow = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title="Show", added_at=1))
            store.follow.set_active(follow, active)
        store.suggestions.replace_deck([_row("tmdb", str(number)) for number in range(cards)])
        service = Suggestions(
            open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
            open_ownership=_Library,
            open_index=lambda: nullcontext(_NoTitles()),
            cursor_key=lambda: b"k" * 32,
            rejections=_Rejections({}),
            owner=lambda: "account-owner",
            bus=EventBus(),
            held=held,
        )

        assert service.read(_actor("account-owner"), None).nothing_to_resemble is told

    @pytest.mark.parametrize("cards", [0, 1], ids=["no deck", "a deck of their cards"])
    def test_what_another_account_follows_changes_nothing_of_what_a_reader_is_told(
        self, store: ConcreteAcquireStore, tmp_path: Path, cards: int
    ) -> None:
        """A reader who follows nothing, over an empty library, is told why whatever the others follow."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title="Theirs", added_at=1))
        store.suggestions.replace_deck(
            [_row("tmdb", "7", reason="similar_to_followed", seed_key="tvdb:1") for _ in range(cards)]
        )
        service = Suggestions(
            open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
            open_ownership=_Library,
            open_index=lambda: nullcontext(_NoTitles()),
            cursor_key=lambda: b"k" * 32,
            rejections=_Rejections({}),
            owner=lambda: "account-owner",
            bus=EventBus(),
            held=list,
        )

        page = service.read(_actor(), None)

        assert (page.items, page.nothing_to_resemble) == ((), True)

    @pytest.mark.parametrize("rejected", [False, True], ids=["the other kind asked", "every card rejected"])
    def test_a_deck_that_draws_on_what_is_popular_is_no_empty_one(
        self, store: ConcreteAcquireStore, tmp_path: Path, rejected: bool
    ) -> None:
        """Over an empty library, a card kept from view for its own reason leaves the deck what it is."""
        store.suggestions.replace_deck([_row("tmdb", "7", reason="popular_now")])
        account = _actor().account_id
        service = Suggestions(
            open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
            open_ownership=_Library,
            open_index=lambda: nullcontext(_NoTitles()),
            cursor_key=lambda: b"k" * 32,
            rejections=_Rejections({account: {("tmdb", "7", "show")}} if rejected else {}),
            owner=lambda: "account-owner",
            bus=EventBus(),
            held=list,
        )

        page = service.read(_actor(), None, kind=None if rejected else "movie")

        assert (page.items, page.nothing_to_resemble) == ((), False)


def _walk(service: Suggestions, limit: int, **asked: object) -> list[str]:
    """Every card's provider id, page after page."""
    page = service.read(_actor(), None, limit=limit, **asked)  # type: ignore[arg-type]
    served = _titles(page.items)
    while page.after is not None:
        page = service.read(_actor(), page.after, limit=limit, **asked)  # type: ignore[arg-type]
        served += _titles(page.items)
    return served


class TestFilmsAndShows:
    """Neither kind is buried under the other, and either may be read alone (2027-01-01)."""

    def test_films_and_shows_take_turns_while_both_are_left(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The deck's first card leads; what is left of one kind ends the deck."""
        store.suggestions.replace_deck(
            [_row("tmdb", f"s{n}") for n in range(4)] + [_row("tmdb", f"f{n}", "movie") for n in range(2)]
        )
        service, _ = _service(tmp_path)

        assert _titles(service.read(_actor(), None).items) == ["s0", "f0", "s1", "f1", "s2", "s3"]

    @pytest.mark.parametrize("limit", [1, 2, 3, 4])
    def test_paging_serves_the_same_order_once_each(
        self, store: ConcreteAcquireStore, tmp_path: Path, limit: int
    ) -> None:
        """Whatever the page's size, the cursor keeps each kind's place and whose turn it is."""
        store.suggestions.replace_deck(
            [_row("tmdb", f"s{n}") for n in range(4)] + [_row("tmdb", f"f{n}", "movie") for n in range(2)]
        )
        service, _ = _service(tmp_path)

        assert _walk(service, limit) == ["s0", "f0", "s1", "f1", "s2", "s3"]

    def test_a_card_rejected_between_two_pages_moves_no_other(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """A place is a card's own key, not a count."""
        store.suggestions.replace_deck(
            [_row("tmdb", "s0"), _row("tmdb", "s1"), _row("tmdb", "f0", "movie"), _row("tmdb", "f1", "movie")]
        )
        rejections = _Rejections({})
        service, _ = _service(tmp_path, rejections=rejections)
        first = service.read(_actor(), None, limit=2)
        rejections.by_account["account-requester"] = {("tmdb", "s0", "show")}

        assert _titles(service.read(_actor(), first.after, limit=2).items) == ["s1", "f1"]

    def test_the_popular_ones_of_a_kind_come_after_its_personal_ones(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """A popular card stored earlier never passes a personal one of its kind, and names no title."""
        store.suggestions.replace_deck(
            [
                _row("tmdb", "p0", "movie", reason="popular_now", seed_key="popular"),
                _row("tmdb", "s0"),
                _row("tmdb", "f0", "movie"),
                _row("tmdb", "s1"),
            ]
        )
        service, _ = _service(tmp_path)

        cards = service.read(_actor(), None).items

        assert _titles(cards) == ["s0", "f0", "s1", "p0"]
        assert (cards[-1].reason, cards[-1].reason_titles) == ("popular_now", ())
        assert _walk(service, 1) == _titles(cards)

    @pytest.mark.parametrize(("kind", "served"), [("movie", ["f0", "f1"]), ("show", ["s0", "s1"])])
    def test_one_kind_is_read_alone_and_the_totals_still_count_both(
        self, store: ConcreteAcquireStore, tmp_path: Path, kind: str, served: list[str]
    ) -> None:
        """The server filters the deck, page after page; what there is to discover is counted whole."""
        store.suggestions.replace_deck(
            [_row("tmdb", "s0"), _row("tmdb", "f0", "movie"), _row("tmdb", "s1"), _row("tmdb", "f1", "movie")]
        )
        service, _ = _service(tmp_path)

        page = service.read(_actor(), None, limit=1, kind=kind)  # type: ignore[arg-type]

        assert _walk(service, 1, kind=kind) == served
        assert page.totals == {"movie": 2, "show": 2}

    def test_a_kind_with_nothing_left_is_an_empty_page(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """No film in the deck: the films' page is empty and final."""
        store.suggestions.replace_deck([_row("tmdb", "s0")])
        service, _ = _service(tmp_path)

        page = service.read(_actor(), None, kind="movie")

        assert (page.items, page.after) == ((), None)


def _six(store: ConcreteAcquireStore) -> None:
    """Three shows then three films."""
    store.suggestions.replace_deck(
        [_row("tmdb", f"s{n}") for n in range(3)] + [_row("tmdb", f"f{n}", "movie") for n in range(3)]
    )


class TestOtherSuggestions:
    """A reader's own gesture puts what was shown behind what was not (2027-01-01)."""

    def test_what_was_shown_goes_behind_what_was_not(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Each kind's unseen first, then the seen; nothing is rejected."""
        _six(store)
        service, _ = _service(tmp_path)

        restarted = service.show_others(_actor(), ["show:tmdb:s0", "movie:tmdb:f0"], None)

        assert restarted is False
        assert _walk(service, 2) == ["s1", "f1", "s2", "f2", "s0", "f0"]
        assert service.read(_actor(), None).totals == {"movie": 3, "show": 3}

    def test_a_seen_card_never_stands_before_an_unseen_one_of_the_other_kind(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """The shows all shown: the films not shown come first, then the turns go on."""
        _six(store)
        service, _ = _service(tmp_path)

        service.show_others(_actor(), [f"show:tmdb:s{n}" for n in range(3)], None)

        assert _walk(service, 2) == ["f0", "f1", "f2", "s0", "s1", "s2"]

    def test_the_longest_unseen_comes_back_first(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Among the seen, the hand shown longest ago leads."""
        store.suggestions.replace_deck([_row("tmdb", f"s{n}") for n in range(4)])
        service, _ = _service(tmp_path)

        service.show_others(_actor(), ["show:tmdb:s2"], None)
        service.show_others(_actor(), ["show:tmdb:s0"], None)

        assert _titles(service.read(_actor(), None).items) == ["s1", "s3", "s2", "s0"]

    def test_it_is_the_accounts_own(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Another account's deck keeps its order."""
        _six(store)
        service, _ = _service(tmp_path)

        service.show_others(_actor("account-a"), ["show:tmdb:s0"], None)

        assert _titles(service.read(_actor("account-b"), None).items)[0] == "s0"

    def test_a_personal_card_seen_goes_behind_a_popular_one_not_seen(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Within what is new, personal before popular; all of it before what was seen."""
        store.suggestions.replace_deck(
            [_row("tmdb", "s0"), _row("tmdb", "p0", reason="popular_now", seed_key="popular"), _row("tmdb", "s1")]
        )
        service, _ = _service(tmp_path)

        service.show_others(_actor(), ["show:tmdb:s0"], None)

        assert _titles(service.read(_actor(), None).items) == ["s1", "p0", "s0"]

    def test_a_deck_seen_whole_starts_again_and_says_so_once(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The marks are forgotten, so the next gesture is an ordinary one."""
        store.suggestions.replace_deck([_row("tmdb", "s0"), _row("tmdb", "s1")])
        service, _ = _service(tmp_path)

        assert service.show_others(_actor(), ["show:tmdb:s0"], None) is False
        assert service.show_others(_actor(), ["show:tmdb:s1"], None) is True
        assert _titles(service.read(_actor(), None).items) == ["s0", "s1"]
        assert service.show_others(_actor(), ["show:tmdb:s0"], None) is False

    def test_a_filtered_reading_starts_its_own_kind_again(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The films seen whole start again; the shows' marks stay."""
        _six(store)
        service, _ = _service(tmp_path)
        service.show_others(_actor(), ["show:tmdb:s0"], None)

        restarted = service.show_others(_actor(), [f"movie:tmdb:f{n}" for n in range(3)], "movie")

        assert restarted is True
        assert _titles(service.read(_actor(), None, kind="show").items) == ["s1", "s2", "s0"]
        assert _titles(service.read(_actor(), None, kind="movie").items) == ["f0", "f1", "f2"]

    def test_the_marks_outlive_a_rebuilt_deck(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A title seen is the same title in the next deck."""
        _six(store)
        service, _ = _service(tmp_path)
        service.show_others(_actor(), ["show:tmdb:s0"], None)

        _six(store)

        assert _titles(service.read(_actor(), None, kind="show").items) == ["s1", "s2", "s0"]

    def test_an_id_that_is_none_is_refused(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Only a card's handle is marked."""
        service, _ = _service(tmp_path)

        with pytest.raises(AppBadRequest):
            service.show_others(_actor(), ["nothing"], None)

    def test_an_actor_without_the_right_marks_nothing(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The same right as reading the deck."""
        service, _ = _service(tmp_path)

        with pytest.raises(AppForbidden):
            service.show_others(_actor(rights=frozenset()), [], None)


class TestPlexList:
    """What the reader put aside on Plex is a list of its own, and no suggestion (operator, 2027-01-01)."""

    def test_the_suggestions_leave_it_out(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Neither its titles nor the deck's card of one of them, under any id; the count says it apart."""
        watched = [replace(_row("tmdb", "w1"), id=1), replace(_row("tmdb", "7"), id=2)]
        store.suggestions.replace_deck([_row("tmdb", "d0"), _row("trakt", "seven", external_ids={"tmdb": "7"})])
        service, _ = _service(tmp_path, watchlist=watched)

        page = service.read(_actor(), None)

        assert _titles(page.items) == ["d0"]
        assert page.totals == {"movie": 0, "show": 1}
        assert page.plex_total == 2

    @pytest.mark.parametrize("limit", [1, 2, 20])
    def test_it_is_read_alone_in_its_order_what_stands_last(
        self, store: ConcreteAcquireStore, tmp_path: Path, limit: int
    ) -> None:
        """Page after page, each title once; one the library holds is said so, behind the others."""
        watched = [replace(_row("tmdb", str(n)), id=n) for n in range(1, 6)]
        store.suggestions.replace_deck([_row("tmdb", "99")])
        rejections = _Rejections({"account-requester": {("tmdb", "4", "show")}})
        service, _ = _service(tmp_path, _Library(show_tmdb={2}), rejections, watchlist=watched)

        assert _walk(service, limit, apart="plex") == ["1", "3", "5", "2"]
        first = service.read(_actor(), None, limit=limit, apart="plex")
        assert (first.plex_total, first.totals) == (4, {"movie": 0, "show": 1})
        assert service.read(_actor(), None, apart="plex").items[-1].standing == "held"

    def test_a_reader_with_no_list_reads_none(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Nothing, and never the deck in its place."""
        store.suggestions.replace_deck([_row("tmdb", "99")])
        service, _ = _service(tmp_path, watchlist=[])

        page = service.read(_actor(), None, apart="plex")

        assert (page.items, page.after, page.plex_total) == ((), None, 0)


class TestOwnTaste:
    """A suggestion is drawn from the library, or from the reader's own follows (operator, 2027-01-01)."""

    def test_what_another_account_follows_suggests_nothing(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Its reader sees the card and why; the other sees neither it nor a figure of it."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=81189), title="Theirs", added_at=1))
        store.suggestions.replace_deck(
            [_row("tmdb", "f", reason="similar_to_followed", seed_key="tvdb:81189"), _row("tmdb", "o")]
        )
        service, _ = _service(tmp_path)

        assert _titles(service.read(_actor("account-owner"), None).items) == ["f", "o"]
        other = service.read(_actor("account-other"), None)
        assert _titles(other.items) == ["o"]
        assert other.totals == {"movie": 0, "show": 1}

    def test_a_card_the_library_brings_too_is_kept_under_the_library(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """One seed another account's, the other held by the library: the reason is the second."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=1), title="Theirs", added_at=1))
        store.suggestions.replace_deck(
            [_row("tmdb", "f", reason="similar_to_followed", seed_key="tmdb:1", also_seeds=("tmdb:2",))]
        )
        service, _ = _service(tmp_path, _Library(show_tmdb={2}))

        (card,) = service.read(_actor("account-other"), None).items

        assert (card.reason, card.seed_key) == ("similar_to_owned", "tmdb:2")

    def test_a_held_title_another_account_follows_still_suggests_to_all(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """The seed bears the follow's first id, the library the other one: what it holds is shared."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1, tmdb_id=2), title="Theirs", added_at=1))
        store.suggestions.replace_deck([_row("tmdb", "f", reason="similar_to_followed", seed_key="tvdb:1")])
        service, _ = _service(tmp_path, _Library(show_tmdb={2}))

        (card,) = service.read(_actor("account-other"), None).items

        assert card.reason == "similar_to_owned"
