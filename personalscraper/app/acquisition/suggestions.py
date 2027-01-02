"""``Suggestions``: the deck of titles worth following, minus what the reader already holds (K3 P11c).

A refresh (``personalscraper acquisition-suggestions-refresh``,
:mod:`personalscraper.acquire.suggestions_refresh`) stores the deck in ``acquire.db``;
:meth:`Suggestions.read` serves it a page at a time. A title leaves a reader's page when

* the library OWNS it: a film a live file holds, a show with any live episode file (the indexer's
  ownership read, as the search's ``owned``);
* a standing FOLLOW holds its id: a ``followed_series`` row of scope ``follow`` that is not removed
  (a paused follow counts, a request row and a removed follow do not, as the search's ``followed``);
* the reader WATCHED it and it brought the card (a title watched is not suggested to who watched it);
* the reader REJECTED it: the rejection is the rejecting account's alone (O-9 A, K3-G7), held in
  ``app.db`` and reached through the :class:`RejectionStore` seam; :meth:`Suggestions.reject` and
  :meth:`Suggestions.undo_rejection` write it.

Owned and followed are told by provider id, never by title. A title is known by its own id when
that is a TVDB, TMDB or IMDb id, and by the ids its provider gave beside it (``external_ids``:
Trakt names a title by a slug and gives its IMDb, TMDB and TVDB ids alongside). A title with no
such id (a slug and nothing else) cannot be asked of the library and always stays: no title guess
stands in for an id.

A card is addressed by its suggestion id, ``<kind>:<provider>:<providerId>``: a title's identity,
which a refresh of the deck keeps. The wire carries it opaque.

The reader's own Plex watchlist (:mod:`personalscraper.app.acquisition.plex_watchlist`) is a list of its
own, read alone (``plex``) and under the same rejections: the reader chose its titles, so none is a
suggestion, and the deck leaves them out (the operator, 2027-01-01). A title of it the library holds or a
follow asks for is not hidden: it is said so (``standing``) and served last.

The deck is one for the environment, its cards drawn from the library and from every account's follows. A
reader is served those drawn from the library, which all share, and from the reader's OWN follows: what
another account follows says nothing of this one's taste (the operator, 2027-01-01).

A card's reason names the title whose recommendation it is, read where that title lives: a follow's
own title, or the library's through the index. A title neither holds any more is not named: only a
standing follow names its seed, and only an index row a live file holds. A follow's title is told to a
reader of that follow alone (a requester of it, or ``acquisition.see.others``; DESIGN § 2.3); to any
other reader the reason names no title.

A cursor is the key of the card a page continues past (the deck's row key, or ``w`` / ``t`` and the
place in the watchlist, before or after the deck), sealed under a key the environment keeps
(:func:`cursor_key_path`): only a cursor the server issued is read, and it stays readable across a
restart (K3-G13).
"""

from __future__ import annotations

import hmac
import re
import zlib
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager, closing
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, Protocol

from personalscraper.acquire.domain import SuggestionRow
from personalscraper.acquire.events import SuggestionsChanged
from personalscraper.acquire.suggestion_popular import row_tokens
from personalscraper.acquire.viewed_suggestions import viewed_keys
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition._deck_order import in_turn
from personalscraper.app.acquisition.completeness import is_held
from personalscraper.app.acquisition.follow_repository import FollowRepository
from personalscraper.app.acquisition.model import FollowId
from personalscraper.app.acquisition.new_seasons import is_watched
from personalscraper.app.acquisition.recommendation_sources import MissingSource
from personalscraper.app.errors import AppBadRequest, AppNotFound, RefusalCode
from personalscraper.core.identity import ItemId, MediaRef
from personalscraper.indexer.library_view import IndexUnavailable
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries, FollowKind, SuggestionReason, SuggestionRow
    from personalscraper.acquire.viewed_suggestions import ViewedSeed
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.accounts.ids import AccountId
    from personalscraper.app.acquisition.completeness import HeldReader
    from personalscraper.app.acquisition.new_seasons import NewSeason
    from personalscraper.app.library.one_title import OneTitle, TitleBook
    from personalscraper.core.event_bus import EventBus
    from personalscraper.indexer.library_view import IndexItem

log = get_logger("app.acquisition.suggestions")

__all__ = [
    "DEFAULT_LIMIT",
    "RejectionFilter",
    "RejectionStore",
    "SuggestedMedium",
    "SuggestionKey",
    "SuggestionPage",
    "Suggestions",
    "cursor_key_path",
    "media_ref_of",
    "rejection_keys",
    "whole_deck",
]

#: Cards a page carries when the caller names no limit.
DEFAULT_LIMIT: Final[int] = 20

#: Rows read from the deck at a time while a page is being filled.
_BATCH: Final[int] = 50

#: A title's identity in a deck and in a rejection: ``(provider, provider_id, kind)``.
type SuggestionKey = tuple[str, str, str]

#: A card's seed as its reason reads it: ``(reason, seed_key, kind)``.
type _Seed = tuple[SuggestionReason, str, FollowKind]

_IMDB_ID = re.compile(r"tt\d+")
#: A suggestion id: the title's kind, the provider that recommended it, and its id there.
_SUGGESTION_ID = re.compile(r"(?P<kind>movie|show):(?P<provider>[^:]+):(?P<provider_id>.+)")
#: A cursor: the key of the card it continues past, then the server's seal on that key.
_CURSOR = re.compile(r"([wtn]?[0-9]{1,18}|d[0-9]{1,18}-[0-9]{1,18}-[ms])\.([0-9a-f]{32})")

#: What a library or a follow already says of a title of the reader's watchlist.
type Standing = Literal["held", "followed", "requested"]

#: A list read apart from the suggestions: the reader's own Plex watchlist, or the shows with a new season.
type Apart = Literal["plex", "seasons"]

#: A card to serve: its row, the key its cursor continues past, and what already stands of it.
type _Served = tuple[SuggestionRow, str, Standing | None]

#: What the seal covers ahead of the card's key.
_SEALED: Final = b"suggestions-cursor:"


def cursor_key_path(app_db: Path) -> Path:
    """Where an environment's cursor key file lives: beside its ``app.db``, never in it.

    Args:
        app_db: The environment's ``app`` store file.

    Returns:
        ``<data_dir>/<app store stem>.cursor.key``.
    """
    return app_db.with_name(f"{app_db.stem}.cursor.key")


def _cursor_to(card: str, key: bytes) -> str:
    """Issue the cursor that continues the deck past a card.

    Args:
        card: The card's key in the deck.
        key: The environment's cursor key.

    Returns:
        The card's key and the server's seal on it.
    """
    return f"{card}.{hmac.new(key, _SEALED + card.encode(), 'sha256').hexdigest()[:32]}"


class RejectionFilter(Protocol):
    """Where a reader's own rejections are told (O-9 A)."""

    def rejected(self, actor: Actor, keys: Sequence[SuggestionKey]) -> Collection[SuggestionKey]:
        """Name which of ``keys`` the actor's own account rejected.

        Args:
            actor: The reader; another account's rejection never counts.
            keys: The titles to check.

        Returns:
            The keys among ``keys`` the account rejected.
        """
        ...


class RejectionStore(RejectionFilter, Protocol):
    """The rejections, read and written for the actor's own account."""

    def refusals(self, actor: Actor) -> Sequence[tuple[SuggestionKey, ...]]:
        """Read every title the actor's own account rejected, each under every id it is known by.

        Args:
            actor: The reader.

        Returns:
            The keys of each title, the one it was rejected under first.
        """
        ...

    def reject(self, actor: Actor, key: SuggestionKey, also: Collection[SuggestionKey] = ()) -> bool:
        """Record that the actor's account rejected a title; one already rejected stays so.

        Args:
            actor: Whose rejection it is.
            key: The title.
            also: The same title at the other providers.

        Returns:
            Whether the account had not rejected it before.
        """
        ...

    def undo(self, actor: Actor, key: SuggestionKey) -> bool:
        """Forget the actor's account's rejection of a title.

        Args:
            actor: Whose rejection it is.
            key: The title.

        Returns:
            Whether the account had rejected it.
        """
        ...


class _IndexReader(Protocol):
    """What is read of the library index to name a seed."""

    def holders(self, provider: str, provider_id: str, kind: FollowKind | None = None) -> list[IndexItem]:
        """Read every row of one kind bearing one provider id, live or not."""
        ...

    def live_folders(self, item_ids: Sequence[ItemId]) -> Mapping[ItemId, set[str]]:
        """Name the folders of each row's live files; a row with none is left out."""
        ...


@dataclass(frozen=True)
class SuggestedMedium:
    """One title of a reader's page.

    Attributes:
        provider: The provider that recommended it.
        provider_id: Its id at that provider: a number, an IMDb id or a slug.
        kind: ``"movie"`` or ``"show"``.
        title: The provider's title.
        year: The release or first-air year, or ``None``.
        rating: The provider's rating, or ``None`` when none came with it.
        poster: The poster's address, or ``None`` when none came with it.
        suggestion_id: The card's handle, which a rejection and its undo address it by.
        reason: Why it is suggested, as a code the interface words.
        seed_key: The title whose recommendation this is (``"tmdb:603"``).
        reason_titles: The titles the reason names: the seed's, or none when nothing holds it or
            the reader may not read the follow that does.
        cursor: The ``after`` that continues the deck past this card.
        ids: The ids the library and the follows know the title by (:func:`media_ref_of`), or
            ``None`` when it has none.
        standing: For a title of the reader's watchlist, that the library holds it, a follow of the
            reader's own holds it, or its own request for the film is out; ``None`` when none.
        season: The season a ``new_season`` card proposes; ``None`` for any other.
        airs_on: When that season starts, or started.
    """

    provider: str
    provider_id: str
    kind: FollowKind
    title: str
    year: int | None
    rating: float | None
    poster: str | None
    reason: SuggestionReason
    seed_key: str
    cursor: str
    suggestion_id: str
    reason_titles: tuple[str, ...] = ()
    ids: MediaRef | None = None
    standing: Standing | None = None
    season: int | None = None
    airs_on: date | None = None


@dataclass(frozen=True)
class SuggestionPage:
    """One page of the deck.

    Attributes:
        items: The cards, in deck order.
        after: The ``after`` that continues the deck, or ``None`` when this page ends it.
        no_source: The recommenders that are no source, and why, when the deck has none to be refilled from;
            told on the deck's first page only (empty when it has one, on a later page, or when this service
            is not told). A reader without ``configuration.view`` is given none to list, the value still true.
        nothing_to_resemble: The deck is empty and nothing is held nor followed: no title can bring a suggestion;
            told on the first page only.
        source: The provider the deck was fed by (the first source that answered, row 924); ``None`` when the
            deck holds no card.
        totals: What there is to discover, by kind: every row of the deck the reader neither owns, follows nor
            rejected, not the page's cards (row 939); on the first page only, ``None`` on a later one, whose
            count would take again the rejections the reader made since.
        plex_total: How many titles of the reader's own Plex watchlist there are to read; on the first page only.
        seasons_total: How many shows with a new season there are to read; on the first page only.
        refresh_cron: The schedule the deck is rebuilt on, told on the first page; ``None`` when nothing rebuilds
            it by itself here, or when this service is not told.
        refresh_told: Whether this page says how the deck is rebuilt.
    """

    items: tuple[SuggestedMedium, ...]
    after: str | None
    no_source: tuple[MissingSource, ...] = ()
    nothing_to_resemble: bool = False
    source: str | None = None
    totals: Mapping[FollowKind, int] | None = None
    plex_total: int | None = None
    seasons_total: int | None = None
    refresh_cron: str | None = None
    refresh_told: bool = False


def media_ref_of(provider: str, provider_id: str, external_ids: Mapping[str, str] | None = None) -> MediaRef | None:
    """Return the ids a title is known by, as the library and the follows key them.

    Args:
        provider: The provider that recommended the title.
        provider_id: Its id at that provider.
        external_ids: The other ids the provider gave beside ``provider_id`` (``"imdb"`` /
            ``"tmdb"`` / ``"tvdb"``); one that is not a well-formed id is left out.

    Returns:
        The ref holding every id that is one: the ids beside ``provider_id``, and ``provider_id``
        itself when it is an IMDb id (``tt…``, whatever the provider) or a TMDB or TVDB number
        (that provider's own). ``None`` when none is: a bare Trakt slug or number names no id the
        library knows.
    """
    imdb: str | None = None
    tmdb: int | None = None
    tvdb: int | None = None
    candidates = dict(external_ids or {})
    if _IMDB_ID.fullmatch(provider_id):
        candidates.setdefault("imdb", provider_id)
    elif provider in ("tmdb", "tvdb"):
        candidates.setdefault(provider, provider_id)
    if _IMDB_ID.fullmatch(candidates.get("imdb", "")):
        imdb = candidates["imdb"]
    if _is_number(candidates.get("tmdb", "")):
        tmdb = int(candidates["tmdb"])
    if _is_number(candidates.get("tvdb", "")):
        tvdb = int(candidates["tvdb"])
    if imdb is None and tmdb is None and tvdb is None:
        return None
    return MediaRef(tvdb_id=tvdb, tmdb_id=tmdb, imdb_id=imdb)


def _is_number(value: str) -> bool:
    """Whether ``value`` is a plain number, as a provider's numeric id is.

    Args:
        value: The text to check.

    Returns:
        ``True`` for ASCII digits only.
    """
    return value.isascii() and value.isdigit()


def _cursor_of(after: str | None, key: bytes) -> str | None:
    """Read the deck key a caller continues from.

    Args:
        after: The ``after`` a previous page gave, or ``None`` to start at the head.
        key: The environment's cursor key.

    Returns:
        The key, or ``None`` for the head.

    Raises:
        AppBadRequest: ``request.invalid`` when ``after`` is not a cursor the server issued.
    """
    if after is None:
        return None
    read = _CURSOR.fullmatch(after)
    if read is None or not hmac.compare_digest(after, _cursor_to(read[1], key)):
        raise AppBadRequest(
            "The cursor is not one the deck gave.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["cursor"]}
        )
    return read[1]


def _key_of(row: SuggestionRow) -> SuggestionKey:
    """Return a row's identity.

    Args:
        row: A deck row.

    Returns:
        ``(provider, provider_id, kind)``.
    """
    return (row.provider, row.provider_id, row.kind)


def rejection_keys(ref: MediaRef | None, kind: str) -> tuple[SuggestionKey, ...]:
    """Name a title as a rejection does, once for each id it is known by.

    Args:
        ref: Its ids, ``None`` when none is known.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        ``(provider, id, kind)`` for TMDB, TVDB and IMDb, those known.
    """
    if ref is None:
        return ()
    known = (("tmdb", ref.tmdb_id), ("tvdb", ref.tvdb_id), ("imdb", ref.imdb_id))
    return tuple((provider, str(one), kind) for provider, one in known if one is not None)


def _every_key(row: SuggestionRow) -> tuple[SuggestionKey, ...]:
    """Name a card under its own id and every other one it carries.

    Args:
        row: A deck row.

    Returns:
        Its identity first.
    """
    return (_key_of(row), *rejection_keys(media_ref_of(row.provider, row.provider_id, row.external_ids), row.kind))


def _names_of(row: SuggestionRow) -> set[str]:
    """Name a card as a title watched is named, under every id it carries.

    Args:
        row: A deck row.

    Returns:
        Its names; none when no id of it is one the library knows.
    """
    ref = media_ref_of(row.provider, row.provider_id, row.external_ids)
    return set() if ref is None else viewed_keys(ref, row.kind)


def _suggestion_id(key: SuggestionKey) -> str:
    """Return the handle a card is addressed by.

    Args:
        key: The title's identity.

    Returns:
        ``<kind>:<provider>:<providerId>``.
    """
    provider, provider_id, kind = key
    return f"{kind}:{provider}:{provider_id}"


def _keyed_by(suggestion_id: str) -> SuggestionKey:
    """Read the title a suggestion id names.

    Args:
        suggestion_id: The handle a card carried.

    Returns:
        ``(provider, provider_id, kind)``.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``suggestionId`` when it is no card's handle.
    """
    read = _SUGGESTION_ID.fullmatch(suggestion_id)
    if read is None:
        raise AppBadRequest(
            "The id is not a suggestion's.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["suggestionId"]}
        )
    return (read["provider"], read["provider_id"], read["kind"])


class _Withheld(tuple[MissingSource, ...]):
    """The sources of a reader who is not told them: none listed, and still « no source », so still true."""

    __slots__ = ()

    def __bool__(self) -> bool:
        """Say the deck has no source, whatever is listed.

        Returns:
            ``True``.
        """
        return True


class Suggestions:
    """Read the suggestions deck for one account, and keep what it rejects."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        open_ownership: Callable[[], HeldReader],
        open_index: Callable[[], AbstractContextManager[_IndexReader]],
        cursor_key: Callable[[], bytes],
        rejections: RejectionStore,
        owner: Callable[[], AccountId],
        bus: EventBus,
        sources_missing: Callable[[], tuple[MissingSource, ...]] | None = None,
        titles: OneTitle | None = None,
        refresh_cron: Callable[[], str | None] | None = None,
        held: Callable[[], Collection[object]] | None = None,
        watchlist: Callable[[Actor], Sequence[SuggestionRow]] | None = None,
        viewed: Callable[[Actor, AcquireStore], Sequence[ViewedSeed]] | None = None,
        new_seasons: Callable[[], Sequence[NewSeason]] | None = None,
        seen: Callable[[Actor], Collection[str]] | None = None,
        episodes_seen: Callable[[Actor], Mapping[str, int]] | None = None,
    ) -> None:
        """Hold the seams; nothing is opened yet.

        Args:
            open_store: Opens the acquire store for one call (closed after it).
            open_ownership: Opens the library's ownership reader for one call (closed after it).
            open_index: Opens a reader of the library index for one call; raises
                ``IndexUnavailable`` when the index cannot be read.
            cursor_key: Reads the key the cursors are sealed under, the same across restarts.
            rejections: The titles each account rejected.
            owner: The account a follow with no requester is the ask of (ruling 9).
            bus: The process's bus, where an account's own deck moving is published.
            sources_missing: Names, per read, the recommenders that are no source when the deck has none to
                be refilled from; ``None`` says nothing of it.
            titles: The titles the library says (row 811): a followed seed the library holds is named as the
                library names it.
            refresh_cron: The schedule the deck is rebuilt on, read at each call; it answers ``None`` when nothing
                rebuilds it by itself. ``None`` itself says nothing of it.
            held: The titles of the library that can bring suggestions; raises ``IndexUnavailable`` when it cannot
                be read. ``None`` says nothing of it.
            watchlist: Reads the actor's own account's Plex watchlist, as last read; ``None`` offers none.
            viewed: Reads the titles the actor's own account watched; ``None`` draws nothing from them.
            new_seasons: Reads the shows of the library with a season to propose; ``None`` offers none.
            seen: Names the titles the actor's own account has seen, a mark by hand included, as ``viewed_keys`` does:
                none is suggested to it. ``None`` leaves none out.
            episodes_seen: Counts the episodes the actor's own account has seen of each show, by the same names;
                ``None`` counts none, so that no new season is proposed.
        """
        self._seen = seen
        self._episodes_seen = episodes_seen
        self._watchlist = watchlist
        self._viewed = viewed
        self._new_seasons = new_seasons
        self._held = held
        self._refresh_cron = refresh_cron
        self._titles = titles
        self._sources_missing = sources_missing
        self._open_store = open_store
        self._open_ownership = open_ownership
        self._open_index = open_index
        self._cursor_key = cursor_key
        self._rejections = rejections
        self._owner = owner
        self._bus = bus

    @requires("readSuggestions")
    def read(
        self,
        actor: Actor,
        after: str | None,
        *,
        limit: int = DEFAULT_LIMIT,
        kind: FollowKind | None = None,
        apart: Apart | None = None,
    ) -> SuggestionPage:
        """Read one page of the deck: what the reader neither owns, follows nor rejected.

        The page is filled from the rows that survive, a film and a show in turn while both are left
        (:mod:`personalscraper.app.acquisition._deck_order`): a title left out costs the page no card.
        ``after`` is the cursor of a card (the previous page's last, or any card of it); a cursor of a
        deck since replaced starts the new deck at its head. The wire carries it opaque, as ``cursor``
        going in and ``nextCursor`` coming out (K3-G13).

        Args:
            actor: Who reads; authorised by ``@requires`` (``acquisition.request``).
            after: The ``after`` of the previous page, ``None`` for the first.
            limit: The most cards the page carries.
            kind: Read films or shows alone; ``None`` reads both. The totals count both all the same.
            apart: Read one of the lists apart in place of the deck, ``kind`` not asked of it: ``plex``, the reader's
                own Plex watchlist in its order; ``seasons``, the library's shows with a new season, the latest first.

        Returns:
            The page; its ``after`` is ``None`` when the deck has no more to read.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``cursor`` when ``after`` is not a cursor the deck gave.
        """
        key = self._cursor_key()
        cursor = _cursor_of(after, key)
        totals: dict[FollowKind, int] | None = None
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            watched = [] if self._watchlist is None else list(self._watchlist(actor))
            offered, standing = (
                self._watched(actor, store, ownership, watched) if apart == "plex" or after is None else ([], [])
            )
            returns = self._seasons(actor, store) if apart == "seasons" or after is None else []
            # THE DECK IS READ WHOLE on every page, the reader's rejections asked once for all of it: its two
            # kinds are laid in turn over all of it, and a first page's totals count exactly what paging to the end
            # serves (row 939).
            own, viewed = ([], {}) if apart is not None and after is not None else self._own_viewed(actor, store)
            deck = [] if apart is not None and after is not None else whole_deck(store)
            left = (
                []
                if apart is not None and after is not None
                else self._left(actor, store, ownership, deck, own, watched)
            )
            if after is None:
                totals = {"movie": 0, "show": 0}
                for row in left:
                    totals[row.kind] += 1
            served: list[_Served]
            if apart == "plex":
                served = _past(offered + standing, cursor)
            elif apart == "seasons":
                served = _past([(row, f"n{row.id}", None) for row, _ in returns], cursor)
            else:
                if kind is not None:
                    left = [row for row in left if row.kind == kind]
                place = cursor if cursor is not None and cursor.startswith("d") else None
                served = [(row, at, None) for row, at in in_turn(left, place, store.suggestions.seen(actor.account_id))]
            served = served[:limit]
            titles = self._seed_titles(actor, store, [row for row, _, _ in served], viewed)
            source = store.suggestions.source() or (own[0].provider if own else None)
            # A DECK THE OTHERS' FOLLOWS ALONE FED is an empty one to a reader who follows nothing. Any other card in it
            # has its own reason not to be shown: rejected, or of the kind not asked.
            drawn = source is not None and any(row.reason != "similar_to_followed" for row in [*deck, *own])
            bare = apart is None and cursor is None and not drawn and self._nothing_to_resemble(actor, store)
        book = self._titles.book() if self._titles is not None and any(one[2] for one in served) else None
        seasons = {_key_of(row): season for row, season in returns}
        items = tuple(
            _medium_of(
                row,
                key,
                card,
                titles.get((row.reason, row.seed_key, row.kind)),
                stands,
                book,
                seasons.get(_key_of(row)),
                sees=actor.holds(Right.PLAYBACK_VIEW),
            )
            for row, card, stands in served
        )
        # A page short of its limit read the deck to its end: nothing follows it.
        missing = (
            () if apart is not None or after is not None or self._sources_missing is None else self._sources_missing()
        )
        # THE SOURCES AND THEIR SECRETS ARE CONFIGURATION (§ 17).
        if missing and not actor.holds(Right.CONFIGURATION_VIEW):
            missing = _Withheld()
        return SuggestionPage(
            items=items,
            after=items[-1].cursor if len(items) == limit else None,
            no_source=missing,
            nothing_to_resemble=bare,
            source=source,
            totals=totals,
            plex_total=None if after is not None else len(offered) + len(standing),
            seasons_total=None if after is not None else len(returns),
            refresh_cron=None if after is not None or self._refresh_cron is None else self._refresh_cron(),
            refresh_told=after is None and self._refresh_cron is not None,
        )

    def _seasons(self, actor: Actor, store: AcquireStore) -> list[tuple[SuggestionRow, NewSeason]]:
        """The shows with a new season the reader neither follows nor rejected, the latest first.

        WHAT THE LIBRARY HOLDS IS EVERYBODY'S: the list says nothing of another account's follow. Rejected, a show never
        comes back in it, whatever season follows. IT IS FOR WHO WATCHES THE SHOW, by the reader's own viewings, marks
        by hand and shared profiles (``is_watched``): one nobody saw is proposed to nobody (the operator, 2027-01-02).

        Args:
            actor: The reader.
            store: The acquire store, open.

        Returns:
            Each as a card, with its season.
        """
        found = [] if self._new_seasons is None else list(self._new_seasons())
        seen = self._episodes_seen(actor) if found and self._episodes_seen is not None else {}
        rows = [
            (
                SuggestionRow(
                    provider=one.provider,
                    provider_id=one.provider_id,
                    kind="show",
                    title=one.title,
                    year=one.year,
                    rating=None,
                    poster=one.poster,
                    reason="new_season",
                    seed_key=f"{one.provider}:{one.provider_id}",
                    refreshed_at=0,
                    id=place,
                    external_ids=dict(one.known_as),
                ),
                one,
            )
            for place, one in enumerate(found, 1)
        ]
        rejected = (
            set(self._rejections.rejected(actor, [key for row, _ in rows for key in _every_key(row)]))
            if rows
            else set()
        )
        follows = self._follows(actor, store)
        return [
            (row, one)
            for row, one in rows
            if is_watched(max((seen.get(name, 0) for name in _names_of(row)), default=0), one.held)
            and rejected.isdisjoint(_every_key(row))
            and not follows(row)
        ]

    def _watched(
        self,
        actor: Actor,
        store: AcquireStore,
        ownership: HeldReader,
        rows: Sequence[SuggestionRow],
    ) -> tuple[list[_Served], list[_Served]]:
        """Split the reader's watchlist, its rejections left out, into what can be taken and what already stands.

        Args:
            actor: The reader.
            store: The acquire store, open.
            ownership: The library's ownership, open.
            rows: The reader's watchlist.

        Returns:
            The titles neither held nor asked for, then those the library holds or a follow asks for.
        """
        rejected = (
            set(self._rejections.rejected(actor, [key for r in rows for key in _every_key(r)])) if rows else set()
        )
        offered: list[_Served] = []
        standing: list[_Served] = []
        follows = self._follows(actor, store)
        for row in rows:
            if not rejected.isdisjoint(_every_key(row)):
                continue
            stands = self._standing(actor, store, ownership, row, follows)
            if stands is None:
                offered.append((row, f"w{row.id}", None))
            else:
                standing.append((row, f"t{row.id}", stands))
        return offered, standing

    def _standing(
        self,
        actor: Actor,
        store: AcquireStore,
        ownership: HeldReader,
        row: SuggestionRow,
        follows: Callable[[SuggestionRow], bool],
    ) -> Standing | None:
        """Say what already stands of a title of the reader's watchlist.

        A held film is held. A show the library holds is said followed when a follow holds it: a
        follow is what brings its episodes. A film asked once is a request, no follow.

        Args:
            actor: The reader: another account's follow or request is not said, the title stays to be taken too.
            store: The acquire store.
            ownership: The library's ownership.
            row: The title.
            follows: Whether a follow of the reader's own holds a title.

        Returns:
            ``"held"``, ``"followed"``, ``"requested"``, or ``None``.
        """
        owned = is_held(ownership, media_ref_of(row.provider, row.provider_id, row.external_ids), row.kind)
        if row.kind == "movie" and owned:
            return "held"
        if follows(row):
            return "followed"
        ref = media_ref_of(row.provider, row.provider_id, row.external_ids)
        if row.kind == "movie" and ref is not None:
            asked = store.follow.find_all_by_ref(ref, kind=row.kind)
            if any(f.removed_at is None and self._asks(actor, store, f) for f in asked):
                return "requested"
        return "held" if owned else None

    def _nothing_to_resemble(self, actor: Actor, store: AcquireStore) -> bool:
        """Whether the reader follows nothing and the library holds no title: what suggestions are drawn from.

        A paused follow is still one: « nothing is followed » would be false over it. Another account's follow is
        none: the silence it would cause would tell of it.

        Args:
            actor: The reader.
            store: The acquire store, open.

        Returns:
            Whether both are empty; false when the library cannot be read, which proves nothing.
        """
        if self._held is None or any(_stands(f) and self._asks(actor, store, f) for f in store.follow.list_all()):
            return False
        try:
            return not self._held()
        except IndexUnavailable:
            log.warning("app.acquisition.suggestions.index_unavailable")
            return False

    def _left(
        self,
        actor: Actor,
        store: AcquireStore,
        ownership: HeldReader,
        rows: Sequence[SuggestionRow],
        own: Sequence[SuggestionRow] = (),
        watched: Sequence[SuggestionRow] = (),
    ) -> list[SuggestionRow]:
        """The rows the reader neither owns, follows, has seen nor rejected, in deck order: what a page may serve.

        Args:
            actor: The reader, whose rejections alone count; asked once for all of ``rows``.
            store: The acquire store, open.
            ownership: The library's ownership, open.
            rows: Rows of the deck, in deck order.
            own: The cards the reader's own viewing brought; each stands for the deck's card of its title.
            watched: The reader's watchlist, whose titles are no suggestion.

        Returns:
            The rows left.
        """
        on_watchlist = {one for row in watched for one in _every_key(row)}
        theirs = {token for row in own for token in row_tokens(row)}
        rows = [
            *own,
            *(row for row in self._own_taste(actor, store, ownership, rows) if row_tokens(row).isdisjoint(theirs)),
        ]
        seen = set() if self._seen is None else set(self._seen(actor))
        # UNDER EVERY ID: a title refused on an exploration page is known by its TMDB id, its card by a slug.
        rejected = set(self._rejections.rejected(actor, [key for r in rows for key in _every_key(r)]))
        follows = self._follows(actor, store)
        return [
            row
            for row in rows
            if rejected.isdisjoint(_every_key(row))
            and on_watchlist.isdisjoint(_every_key(row))
            and not follows(row)
            and seen.isdisjoint(_names_of(row))
            and not is_held(ownership, media_ref_of(row.provider, row.provider_id, row.external_ids), row.kind)
        ]

    def _own_viewed(self, actor: Actor, store: AcquireStore) -> tuple[list[SuggestionRow], dict[str, ViewedSeed]]:
        """Gather the cards the reader's own viewing brought, ranked; another account's viewing brings nothing here.

        Each seed's first card comes before any seed's second; among them the heaviest and latest watched first.

        Args:
            actor: The reader.
            store: The acquire store, open.

        Returns:
            The cards, one per title, and the reader's seeds by the key their cards name.
        """
        seeds = [] if self._viewed is None else list(self._viewed(actor, store))
        if not seeds:
            return [], {}
        by_token = {token: seed for seed in reversed(seeds) for token in seed.tokens}
        watched = set(by_token)
        best: dict[str, ViewedSeed] = {}
        places: dict[str, int] = {}
        cards: list[SuggestionRow] = []
        for row in store.viewed.rows():
            kind, provider, number = row.seed_key.split(":", 2)
            seed = by_token.get((provider, number) if provider == "imdb" else (kind, provider, number))
            if seed is None or not row_tokens(row).isdisjoint(watched):
                continue
            place = places.get(row.seed_key, 0)
            places[row.seed_key] = place + 1
            best[row.seed_key] = seed
            cards.append(replace(row, rank=_rank_of(place, seed, row)))
        taken: set[tuple[str, ...]] = set()
        own: list[SuggestionRow] = []
        for row in sorted(cards, key=lambda one: one.rank or 0):
            if row_tokens(row).isdisjoint(taken):
                taken |= row_tokens(row)
                own.append(row)
        return own, best

    def _own_taste(
        self, actor: Actor, store: AcquireStore, ownership: HeldReader, rows: Sequence[SuggestionRow]
    ) -> list[SuggestionRow]:
        """Leave out the cards only another account's follow brought.

        A card is shown under the first of its seeds that speaks to the reader: a follow of their own, else a title
        the library holds.

        Args:
            actor: The reader.
            store: The acquire store, open.
            ownership: The library's ownership, open.
            rows: Rows of the deck, in deck order.

        Returns:
            The rows left, each with the reason and the seed the reader has.
        """
        told: dict[tuple[str, FollowKind], SuggestionReason | None] = {}

        def reason_of(seed: str, kind: FollowKind) -> SuggestionReason | None:
            """Say what a seed is to the reader; ``None`` when it is another account's alone."""
            if (seed, kind) not in told:
                ref = media_ref_of(*_split_seed(seed))
                follows = [] if ref is None else store.follow.find_all_by_ref(ref, kind=kind)
                if any(_stands(f) and self._asks(actor, store, f) for f in follows):
                    told[(seed, kind)] = "similar_to_followed"
                else:
                    # UNDER EVERY ID THE FOLLOW KNOWS: the refresh names a title both followed and held by the follow's
                    # first id, which the library may not bear.
                    known = (ref, *(f.media_ref for f in follows))
                    told[(seed, kind)] = (
                        "similar_to_owned" if any(is_held(ownership, one, kind) for one in known) else None
                    )
            return told[(seed, kind)]

        left: list[SuggestionRow] = []
        for row in rows:
            if row.reason != "similar_to_followed":
                left.append(row)
                continue
            seeds = (row.seed_key, *row.also_seeds)
            mine = [(seed, reason) for seed in seeds if (reason := reason_of(seed, row.kind)) is not None]
            if mine:
                seed, reason = next((one for one in mine if one[1] == "similar_to_followed"), mine[0])
                left.append(replace(row, seed_key=seed, reason=reason))
        return left

    @requires("showOtherSuggestions")
    def show_others(self, actor: Actor, shown: Sequence[str], kind: FollowKind | None) -> bool:
        """Put the cards the actor's account was shown behind those it was not; nothing is rejected.

        Once every card left of what is read was shown, its marks are forgotten and the deck starts again.
        Nothing is published: only the reader's own gesture moves their deck, and this is it.

        Args:
            actor: Whose gesture it is; authorised by ``@requires`` (``acquisition.request``).
            shown: The handles of the cards the reader had in front of them.
            kind: The kind read alone, ``None`` for both.

        Returns:
            Whether the deck starts again.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``suggestionId`` when a handle is no card's.
        """
        keys = [_keyed_by(one) for one in shown]
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            store.suggestions.mark_seen(actor.account_id, keys)
            # THE SAME CARDS AS A PAGE SERVES.
            watched = [] if self._watchlist is None else list(self._watchlist(actor))
            own, _ = self._own_viewed(actor, store)
            cards = self._left(actor, store, ownership, whole_deck(store), own, watched)
            read = [_key_of(row) for row in cards if kind is None or row.kind == kind]
            marked = store.suggestions.seen(actor.account_id)
            restarted = bool(read) and all(key in marked for key in read)
            if restarted:
                store.suggestions.forget_seen(actor.account_id, read)
        return restarted

    @requires("rejectSuggestion")
    def reject(self, actor: Actor, suggestion_id: str) -> None:
        """Reject a card for the actor's account alone (O-9 A): its deck no longer holds the title.

        A title the account already rejected stays rejected.

        Args:
            actor: Whose rejection it is; authorised by ``@requires`` (``acquisition.request``).
            suggestion_id: The card's handle.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``suggestionId`` when it is no card's handle.
            AppNotFound: ``suggestion.not_found`` when no card of the reader's deck bears it.
        """
        title = _keyed_by(suggestion_id)
        with closing(self._open_store()) as store:
            card = store.suggestions.card(*title)
            # THE DECK HOLDS FOR THIS READER THE CARDS A PAGE MAY SERVE IT, by the same rule (:meth:`_own_taste`):
            # any other is no card to it.
            if card is not None:
                with closing(self._open_ownership()) as ownership:
                    card = next(iter(self._own_taste(actor, store, ownership, [card])), None)
            if card is None:
                card = next((row for row in self._own_viewed(actor, store)[0] if _key_of(row) == title), None)
        if card is None and self._watchlist is not None:
            card = next((row for row in self._watchlist(actor) if _key_of(row) == title), None)
        if card is None:
            with closing(self._open_store()) as store:
                card = next((row for row, _ in self._seasons(actor, store) if _key_of(row) == title), None)
        if card is None:
            raise AppNotFound("No card of the deck bears this id.", code=RefusalCode.SUGGESTION_NOT_FOUND)
        if self._rejections.reject(actor, title, _every_key(card)[1:]):
            self._bus.emit(SuggestionsChanged(account_ids=(actor.account_id,)))

    @requires("undoSuggestionRejection")
    def undo_rejection(self, actor: Actor, suggestion_id: str) -> None:
        """Undo the actor's account's rejection of a card.

        The account's rejections are read, never the deck: a title a later deck dropped is undone too.

        Args:
            actor: Whose rejection it is; authorised by ``@requires`` (``acquisition.request``).
            suggestion_id: The card's handle.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``suggestionId`` when it is no card's handle.
            AppNotFound: ``suggestion.not_found`` when the account holds no rejection of it.
        """
        if not self._rejections.undo(actor, _keyed_by(suggestion_id)):
            raise AppNotFound("This account rejected no suggestion of this id.", code=RefusalCode.SUGGESTION_NOT_FOUND)
        self._bus.emit(SuggestionsChanged(account_ids=(actor.account_id,)))

    def _seed_titles(
        self,
        actor: Actor,
        store: AcquireStore,
        rows: Sequence[SuggestionRow],
        viewed: Mapping[str, ViewedSeed],
    ) -> dict[_Seed, str]:
        """Name the seeds of a page's cards by their titles, each seed read once.

        A followed seed's title is its standing follow's, told to a reader of that follow alone; an
        owned one's is the library's, read through the index (opened only when a card asks it) off a
        row a live file holds.

        Args:
            actor: Who reads: the follows named are those it may read.
            store: The acquire store (the follows).
            rows: The page's rows.
            viewed: The reader's own watched titles by the key their cards name.

        Returns:
            ``(reason, seed_key, kind)`` → the title, for the seeds something still holds and the
            reader may be told; the owned ones are all absent when the index cannot be read.
        """
        titles: dict[_Seed, str] = {}
        seeds = dict.fromkeys((r.reason, r.seed_key, r.kind) for r in rows)
        for reason, seed_key, kind in seeds:
            if reason == "similar_to_viewed" and (title := self._watched_title(viewed.get(seed_key))):
                titles[(reason, seed_key, kind)] = title
            if reason != "similar_to_followed":
                continue
            ref = media_ref_of(*_split_seed(seed_key))
            follows = [] if ref is None else store.follow.find_all_by_ref(ref, kind=kind)
            title = next((f.shown_title for f in follows if _stands(f) and self._reads(actor, store, f)), None)
            if title is not None:
                # ONE TITLE PER MEDIUM (row 811): the library's when it holds the seed.
                if self._titles is not None:
                    title = self._titles.book().of(ref, "movie" if kind == "movie" else "show", title)
                titles[(reason, seed_key, kind)] = title
        owned = [seed for seed in seeds if seed[0] == "similar_to_owned"]
        if not owned:
            return titles
        try:
            with self._open_index() as index:
                for reason, seed_key, kind in owned:
                    held = [item for item in index.holders(*_split_seed(seed_key), kind=kind) if item.title]
                    live = index.live_folders([item.item_id for item in held])
                    title = next((item.title for item in held if item.item_id in live), None)
                    if title is not None:
                        titles[(reason, seed_key, kind)] = title
        except IndexUnavailable:
            log.warning("app.acquisition.suggestions.index_unavailable")
        return titles

    def _watched_title(self, seed: ViewedSeed | None) -> str | None:
        """Name a title the reader watched: the library's when it holds it, else Plex's (row 811).

        Args:
            seed: The watched title, ``None`` when the card's is no longer among the reader's.

        Returns:
            Its title, ``None`` when none is known.
        """
        if seed is None:
            return None
        if self._titles is None:
            return seed.title or None
        return self._titles.book().of(seed.ref, "movie" if seed.kind == "movie" else "show", seed.title) or None

    def _follows(self, actor: Actor, store: AcquireStore) -> Callable[[SuggestionRow], bool]:
        """Read the reader's own standing follows once, to tell which titles they hold by a provider id.

        READ ONCE FOR THE WHOLE DECK: asked title by title, the follows were searched hundreds of times for a page.

        The comparison is within the title's kind (TMDB numbers films and shows apart). A row stands when its
        scope is ``follow`` and it is not removed; a paused follow stands. Another account's follow hides
        nothing: a title missing from a reader's deck told it what its neighbour follows, and one the reader may
        see is offered to be followed too (operator, 2026-12-30).

        Args:
            actor: The reader.
            store: The acquire store.

        Returns:
            Whether at least one such follow holds a deck row's title; ``False`` for an id no follow can hold.
        """
        held = {
            token
            for follow in store.follow.list_all()
            if _stands(follow) and self._asks(actor, store, follow)
            for token in _ref_tokens(follow.media_ref, follow.kind)
        }

        def holds(row: SuggestionRow) -> bool:
            """Whether one of them holds a deck row's title."""
            ref = media_ref_of(row.provider, row.provider_id, row.external_ids)
            return ref is not None and not held.isdisjoint(_ref_tokens(ref, row.kind))

        return holds

    def _asks(self, actor: Actor, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether the reader is one of a follow's own requesters.

        Args:
            actor: Who reads.
            store: The acquire store (the follow's requesters).
            row: The follow's row.

        Returns:
            ``True`` for a requester of the follow, whatever else its role reads.
        """
        follow = None if row.id is None else FollowRepository(store).get_by_id(FollowId(row.id))
        return follow is not None and follow.ask_of(actor.account_id, owner=self._owner()) is not None

    def _reads(self, actor: Actor, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether the reader may read a follow, and so be told its title (DESIGN § 2.3).

        Args:
            actor: Who reads.
            store: The acquire store (the follow's requesters).
            row: The follow's row.

        Returns:
            ``True`` for a requester of the follow, or a holder of ``acquisition.see.others``.
        """
        follow = None if row.id is None else FollowRepository(store).get_by_id(FollowId(row.id))
        return follow is not None and follow.readable_by(actor, self._owner())


def _ref_tokens(ref: MediaRef, kind: str) -> set[tuple[str, ...]]:
    """Name a medium by each of its ids, as ``FollowStore.find_all_by_ref`` compares them.

    Args:
        ref: Its ids.
        kind: ``"movie"`` or ``"show"``: TVDB and TMDB number them apart, IMDb together.

    Returns:
        One token per id it carries.
    """
    numbered = {
        (kind, name, str(one)) for name, one in (("tvdb", ref.tvdb_id), ("tmdb", ref.tmdb_id)) if one is not None
    }
    return numbered | ({("imdb", ref.imdb_id)} if ref.imdb_id is not None else set())


def whole_deck(store: AcquireStore) -> list[SuggestionRow]:
    """Read the deck whole, in deck order.

    Args:
        store: The acquire store, open.

    Returns:
        Every row of the deck.
    """
    rows: list[SuggestionRow] = []
    cursor: int | None = None
    while batch := store.suggestions.after(cursor, _BATCH):
        rows.extend(batch)
        cursor = batch[-1].id
    return rows


def _rank_of(place: int, seed: ViewedSeed, row: SuggestionRow) -> int:
    """Order the cards the reader's viewing brought: a number that stays while the seed is not watched again.

    Args:
        place: The card's place among its seed's.
        seed: The watched title.
        row: The card.

    Returns:
        Below ``2**40``: the place, then how heavy the seed is, then how lately it was watched, then the card.
    """
    later = (1 << 25) - 1 - int(seed.watched_at // 600)
    return (
        (min(place, 15) << 36) | (int(seed.weight) << 34) | (later << 9) | (zlib.crc32(row.provider_id.encode()) % 512)
    )


def _stands(row: FollowedSeries) -> bool:
    """Whether a row is a follow still held: of scope ``follow`` and not removed (paused included).

    Args:
        row: The ``followed_series`` row.

    Returns:
        ``False`` for a one-off request and a removed follow.
    """
    return row.scope == "follow" and row.removed_at is None


def _split_seed(seed_key: str) -> tuple[str, str]:
    """Split a seed's name in the deck (``"tvdb:81189"``) into its provider and id.

    Args:
        seed_key: The name.

    Returns:
        ``(provider, provider_id)``.
    """
    provider, _, provider_id = seed_key.partition(":")
    return provider, provider_id


def _past(cards: Sequence[_Served], cursor: str | None) -> list[_Served]:
    """Return the cards of a list apart past a place: the watchlist's to take (``w``) before those that stand (``t``).

    Args:
        cards: The cards, in the order they are read.
        cursor: The card to continue past, ``None`` for the head; a place of the deck is the head.

    Returns:
        The cards after it, in order.
    """
    if cursor is None or cursor.startswith("d"):
        return list(cards)
    group, place = cursor[0], int(cursor.lstrip("wtn"))
    return [one for one in cards if (one[1][0] == "t", one[0].id or 0) > (group == "t", place)]


def _medium_of(
    row: SuggestionRow,
    key: bytes,
    card: str,
    seed_title: str | None,
    standing: Standing | None,
    book: TitleBook | None,
    season: NewSeason | None = None,
    *,
    sees: bool,
) -> SuggestedMedium:
    """Map a deck row to a card.

    Args:
        row: The deck row, its key set.
        key: The environment's cursor key.
        card: What the row's cursor names it by.
        seed_title: The title of the row's seed, ``None`` when nothing holds it.
        standing: What already stands of the title.
        book: The library's titles, for a title that stands: one title per medium (row 811).
        season: The season a show with a new one is proposed for.
        sees: Whether the reader may see viewings (``playback.view``). NOBODY ELSE IS TOLD THAT THEIRS ARE KEPT (the
            operator, 2027-01-02): a card drawn from them is then ``for_you``, and names no title.

    Returns:
        The card; its cursor continues the deck past the row.
    """
    ref = media_ref_of(row.provider, row.provider_id, row.external_ids)
    hidden = row.reason == "similar_to_viewed" and not sees
    title = row.title
    if standing is not None and book is not None and ref is not None:
        title = book.of(ref, "movie" if row.kind == "movie" else "show", title)
    return SuggestedMedium(
        season=None if season is None else season.season,
        airs_on=None if season is None else season.airs_on,
        standing=standing,
        provider=row.provider,
        provider_id=row.provider_id,
        kind=row.kind,
        title=title,
        year=row.year,
        rating=row.rating,
        poster=row.poster,
        reason="for_you" if hidden else row.reason,
        seed_key="" if hidden else row.seed_key,
        cursor=_cursor_to(card, key),
        suggestion_id=_suggestion_id(_key_of(row)),
        reason_titles=() if seed_title is None or hidden else (seed_title,),
        ids=ref,
    )
