"""Read each account's Plex watchlist into ``app.db``, where its suggestions offer it.

A reading only: nothing is written to Plex, nothing is followed nor downloaded. Each account that
kept a token is read with its own, and holds its own list alone.

A reading that succeeds replaces the account's list whole, so a title taken off the watchlist leaves.
One plex.tv did not answer keeps the last list; one whose token plex.tv refuses, an account cut off
and a token forgotten lose it: an account is shown nothing its Plex access no longer gives. A refused token is
told to its account, in the application (:data:`PLEX_REFUSED_CODE`): signing in again by Plex repairs it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.acquire.domain import SuggestionRow
from personalscraper.acquire.events import SuggestionsChanged
from personalscraper.acquire.suggestions_refresh import CardReader, SheetTitleReader, complete_cards
from personalscraper.api.plex_account import PlexAccountUnreachable, PlexTokenRefused, PlexWatchlistTitle
from personalscraper.app.accounts.events import OwnAccountMoved
from personalscraper.app.accounts.notice_repository import NOTICE_CAP_PER_ACCOUNT
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping

    from personalscraper.app.accounts.model import PlexLink
    from personalscraper.app.accounts.token_vault import TokenVault
    from personalscraper.app.store.store import AppStore
    from personalscraper.core.event_bus import EventBus

__all__ = ["WatchlistClient", "refresh_watchlists"]

log = get_logger("app.acquisition.plex_watchlist")

#: What the notice of a refused token tells (the contract's ``NoticeCode``); no parameter.
PLEX_REFUSED_CODE: Final = "account.plex.refused"

#: The ids a title is named by, the one its card is addressed by first.
_PROVIDERS = ("tmdb", "tvdb", "imdb")


class WatchlistClient(Protocol):
    """What is read of plex.tv: :class:`~personalscraper.api.plex_account.PlexAccountClient`, or a test's."""

    def watchlist(self, token: str) -> list[PlexWatchlistTitle]:
        """Read an account's watchlist whole."""
        ...


class _Cards:
    """A watchlist being read, as the card completion holds cards (``CardDeck`` and ``CardStore``)."""

    def __init__(self, rows: Sequence[SuggestionRow]) -> None:
        """Hold the rows, each with its place as its key.

        Args:
            rows: The account's titles.
        """
        self.rows = {row.id: row for row in rows if row.id is not None}

    @property
    def suggestions(self) -> _Cards:
        """The cards."""
        return self

    def undetailed(self) -> list[SuggestionRow]:
        """Return the cards TMDB has not answered for."""
        return [row for row in self.rows.values() if row.details_at is None]

    def set_details(
        self, row_id: int, *, title: str, poster: str | None, external_ids: Mapping[str, str], details_at: int
    ) -> None:
        """Keep what TMDB answered for one card."""
        self.rows[row_id] = replace(
            self.rows[row_id],
            title=title,
            poster=poster,
            external_ids=dict(external_ids),
            details_at=details_at,
        )


def _rows(titles: Sequence[PlexWatchlistTitle], held: Sequence[SuggestionRow]) -> tuple[list[SuggestionRow], int]:
    """Make the rows of a reading, what TMDB already answered kept.

    Args:
        titles: The watchlist, in its order.
        held: The rows of the last reading.

    Returns:
        The rows, each title once, and how many titles Plex gave no id for: they are left out, since
        nothing but an id says whether the library holds a title, and no title guess stands in for one.
    """
    known: dict[tuple[str, str, str], SuggestionRow] = {(row.kind, row.provider, row.provider_id): row for row in held}
    rows: dict[tuple[str, str, str], SuggestionRow] = {}
    unidentified = 0
    for position, title in enumerate(titles, start=1):
        provider = next((one for one in _PROVIDERS if one in title.ids), None)
        if provider is None:
            unidentified += 1
            continue
        key = (title.kind, provider, title.ids[provider])
        before = known.get(key)
        if before is not None and before.details_at is not None:
            row = replace(before, id=position)
        else:
            row = SuggestionRow(
                id=position,
                provider=provider,
                provider_id=title.ids[provider],
                kind="movie" if title.kind == "movie" else "show",
                title=title.title,
                year=title.year,
                rating=None,
                poster=None,
                reason="on_plex_watchlist",
                seed_key="",
                refreshed_at=0,
                external_ids={name: value for name, value in title.ids.items() if name != provider},
            )
        rows.setdefault(key, row)
    return list(rows.values()), unidentified


def _keep(store: AppStore, account_id: str, rows: Sequence[SuggestionRow], bus: EventBus) -> None:
    """Write an account's list when it differs from the one held, and say so to that account.

    Args:
        store: The ``app`` store.
        account_id: The account.
        rows: Its list now.
        bus: Where the change is told.
    """
    with store.immediate():
        if list(rows) == store.plex_watchlist.rows(account_id):
            return
        store.plex_watchlist.replace(account_id, rows)
    bus.emit(SuggestionsChanged(account_ids=(account_id,)))


def _tell_refused(store: AppStore, link: PlexLink, bus: EventBus, *, now: int) -> None:
    """Tell an account that plex.tv refuses its token, once for a token.

    Args:
        store: The ``app`` store.
        link: Its Plex link, holding the token.
        bus: Where the notice is said, so that an open « Avis » shows it at once.
        now: The reading's unix time.
    """
    since = link.token_stored_at or 0.0
    notices = store.notices.notices_of(link.account_id, limit=NOTICE_CAP_PER_ACCOUNT)
    if any(one.code == PLEX_REFUSED_CODE and one.created_at >= since for one in notices):
        return
    store.notices.insert_notice(link.account_id, PLEX_REFUSED_CODE, {}, now=now)
    bus.emit(OwnAccountMoved(account_ids=(link.account_id,)))


def refresh_watchlists(
    store: AppStore,
    vault: TokenVault,
    client: WatchlistClient,
    cards: CardReader | None,
    titles: SheetTitleReader | None,
    *,
    bus: EventBus,
    now: int,
) -> dict[str, int]:
    """Read the watchlist of every account that kept a token.

    Args:
        store: The ``app`` store.
        vault: Opens each account's own token.
        client: Reads plex.tv.
        cards: Reads a title and poster from TMDB; ``None`` keeps Plex's title, with no poster.
        titles: Reads a show's title where its sheet reads it.
        bus: Told of each account whose list changed.
        now: The reading's unix time.

    Returns:
        ``accounts`` read from plex.tv, ``refused`` and ``unreachable`` among them, ``titles`` held
        by those read, ``unidentified`` left out for want of an id.
    """
    counts = {"accounts": 0, "refused": 0, "unreachable": 0, "titles": 0, "unidentified": 0}
    readable: set[str] = set()
    for link in store.accounts.plex_links_with_token():
        account = store.accounts.account(link.account_id)
        assert link.token_ciphertext is not None  # the query keeps only rows holding one
        if account is None or not account.sign_in_allowed:
            continue
        token = vault.open(link.account_id, link.token_ciphertext)
        if token is None:
            continue
        readable.add(link.account_id)
        counts["accounts"] += 1
        try:
            watched = client.watchlist(token)
        except PlexTokenRefused:
            log.warning("plex_watchlist.token_refused", account_id=link.account_id)
            counts["refused"] += 1
            _keep(store, link.account_id, [], bus)
            _tell_refused(store, link, bus, now=now)
            continue
        except PlexAccountUnreachable:
            counts["unreachable"] += 1  # the client logged it; the last list stands for the next run
            continue
        rows, unidentified = _rows(watched, store.plex_watchlist.rows(link.account_id))
        deck = _Cards(rows)
        complete_cards(deck, cards, titles, now=now)
        _keep(store, link.account_id, list(deck.rows.values()), bus)
        counts["titles"] += len(rows)
        counts["unidentified"] += unidentified
    for account_id in store.plex_watchlist.account_ids():
        if account_id not in readable:
            _keep(store, account_id, [], bus)
    return counts
