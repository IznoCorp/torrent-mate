"""Suggestions drawn from what each account watched on Plex (2027-01-02): three accounts, each its own.

Real ``app.db`` and ``acquire.db``, a fake recommender; nothing reaches the network. Ids and titles are invented.
``mine`` and ``other`` are linked to a Plex person; ``plain`` signs in with a password.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.viewed_seeds import SeedWeight
from personalscraper.acquire.viewed_suggestions import (
    REASK_S,
    VIEWED_PER_RUN,
    ViewedReport,
    ViewedSeed,
    refresh_viewed,
)
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.app.accounts.model import PlexLink
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.rejection_repository import AccountRejections
from personalscraper.app.acquisition.suggestions import SuggestionPage, Suggestions
from personalscraper.app.acquisition.viewed_titles import seen_titles, viewed_seeds, watched_by_accounts
from personalscraper.app.errors import AppNotFound
from personalscraper.app.playback.history import OWNER_ACCOUNT, OWNER_SHOWS_SETTING
from personalscraper.app.playback.model import Circle
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests.commands.test_suggestions_refresh import _Provider, _rec
from tests.unit.app.acquisition.test_suggestions import _actor, _Library, _NoTitles, _row

_NOW = 1_800_000_000
_DAY = 86400
_MINE, _OTHER, _PLAIN = "account-mine", "account-other", "account-plain"


@pytest.fixture
def app_store(tmp_path: Path) -> Iterator[AppStore]:
    """Three accounts; the first two linked to their Plex person."""
    store = AppStore(tmp_path / "app.db")
    try:
        role = store.roles.roles()[0].id
        for account in (_MINE, _OTHER, _PLAIN):
            store._ensure_open().execute(
                "INSERT INTO account (id, name, email, avatar, role_id, created_at, updated_at, language)"
                " VALUES (?, ?, ?, '', ?, 0, 0, 'fr')",
                (account, account, f"{account}@example.org", role),
            )
        for plex_id, account in ((11, _MINE), (22, _OTHER)):
            store.accounts.upsert_plex_link(
                PlexLink(account, plex_id, str(plex_id), account, "shared", None, None, 0, 0)
            )
            store.playback.put_person(plex_id, plex_id=plex_id, name=account, circle=Circle.FRIEND, now=0)
        yield store
    finally:
        store.close()


@pytest.fixture
def acquire(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """The acquire store, with a shared deck of one card the library's title brought."""
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    store.suggestions.replace_deck([_row("tmdb", "900", "movie", title="Shared", seed_key="tmdb:300")])
    try:
        yield store
    finally:
        store.close()


def _person(app_store: AppStore, account: str) -> int:
    """The test's person."""
    plex_id = {_MINE: 11, _OTHER: 22}[account]
    return app_store.playback.person_of(plex_id, name=account, now=0)


def _watch(
    app_store: AppStore,
    account: str,
    tmdb: int,
    *,
    at: float = _NOW - 100 * _DAY,
    kind: str = "movie",
    episode: int | None = None,
    **extra: object,
) -> None:
    """One viewing of a film, or of an episode of a show."""
    values: dict[str, object] = {
        "person_id": _person(app_store, account),
        "source": "plex",
        "kind": "movie" if kind == "movie" else "episode",
        "provider": "tmdb",
        "provider_id": str(tmdb),
        "title": f"Watched {tmdb}",
        "show_title": None if kind == "movie" else f"Watched {tmdb}",
        "season": None if kind == "movie" else 1,
        "episode": episode,
        "ended_at": at,
        "finished": True,
    }
    values.update(extra)
    app_store.playback.add_viewing(values)


def _answers(**by_seed: list[str]) -> _Provider:
    """A TMDB recommender: film id to the ids it recommends."""
    return _Provider(
        "tmdb",
        {
            seed.removeprefix("f"): [_rec(one, f"Card {one}", MediaType.MOVIE, provider="tmdb") for one in cards]
            for seed, cards in by_seed.items()
        },
    )


def _run(
    app_store: AppStore, acquire: ConcreteAcquireStore, provider: _Provider, *, now: int = _NOW, max_seeds: int = 20
) -> ViewedReport:
    """The test's run."""
    watched = watched_by_accounts(app_store, acquire.catalogue, now=now)
    return refresh_viewed(acquire, watched, [provider], now=now, calls=1000, max_seeds=max_seeds)


def _service(tmp_path: Path, app_store: AppStore, library: _Library | None = None) -> Suggestions:
    """The test's service."""
    held = library or _Library()
    return Suggestions(
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
        open_ownership=lambda: held,
        open_index=lambda: nullcontext(_NoTitles()),
        cursor_key=lambda: b"k" * 32,
        rejections=AccountRejections(app_store),
        owner=lambda: _MINE,
        bus=EventBus(),
        viewed=lambda actor, store: viewed_seeds(app_store, actor.account_id, store.catalogue, now=_NOW),
        seen=lambda actor: seen_titles(app_store, actor.account_id),
    )


#: The rights of who may see viewings, and is told its suggestions come from its own.
_SEES = frozenset({Right.ACQUISITION_REQUEST, Right.PLAYBACK_VIEW})


def _read(service: Suggestions, account: str, after: str | None = None, limit: int = 20) -> SuggestionPage:
    """The test's read, by an account that may see viewings."""
    return service.read(_actor(account, _SEES), after, limit=limit)


def _told(page: SuggestionPage) -> list[tuple[str, str, tuple[str, ...]]]:
    """The test's told."""
    return [(card.provider_id, card.reason, card.reason_titles) for card in page.items]


def _two_viewers(app_store: AppStore, acquire: ConcreteAcquireStore) -> None:
    """``mine`` watched 100, ``other`` 200; both bring 700, each its own second card."""
    _watch(app_store, _MINE, 100)
    _watch(app_store, _OTHER, 200)
    _run(app_store, acquire, _answers(f100=["700", "701"], f200=["700", "802"]))


def test_each_account_reads_its_own_cards_first_with_its_own_reason_and_total(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """Each account reads its own cards first with its own reason and total."""
    _two_viewers(app_store, acquire)
    service = _service(tmp_path, app_store)

    mine, other, plain = (_read(service, one) for one in (_MINE, _OTHER, _PLAIN))

    assert _told(mine)[:2] == [
        ("700", "similar_to_viewed", ("Watched 100",)),
        ("701", "similar_to_viewed", ("Watched 100",)),
    ]
    assert _told(other)[:2] == [
        ("700", "similar_to_viewed", ("Watched 200",)),
        ("802", "similar_to_viewed", ("Watched 200",)),
    ]
    assert [card.provider_id for card in mine.items] == ["700", "701", "900"]
    assert [card.provider_id for card in plain.items] == ["900"]
    assert [page.totals["movie"] for page in (mine, other, plain) if page.totals] == [3, 3, 1]


def test_who_may_not_see_viewings_is_never_told_theirs_are_kept(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """The same cards in the same order, without a word of what was watched (the operator, 2027-01-02)."""
    _two_viewers(app_store, acquire)
    service = _service(tmp_path, app_store)

    page = service.read(_actor(_MINE), None)

    assert _told(page)[:2] == [("700", "for_you", ()), ("701", "for_you", ())]
    assert [card.provider_id for card in page.items] == [card.provider_id for card in _read(service, _MINE).items]
    assert "similar_to_viewed" not in repr(page) and "Watched" not in repr(page)


def test_an_account_with_no_viewing_reads_what_it_read_before(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """An account with no viewing reads what it read before."""
    before = _told(_read(_service(tmp_path, app_store), _OTHER))
    _watch(app_store, _MINE, 100)
    _run(app_store, acquire, _answers(f100=["700"]))

    assert _told(_read(_service(tmp_path, app_store), _OTHER)) == before


def test_the_library_brings_a_title_to_one_reader_and_their_viewing_to_the_other(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """The library brings a title to one reader and their viewing to the other."""
    _watch(app_store, _MINE, 100)
    _run(app_store, acquire, _answers(f100=["900"]))
    service = _service(tmp_path, app_store)

    assert _told(_read(service, _MINE)) == [("900", "similar_to_viewed", ("Watched 100",))]
    assert _told(_read(service, _OTHER)) == [("900", "similar_to_owned", ())]


def test_a_rejection_stays_the_rejecting_accounts_and_anothers_card_cannot_be_named(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """A rejection stays the rejecting accounts and anothers card cannot be named."""
    _two_viewers(app_store, acquire)
    service = _service(tmp_path, app_store)

    service.reject(_actor(_MINE), "movie:tmdb:700")

    assert "700" not in [card.provider_id for card in _read(service, _MINE).items]
    assert "700" in [card.provider_id for card in _read(service, _OTHER).items]
    with pytest.raises(AppNotFound):
        service.reject(_actor(_MINE), "movie:tmdb:802")


@pytest.mark.parametrize("act", ["cut", "unlinked"])
def test_an_account_cut_or_unlinked_loses_its_cards(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore, act: str
) -> None:
    """An account cut or unlinked loses its cards."""
    _two_viewers(app_store, acquire)
    table = "UPDATE account SET sign_in_allowed = 0 WHERE id = ?"
    if act == "unlinked":
        table = "DELETE FROM plex_link WHERE account_id = ?"
    app_store._ensure_open().execute(table, (_MINE,))

    assert [card.provider_id for card in _read(_service(tmp_path, app_store), _MINE).items] == ["900"]
    _run(app_store, acquire, _answers())
    assert {row.seed_key for row in acquire.viewed.rows()} == {"movie:tmdb:200"}
    assert set(acquire.viewed.asked_at()) == {"movie:tmdb:200"}


def test_a_title_watched_is_not_suggested_to_who_watched_it(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """A title watched is not suggested to who watched it."""
    _watch(app_store, _MINE, 100)
    _watch(app_store, _MINE, 101)
    _run(app_store, acquire, _answers(f100=["101", "700"]))

    assert [card.provider_id for card in _read(_service(tmp_path, app_store), _MINE).items] == ["700", "900"]


def test_the_pages_follow_one_another_and_other_suggestions_turn_them(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """The pages follow one another and other suggestions turn them."""
    _watch(app_store, _MINE, 100, at=_NOW - 100 * _DAY)
    _watch(app_store, _MINE, 101, at=_NOW - 50 * _DAY)
    _run(app_store, acquire, _answers(f100=["700", "701"], f101=["710", "711"]))
    service = _service(tmp_path, app_store)

    first = _read(service, _MINE, limit=2)
    second = _read(service, _MINE, after=first.after, limit=10)

    # Each watched title's first card before either's second, the latest watched first.
    assert [card.provider_id for card in (*first.items, *second.items)] == ["710", "700", "711", "701", "900"]

    service.show_others(_actor(_MINE), [card.suggestion_id for card in first.items], None)
    assert [card.provider_id for card in _read(service, _MINE).items][:3] == ["711", "701", "900"]


def test_a_whole_history_is_walked_a_bounded_number_of_titles_a_run(
    app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """A whole history is walked a bounded number of titles a run."""
    for number in range(30):
        _watch(app_store, _MINE, 1000 + number, at=_NOW - (100 + number) * _DAY)
    for number in range(15):
        _watch(app_store, _OTHER, 2000 + number)
    provider = _answers(**{f"f{seed}": [str(seed + 5000)] for seed in [*range(1000, 1030), *range(2000, 2015)]})

    asked: list[list[str]] = []
    for day in range(4):
        provider.calls.clear()
        _run(app_store, acquire, provider, now=_NOW + day * _DAY)
        asked.append([seed for seed, _ in provider.calls])

    assert [len(one) for one in asked] == [20, 20, 5, 0]
    assert len({seed for one in asked for seed in one}) == 45
    # One account's after another's, the latest watched first.
    assert sum(seed.startswith("2") for seed in asked[0]) == 10 and asked[0][0] == "1000"
    assert len(acquire.viewed.rows()) == 45

    provider.calls.clear()
    _run(app_store, acquire, provider, now=_NOW + REASK_S + 4 * _DAY)
    assert len(provider.calls) == 20


def test_a_source_that_fails_keeps_the_titles_cards_and_asks_it_again(
    app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """A source that fails keeps the titles cards and asks it again."""
    _watch(app_store, _MINE, 100)
    _run(app_store, acquire, _answers(f100=["700"]))
    asked = acquire.viewed.asked_at()
    down = _Provider("tmdb", failing={"100"})

    report = _run(app_store, acquire, down, now=_NOW + REASK_S)

    assert report.failed == 1 and [row.provider_id for row in acquire.viewed.rows()] == ["700"]
    assert acquire.viewed.asked_at() == asked


def test_the_deck_is_not_touched_by_what_was_watched(app_store: AppStore, acquire: ConcreteAcquireStore) -> None:
    """The deck is not touched by what was watched."""
    before = acquire.suggestions.after(None, 100)
    _two_viewers(app_store, acquire)

    assert acquire.suggestions.after(None, 100) == before
    assert acquire.suggestions.seeds_asked_at() == {}


def test_only_what_was_really_watched_is_a_seed(app_store: AppStore, acquire: ConcreteAcquireStore) -> None:
    """Only what was really watched is a seed."""
    long_ago = _NOW - 100 * _DAY
    # A show tried, a season marked by hand at once (its first row unflagged by the import), a film heard given up.
    _watch(app_store, _MINE, 10, kind="show", episode=1)
    for number in range(1, 5):
        _watch(app_store, _MINE, 11, kind="show", episode=number, at=long_ago + number, marked=number > 1)
    _watch(app_store, _MINE, 12, source="heard", finished=False)
    # A show watched further, and a film.
    for number in range(1, 4):
        _watch(app_store, _MINE, 13, kind="show", episode=number, at=long_ago + number * _DAY)
    _watch(app_store, _MINE, 14, at=long_ago - _DAY)

    found = viewed_seeds(app_store, _MINE, acquire.catalogue, now=_NOW)

    assert [(seed.kind, seed.ref.tmdb_id) for seed in found] == [("movie", 14), ("show", 13)]


def test_a_viewing_is_named_by_the_ids_its_plex_item_carries_never_by_its_title(
    app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """A viewing is named by the ids its plex item carries never by its title."""
    app_store.playback.put_item_ids("item-1", [("tmdb", "100"), ("imdb", "tt0000100")])
    _watch(app_store, _MINE, 100, rating_key="item-1")
    _watch(app_store, _MINE, 100, provider="imdb", provider_id="tt0000100", at=_NOW - 10 * _DAY)
    _watch(app_store, _MINE, 101, provider=None, provider_id=None)

    (seed,) = viewed_seeds(app_store, _MINE, acquire.catalogue, now=_NOW)

    assert (seed.ref.tmdb_id, seed.ref.imdb_id) == (100, "tt0000100")
    assert seed.weight == 0  # the same film twice: watched again
    assert viewed_seeds(app_store, _PLAIN, acquire.catalogue, now=_NOW) == []


def test_a_title_no_source_can_be_asked_by_or_knows_takes_no_place_for_long(
    app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """A show named by TVDB alone, and a film TMDB no longer knows, block nobody's turn."""
    for number in range(1, 4):
        _watch(app_store, _MINE, 13, kind="show", episode=number, provider="tvdb", at=_NOW - (100 - number) * _DAY)
    _watch(app_store, _MINE, 100)
    _watch(app_store, _MINE, 101, at=_NOW - 200 * _DAY)

    class _Gone(_Provider):
        def get_recommendations(self, media_id: str, media_type: MediaType = MediaType.MOVIE) -> list:
            self.calls.append((media_id, media_type))
            if media_id == "100":
                raise ApiError(provider="tmdb", http_status=404, message="not found")
            return []

    gone = _Gone("tmdb")
    report = _run(app_store, acquire, gone, max_seeds=1)
    _run(app_store, acquire, gone, now=_NOW + _DAY, max_seeds=1)

    assert (report.failed, [seed for seed, _ in gone.calls]) == (0, ["100", "101"])


def test_a_show_named_by_tvdb_alone_is_asked_by_the_ids_the_library_knows_it_by(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """The library joins the ids; the card still stands under the viewing's own."""
    for number in range(1, 4):
        _watch(app_store, _MINE, 13, kind="show", episode=number, provider="tvdb", at=_NOW - (100 - number) * _DAY)
    provider = _Provider("tmdb", {"77": [_rec("701", "Card 701", MediaType.TV, provider="tmdb")]})
    watched = watched_by_accounts(app_store, acquire.catalogue, now=_NOW)

    refresh_viewed(
        acquire,
        watched,
        [provider],
        now=_NOW,
        calls=10,
        held=[(MediaRef(tvdb_id=13, tmdb_id=77), "show")],
    )

    # A show's card and the deck's film take turns; the show is the reader's own.
    cards = _read(_service(tmp_path, app_store), _MINE).items
    assert sorted((card.provider_id, card.reason) for card in cards) == [
        ("701", "similar_to_viewed"),
        ("900", "similar_to_owned"),
    ]


def test_the_lists_apart_hold_no_card_of_what_was_watched(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """The Plex list and the new seasons are read without what the viewing brought."""
    _watch(app_store, _MINE, 100)
    _run(app_store, acquire, _answers(f100=["700"]))
    service = _service(tmp_path, app_store)

    for apart in ("plex", "seasons"):
        assert service.read(_actor(_MINE), None, apart=apart).items == ()


@pytest.mark.parametrize(
    ("kind", "viewing", "held", "asked"),
    [
        ("show", {"provider": "tmdb"}, MediaRef(tvdb_id=5013, tmdb_id=13), "13"),
        ("movie", {"provider": "imdb", "provider_id": "tt0000013"}, MediaRef(tmdb_id=13, imdb_id="tt0000013"), "13"),
    ],
    ids=["a show seen under tmdb, held under tvdb too", "a film seen under imdb, held under tmdb too"],
)
def test_a_title_the_library_knows_by_more_ids_is_asked_once_and_read(
    tmp_path: Path,
    app_store: AppStore,
    acquire: ConcreteAcquireStore,
    kind: str,
    viewing: dict[str, str],
    held: MediaRef,
    asked: str,
) -> None:
    """Four daily runs: one ask, the card kept, and the reader sees it."""
    for number in range(1, 4 if kind == "show" else 2):
        _watch(app_store, _MINE, 13, kind=kind, episode=number, at=_NOW - (100 - number) * _DAY, **viewing)
    media = MediaType.TV if kind == "show" else MediaType.MOVIE
    provider = _Provider("tmdb", {asked: [_rec("701", "Card 701", media, provider="tmdb")]})

    for day in range(4):
        watched = watched_by_accounts(app_store, acquire.catalogue, now=_NOW + day * _DAY)
        refresh_viewed(acquire, watched, [provider], now=_NOW + day * _DAY, calls=10, held=[(held, kind)])

    assert [seed for seed, _ in provider.calls] == [asked]
    cards = _read(_service(tmp_path, app_store), _MINE).items
    assert ("701", "similar_to_viewed") in [(card.provider_id, card.reason) for card in cards]


class _Failing(_Provider):
    """A source that fails one title's ask with an HTTP status, and answers the others nothing."""

    def __init__(self, status: int, on: str | None = None, name: str = "tmdb") -> None:
        super().__init__(name, {})
        self.status, self.on = status, on

    def get_recommendations(self, media_id: str, media_type: MediaType = MediaType.MOVIE) -> list:
        """Record the ask, then fail it when it is the one told, every one when none is."""
        self.calls.append((media_id, media_type))
        if self.on in (None, media_id):
            raise ApiError(provider=self.provider_name, http_status=self.status, message="no")
        return []


def test_a_source_that_says_too_many_stops_the_run_there(app_store: AppStore, acquire: ConcreteAcquireStore) -> None:
    """What was answered is marked; the title refused and those after it wait for the next run."""
    for number in range(4):
        _watch(app_store, _MINE, 100 + number, at=_NOW - (100 + number) * _DAY)
    provider = _Failing(429, on="101")

    report = _run(app_store, acquire, provider)

    assert [seed for seed, _ in provider.calls] == ["100", "101"]
    assert set(acquire.viewed.asked_at()) == {"movie:tmdb:100"}
    assert report.remaining == 3


def test_a_spent_bound_asks_nothing(app_store: AppStore, acquire: ConcreteAcquireStore) -> None:
    """With no call left, no title is asked and all stay due."""
    _watch(app_store, _MINE, 100)
    _watch(app_store, _MINE, 101)
    provider = _answers(f100=["700"], f101=["701"])

    watched = watched_by_accounts(app_store, acquire.catalogue, now=_NOW)
    report = refresh_viewed(acquire, watched, [provider], now=_NOW, calls=0)

    assert (provider.calls, report.remaining, acquire.viewed.asked_at()) == ([], 2, {})


def test_a_source_refused_keeps_what_every_later_title_had(app_store: AppStore, acquire: ConcreteAcquireStore) -> None:
    """The source refused on the first title is not asked for the second, which loses nothing for it."""
    _watch(app_store, _MINE, 100)
    _watch(app_store, _MINE, 101, at=_NOW - 200 * _DAY)
    _run(app_store, acquire, _answers(f100=["700"], f101=["701"]))
    stamped = acquire.viewed.asked_at()
    refusing, silent = _Failing(403, name="trakt"), _Provider("tmdb", {})
    watched = watched_by_accounts(app_store, acquire.catalogue, now=_NOW + REASK_S)
    # Trakt is asked by IMDb id.
    known = [(MediaRef(tmdb_id=one, imdb_id=f"tt{one:07d}"), "movie") for one in (100, 101)]

    refresh_viewed(acquire, watched, [refusing, silent], now=_NOW + REASK_S, calls=10, held=known)

    assert len(refusing.calls) == 1
    assert sorted(row.provider_id for row in acquire.viewed.rows()) == ["700", "701"]
    assert acquire.viewed.asked_at() == stamped


def test_a_failed_ask_names_no_watched_title_in_the_log(
    app_store: AppStore, acquire: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
) -> None:
    """The log says which source failed and how, never for which title."""
    _watch(app_store, _MINE, 987654)

    with caplog.at_level("DEBUG"):
        _run(app_store, acquire, _Failing(503))

    assert "ask_failed" in caplog.text and "987654" not in caplog.text


def test_a_source_that_says_too_many_after_an_empty_answer_leaves_the_title_due(acquire: ConcreteAcquireStore) -> None:
    """The second source was not heard: the title is not marked as answered."""
    seed = ViewedSeed(MediaRef(tmdb_id=13, imdb_id="tt0000013"), "movie", SeedWeight.WHOLE, _NOW - _DAY, "Film 13")

    report = refresh_viewed(acquire, [[seed]], [_Provider("tmdb", {}), _Failing(429, name="trakt")], now=_NOW, calls=10)

    assert (acquire.viewed.asked_at(), report.remaining) == ({}, 1)


def test_one_title_two_accounts_see_under_different_ids_is_asked_once_for_both(acquire: ConcreteAcquireStore) -> None:
    """Each reader finds the cards under the key their own viewing bears."""
    short = ViewedSeed(MediaRef(tmdb_id=13), "show", SeedWeight.WHOLE, _NOW - _DAY, "Show 13")
    long = ViewedSeed(MediaRef(tvdb_id=5013, tmdb_id=13), "show", SeedWeight.WHOLE, _NOW - _DAY, "Show 13")
    provider = _Provider("tmdb", {"13": [_rec("701", "Card 701", MediaType.TV, provider="tmdb")]})

    for day in range(3):
        refresh_viewed(acquire, [[short], [long]], [provider], now=_NOW + day * _DAY, calls=10)

    assert [seed for seed, _ in provider.calls] == ["13"]
    assert sorted(row.seed_key for row in acquire.viewed.rows()) == ["show:tmdb:13", "show:tvdb:5013"]


def test_titles_waiting_on_a_refused_source_keep_no_later_title_out(acquire: ConcreteAcquireStore) -> None:
    """More than a run's worth wait on the refused source: a title never asked about is taken before all of them."""

    def seed(number: int) -> ViewedSeed:
        ref = MediaRef(tmdb_id=number, imdb_id=f"tt{number:07d}")
        return ViewedSeed(ref, "movie", SeedWeight.WHOLE, _NOW - number, f"Film {number}")

    early, later = [seed(100 + number) for number in range(25)], seed(900)
    providers = [_Provider("tmdb", {"900": [_rec("700", "Card 700", provider="tmdb")]}), _Failing(403, name="trakt")]
    for day in range(2):
        refresh_viewed(acquire, [early], providers, now=_NOW + day * _DAY, calls=10)
    assert {call for call, _ in providers[0].calls} == {str(100 + number) for number in range(25)}
    providers[0].calls.clear()

    refresh_viewed(acquire, [[*early, later]], providers, now=_NOW + 2 * _DAY, calls=10)

    asked = [call for call, _ in providers[0].calls]
    assert (asked[0], len(asked)) == ("900", VIEWED_PER_RUN)
    assert [row.provider_id for row in acquire.viewed.rows()] == ["700"]


def test_a_title_seen_is_not_suggested_to_who_saw_it_a_mark_by_hand_included(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """The deck's 900, marked « watched » by hand, leaves that account's suggestions and its figures, no other's."""
    _watch(app_store, _MINE, 900, marked=True)
    service = _service(tmp_path, app_store)

    mine, other = _read(service, _MINE), _read(service, _OTHER)

    assert ([card.provider_id for card in mine.items], mine.totals) == ([], {"movie": 0, "show": 0})
    assert [card.provider_id for card in other.items] == ["900"]


def test_a_film_given_up_and_a_show_barely_tried_are_not_seen(app_store: AppStore) -> None:
    """Three episodes make a show seen; two do not, nor a film left before its end."""
    _watch(app_store, _MINE, 1, finished=False, source="heard")
    for episode in (1, 2):
        _watch(app_store, _MINE, 2, kind="show", episode=episode)
    for episode in (1, 2, 3):
        _watch(app_store, _MINE, 3, kind="show", episode=episode)

    assert seen_titles(app_store, _MINE) == {"show:tmdb:3"}


def test_plexs_own_count_says_what_the_owner_has_seen_and_nobody_else(app_store: AppStore) -> None:
    """Nine episodes marked as watched, of which the history has no row: the owner has seen the show."""
    app_store.settings.set_setting(OWNER_SHOWS_SETTING, '[[["tvdb://77", "tmdb://7"], 9], [["tvdb://78"], 2]]')
    app_store.playback.put_person(OWNER_ACCOUNT, plex_id=5000, name="owner", circle=Circle.OWNER, now=0)
    app_store._ensure_open().execute(
        "UPDATE plex_link SET plex_id = 5000, server_access = 'owner' WHERE account_id = ?", (_MINE,)
    )

    assert seen_titles(app_store, _MINE) == {"show:tvdb:77", "show:tmdb:7"}
    assert seen_titles(app_store, _OTHER) == set()
