"""What the titles watched bring: asked of the recommenders a few at a time, until each has had its turn (2027-01-02).

A run asks at most :data:`VIEWED_PER_RUN` watched titles, one account's after another's, each account's never asked
first, the heaviest and latest watched first among them; a title is asked again :data:`REASK_S` later. What a title
brings stands until it is asked again, so a whole history of several years builds up run after run, and a run's cost
does not grow with it. A title whose every ask failed keeps its cards and comes back first. The cards are kept under
their title, never under an account (:mod:`personalscraper.acquire._viewed_store`), and this run never touches the
deck, its seeds nor its sources' outcomes.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

from personalscraper.acquire.domain import FollowKind
from personalscraper.acquire.suggestions_refresh import (
    CardReader,
    HeldTitle,
    Recommender,
    SheetTitleReader,
    _Budget,
    _carried,
    _complete_details,
    _complete_ids,
    _deck,
    _identity,
    _identity_of,
    _key_of,
    _native_id,
    _row_of,
    _Seed,
)
from personalscraper.acquire.viewed_seeds import SeedWeight
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.core._contracts import AUTH_HTTP_STATUSES
from personalscraper.core.identity import MediaRef
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore, ViewedSubStore

log = get_logger("acquire.viewed_suggestions")

__all__ = [
    "CARDS_PER_SEED",
    "REASK_S",
    "VIEWED_PER_RUN",
    "ViewedReport",
    "ViewedSeed",
    "refresh_viewed",
    "viewed_keys",
]

#: A source's « no such id ».
_NOT_FOUND: Final = 404
#: A source's « too many requests ».
_TOO_MANY: Final = 429
#: The watched titles asked in one run, every account together.
VIEWED_PER_RUN: Final = 20
#: The most cards one watched title brings.
CARDS_PER_SEED: Final = 10
#: A watched title is asked again this long after it answered.
REASK_S: Final = 30 * 86400


def viewed_keys(ref: MediaRef, kind: str) -> set[str]:
    """Name a watched title once for each id it has, within its kind (TMDB numbers films and shows apart).

    Args:
        ref: Its ids.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        ``"<kind>:<provider>:<id>"`` of each.
    """
    ids = (("tvdb", ref.tvdb_id), ("tmdb", ref.tmdb_id), ("imdb", ref.imdb_id))
    return {f"{kind}:{provider}:{one}" for provider, one in ids if one is not None}


@dataclass(frozen=True)
class ViewedSeed:
    """One title a person watched far enough to be a seed.

    Attributes:
        ref: Its provider ids (at least one).
        kind: ``"movie"`` or ``"show"``.
        weight: How far it was watched.
        watched_at: When it was last watched, epoch seconds.
        title: Its title as Plex gave it.
    """

    ref: MediaRef
    kind: FollowKind
    weight: SeedWeight
    watched_at: float
    title: str

    @property
    def key(self) -> str:
        """The name its cards are written under."""
        return f"{self.kind}:{_key_of(self.ref)}"

    @property
    def tokens(self) -> set[tuple[str, ...]]:
        """The tokens it is recognised by, as a card is."""
        return _identity(self.ref, self.kind)


@dataclass(frozen=True)
class ViewedReport:
    """What one run over the watched titles did.

    Attributes:
        asked: Provider calls that answered.
        failed: Provider calls that failed.
        stored: Cards written.
        remaining: Titles due that this run left for later: its bounds, or a source that said too many.
        calls_left: What is left of the run's bound on completing calls.
    """

    asked: int = 0
    failed: int = 0
    stored: int = 0
    remaining: int = 0
    calls_left: int = 0


def _joined(ref: MediaRef, kind: str, known: Mapping[tuple[str, ...], MediaRef]) -> MediaRef:
    """Give a watched title's ids those the library knows it by, beside its own, to ask a source by.

    Args:
        ref: The viewing's ids.
        kind: ``"movie"`` or ``"show"``.
        known: The library's ids by each token.

    Returns:
        Every id of either; the viewing's own where both name one.
    """
    other = next((known[token] for token in _identity(ref, cast("FollowKind", kind)) if token in known), None)
    if other is None:
        return ref
    return MediaRef(
        tvdb_id=ref.tvdb_id or other.tvdb_id,
        tmdb_id=ref.tmdb_id or other.tmdb_id,
        imdb_id=ref.imdb_id or other.imdb_id,
    )


class _Viewed:
    """The watched titles' cards, as the deck's completion reads cards."""

    def __init__(self, store: AcquireStore) -> None:
        """Hold the store.

        Args:
            store: The acquire store.
        """
        self._store = store

    @property
    def suggestions(self) -> ViewedSubStore:
        """The cards."""
        return self._store.viewed


def _due(
    accounts: Sequence[Sequence[ViewedSeed]], asked: dict[str, int], waiting: dict[str, int], now: int, limit: int
) -> tuple[list[ViewedSeed], int]:
    """Pick the titles of this run: one account's after another's, each title once.

    Args:
        accounts: Each account's watched titles, heaviest and latest first.
        asked: When each title was last asked.
        waiting: When each title a refused source alone left unanswered was last tried; these are taken after all
            the others, the longest untried first.
        now: Unix time.
        limit: The most titles picked.

    Returns:
        The titles picked, and how many due are left.
    """

    def at(times: dict[str, int], seed: ViewedSeed) -> int:
        return max((times[key] for key in viewed_keys(seed.ref, seed.kind) if key in times), default=-1)

    due_seeds = [[s for s in seeds if at(asked, s) < 0 or now - at(asked, s) >= REASK_S] for seeds in accounts]
    # EVERY ACCOUNT'S OTHERS BEFORE ANY ACCOUNT'S WAITING ONES: a refused source must not hold the walk.
    turns = [
        [iter(sorted((s for s in seeds if at(waiting, s) < 0), key=lambda s: at(asked, s))) for seeds in due_seeds],
        [iter(sorted((s for s in seeds if at(waiting, s) >= 0), key=lambda s: at(waiting, s))) for seeds in due_seeds],
    ]
    picked: list[ViewedSeed] = []
    taken: set[str] = set()  # the ids of the titles picked
    seen: set[str] = set()  # the ids of the titles due
    due = 0
    for queues in turns:
        while queues:
            standing = []
            for queue in queues:
                for seed in queue:
                    ids = viewed_keys(seed.ref, seed.kind)
                    due += seen.isdisjoint(ids)
                    seen |= ids
                    if taken.isdisjoint(ids):
                        if len(picked) < limit:
                            picked.append(seed)
                            taken |= ids
                        standing.append(queue)
                        break
            queues = standing
    return picked, due - len(picked)


def refresh_viewed(
    store: AcquireStore,
    accounts: Sequence[Sequence[ViewedSeed]],
    providers: Sequence[Recommender],
    *,
    now: int,
    calls: int,
    cards: CardReader | None = None,
    show_titles: SheetTitleReader | None = None,
    max_seeds: int = VIEWED_PER_RUN,
    held: Iterable[HeldTitle] = (),
) -> ViewedReport:
    """Give the watched titles their turn, and drop what no account's viewing holds any more.

    Args:
        store: The acquire store.
        accounts: Each linked account's watched titles, heaviest and latest first.
        providers: The recommending providers, in priority order; each title is asked of the first that gives cards.
        now: Unix time.
        calls: The most provider calls spent completing cards.
        cards: Reads a card's title and poster from TMDB.
        show_titles: Reads a show's title as its sheet does.
        max_seeds: The most titles asked.
        held: The titles the library holds: a watched one Plex named by one id takes the others from there.

    Returns:
        The run's report.

    Raises:
        Exception: A defect met while completing a card, as the deck's completion raises it.
    """
    budget = _Budget(calls)
    wanted = {key for seeds in accounts for seed in seeds for key in viewed_keys(seed.ref, seed.kind)}
    asked_at, waiting = store.viewed.asked_at(), store.viewed.waiting()
    store.viewed.forget([key for key in {*asked_at, *waiting} if key not in wanted])
    # A TITLE NO SOURCE CAN BE ASKED BY would stay due for ever, ahead of the others: it takes no place.
    known = {token: ref for ref, kind in held for token in _identity(ref, kind)}
    askable = [
        [
            seed
            for seed in seeds
            if any(_native_id(one, _joined(seed.ref, seed.kind, known)) is not None for one in providers)
        ]
        for seeds in accounts
    ]
    picked, remaining = _due(askable, asked_at, waiting, now, max_seeds)
    previous = {_identity_of(row): row for row in [*store.viewed.rows(), *_deck(store)]}
    asked = failed = stored = done = 0
    refused: set[str] = set()
    for seed in picked:
        if not budget.left:
            break
        # ASKED BY EVERY ID THE LIBRARY KNOWS, WRITTEN UNDER THE VIEWING'S OWN: the one key its reader holds.
        ref = _joined(seed.ref, seed.kind, known)
        seed_of = _Seed(ref=ref, kind=seed.kind, reason="similar_to_owned", key=seed.key)
        media_type = MediaType.MOVIE if seed.kind == "movie" else MediaType.TV
        answered = broke = shut = False  # shut: a refused source said nothing of this title
        unheard = False  # something else than a refusal left it unanswered
        found = []
        # ONE TITLE, EVERY KEY A READER HOLDS IT UNDER: two accounts may see it under different ids.
        mine = viewed_keys(seed.ref, seed.kind)
        views = [one for seeds in accounts for one in seeds if not mine.isdisjoint(viewed_keys(one.ref, one.kind))]
        for provider in providers:
            if not budget.left:
                broke = unheard = True  # no call left: nothing more is asked, of this source or the next
                break
            media_id = _native_id(provider, ref)
            if media_id is None:
                continue
            if provider.provider_name in refused:
                broke = shut = True  # it says nothing of this title either
                continue
            try:
                recommendations = provider.get_recommendations(media_id, media_type)
            except Exception as exc:  # noqa: BLE001 — fail-soft: one bad title must not stop the run
                status = exc.http_status if isinstance(exc, ApiError) else None
                if status == _TOO_MANY:
                    failed += 1
                    broke = unheard = True
                    budget.stop()  # NO HAMMERING: the run asks nothing more, the title stays due
                    break
                if status != _NOT_FOUND:
                    failed += 1
                    broke = True
                    if status in AUTH_HTTP_STATUSES:
                        refused.add(provider.provider_name)
                        shut = True
                    else:
                        unheard = True
                    # NEVER THE TITLE: the log is not where what somebody watched is told.
                    log.warning(
                        "acquire.viewed_suggestions.ask_failed",
                        provider=provider.provider_name,
                        status=status,
                        error=type(exc).__name__,
                    )
                    continue
                recommendations = []  # the source knows no such title: an answer
            asked += 1
            answered = True
            rows = [row for one in recommendations if (row := _row_of(one, seed_of, now)) is not None]
            rows = rows[:CARDS_PER_SEED]
            found = _complete_ids(provider, rows, budget)
            if len(found) < len(rows) and (not budget.left or not found):
                found, broke, unheard = (
                    [],
                    True,
                    True,
                )  # the bound cut it, or no card's ids could be read: the title comes back
            if found:
                break
        # A FAILED ASK SAYS NOTHING OF WHAT THE TITLE BRINGS: its cards stand, and it stays due.
        if found or (answered and not broke):
            store.viewed.forget({key for one in views for key in viewed_keys(one.ref, one.kind)})
            for key in {one.key for one in views}:
                store.viewed.replace(key, [_carried(row, previous) for row in found], now)
            stored += len(found)
        elif not budget.left:
            break  # this title was not answered for: it and those after it wait for the next run
        elif shut and not unheard:
            store.viewed.wait({one.key for one in views}, now)
        done += 1
    remaining += len(picked) - done
    _complete_details(_Viewed(store), cards, show_titles, now, budget)
    log.info("acquire.viewed_suggestions.done", asked=asked, failed=failed, stored=stored, remaining=remaining)
    return ViewedReport(asked, failed, stored, remaining, budget.left)
