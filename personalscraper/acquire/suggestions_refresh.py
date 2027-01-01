"""The suggestions deck's refresh: recommendations over the follows' and the library's ids (K3 P11c).

``personalscraper acquisition-suggestions-refresh`` is the deck's only writer. It seeds the
providers' recommendations with the titles an account follows (first: an explicit signal) and the
titles the library holds, then replaces the deck in one transaction. The library's titles come in
through a callable: ``acquire/`` never imports the indexer, and the application layer reads the
library THROUGH THE INDEXER (``app.acquisition.held_titles``), never ``library.db`` by SQL.

Politeness, as ``library-catalogue-refresh``'s: a deck refreshed within
:data:`DEFAULT_MIN_INTERVAL_S` is not built again (unless forced): its run asks the seeds never asked
yet (titles held or followed since) and ADDS what they bring. A run takes both kinds in turn. Where the
personal cards leave a kind short, the titles popular now complete it
(:mod:`personalscraper.acquire.suggestion_popular`). At most ``max_seeds`` seeds
are asked per run. The seeds rotate: the store remembers when each was asked
(``suggestion_seed``) and a run takes the seeds least recently asked first, the follows before the
library among equals, so the seeds a run left over are the next run's first. A provider failure on
one seed is counted and the run goes on (that seed is not marked asked, and is retried first); a
run in which no provider gave a title leaves the previous deck and its date untouched, so an outage
neither empties the deck nor makes it look fresh. A title that two seeds recommend is stored once,
under the first seed that reaches it in the round-by-round walk, the others kept beside it.

A title that left the library and the follows is no source any more: every run, a fresh deck's and one no provider
answers included, first withdraws what it alone brought (:func:`_withdraw_departed`). The seeds are read before
anything is written, so a library that cannot be read removes nothing; the titles of an unplugged disk stay in the
index, and stay sources.

Each provider is asked by the id it numbers titles with (TMDB's, TVDB's; IMDb's for Trakt and the
rest): a seed holding no such id costs the provider no call and the run no slot.

The sources are asked in priority order and the deck is fed by the FIRST that answers with a title it can show
(row 924): a source that refuses our key (401, 403) or does not answer leaves the turn to the next, and is never
the reason a deck another source can fill stays empty. A TMDB show card is given its TVDB id before it is stored
(the library knows most shows by it); a card whose ids could not be read is left out. Then the deck's cards take
their title in the configured metadata language and their poster from TMDB by their TMDB id (rows 941, 942),
stored with the instant TMDB answered (``details_at``), at most :data:`DEFAULT_MAX_DETAILS` calls a run. A show
TVDB knows then takes TVDB's title: its sheet is TVDB's answer, and a card names what it opens.

Each run that asks keeps, per source it asked, how its calls ended (``suggestion_source``, row 916): a call answered;
none did and one was refused (401, 403: the source refuses our key); none did and none was refused (an outage). It is
derived here and only here, written before the run returns whatever the deck became; the screens read it served.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable

import requests

from personalscraper.acquire._suggestion_store import undetailed_rows
from personalscraper.acquire.domain import FollowKind, SourceOutcomeRow, SuggestionReason, SuggestionRow
from personalscraper.acquire.suggestion_popular import (
    MAX_PAGES,
    POPULAR,
    POPULAR_FLOOR,
    POPULAR_SEED,
    PopularReader,
    RejectedKey,
    is_short,
    row_tokens,
)
from personalscraper.api._contracts import ApiError, CircuitOpenError, MediaType
from personalscraper.api.metadata._base import MediaDetails, Recommendation, TitleCard
from personalscraper.api.metadata.title_mode import TitleMode, title_mode
from personalscraper.core._contracts import AUTH_HTTP_STATUSES
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore

log = get_logger("acquire.suggestions_refresh")

__all__ = [
    "DEFAULT_MAX_DETAILS",
    "DEFAULT_MAX_SEEDS",
    "DEFAULT_MIN_INTERVAL_S",
    "CardReader",
    "HeldTitle",
    "IdsReader",
    "Recommender",
    "SheetTitleReader",
    "SuggestionsRefreshReport",
    "awaits_card_titles",
    "refresh_suggestions",
]

#: A deck refreshed less than this long ago is not asked again. Six days, not a week: the job runs
#: daily, its runs start a few seconds apart, and a gate of exactly seven days would skip the run that
#: starts a second earlier than the one a week before. The runs in between only complete the cards.
DEFAULT_MIN_INTERVAL_S: Final[int] = 6 * 86400

#: Seeds asked in one run unless the operator says otherwise (each costs one call per provider).
DEFAULT_MAX_SEEDS: Final[int] = 25

#: The ``MediaRef`` field a provider numbers titles with; every other provider is asked by IMDb id.
_NATIVE_ID: Final[dict[str, str]] = {"tmdb": "tmdb_id", "tvdb": "tvdb_id"}

#: TMDB calls one run spends completing cards (a show's ids, a card's title and poster). It follows TMDB's own
#: limit, not the deck's size: the client's limiter holds it at 40 a second, so a new deck of some five hundred
#: cards completes in its own run (about 13 s), and what a run left out the next day's takes; it
#: stays a bound, the cards past it taken by the next run (``details_remaining``).
DEFAULT_MAX_DETAILS: Final[int] = 1000

#: TMDB's « no such id »: an answer, not an outage.
_NOT_FOUND: Final[int] = 404

#: TMDB's « too many requests »: the run asks it nothing more, the cards left wait for a later refresh.
_TOO_MANY: Final[int] = 429

#: The provider a card's title, poster and ids are read from, by its id there (rows 941, 942).
_DETAILS_PROVIDER: Final[str] = "tmdb"

#: What a TMDB completion call raises when TMDB or the way to it fails: an HTTP answer that is no success, an open
#: circuit, a timeout or a lost connection. Anything else is a defect of ours, never taken for an outage.
_TRANSPORT_FAILURES: Final = (ApiError, CircuitOpenError, requests.RequestException)

#: The rows read at a time when the whole stored deck is read.
_DECK_PAGE: Final[int] = 500


class Recommender(Protocol):
    """A provider that recommends: the registry's ``RecommendationProvider``, with its name."""

    provider_name: str

    def get_recommendations(self, media_id: str, media_type: MediaType) -> list[Recommendation]:
        """Fetch the titles related to ``media_id``.

        Args:
            media_id: The seed's id in the provider's own numbering.
            media_type: ``"movie"`` or ``"tv"``.

        Returns:
            The recommendations, possibly none.
        """
        ...


@runtime_checkable
class IdsReader(Protocol):
    """A source whose show cards are numbered by its own id alone and who gives a show's other ids (TMDB)."""

    def get_external_ids(self, tv_id: str) -> dict[str, str]:
        """Return the ids a show is known by elsewhere.

        Args:
            tv_id: The show's id at this source.

        Returns:
            ``"tvdb"`` / ``"imdb"`` → the id as text, for those it knows.
        """
        ...


class CardReader(Protocol):
    """Reads what a card shows of a title by its TMDB id: the title in the configured language, the poster."""

    def get_title_card(self, tmdb_id: str, media_type: MediaType) -> TitleCard:
        """Read one title.

        Args:
            tmdb_id: The title's TMDB id.
            media_type: ``"movie"`` or ``"tv"``.

        Returns:
            Its title, poster and, for a show, ids.
        """
        ...


class SheetTitleReader(Protocol):
    """Reads a show as its sheet does (TVDB): its title in the configured language, else its default one."""

    def get_series(self, series_id: int) -> MediaDetails:
        """Read one show.

        Args:
            series_id: The show's TVDB id.

        Returns:
            Its details, whose title is the sheet's.
        """
        ...


class CardStore(Protocol):
    """Where cards waiting for their title and poster are read and written."""

    def undetailed(self) -> list[SuggestionRow]:
        """Return the cards TMDB has not answered for, their key set."""
        ...

    def set_details(
        self, row_id: int, *, title: str, poster: str | None, external_ids: Mapping[str, str], details_at: int
    ) -> None:
        """Write what TMDB answered for one card."""
        ...


class CardDeck(Protocol):
    """A store of cards: the acquire store, or an account's watchlist being read."""

    @property
    def suggestions(self) -> CardStore:
        """The cards."""
        ...


class _Budget:
    """The TMDB calls a run may still spend completing cards."""

    def __init__(self, calls: int) -> None:
        """Hold the bound.

        Args:
            calls: The most calls the run spends.
        """
        self._left = calls

    def take(self) -> bool:
        """Spend one call when one is left.

        Returns:
            Whether the call may be made.
        """
        if self._left <= 0:
            return False
        self._left -= 1
        return True

    @property
    def left(self) -> int:
        """The calls not spent."""
        return self._left

    def stop(self) -> None:
        """Spend what is left: TMDB asked us to slow down (429), and hammering it would only prolong that."""
        self._left = 0


#: A title the library holds: its provider ids and its kind.
type HeldTitle = tuple[MediaRef, FollowKind]


@dataclass(frozen=True)
class SuggestionsRefreshReport:
    """What one refresh run did.

    Attributes:
        asked: Provider calls that answered.
        failed: Provider calls that failed (the run went on; a source that refused our key is asked once).
        stored: Titles the new deck holds; ``0`` when the deck was left as it was.
        remaining: Seeds not asked in this run because ``max_seeds`` was reached (they come first
            in the next run).
        fresh: Whether the run asked nobody because the deck is younger than the interval.
        details_remaining: Cards holding a TMDB id whose title and poster TMDB has not answered for yet (the
            run's bound reached, or a failed call): the next run takes them.
        calls_left: What the run did not spend of ``max_details``: the library's synopses are asked with it.
        withdrawn: Cards that left with the titles, no longer held nor followed, that alone brought them.
    """

    asked: int = 0
    failed: int = 0
    stored: int = 0
    remaining: int = 0
    fresh: bool = False
    details_remaining: int = 0
    calls_left: int = 0
    withdrawn: int = 0


@dataclass(frozen=True)
class _Seed:
    """One title the providers are asked for recommendations of.

    Attributes:
        ref: Its provider ids.
        kind: ``"movie"`` or ``"show"``.
        reason: The code its recommendations carry.
        key: Its name in the deck (``"tvdb:81189"``).
    """

    ref: MediaRef
    kind: FollowKind
    reason: SuggestionReason
    key: str


def _identity(ref: MediaRef, kind: FollowKind) -> set[tuple[str, ...]]:
    """Return the tokens by which two sources of one title are recognised.

    TMDB and TVDB number films and shows apart, so their ids are tokens within a kind; an IMDb
    id numbers both together.

    Args:
        ref: The title's provider ids.
        kind: Its kind.

    Returns:
        One token per id the ref holds.
    """
    tokens: set[tuple[str, ...]] = set()
    if ref.tvdb_id is not None:
        tokens.add((kind, "tvdb", str(ref.tvdb_id)))
    if ref.tmdb_id is not None:
        tokens.add((kind, "tmdb", str(ref.tmdb_id)))
    if ref.imdb_id is not None:
        tokens.add(("imdb", ref.imdb_id))
    return tokens


def _key_of(ref: MediaRef) -> str:
    """Name a title by its first id: TVDB, TMDB, then IMDb.

    Args:
        ref: The title's provider ids (at least one set).

    Returns:
        ``"tvdb:81189"``, ``"tmdb:603"`` or ``"imdb:tt0133093"``.
    """
    if ref.tvdb_id is not None:
        return f"tvdb:{ref.tvdb_id}"
    if ref.tmdb_id is not None:
        return f"tmdb:{ref.tmdb_id}"
    return f"imdb:{ref.imdb_id}"


def _seeds(store: AcquireStore, library_titles: Callable[[], Iterable[HeldTitle]]) -> list[_Seed]:
    """Gather the seeds: the standing active follows, then the library's live titles.

    A title both followed and held is one seed, the follow's.

    Args:
        store: The acquire store (the follows).
        library_titles: Reads the titles the library holds, most recently added first.

    Returns:
        The seeds, the follows first, the library most recently added first (the order of the
        seeds no run has asked yet; :func:`refresh_suggestions` reorders the others by their age).
    """
    seeds: list[_Seed] = []
    seen: set[tuple[str, ...]] = set()

    def add(ref: MediaRef, kind: FollowKind, reason: SuggestionReason) -> None:
        tokens = _identity(ref, kind)
        if tokens & seen:
            return
        seen.update(tokens)
        seeds.append(_Seed(ref=ref, kind=kind, reason=reason, key=_key_of(ref)))

    for follow in store.follow.list_active():
        add(follow.media_ref, follow.kind, "similar_to_followed")
    for ref, kind in library_titles():
        add(ref, kind, "similar_to_owned")
    return seeds


def _withdraw_departed(store: AcquireStore, standing: Sequence[_Seed]) -> int:
    """Take out of the deck what only titles that are neither held nor followed any more brought to it.

    A card another standing title recommends too stays where it is, under that title. A title is recognised by any of
    its ids, so one whose first id changed (a show that gained its TVDB id) has not departed.

    Args:
        store: The acquire store.
        standing: The titles held or followed now.

    Returns:
        How many cards left.
    """
    reasons: dict[tuple[str, ...], SuggestionReason] = {}
    for seed in standing:
        for token in _identity(seed.ref, seed.kind):
            reasons.setdefault(token, seed.reason)
    names = {":".join(token[-2:]) for token in reasons}

    def reason_of(key: str, kind: FollowKind) -> SuggestionReason | None:
        """Say why a seed counts for a card of its kind; ``None`` once it departed."""
        provider, _, number = key.partition(":")
        return reasons.get((provider, number) if provider == "imdb" else (kind, provider, number))

    gone: list[int] = []
    moved: list[SuggestionRow] = []
    for row in _deck(store):
        assert row.id is not None  # read from the store
        if row.reason == POPULAR:
            continue  # no title brought it: none can take it away
        keys = (row.seed_key, *row.also_seeds)
        left = [key for key in keys if reason_of(key, row.kind) is not None]
        if not left:
            gone.append(row.id)
        elif len(left) < len(keys):
            reason = reason_of(left[0], row.kind) or row.reason
            moved.append(replace(row, seed_key=left[0], also_seeds=tuple(left[1:]), reason=reason))
    departed = [key for key in store.suggestions.seeds_asked_at() if key not in names]
    if gone or moved or departed:
        store.suggestions.withdraw(departed, gone, moved)
        log.info(
            "acquire.suggestions_refresh.withdrawn", cards=len(gone), kept_by_others=len(moved), seeds=len(departed)
        )
    return len(gone)


def _with_every_seed(
    row: SuggestionRow, source: _Source, previous: dict[tuple[str, str, str], SuggestionRow]
) -> SuggestionRow:
    """Name beside a card's seed every other title that recommends it.

    Args:
        row: The card, under the first seed that reached it.
        source: What the source answered, seed by seed.
        previous: The previous deck: a seed this run did not ask keeps what it brought there.

    Returns:
        The card, its ``also_seeds`` set.
    """
    identity = _identity_of(row)
    now = [seed.key for seed, rows in source.answers if any(_identity_of(one) == identity for one in rows)]
    before = previous.get(identity)
    earlier = () if before is None or before.reason == POPULAR else (before.seed_key, *before.also_seeds)
    others = dict.fromkeys([*now, *(key for key in earlier if key not in source.asked_seeds)])
    others.pop(row.seed_key, None)
    return replace(row, also_seeds=tuple(others))


def _native_id(provider: Recommender, ref: MediaRef) -> str | None:
    """Return the id a provider is asked a seed by.

    Args:
        provider: The recommending provider.
        ref: The seed's provider ids.

    Returns:
        The id in the provider's numbering; ``None`` when the seed holds none.
    """
    value = getattr(ref, _NATIVE_ID.get(provider.provider_name, "imdb_id"))
    return None if value is None else str(value)


def refresh_suggestions(
    store: AcquireStore,
    library_titles: Callable[[], Iterable[HeldTitle]],
    providers: Sequence[Recommender],
    *,
    now: int,
    max_seeds: int,
    min_interval_s: int = DEFAULT_MIN_INTERVAL_S,
    force: bool = False,
    cards: CardReader | None = None,
    show_titles: SheetTitleReader | None = None,
    max_details: int = DEFAULT_MAX_DETAILS,
    popular: PopularReader | None = None,
    rejected: Sequence[Collection[RejectedKey]] = (),
    floor: int = POPULAR_FLOOR,
) -> SuggestionsRefreshReport:
    """Rebuild the suggestions deck from the first source that answers, politely, then complete its cards.

    The sources are asked in priority order, each over the seeds alone; the first whose answers hold a title the
    deck can show replaces the deck, and the ones after it are not asked (row 924). A source that refuses our key
    (401, 403) is not asked again in the run. When no source gives a title, the previous deck and its date stand.
    A seed whose ask failed keeps the cards the previous deck held for it from that source; a seed that answered
    with nothing loses them (row 676).
    Before that, and whatever follows, what only departed titles brought leaves the deck.
    The deck's cards then take their title in the configured metadata language and their poster from TMDB
    (``cards``), at most ``max_details`` calls a run, the rest taken by the next run (rows 941, 942); that pass
    runs on a fresh deck too.

    Args:
        store: The acquire store (the follows read, the deck written).
        library_titles: Reads the titles the library holds (through the indexer), most recently added first.
        providers: The recommending providers, in priority order; none means nothing is asked.
        now: Current unix time (stamped as ``refreshed_at``).
        max_seeds: The most seeds asked of one source in this run; the least recently asked go first.
        min_interval_s: A deck refreshed less than this long ago is not asked again.
        force: Ask even when the deck is fresh.
        cards: Reads a card's title, poster and ids from TMDB by its TMDB id; ``None`` completes nothing.
        show_titles: Reads a show as its sheet does, by its TVDB id; ``None`` leaves TMDB's title on every card.
        max_details: The most provider calls the run spends completing cards.
        popular: Says what is popular now, to complete a kind left short; ``None`` completes nothing.
        rejected: Each account's rejections: a kind is short when one account is left short of it.
        floor: The fewest cards of each kind an account is left with.

    Returns:
        The run's report.

    Raises:
        Exception: Whatever a TMDB completion call raised that is no transport failure (a defect of ours, a parser
            that cannot read an answer), logged with its traceback: the run settles in error rather than retry it
            at every card and every run (see :func:`_complete_ids` and :func:`_complete_details` for what stands).
    """
    budget = _Budget(max_details)
    standing = _seeds(store, library_titles)
    withdrawn = _withdraw_departed(store, standing)

    last = store.suggestions.refreshed_at()
    fresh = not force and last is not None and now - last < min_interval_s

    def settled(report: SuggestionsRefreshReport) -> SuggestionsRefreshReport:
        """Complete the deck and its cards, then report the run with the calls it has left."""
        if popular is not None:
            _fill_popular(store, popular, standing, rejected, floor, now, budget, renew=not fresh)
        details_remaining = _complete_details(store, cards, show_titles, now, budget)
        return replace(report, details_remaining=details_remaining, calls_left=budget.left, withdrawn=withdrawn)

    last_asked = store.suggestions.seeds_asked_at()
    if fresh:
        assert last is not None  # a fresh deck has its date
        # A SEED NO SOURCE CAN BE ASKED BY is never asked: it must not make every run ask.
        never_asked = _in_turn(
            [
                seed
                for seed in standing
                if seed.key not in last_asked and any(_native_id(one, seed.ref) is not None for one in providers)
            ]
        )
        if not never_asked:
            return settled(SuggestionsRefreshReport(fresh=True))
        return settled(_add_new_seeds(store, providers, never_asked, last, now, max_seeds, budget, show_titles))
    if not providers:
        # A WARNING, NOT AN INFO: a run that asked nobody must not read as a quiet success (dev audit D25). The run
        # itself stays a success (a job red for good on an instance without Trakt would be a false defect);
        # the deck read tells the reader why it stays empty.
        log.warning("acquire.suggestions_refresh.no_provider")
        return settled(SuggestionsRefreshReport())

    # Least recently asked first; the sort is stable, so seeds never asked keep the follows-first order.
    seeds = _in_turn(sorted(standing, key=lambda s: last_asked.get(s.key, -1)))
    previous = {_identity_of(row): row for row in _deck(store)}
    asked = failed = remaining = 0
    answered_seeds: dict[str, int] = {}
    tallies: dict[str, _Tally] = {}
    for provider in providers:
        source = _ask_source(provider, seeds, now, max_seeds)
        tallies[provider.provider_name] = source.tally
        asked += source.answered
        failed += source.failed
        remaining = source.remaining
        answered_seeds.update(source.asked_seeds)
        laid = _interleaved(source.answers)
        if show_titles is not None:
            # NO SOURCE GIVES A SHOW ITS SHEET'S TITLE, TMDB's own recommendations included: it is read below.
            laid = [replace(row, details_at=None) if row.kind == "show" else row for row in laid]
        laid = [_carried(_with_every_seed(row, source, previous), previous) for row in laid]
        rows = _complete_ids(provider, laid, budget)
        if not rows:
            continue  # nothing this source gave can be shown: the next source is asked (row 924)
        rows += _kept_for_failed_seeds(provider, source, previous, rows)
        # THE POPULAR ONES STAND until they are taken again, which a silent source leaves undone.
        rows += _popular_beside(previous.values(), rows)
        _record_outcomes(store, tallies, now)
        store.suggestions.replace_deck(rows, asked_seeds=source.asked_seeds)
        return settled(SuggestionsRefreshReport(asked, failed, len(rows), remaining))
    _record_outcomes(store, tallies, now)
    # THE DECK STANDS, THE SEEDS ANSWERED FOR MOVE ON: the next run asks the others rather than the same head again.
    store.suggestions.remember_seeds(answered_seeds)
    return settled(SuggestionsRefreshReport(asked, failed, remaining=remaining))


def _in_turn(seeds: Sequence[_Seed]) -> list[_Seed]:
    """Take a film and a show in turn while both are left, each kind in its own order.

    A run asks a bounded number of seeds: taken by age alone they could all be shows.

    Args:
        seeds: The seeds, in the order of their age.

    Returns:
        The same seeds, the first one's kind leading.
    """
    films = [seed for seed in seeds if seed.kind == "movie"]
    shows = [seed for seed in seeds if seed.kind != "movie"]
    first, second = (films, shows) if seeds and seeds[0].kind == "movie" else (shows, films)
    turns = [seed for pair in zip(first, second, strict=False) for seed in pair]
    return turns + first[len(second) :] + second[len(first) :]


def _add_new_seeds(
    store: AcquireStore,
    providers: Sequence[Recommender],
    seeds: Sequence[_Seed],
    built_at: int,
    now: int,
    max_seeds: int,
    budget: _Budget,
    show_titles: SheetTitleReader | None,
) -> SuggestionsRefreshReport:
    """Ask the seeds a fresh deck never asked, and add what they bring: nothing of the deck is replaced.

    Args:
        store: The acquire store.
        providers: The recommending providers, in priority order.
        seeds: The seeds never asked.
        built_at: When the deck was built: the added cards carry it, so the six days still run from then.
        now: The run's unix time.
        max_seeds: The most seeds asked of one source.
        budget: The run's TMDB calls left.
        show_titles: Reads a show's title as its sheet does, ``None`` when TVDB is not built.

    Returns:
        The run's report, ``stored`` counting the cards added.
    """
    asked = failed = remaining = added = 0
    answered: dict[str, int] = {}
    tallies: dict[str, _Tally] = {}
    for provider in providers:
        source = _ask_source(provider, seeds, now, max_seeds)
        tallies[provider.provider_name] = source.tally
        asked += source.answered
        failed += source.failed
        remaining = source.remaining
        answered.update(source.asked_seeds)
        deck = {_identity_of(row): row for row in _deck(store)}
        laid = _interleaved(source.answers)
        if show_titles is not None:
            laid = [replace(row, details_at=None) if row.kind == "show" else row for row in laid]
        laid = [_carried(_with_every_seed(row, source, deck), deck) for row in laid]
        rows = _complete_ids(provider, laid, budget)
        if not rows:
            continue
        # A CARD THE DECK HOLDS STAYS WHERE IT IS: it takes the new seed beside its own, a popular one becomes
        # personal.
        by_token = {token: row for row in deck.values() for token in row_tokens(row)}
        moved = [
            replace(before, reason=row.reason, seed_key=row.seed_key, also_seeds=row.also_seeds)
            if before.reason == POPULAR
            else replace(before, also_seeds=tuple(dict.fromkeys((*before.also_seeds, row.seed_key))))
            for row in rows
            if (before := _same_title(row, deck, by_token)) is not None
        ]
        new = [replace(row, refreshed_at=built_at) for row in rows if _same_title(row, deck, by_token) is None]
        store.suggestions.withdraw((), (), moved)
        store.suggestions.append(new)
        added = len(new)
        break
    _record_outcomes(store, tallies, now)
    store.suggestions.remember_seeds(answered)
    return SuggestionsRefreshReport(asked, failed, added, remaining)


def _same_title(
    row: SuggestionRow,
    deck: Mapping[tuple[str, str, str], SuggestionRow],
    by_token: Mapping[tuple[str, ...], SuggestionRow],
) -> SuggestionRow | None:
    """Find the deck's card of the same title, whichever provider names it.

    Args:
        row: The title.
        deck: The deck's cards by identity.
        by_token: The same by each id they carry.

    Returns:
        The card, or ``None``.
    """
    return deck.get(_identity_of(row)) or next((by_token[one] for one in row_tokens(row) if one in by_token), None)


def _popular_beside(previous: Iterable[SuggestionRow], rows: Sequence[SuggestionRow]) -> list[SuggestionRow]:
    """Return the popular cards of the previous deck that no new row is the same title as.

    Args:
        previous: The previous deck.
        rows: The new deck's rows.

    Returns:
        Them, in their order.
    """
    taken = {token for row in rows for token in row_tokens(row)}
    return [row for row in previous if row.reason == POPULAR and row_tokens(row).isdisjoint(taken)]


def _fill_popular(
    store: AcquireStore,
    popular: PopularReader,
    standing: Sequence[_Seed],
    rejected: Sequence[Collection[RejectedKey]],
    floor: int,
    now: int,
    budget: _Budget,
    *,
    renew: bool,
) -> None:
    """Complete each kind an account is left short of with what is popular now.

    A source that does not answer leaves the popular cards as they were.

    Args:
        store: The acquire store.
        popular: Says what is popular.
        standing: The titles held or followed.
        rejected: Each account's rejections.
        floor: The fewest cards of each kind an account is left with.
        now: The run's unix time.
        budget: The run's TMDB calls left (a show's ids are read from it).
        renew: Whether the deck's own six days have come: the popular cards are then taken again whole.
    """
    held = {token for seed in standing for token in _identity(seed.ref, seed.kind)}
    # WHERE TITLES ARE HELD THE CARDS ADDED KEEP THE DECK'S DATE: a build whose sources failed is tried again.
    stamp = now if not standing else store.suggestions.refreshed_at() or now
    kinds: tuple[tuple[FollowKind, MediaType], ...] = (("movie", MediaType.MOVIE), ("show", MediaType.TV))
    for kind, media_type in kinds:
        deck = _deck(store)
        old = [row for row in deck if row.reason == POPULAR and row.kind == kind]
        kept = [row for row in deck if not (renew and row.reason == POPULAR and row.kind == kind)]
        taken = held | {token for row in kept for token in row_tokens(row)}
        seed = _Seed(ref=MediaRef(tmdb_id=0), kind=kind, reason=POPULAR, key=POPULAR_SEED)
        found: list[SuggestionRow] = []
        answered = True
        page = 1
        while page <= MAX_PAGES and is_short([*kept, *found], kind, held, rejected, floor):
            try:
                titles = popular.get_popular(media_type, page)
                rows = [row for one in titles if (row := _row_of(one, seed, stamp)) is not None]
                rows = _complete_ids(popular, [r for r in rows if row_tokens(r).isdisjoint(taken)], budget)
            except _TRANSPORT_FAILURES as exc:
                log.warning("acquire.suggestions_refresh.popular_silent", kind=kind, error=str(exc))
                answered = False
                break
            if not titles:
                break
            for row in rows:
                if row_tokens(row).isdisjoint(taken):
                    found.append(row)
                    taken |= row_tokens(row)
            page += 1
        if renew:
            if not answered:
                continue  # the previous ones stand
            store.suggestions.withdraw((), [row.id for row in old if row.id is not None], ())
        store.suggestions.append(found)
        if found:
            log.info("acquire.suggestions_refresh.popular_added", kind=kind, cards=len(found))


def _record_outcomes(store: AcquireStore, tallies: dict[str, _Tally], now: int) -> None:
    """Keep how the run's ask of each source ended; a failed write never fails the run (row 916).

    Args:
        store: The acquire store.
        tallies: Each source the run reached, with its calls; a source no seed could be asked of is not written,
            nor one never reached because an earlier source fed the deck: each keeps the row of the last run that
            asked it.
        now: The refresh's unix time.
    """
    rows = [tally.row(provider, now) for provider, tally in tallies.items() if tally.asked]
    if not rows:
        return
    try:
        store.suggestions.record_outcomes(rows)
    except Exception:  # noqa: BLE001 — the outcome is told to the screens; losing it must not lose the run's counts
        log.warning("acquire.suggestions_refresh.outcome_write_failed", exc_info=True)


@dataclass
class _Tally:
    """How one source's calls of a run went, folded into its outcome (row 916).

    Attributes:
        answered: Whether a call answered.
        refused: The status of the last refusal (401, 403), ``None`` when no call was refused.
        status: The status of the last failure that came with one, ``None`` when none did.
        asked: Whether the source was called at all.
    """

    answered: bool = False
    refused: int | None = None
    status: int | None = None
    asked: bool = False

    def failed(self, exc: Exception) -> None:
        """Count one failed call.

        Args:
            exc: What the call raised: an :class:`ApiError` carries its status; anything else (a timeout, a lost
                connection, an open circuit) came with none.
        """
        self.asked = True
        if isinstance(exc, ApiError):
            # STATUS 0 IS NO STATUS: an ApiError raised on a body that was no JSON (``trakt.py``) carries 0, and
            # « HTTP 0 » is no answer the server gave; it is stored as none came.
            self.status = exc.http_status or None
            if exc.http_status in AUTH_HTTP_STATUSES:
                self.refused = exc.http_status

    def row(self, provider: str, now: int) -> SourceOutcomeRow:
        """Fold the run's calls into the source's outcome.

        A call that answered makes the source ``answered``; else one refusal makes it ``refused``, whatever else
        failed beside it (a refusal mixed with timeouts is a refusal); else it is ``unreachable``.

        Args:
            provider: The source.
            now: The refresh's unix time.

        Returns:
            The row the store keeps.
        """
        if self.answered:
            return SourceOutcomeRow(provider, "answered", None, now)
        if self.refused is not None:
            return SourceOutcomeRow(provider, "refused", self.refused, now)
        return SourceOutcomeRow(provider, "unreachable", self.status, now)


@dataclass
class _Source:
    """What one source's ask over the seeds came to.

    Attributes:
        answers: Each seed it answered for, in the order it was asked, with the rows that answer gives, in the
            order it gave them (a title another seed gave too is kept here too: :func:`_interleaved` keeps one).
        asked_seeds: The seeds it answered for, ``seed_key`` → the refresh's unix time.
        answered: Its calls that answered.
        failed: Its calls that failed.
        remaining: Seeds it could be asked by and was not, ``max_seeds`` being reached.
        tally: How its calls went (row 916).
        failed_seeds: The seeds whose ask failed: what they recommend is not known this run (row 676).
    """

    answers: list[tuple[_Seed, list[SuggestionRow]]] = field(default_factory=list)
    asked_seeds: dict[str, int] = field(default_factory=dict)
    answered: int = 0
    failed: int = 0
    remaining: int = 0
    tally: _Tally = field(default_factory=_Tally)
    failed_seeds: set[str] = field(default_factory=set)


def _ask_source(provider: Recommender, seeds: Sequence[_Seed], now: int, max_seeds: int) -> _Source:
    """Ask one source for the recommendations of at most ``max_seeds`` seeds; stop at its first refusal.

    Args:
        provider: The source.
        seeds: The seeds, the least recently asked first.
        now: The refresh's unix time.
        max_seeds: The most seeds it is asked for.

    Returns:
        What its answers give.
    """
    source = _Source()
    seeds_asked = 0
    for seed in seeds:
        media_id = _native_id(provider, seed.ref)
        if media_id is None:
            continue  # this source cannot be asked by this seed's ids: no call, no slot
        if seeds_asked >= max_seeds:
            source.remaining += 1
            continue
        seeds_asked += 1
        media_type = MediaType.MOVIE if seed.kind == "movie" else MediaType.TV
        recommendations = _ask(provider, media_id, media_type, seed)
        if isinstance(recommendations, Exception):
            source.tally.failed(recommendations)
            source.failed += 1
            source.failed_seeds.add(seed.key)
            if isinstance(recommendations, ApiError) and recommendations.http_status in AUTH_HTTP_STATUSES:
                # A REFUSED KEY IS REFUSED FOR EVERY SEED: asking the others costs calls and delays the next source.
                log.warning(
                    "acquire.suggestions_refresh.source_refused",
                    provider=provider.provider_name,
                    status=recommendations.http_status,
                )
                break
            continue
        source.tally.answered = source.tally.asked = True
        source.answered += 1
        source.asked_seeds[seed.key] = now
        rows = [row for rec in recommendations if (row := _row_of(rec, seed, now)) is not None]
        source.answers.append((seed, rows))
    return source


def _interleaved(answers: list[tuple[_Seed, list[SuggestionRow]]]) -> list[SuggestionRow]:
    """Lay the seeds' rows out in the order the deck shows them: round by round, never one seed's block (row 939).

    The seeds are walked in the order they were asked, a film seed and a show seed alternating while both kinds
    have seeds left, then the rest of the kind that has more. Each round takes from each seed, in that walk, its
    next row not already laid out: a title two seeds answer is kept once, under the first seed that reaches it.
    The same answers give the same order.

    Args:
        answers: Each seed asked, in the order it was asked, with the rows it gathered.

    Returns:
        The deck, one row per ``(provider, provider_id, kind)``.
    """
    films = [rows for seed, rows in answers if seed.kind == "movie"]
    shows = [rows for seed, rows in answers if seed.kind != "movie"]
    first, second = (films, shows) if answers and answers[0][0].kind == "movie" else (shows, films)
    walk = [rows for pair in zip(first, second, strict=False) for rows in pair]
    walk += first[len(second) :] + second[len(first) :]
    queues = [iter(rows) for rows in walk]
    deck: dict[tuple[str, str, str], SuggestionRow] = {}
    while queues:
        standing = []
        for queue in queues:
            for row in queue:
                key = _identity_of(row)
                if key not in deck:
                    deck[key] = row
                    standing.append(queue)
                    break
        queues = standing
    return list(deck.values())


def _kept_for_failed_seeds(
    provider: Recommender,
    source: _Source,
    previous: dict[tuple[str, str, str], SuggestionRow],
    rows: list[SuggestionRow],
) -> list[SuggestionRow]:
    """Keep the previous deck's cards of this source's seeds whose ask failed (row 676).

    A failed ask says nothing of what the seed recommends, so its cards stand; a seed that answered with nothing
    is a fact, and its cards go with the rest of the previous deck.

    Args:
        provider: The source that replaces the deck.
        source: What its ask came to.
        previous: The previous deck, by identity, in deck order.
        rows: The new deck's rows.

    Returns:
        The previous rows to append after ``rows``, in their previous order, none already in ``rows``.
    """
    taken = {_identity_of(row) for row in rows}
    return [
        row
        for identity, row in previous.items()
        if row.provider == provider.provider_name
        and not source.failed_seeds.isdisjoint((row.seed_key, *row.also_seeds))
        and identity not in taken
    ]


def _identity_of(row: SuggestionRow) -> tuple[str, str, str]:
    """Return a deck row's identity: ``(provider, provider_id, kind)``.

    Args:
        row: The row.

    Returns:
        The identity.
    """
    return (row.provider, row.provider_id, row.kind)


def _deck(store: AcquireStore) -> list[SuggestionRow]:
    """Read the whole stored deck, in deck order.

    Args:
        store: The acquire store.

    Returns:
        Every row of the deck.
    """
    rows: list[SuggestionRow] = []
    cursor: int | None = None
    while batch := store.suggestions.after(cursor, _DECK_PAGE):
        rows.extend(batch)
        cursor = batch[-1].id
    return rows


def _carried(row: SuggestionRow, previous: dict[tuple[str, str, str], SuggestionRow]) -> SuggestionRow:
    """Carry what TMDB answered for a title the previous deck held over to the new row (rows 941, 942).

    A rebuilt deck thus pays TMDB only for the cards that are new; a title the previous deck held without
    TMDB's answer stays to be completed.

    Args:
        row: The new row.
        previous: The previous deck, by identity.

    Returns:
        The row, with the previous title, poster, ids and ``details_at`` when TMDB had answered for it.
    """
    before = previous.get(_identity_of(row))
    if before is None:
        return row
    ids = {**before.external_ids, **row.external_ids}
    if before.details_at is None:
        return replace(row, external_ids=ids)
    return replace(row, title=before.title, poster=before.poster, external_ids=ids, details_at=before.details_at)


def _complete_ids(
    provider: Recommender | PopularReader, rows: list[SuggestionRow], budget: _Budget
) -> list[SuggestionRow]:
    """Complete a show card's ids before the library is asked whether it owns the show (row 924).

    TMDB recommends by its own id alone, and the library knows many shows by their TVDB id only: a TMDB show card
    with no TVDB id is asked its ids, once. A card whose ids could not be read is NOT stored, never shown as « not
    owned » by guess; the others stand, so it never empties the deck nor fails the source. A source that gives the
    ids with its titles (Trakt) has nothing to complete.

    Args:
        provider: The source that gave the rows.
        rows: Its rows, in deck order.
        budget: The run's TMDB calls left.

    Returns:
        The rows that can be stored, in deck order.

    Raises:
        Exception: What a call raised that is no transport failure (:data:`_TRANSPORT_FAILURES`), logged with its
            traceback. Nothing is written before it: the previous deck stands as it was, and so do the sources'
            last outcomes.
    """
    if not isinstance(provider, IdsReader):
        return rows
    kept: list[SuggestionRow] = []
    for row in rows:
        if row.kind != "show" or "tvdb" in row.external_ids:
            kept.append(row)
            continue
        if not budget.take():
            log.warning("acquire.suggestions_refresh.ids_incomplete", provider=row.provider, reason="bound")
            continue
        try:
            ids = provider.get_external_ids(row.provider_id)
        except _TRANSPORT_FAILURES as exc:  # one card nobody could check is left out, the deck stands
            if isinstance(exc, ApiError) and exc.http_status == _TOO_MANY:
                budget.stop()  # NO HAMMERING: the run asks TMDB nothing more
            log.warning(
                "acquire.suggestions_refresh.ids_incomplete",
                provider=row.provider,
                provider_id=row.provider_id,
                error=str(exc),
            )
            continue
        except Exception:
            # A DEFECT IS NO OUTAGE: taken for one, it would drop this card from every deck at every run, unseen.
            log.error("acquire.suggestions_refresh.ids_defect", provider_id=row.provider_id, exc_info=True)
            raise
        kept.append(replace(row, external_ids={**ids, **row.external_ids}))
    return kept


def _tmdb_id(row: SuggestionRow) -> str | None:
    """Return the TMDB id a card is read by.

    Args:
        row: The card.

    Returns:
        Its TMDB id; ``None`` when it has none.
    """
    return row.provider_id if row.provider == _DETAILS_PROVIDER else row.external_ids.get(_DETAILS_PROVIDER)


def _sheet_title(titles: SheetTitleReader | None, tvdb_id: str | None, budget: _Budget) -> str | None:
    """Read the title a show's sheet carries.

    Args:
        titles: Reads a show from TVDB; ``None`` when TVDB is not built.
        tvdb_id: The show's TVDB id, ``None`` when it has none: its sheet is then TMDB's, and so is its title.
        budget: The run's calls left.

    Returns:
        TVDB's title; ``None`` when the card keeps TMDB's (no reader, no id, or TVDB knows no such show).

    Raises:
        ApiError: TVDB failed, or the run's bound is reached: the card waits for a later run.
        CircuitOpenError: TVDB's circuit is open.
        requests.RequestException: TVDB could not be reached.
    """
    if titles is None or tvdb_id is None or not tvdb_id.isdecimal():
        return None
    if not budget.take():
        raise ApiError(provider="tvdb", http_status=0, message="the run's bound on provider calls is reached")
    try:
        with title_mode(TitleMode.AS_SERVED):
            return titles.get_series(int(tvdb_id)).title.strip() or None
    except ApiError as exc:
        if exc.http_status == _NOT_FOUND:
            return None
        raise


def awaits_card_titles(db_path: Path) -> bool:
    """Say whether a card of the deck still waits for its title, read-only.

    Migration 056 left the shows stored before it to be read again, under the title their sheet does not carry; an
    outage leaves cards waiting the same way.

    Args:
        db_path: ``acquire.db``.

    Returns:
        ``True`` when :func:`refresh_suggestions` would ask for one of them, a client given; ``False`` where the
        store is absent or older than the deck's titles (migration 045).

    Raises:
        sqlite3.Error: The store cannot be read: nothing is known.
    """
    if not db_path.exists():
        return False
    with closing(connect_read_only(db_path)) as conn:
        if "details_at" not in {column[1] for column in conn.execute("PRAGMA table_info(suggestion)")}:
            return False
        return any(_tmdb_id(row) is not None for row in undetailed_rows(conn))


def complete_cards(
    deck: CardDeck,
    cards: CardReader | None,
    titles: SheetTitleReader | None,
    *,
    now: int,
    calls: int = DEFAULT_MAX_DETAILS,
) -> int:
    """Give cards kept outside the deck their title and poster, exactly as the deck's are given theirs.

    Args:
        deck: Holds the cards, as the acquire store holds the deck's.
        cards: Reads a card from TMDB; ``None`` completes nothing.
        titles: Reads a show's title where its sheet reads it.
        now: The unix time of the run.
        calls: The most provider calls spent.

    Returns:
        The cards still to complete.
    """
    return _complete_details(deck, cards, titles, now, _Budget(calls))


def _complete_details(
    store: CardDeck, cards: CardReader | None, titles: SheetTitleReader | None, now: int, budget: _Budget
) -> int:
    """Give the deck's cards their title in the configured language and their poster, from TMDB (rows 941, 942).

    Each card TMDB has not answered for yet and that holds a TMDB id is read once, within the run's bound, in deck
    order. TMDB's answer is stored with its instant (``details_at``); a « not found » (404) is an answer too: the
    provider's title stays and the card is not asked again. A failed call (an outage, a timeout, a 429, a 5xx)
    leaves the card as it was, with the provider's title and no poster, for the next run to take again; a 429
    also stops the run's calls, every card after it waiting too.

    Args:
        store: The acquire store.
        cards: Reads a card from TMDB; ``None`` completes nothing.
        titles: Reads a show's title where its sheet reads it; ``None`` keeps TMDB's.
        now: The refresh's unix time.
        budget: The run's TMDB calls left.

    Returns:
        The cards still to complete: holding a TMDB id, not answered for.

    Raises:
        Exception: What a call raised that is no transport failure (:data:`_TRANSPORT_FAILURES`), logged with its
            traceback. The deck is already replaced by then: it stands, the cards completed before keep their
            answer, and this card and every one after it wait, with the provider's title and no poster, for a
            later run.
    """
    todo = [row for row in store.suggestions.undetailed() if _tmdb_id(row) is not None]
    if cards is None:
        return len(todo)
    left = 0
    for row in todo:
        tmdb_id = _tmdb_id(row)
        assert tmdb_id is not None and row.id is not None  # filtered above; a stored row has its key
        if not budget.take():
            left += 1
            continue
        media_type = MediaType.MOVIE if row.kind == "movie" else MediaType.TV
        try:
            card = cards.get_title_card(tmdb_id, media_type)
        except ApiError as exc:
            if exc.http_status != _NOT_FOUND:
                log.warning("acquire.suggestions_refresh.details_failed", tmdb_id=tmdb_id, error=str(exc))
                if exc.http_status == _TOO_MANY:
                    budget.stop()  # NO HAMMERING: every card after this one waits for a later refresh
                left += 1
                continue
            card = TitleCard(title="")  # TMDB knows no such id: an answer, the provider's title stays
        except (CircuitOpenError, requests.RequestException) as exc:  # an outage leaves the card for the next run
            log.warning("acquire.suggestions_refresh.details_failed", tmdb_id=tmdb_id, error=str(exc))
            left += 1
            continue
        except Exception:
            # A DEFECT IS NO OUTAGE: taken for one, it would spend a call on every card at every run, unseen.
            log.error("acquire.suggestions_refresh.details_defect", tmdb_id=tmdb_id, exc_info=True)
            raise
        ids = {**card.external_ids, **row.external_ids}
        try:
            sheet_title = _sheet_title(titles, ids.get("tvdb"), budget) if row.kind == "show" else None
        except _TRANSPORT_FAILURES as exc:  # TVDB failed: the card waits whole, never under a title its sheet denies
            log.warning("acquire.suggestions_refresh.sheet_title_failed", tvdb_id=ids.get("tvdb"), error=str(exc))
            if isinstance(exc, ApiError) and exc.http_status == _TOO_MANY:
                budget.stop()
            left += 1
            continue
        store.suggestions.set_details(
            row.id,
            title=sheet_title or card.title.strip() or row.title,
            poster=card.poster or row.poster,
            external_ids=ids,
            details_at=now,
        )
    return left


def _ask(provider: Recommender, media_id: str, media_type: MediaType, seed: _Seed) -> list[Recommendation] | Exception:
    """Ask one provider for a seed's recommendations, fail-soft.

    Args:
        provider: The recommending provider.
        media_id: The seed's id in the provider's numbering.
        media_type: The seed's media type.
        seed: The seed (named in the log).

    Returns:
        The recommendations (possibly none); what the provider raised when it failed.
    """
    try:
        return provider.get_recommendations(media_id, media_type)
    except Exception as exc:  # noqa: BLE001 — fail-soft: one bad seed must not stop the run
        log.warning(
            "acquire.suggestions_refresh.ask_failed",
            provider=provider.provider_name,
            seed=seed.key,
            error=str(exc),
        )
        return exc


def _row_of(rec: Recommendation, seed: _Seed, now: int) -> SuggestionRow | None:
    """Map a provider's recommendation to a deck row.

    Args:
        rec: The recommendation.
        seed: The seed it answers.
        now: The refresh's unix time.

    Returns:
        The row; ``None`` for a recommendation with no id or no title.
    """
    if not rec.provider_id.strip() or not rec.title.strip():
        return None
    return SuggestionRow(
        provider=rec.provider,
        provider_id=rec.provider_id,
        kind="movie" if rec.media_type == MediaType.MOVIE else "show",
        title=rec.title,
        year=rec.year,
        rating=None,
        poster=rec.poster,
        reason=seed.reason,
        seed_key=seed.key,
        refreshed_at=now,
        external_ids=dict(rec.external_ids),
        # TMDB's own recommendations come in the configured language with their poster: nothing to complete.
        details_at=now if rec.provider == _DETAILS_PROVIDER else None,
    )
