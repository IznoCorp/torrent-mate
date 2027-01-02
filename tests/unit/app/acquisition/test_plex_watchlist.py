"""The Plex watchlist in an account's suggestions: offered, said held or followed, its own alone.

The reading is from a fake plex.tv client over a real ``app.db`` and ``acquire.db``; nothing
reaches the network. The ids and titles are invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from personalscraper.acquire.domain import FollowedSeries
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.plex_account import PlexAccountUnreachable, PlexTokenRefused, PlexWatchlistTitle
from personalscraper.app.accounts.model import PlexLink
from personalscraper.app.accounts.token_vault import TokenVault
from personalscraper.app.acquisition.plex_watchlist import refresh_watchlists
from personalscraper.app.acquisition.rejection_repository import AccountRejections
from personalscraper.app.acquisition.suggestions import Suggestions
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests.unit.app.acquisition.test_suggestions import _actor, _Library, _NoTitles, _row

_MINE = "account-mine"
_OTHER = "account-other"


class _Plex:
    """plex.tv: each token's watchlist, or what reading it raises."""

    def __init__(self, lists: dict[str, list[PlexWatchlistTitle] | Exception]) -> None:
        self.lists = lists
        self.read: list[str] = []

    def watchlist(self, token: str) -> list[PlexWatchlistTitle]:
        self.read.append(token)
        answer = self.lists[token]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _watched(kind: str, tmdb: int, title: str | None = None) -> PlexWatchlistTitle:
    return PlexWatchlistTitle(kind=kind, title=title or f"Watched {tmdb}", year=2020, ids={"tmdb": str(tmdb)})


@pytest.fixture
def vault() -> TokenVault:
    """The vault the tokens are sealed in."""
    return TokenVault([Fernet.generate_key()])


@pytest.fixture
def app_store(tmp_path: Path, vault: TokenVault) -> Iterator[AppStore]:
    """Two accounts, each with a kept token."""
    store = AppStore(tmp_path / "app.db")
    try:
        role = store.roles.roles()[0].id
        for plex_id, account in enumerate((_MINE, _OTHER), start=1):
            store._ensure_open().execute(
                "INSERT INTO account (id, name, email, avatar, role_id, created_at, updated_at, language)"
                " VALUES (?, ?, ?, '', ?, 0, 0, 'fr')",
                (account, account, f"{account}@example.org", role),
            )
            store.accounts.upsert_plex_link(
                PlexLink(
                    account_id=account,
                    plex_id=plex_id,
                    plex_uuid=str(plex_id),
                    plex_username=account,
                    server_access="shared",
                    token_ciphertext=vault.seal(account, f"token-{account}"),
                    token_stored_at=0.0,
                    linked_at=0.0,
                    last_sign_in_at=0.0,
                )
            )
        yield store
    finally:
        store.close()


@pytest.fixture
def acquire(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store the test seeds the deck and the follows in."""
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield store
    finally:
        store.close()


def _refresh(
    app_store: AppStore, vault: TokenVault, plex: _Plex, now: int = 1_800_000_000
) -> tuple[dict[str, int], list[object]]:
    bus = EventBus()
    told: list[object] = []
    from personalscraper.acquire.events import SuggestionsChanged

    bus.subscribe(SuggestionsChanged, told.append)
    counts = refresh_watchlists(app_store, vault, plex, None, None, bus=bus, now=now)
    return counts, [event.account_ids for event in told]  # type: ignore[attr-defined]


def _service(tmp_path: Path, app_store: AppStore, library: _Library | None = None) -> Suggestions:
    held = library or _Library()
    return Suggestions(
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
        open_ownership=lambda: held,
        open_index=lambda: nullcontext(_NoTitles()),
        cursor_key=lambda: b"k" * 32,
        rejections=AccountRejections(app_store),
        owner=lambda: _MINE,
        bus=EventBus(),
        watchlist=lambda actor: app_store.plex_watchlist.rows(actor.account_id),
    )


def _cards(service: Suggestions, account: str = _MINE, after: str | None = None, limit: int = 20) -> list[tuple]:
    page = service.read(_actor(account), after, limit=limit, apart="plex")
    return [(card.provider_id, card.reason, card.standing) for card in page.items]


def test_each_account_is_offered_its_own_watchlist_with_what_it_holds_and_follows_said_last(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore, vault: TokenVault
) -> None:
    """Its own list, apart from the suggestions; what is held or followed is said, and read last."""
    mine = [_watched("movie", 1), _watched("movie", 2), _watched("show", 3), _watched("movie", 4)]
    _refresh(app_store, vault, _Plex({f"token-{_MINE}": mine, f"token-{_OTHER}": [_watched("movie", 9)]}))
    acquire.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tmdb_id=3),
            title="Watched 3",
            added_at=1,
        )
    )
    # The deck holds a title of the watchlist too: chosen already, it is no suggestion.
    acquire.suggestions.replace_deck([_row("tmdb", "4", "movie"), _row("tmdb", "7", "movie")])
    service = _service(tmp_path, app_store, _Library(movie_tmdb={2}))

    assert _cards(service) == [
        ("1", "on_plex_watchlist", None),
        ("4", "on_plex_watchlist", None),
        ("2", "on_plex_watchlist", "held"),
        ("3", "on_plex_watchlist", "followed"),
    ]
    assert [card[0] for card in _cards(service, _OTHER)] == ["9"]
    suggested = {one: service.read(_actor(one), None) for one in (_MINE, _OTHER)}
    assert {one: [card.provider_id for card in page.items] for one, page in suggested.items()} == {
        _MINE: ["7"],
        _OTHER: ["4", "7"],
    }
    assert (suggested[_MINE].totals, suggested[_MINE].plex_total) == ({"movie": 1, "show": 0}, 4)


def test_the_pages_of_the_list_follow_one_another(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore, vault: TokenVault
) -> None:
    """Page by page, every card once."""
    mine = [_watched("movie", 1), _watched("movie", 2), _watched("movie", 3)]
    _refresh(app_store, vault, _Plex({f"token-{_MINE}": mine, f"token-{_OTHER}": []}))
    acquire.suggestions.replace_deck([_row("tmdb", "7", "movie"), _row("tmdb", "8", "movie")])
    service = _service(tmp_path, app_store, _Library(movie_tmdb={2}))

    seen: list[str] = []
    after: str | None = None
    while True:
        page = service.read(_actor(_MINE), after, limit=1, apart="plex")
        seen.extend(card.provider_id for card in page.items)
        after = page.after
        if after is None:
            break

    assert seen == ["1", "3", "2"]


def test_a_card_of_the_watchlist_is_rejected_for_that_account_alone(
    tmp_path: Path, app_store: AppStore, acquire: ConcreteAcquireStore, vault: TokenVault
) -> None:
    """The deck's own rejection serves a card only the watchlist holds."""
    both = [_watched("movie", 1)]
    _refresh(app_store, vault, _Plex({f"token-{_MINE}": both, f"token-{_OTHER}": both}))
    service = _service(tmp_path, app_store)

    service.reject(_actor(_MINE), "movie:tmdb:1")

    assert _cards(service) == []
    assert [card[0] for card in _cards(service, _OTHER)] == ["1"]


def test_a_title_taken_off_the_watchlist_leaves_and_an_unanswered_reading_keeps_the_last(
    app_store: AppStore, vault: TokenVault
) -> None:
    """Unanswered keeps the list; answered replaces it; a refused token takes it away."""
    first = {f"token-{_MINE}": [_watched("movie", 1), _watched("movie", 2)], f"token-{_OTHER}": []}
    _refresh(app_store, vault, _Plex(first))

    counts, told = _refresh(app_store, vault, _Plex({**first, f"token-{_MINE}": PlexAccountUnreachable("no answer")}))
    assert [row.provider_id for row in app_store.plex_watchlist.rows(_MINE)] == ["1", "2"]
    assert (counts["unreachable"], told) == (1, [])

    counts, told = _refresh(app_store, vault, _Plex({**first, f"token-{_MINE}": [_watched("movie", 2)]}))
    assert [row.provider_id for row in app_store.plex_watchlist.rows(_MINE)] == ["2"]
    assert told == [(_MINE,)]

    counts, told = _refresh(app_store, vault, _Plex({**first, f"token-{_MINE}": PlexTokenRefused("401")}))
    assert app_store.plex_watchlist.rows(_MINE) == []
    assert (counts["refused"], told) == (1, [(_MINE,)])


def test_a_forgotten_token_takes_its_watchlist_with_it(app_store: AppStore, vault: TokenVault) -> None:
    """No kept token, no list."""
    lists = {f"token-{_MINE}": [_watched("movie", 1)], f"token-{_OTHER}": []}
    _refresh(app_store, vault, _Plex(lists))
    app_store.accounts.set_token_ciphertext(_MINE, None, now=None)

    _, told = _refresh(app_store, vault, _Plex(lists))

    assert app_store.plex_watchlist.rows(_MINE) == []
    assert told == [(_MINE,)]


def test_a_refused_token_is_told_to_its_account_once_until_it_signs_in_again(
    app_store: AppStore, vault: TokenVault
) -> None:
    """The list emptied in silence. Its owner alone is told, once, and again for a token refused after a new sign-in."""
    lists = {f"token-{_MINE}": PlexTokenRefused("401"), f"token-{_OTHER}": []}

    def told(account: str) -> list[str]:
        """What an account's notices say.

        Args:
            account: The account.

        Returns:
            Their codes.
        """
        return [notice.code for notice in app_store.notices.notices_of(account, limit=10)]

    _refresh(app_store, vault, _Plex(lists))
    _refresh(app_store, vault, _Plex(lists))
    assert (told(_MINE), told(_OTHER)) == (["account.plex.refused"], [])

    app_store.accounts.set_token_ciphertext(_MINE, vault.seal(_MINE, f"token-{_MINE}"), now=1_800_000_001.0)
    _refresh(app_store, vault, _Plex(lists), now=1_800_003_600)
    assert told(_MINE) == ["account.plex.refused"] * 2
