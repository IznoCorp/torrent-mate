"""``FollowRules``: the rules an account states, the titles they propose, and what the account accepts of them.

A rule (``acquire/follow_rules.py``) names a studio, a director, a collection, words of a title or an IMDb id. It is
its account's alone. Its matches are PROPOSALS: the account asks for them one by one or several at once, after
reading how many there are and about what they would weigh. A title's state is derived at each read, never kept:

* ``requested``: a rule of the account asked for it, or a follow the account reads holds it, standing or removed;
* ``held``: the library holds it, or was once seen holding it;
* ``refused``: the account rejected it, here or among the suggestions (one store of rejections, O-9 A);
* ``proposed``: none of these.

Each is told by every id the title is known by. So matching again never proposes a second time what was refused,
asked for or held.

A rule allowed to ask by itself does so for FUTURE releases only: dated after the day it was allowed, resumed or last
widened, and ONCE RELEASED, never ahead (a film followed ahead downloads the day it comes out, whatever the week
already holds). Its account's rules together ask for at most ``auto_per_week`` in any seven days, a film counting one
and a show one for each season its follow asks for: those out already, read before it is asked for, then each that
starts. The titles of all the account's rules take their turn together. One that does not fit in what is left waits, and
those after it wait behind it, whichever rule they are of, so that a show of several seasons gets its turn; a rule
allowed more a week than the one that waits is not held to it. A show with more seasons out than the number is never
asked for, and is the person's to ask. A title that could not be asked for says why on its card and goes behind those
not tried since. An account that is gone, or may no longer sign in, has nothing asked for it. The rule is read again and
the week counted in the transaction that makes the follow, so that a change made meanwhile, or another run, is obeyed.
Nothing is asked while the library cannot say what it holds. It asks as its own account, with that account's rights.
What a rule asks for is an
ordinary follow, made by :class:`~personalscraper.app.acquisition.follows.FollowService`: the size ceiling, the
freeleech-only trackers, the ratio's standing and the French audio filter hold it as they hold any other.

Several proposals accepted at once, and what a rule asks for by itself, are not primed: the scheduled passes detect
and search them, under their own pace. One proposal accepted alone is primed as « Suivre » is.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager, closing
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Final, Literal, Protocol, cast

from personalscraper.acquire.events import SuggestionsChanged
from personalscraper.acquire.follow_rules import (
    FILM_ONLY,
    TRANSPORT_FAILURES,
    AskFailure,
    Catalogue,
    Criterion,
    FollowRule,
    Found,
    RuleFailure,
    RuleKinds,
    RuleMatch,
    RuleRequest,
    find_matches,
    kinds_of,
    stops_every_ask,
    title_words,
)
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.follow_repository import FollowAmbiguous, FollowRepository
from personalscraper.app.acquisition.model import AcquisitionKey, FollowId
from personalscraper.app.acquisition.suggestions import rejection_keys
from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppNotFound,
    AppRefusal,
    AppUnavailable,
    RefusalCode,
    provider_refusal,
)
from personalscraper.core import refuses_key
from personalscraper.core.ownership import LiveTitles
from personalscraper.indexer.library_view import IndexUnavailable
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries, FollowKind
    from personalscraper.api.metadata._tmdb_catalogue import NamedSubject
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.acquisition.follows import FollowService
    from personalscraper.app.acquisition.suggestions import RejectionStore, SuggestionKey
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import MediaRef

log = get_logger("app.acquisition.follow_rules")

__all__ = [
    "MAX_AUTO_PER_WEEK",
    "MAX_REQUESTS_PER_CALL",
    "MAX_RULES",
    "MIN_INTERVAL_S",
    "AutoFailure",
    "FollowRules",
    "MatchView",
    "RequestOutcome",
    "RuleChange",
    "RuleDraft",
    "RuleMatches",
    "RuleRefresh",
    "RuleView",
    "FollowCost",
    "FollowsEstimate",
    "SizeEstimate",
]

type MatchState = Literal["proposed", "requested", "refused", "held"]

#: What asking for one proposal came to.
type RequestResult = Literal["requested", "already_requested", "held", "failed"]

#: Why a rule allowed to ask for a title by itself did not: what failed, nothing of the show is out after all, or its
#: account may no longer have it ask.
type AutoFailure = Literal[AskFailure, "not_out", "not_allowed"]

#: The most rules an account has at once: each is read from the provider every day.
MAX_RULES: Final[int] = 30

#: The most a rule may be allowed to ask for by itself in a week.
MAX_AUTO_PER_WEEK: Final[int] = 10

#: The most proposals one call asks for: each reads its release from the provider.
MAX_REQUESTS_PER_CALL: Final[int] = 10

#: A rule asked of the provider less than this long ago is not asked again by the daily job.
MIN_INTERVAL_S: Final[int] = 20 * 3600

#: The most rules one run of the daily job matches again; the others come first in the next.
_MAX_RULES_PER_RUN: Final[int] = 50

_WEEK_S: Final[int] = 7 * 86400

#: The most titles the rules of an account try to ask for in one run: some turn out to be held, and each costs a call.
_MAX_TRIES: Final[int] = 40

#: How long, and how many, answers of the provider are kept for the preview, the creation and the edits.
_CACHE_TTL_S: Final[int] = 600
_CACHE_ENTRIES: Final[int] = 32

#: The providers whose ids number one title, the surest first: one known on both sides says whether two are the same.
_NUMBERED_BY: Final = ("tmdb", "tvdb", "imdb")

_IMDB_ID = re.compile(r"tt\d{5,12}")
_NUMBER = re.compile(r"[1-9]\d{0,11}")
_MATCH_ID = re.compile(r"(?P<kind>movie|show):tmdb:(?P<tmdb_id>[1-9]\d{0,11})")
_LABEL_MAX: Final[int] = 120
_WORDS_MIN: Final[int] = 3
_FIRST_YEAR: Final[int] = 1888
_LAST_YEAR: Final[int] = 2100

_PROVIDER: Final = "tmdb"


class _LibraryReader(Protocol):
    """What the library says it holds."""

    def live_titles(self) -> LiveTitles:
        """Read every title held, and whether the library could be read whole."""
        ...

    def close(self) -> None:
        """Release what was opened."""
        ...


class _SizeReader(Protocol):
    """What is read of the library index to estimate a size."""

    def typical_sizes(self) -> tuple[int | None, int | None]:
        """Read the bytes of a typical film and of a typical episode."""
        ...


@dataclass(frozen=True)
class RuleDraft:
    """A rule as a person states it, not stored yet.

    Attributes:
        criterion: What it matches on.
        value: What it matches.
        kinds: Films, shows or both; a director and a collection are films whatever is said.
        since_year: The first year it covers, or ``None``.
        label: Its name; the words themselves, or the title found, when it has none.
        auto_per_week: The most it may ask for by itself in a week; ``None``, never.
    """

    criterion: Criterion
    value: str
    kinds: RuleKinds = "both"
    since_year: int | None = None
    label: str = ""
    auto_per_week: int | None = None


@dataclass(frozen=True)
class RuleChange:
    """What an edit changes of a rule; a field not named in ``changed`` is left as it is.

    Attributes:
        changed: The names of the fields given.
        kinds: Films, shows or both.
        since_year: The first year it covers, or ``None``.
        paused: Whether it is paused.
        auto_per_week: The most it may ask for by itself in a week; ``None``, never.
    """

    changed: Collection[str]
    kinds: RuleKinds = "both"
    since_year: int | None = None
    paused: bool = False
    auto_per_week: int | None = None


@dataclass(frozen=True)
class MatchView:
    """One title a rule matched, as its account reads it.

    Attributes:
        match: The provider's facts.
        state: Where it stands for the account.
        automatic: A rule asked for it by itself.
        waiting: The rule may ask for it by itself, and waits for a place in the week.
        seasons_beyond: The seasons out of a show the rule would ask for by itself, were they not more than its
            week's number; ``None`` for any other title.
        auto_failure: Why the rule could not ask for it by itself, though it may; ``None`` when nothing failed.
        estimate: The bytes it would weigh, about; ``None`` when nothing tells.
    """

    match: RuleMatch
    state: MatchState
    automatic: bool = False
    waiting: bool = False
    seasons_beyond: int | None = None
    auto_failure: AutoFailure | None = None
    estimate: int | None = None

    @property
    def match_id(self) -> str:
        """The handle it is addressed by: ``<kind>:tmdb:<id>``."""
        return f"{self.match.kind}:tmdb:{self.match.tmdb_id}"


@dataclass(frozen=True)
class SizeEstimate:
    """What the titles proposed would weigh together, about.

    Attributes:
        bytes: The sum of the sizes known.
        unknown: How many titles it leaves out, nothing telling their size.
    """

    bytes: int
    unknown: int


@dataclass(frozen=True)
class FollowCost:
    """What following one title would ask for, about.

    Attributes:
        medium: The title, as it was asked.
        kind: ``movie`` or ``show``.
        seasons: A show's seasons already out; ``None`` for a film and for a show not read.
        episodes: Their episodes; ``None`` likewise.
        bytes: What it would weigh; ``None`` when nothing tells.
    """

    medium: str
    kind: str
    seasons: int | None
    episodes: int | None
    bytes: int | None


@dataclass(frozen=True)
class FollowsEstimate:
    """What following a few titles would ask for.

    Attributes:
        items: One per title, in the order asked.
        estimate: Their sum.
    """

    items: tuple[FollowCost, ...]
    estimate: SizeEstimate


@dataclass(frozen=True)
class RuleView:
    """A rule as its account reads it.

    Attributes:
        rule: The rule.
        counts: How many of its matches stand at each state.
        automatic_this_week: The places its account's rules together took in the last seven days: a film one, a show
            one for each season that started.
        possession_unknown: The library cannot say what it holds: a title proposed may be held.
    """

    rule: FollowRule
    counts: dict[MatchState, int]
    automatic_this_week: int
    possession_unknown: bool = False


@dataclass(frozen=True)
class RuleMatches:
    """A rule's titles, or a draft's.

    Attributes:
        matches: The titles: the proposals first, then those already asked for, held and refused.
        total: How many the provider counts, read or not.
        read: How many were read.
        estimate: What the proposals would weigh together.
        unread: How many shows are missing from them, their record not read.
        possession_unknown: The library cannot say what it holds: a title proposed may be held.
        view: The rule; ``None`` for a draft.
        existing: The account's standing rule on the same criterion and value, for a draft.
    """

    matches: tuple[MatchView, ...]
    total: int
    read: int
    estimate: SizeEstimate
    unread: int = 0
    possession_unknown: bool = False
    view: RuleView | None = None
    existing: int | None = None


@dataclass(frozen=True)
class RequestOutcome:
    """What asking for one proposal came to.

    Attributes:
        match_id: The proposal.
        result: ``requested``, ``already_requested``, ``held``, or ``failed``.
    """

    match_id: str
    result: RequestResult


@dataclass(frozen=True)
class RuleRefresh:
    """What one run of the daily job did of the rules.

    Attributes:
        matched: Rules the provider answered for.
        failed: Rules it did not.
        requested: Titles asked for by a rule itself.
        unread: Shows left out of what they matched, their record not read.
    """

    matched: int = 0
    failed: int = 0
    requested: int = 0
    unread: int = 0


#: What an answer of the provider is kept under: the criterion, its value, the first year asked, the kind.
type _AskKey = tuple[Criterion, str, int | None, FollowKind]


class _FoundCache:
    """The provider's last answers, so that a preview, its variants and the creation cost one ask."""

    def __init__(self) -> None:
        """Start empty."""
        self._held: OrderedDict[_AskKey, tuple[float, Found]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: _AskKey, now: float) -> Found | None:
        """Return an answer still fresh.

        Args:
            key: What was asked.
            now: The clock.

        Returns:
            The answer, or ``None``.
        """
        with self._lock:
            held = self._held.get(key)
            return held[1] if held is not None and now - held[0] < _CACHE_TTL_S else None

    def put(self, key: _AskKey, found: Found, now: float) -> None:
        """Keep an answer read whole.

        Args:
            key: What was asked.
            found: The answer; one that left shows out is not kept, so the next ask reads them.
            now: The clock.
        """
        if found.unread:
            return
        with self._lock:
            self._held[key] = (now, found)
            self._held.move_to_end(key)
            while len(self._held) > _CACHE_ENTRIES:
                self._held.popitem(last=False)


def _invalid(*fields: str) -> AppBadRequest:
    """Build the refusal of a field.

    Args:
        *fields: The fields refused.

    Returns:
        ``request.invalid`` naming them.
    """
    return AppBadRequest(
        "The follow rule cannot be read.", code=RefusalCode.REQUEST_INVALID, params={"fields": list(fields)}
    )


def _checked(draft: RuleDraft) -> RuleDraft:
    """Read a draft: its value in the criterion's format, its kinds, its year and its weekly bound.

    Args:
        draft: The draft as sent.

    Returns:
        The draft, its value normalised and its label filled for words and ids.

    Raises:
        AppBadRequest: ``request.invalid`` naming the fields that cannot be read.
    """
    value = " ".join(draft.value.split())
    if draft.criterion == "title":
        good = sum(len(word) for word in title_words(value)) >= _WORDS_MIN and len(value) <= _LABEL_MAX
    elif draft.criterion == "imdb":
        good = _IMDB_ID.fullmatch(value) is not None
    else:
        good = _NUMBER.fullmatch(value) is not None
    if not good:
        raise _invalid("value")
    if draft.since_year is not None and not _FIRST_YEAR <= draft.since_year <= _LAST_YEAR:
        raise _invalid("sinceYear")
    if draft.auto_per_week is not None and not 1 <= draft.auto_per_week <= MAX_AUTO_PER_WEEK:
        raise _invalid("autoPerWeek")
    label = " ".join(draft.label.split())[:_LABEL_MAX]
    return replace(
        draft,
        # A TITLE'S WORDS ARE ONE RULE HOWEVER TYPED: « Alien » and « alien » would stand side by side.
        value=value.casefold() if draft.criterion == "title" else value,
        kinds="movie" if draft.criterion in FILM_ONLY else draft.kinds,
        label=label or value,
    )


@dataclass
class _Standing:
    """What places any number of titles for one account, each store read once.

    Attributes:
        refused: Every title the account refused.
        asked: The titles its rules asked for, and whether a rule did so by itself.
        follows: The follows holding an id: ``(kind, provider, id)`` → their rows.
        library: What the library holds.
        used: The places its rules took in the last seven days.
        reads: Whether the account reads a follow, by its row.
    """

    refused: Refusals
    asked: dict[tuple[FollowKind, int], bool]
    follows: dict[tuple[str, str, str], list[FollowedSeries]]
    library: LiveTitles
    used: int
    reads: Callable[[FollowedSeries], bool]


class _Withheld(Exception):
    """A follow is not made after all: raised in its transaction, which then writes nothing.

    Attributes:
        result: What the ask came to.
    """

    def __init__(self, result: RequestResult) -> None:
        """Say what the ask came to.

        Args:
            result: The outcome.
        """
        super().__init__(result)
        self.result = result


@dataclass
class _RuleGuard:
    """What a rule's ask checks and writes in the transaction that makes the follow.

    Attributes:
        rule_id: The rule.
        account_id: Its account.
        match: The title.
        automatic: The rule asks by itself: it is read again, and the week counted.
        now: Epoch seconds.
        today: The date.
        standing: Whether the account already asked for a title, from an open store.
        refused: Whether it refuses a title now.
        recorded: Whether the request was written.
    """

    rule_id: int
    account_id: str
    match: RuleMatch
    automatic: bool
    now: int
    today: date
    standing: Callable[[AcquireStore, RuleMatch], bool]
    refused: Callable[[RuleMatch], bool]
    recorded: bool = False

    def before(self, store: AcquireStore) -> None:
        """Check that the rule stands as it did, and that the title was not asked for meanwhile.

        Args:
            store: The store, under its writer lock.

        Raises:
            _Withheld: The follow is not to be made.
        """
        rule = store.rules.get(self.rule_id)
        if rule is None or rule.account_id != self.account_id:
            raise _Withheld("failed")
        if self.standing(store, self.match):
            raise _Withheld("already_requested")
        if self.automatic and not (
            _asks_by_itself(rule, self.match, self.today)
            and store.rules.used_since(self.account_id, self.now - _WEEK_S, now=self.now) + self.match.places
            <= (rule.auto_per_week or 0)
            and not self.refused(self.match)
        ):
            raise _Withheld("failed")

    def after(self, store: AcquireStore, follow_id: FollowId) -> None:
        """Keep which rule asked.

        Args:
            store: The store, under its writer lock.
            follow_id: The follow made.
        """
        title = self.match
        asked = RuleRequest(self.rule_id, title.kind, title.tmdb_id, self.automatic, self.now, title.places)
        store.rules.record_request(asked, int(follow_id))
        self.recorded = True


class FollowRules:
    """The follow rules' use cases, for a signed-in actor, and their daily matching."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        open_ownership: Callable[[], _LibraryReader],
        open_index: Callable[[], AbstractContextManager[_SizeReader]],
        catalogue: Callable[[], Catalogue | None],
        seasons_out: Callable[[MediaRef, str, date], int | None],
        follows: FollowService,
        rejections: RejectionStore,
        actor_of: Callable[[AccountId], Actor | None],
        owner: Callable[[], AccountId],
        bus: EventBus,
        max_film_bytes: float | None = None,
        max_episode_bytes: float | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold the seams; nothing is opened and no provider asked yet.

        Args:
            open_store: Opens the acquire store for one call (closed after it).
            open_ownership: Opens the library's ownership reader for one call (closed after it).
            open_index: Opens a reader of the library index; raises ``IndexUnavailable`` when it cannot be read.
            catalogue: The provider's client, ``None`` when it is not built (no key).
            seasons_out: Counts the seasons a show's follow would ask for on a day; ``None`` when they cannot be read.
            follows: Makes the follow of a title asked for.
            rejections: The titles each account rejected, the ones the suggestions read.
            actor_of: The actor an account is now, ``None`` when it is gone.
            owner: The account a follow with no requester is the ask of (ruling 9).
            bus: The process's bus, where an account's own rules moving is published.
            max_film_bytes: The size ceiling of a film, which bounds an estimate too; ``None`` for none.
            max_episode_bytes: That of an episode.
            clock: The epoch clock.
        """
        self._open_store = open_store
        self._open_ownership = open_ownership
        self._open_index = open_index
        self._catalogue = catalogue
        self._seasons_out = seasons_out
        self._follows = follows
        self._rejections = rejections
        self._actor_of = actor_of
        self._owner = owner
        self._bus = bus
        self._max_film_bytes = max_film_bytes
        self._max_episode_bytes = max_episode_bytes
        self._clock = clock
        self._cache = _FoundCache()

    # ── reads ────────────────────────────────────────────────────────────

    @requires("readFollowRules")
    def read(self, actor: Actor) -> list[RuleView]:
        """Read the actor's own rules, the newest first.

        Args:
            actor: The reader.

        Returns:
            Its rules, each with its matches counted by state.
        """
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            standing = self._standing(actor, store, ownership)
            found = store.rules.matches_of(actor.account_id)
            return [
                self._counted(standing, rule, self._states(standing, _covered(rule, found.get(rule.id or 0, []))))
                for rule in store.rules.list_for(actor.account_id)
            ]

    @requires("readFollowRuleMatches")
    def matches(self, actor: Actor, rule_id: int) -> RuleMatches:
        """Read one of the actor's rules and every title it matched.

        Args:
            actor: The reader.
            rule_id: The rule.

        Returns:
            The rule and its titles.

        Raises:
            AppNotFound: ``rule.not_found`` when the account has no such rule.
        """
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            rule = self._own(actor, store, rule_id)
            standing = self._standing(actor, store, ownership)
            found = store.rules.matches_of(actor.account_id)
            turn = self._turn(standing, store.rules.list_for(actor.account_id), found)
            views = self._told(
                actor, rule, self._states(standing, _covered(rule, found.get(rule_id, []))), turn, standing
            )
            views = self._sized(views)
        return RuleMatches(
            _laid(views, self._today()),
            rule.catalogue_total,
            rule.catalogue_read,
            _estimate_of(views),
            unread=rule.unread,
            possession_unknown=standing.library.unknown is not None,
            view=self._counted(standing, rule, views),
        )

    @requires("searchRuleSubjects")
    def find_subjects(self, actor: Actor, criterion: str, name: str) -> list[NamedSubject]:
        """Find the studios, directors or collections a name names.

        Args:
            actor: Who asks.
            criterion: ``studio``, ``director``, ``actor`` or ``collection``.
            name: What was typed.

        Returns:
            What the provider found; nothing for a name of fewer than two characters.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``criterion`` for another one.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
        """
        typed = " ".join(name.split())
        catalogue = self._client()
        finders = {
            "studio": catalogue.find_studios,
            "director": catalogue.find_directors,
            "actor": catalogue.find_actors,
            "collection": catalogue.find_collections,
        }
        finder = finders.get(criterion)
        if finder is None:
            raise _invalid("criterion")
        if len(typed) < 2:
            return []
        try:
            return finder(typed)
        except TRANSPORT_FAILURES as exc:
            raise provider_refusal(_PROVIDER, exc) from exc

    @requires("estimateFollows")
    def estimate_follows(self, actor: Actor, media: Sequence[str]) -> FollowsEstimate:
        """Say what following some titles would ask for, following none.

        A show's follow asks for every season already out. A film costs no call to the provider; a show one.

        Args:
            actor: Who asks.
            media: The titles, each ``movie:tmdb:<id>`` or ``show:tmdb:<id>``.

        Returns:
            Each title's seasons, episodes and weight, and their sum.

        Raises:
            AppUnavailable: ``provider.unavailable`` when a show is asked and no client is built.
        """
        film, episode = self._typical_sizes()
        today = self._today().isoformat()
        items: list[FollowCost] = []
        for one in media:
            kind, _, number = one.split(":")
            if kind == "movie":
                items.append(FollowCost(one, "movie", None, None, film))
                continue
            try:
                out = [count for aired, count in self._client().show_seasons(int(number)) if aired and aired <= today]
            except TRANSPORT_FAILURES as exc:
                log.warning("app.follow_rules.seasons_unread", medium=one, error=str(exc))
                items.append(FollowCost(one, "show", None, None, None))
                continue
            episodes = sum(out)
            items.append(FollowCost(one, "show", len(out), episodes, None if episode is None else episode * episodes))
        known = [item.bytes for item in items if item.bytes is not None]
        return FollowsEstimate(tuple(items), SizeEstimate(sum(known), len(items) - len(known)))

    @requires("previewFollowRule")
    def preview(self, actor: Actor, draft: RuleDraft) -> RuleMatches:
        """Read what a rule would propose, storing nothing.

        Args:
            actor: Who asks.
            draft: The rule stated.

        Returns:
            Its titles, and the account's standing rule on the same thing when there is one.

        Raises:
            AppBadRequest: ``request.invalid`` naming what cannot be read.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
        """
        stated = _checked(draft)
        found = self._find(stated.criterion, stated.value, kinds_of(stated.kinds), stated.since_year)
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            standing = self._standing(actor, store, ownership)
            existing = self._existing(actor, store, stated)
            matches = [one for answer in found.values() for one in answer.matches if _in_years(one, stated.since_year)]
            views = self._sized(self._states(standing, matches))
        return RuleMatches(
            _laid(views, self._today()),
            sum(answer.total for answer in found.values()),
            sum(answer.read for answer in found.values()),
            _estimate_of(views),
            unread=sum(answer.unread for answer in found.values()),
            possession_unknown=standing.library.unknown is not None,
            existing=None if existing is None else existing.id,
        )

    # ── writes ───────────────────────────────────────────────────────────

    @requires("createFollowRule")
    def create(self, actor: Actor, draft: RuleDraft) -> RuleView:
        """State a rule: it is matched at once and asks for nothing.

        Args:
            actor: Whose rule it is.
            draft: The rule.

        Returns:
            The rule, its proposals counted.

        Raises:
            AppBadRequest: ``request.invalid`` naming what cannot be read.
            AppConflict: ``rule.already_exists`` when the account has a standing rule on the same thing;
                ``rule.too_many`` when it has :data:`MAX_RULES`.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``; nothing is stored.
        """
        stated = _checked(draft)
        with closing(self._open_store()) as store:
            self._require_room(actor, store, stated)  # before the provider is asked for nothing
        found = self._find(stated.criterion, stated.value, kinds_of(stated.kinds), stated.since_year)
        named = [one.title for answer in found.values() for one in answer.matches]
        label = stated.label
        if stated.criterion == "imdb" and named and label == stated.value:
            label = named[0]  # an id names nothing a person reads
        now = int(self._clock())
        rule = FollowRule(
            account_id=actor.account_id,
            criterion=stated.criterion,
            value=stated.value,
            label=label,
            kinds=stated.kinds,
            created_at=now,
            since_year=stated.since_year,
            auto_per_week=stated.auto_per_week,
            auto_since=None if stated.auto_per_week is None else now,
        )
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            with store.transaction():
                self._require_room(actor, store, stated)
                rule_id = store.rules.add(rule)
            self._store_found(store, ownership, rule_id, found, now)
            view = self._view(actor, store, ownership, self._own(actor, store, rule_id))
        log.info("app.follow_rules.created", rule_id=rule_id, criterion=rule.criterion, matches=len(named))
        self._announce(actor.account_id)
        return view

    @requires("updateFollowRule")
    def update(self, actor: Actor, rule_id: int, change: RuleChange) -> RuleView:
        """Pause or resume a rule, change what it covers, or whether it may ask by itself.

        What it matches on is the rule itself and never changes: another studio is another rule. Allowing it to ask
        by itself starts from now, and so does resuming it, or having it cover a kind or years more: a title released
        until today is never asked automatically. The fields left out keep the value they have when it is written,
        not the one they had when the edit began.

        Args:
            actor: Whose rule it is.
            rule_id: The rule.
            change: What changes.

        Returns:
            The rule as it now stands.

        Raises:
            AppBadRequest: ``request.invalid`` naming what cannot be read.
            AppNotFound: ``rule.not_found`` when the account has no such rule.
            AppUnavailable: The rule covers another kind or other years and the provider did not answer; nothing is
                written.
        """
        now = int(self._clock())
        with closing(self._open_store()) as store:
            before = self._own(actor, store, rule_id)
        asked = _edited(before, change)
        added = [kind for kind in kinds_of(asked.kinds) if kind not in kinds_of(before.kinds)]
        # The provider is asked before anything is written, and never under the writer lock.
        # Other years of a studio are another read; of the other criteria every year was read, and is only left out.
        other_years = before.criterion == "studio" and asked.since_year != before.since_year
        to_read = kinds_of(asked.kinds) if other_years else added
        found = self._find(before.criterion, before.value, to_read, asked.since_year)
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            with store.transaction():
                rule = self._own(actor, store, rule_id)
                asked = _edited(rule, change)
                paused = change.paused if "paused" in change.changed else rule.paused
                # FROM NOW: allowed, resumed, or covering more. What it comes to cover was never « to come » for it.
                afresh = (rule.paused and not paused) or _covers_more(rule, asked)
                kept = None if afresh else rule.auto_since
                store.rules.update(
                    rule_id,
                    kinds=asked.kinds,
                    since_year=asked.since_year,
                    paused=paused,
                    auto_per_week=asked.auto_per_week,
                    auto_since=None if asked.auto_per_week is None else (kept or now),
                )
            if found:
                self._store_found(
                    store,
                    ownership,
                    rule_id,
                    found,
                    now,
                    whole=set(found) == set(kinds_of(asked.kinds)),
                    # READ IN PART, WHAT IT NOW COVERS IS READ WHOLE THE NEXT DAY: from sixty days before the last
                    # whole read alone, the older titles left out would never be seen.
                    restart=any(answer.unread for answer in found.values()),
                    covering=(asked.kinds, asked.since_year),
                )
            view = self._view(actor, store, ownership, self._own(actor, store, rule_id))
        log.info("app.follow_rules.updated", rule_id=rule_id, changed=sorted(change.changed))
        self._announce(actor.account_id)
        return view

    @requires("deleteFollowRule")
    def remove(self, actor: Actor, rule_id: int) -> None:
        """Delete a rule and its proposals; what it asked for stays, and still says which rule asked.

        Args:
            actor: Whose rule it is.
            rule_id: The rule.

        Raises:
            AppNotFound: ``rule.not_found`` when the account has no such rule.
        """
        with closing(self._open_store()) as store:
            self._own(actor, store, rule_id)
            store.rules.delete(rule_id, int(self._clock()))
        log.info("app.follow_rules.deleted", rule_id=rule_id)
        self._announce(actor.account_id)

    @requires("requestRuleMatches")
    def request(self, actor: Actor, rule_id: int, match_ids: Sequence[str]) -> list[RequestOutcome]:
        """Ask for proposals of a rule: each becomes the actor's own follow, named after the rule.

        One alone is primed at once, as « Suivre » is; several wait for the scheduled passes, which search them
        at their own pace. A title already asked for or held is said so and nothing is done of it.

        Args:
            actor: Who asks.
            rule_id: The rule.
            match_ids: The proposals, at most :data:`MAX_REQUESTS_PER_CALL`.

        Returns:
            What each came to, in the order asked.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``matchIds``.
            AppNotFound: ``rule.not_found`` when the account has no such rule, or it matched no such title.
        """
        keys = [_match_key(one, "matchIds") for one in dict.fromkeys(match_ids)]
        if not 1 <= len(keys) <= MAX_REQUESTS_PER_CALL:
            raise _invalid("matchIds")
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            self._own(actor, store, rule_id)
            by_key = {one.key: one for one in store.rules.matches(rule_id)}
            if any(key not in by_key for key in keys):
                raise _not_found()
            views = self._states(self._standing(actor, store, ownership), [by_key[key] for key in keys])
        outcomes = [
            RequestOutcome(
                view.match_id, self._ask(actor, rule_id, view, automatic=False, prime=len(views) == 1) or "failed"
            )
            for view in views
        ]
        self._announce(actor.account_id)
        return outcomes

    @requires("refuseRuleMatch")
    def refuse(self, actor: Actor, rule_id: int, match_id: str) -> None:
        """Refuse a proposal: no rule of the account, nor the suggestions, proposes it again.

        Args:
            actor: Whose refusal it is.
            rule_id: The rule.
            match_id: The proposal.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``matchId``.
            AppNotFound: ``rule.not_found`` when the account has no such rule, or it matched no such title.
        """
        key = _match_key(match_id, "matchId")
        with closing(self._open_store()) as store:
            self._own(actor, store, rule_id)
            match = next((one for one in store.rules.matches(rule_id) if one.key == key), None)
        if match is None:
            raise _not_found()
        first, *others = rejection_keys(match.ref, match.kind)
        if self._rejections.reject(actor, first, others):
            self._announce(actor.account_id)

    @requires("undoRuleMatchRefusal")
    def undo_refusal(self, actor: Actor, rule_id: int, match_id: str) -> None:
        """Take a refusal back: the title is proposed again.

        Args:
            actor: Whose refusal it is.
            rule_id: The rule.
            match_id: The title.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``matchId``.
            AppNotFound: ``rule.not_found`` when the account has no such rule or did not refuse the title.
        """
        key = _match_key(match_id, "matchId")
        with closing(self._open_store()) as store:
            self._own(actor, store, rule_id)
            match = next((one for one in store.rules.matches(rule_id) if one.key == key), None)
        if match is None or not self._take_back(actor, match):
            raise _not_found()
        self._announce(actor.account_id)

    # ── the daily matching ───────────────────────────────────────────────

    def refresh(self) -> RuleRefresh:
        """Match the rules due again, and ask for what those allowed to may ask for by themselves.

        The rules last tried the longest ago come first; those of an account that is gone or may no longer sign in are
        left out before they are counted, so that they hold no other's turn. A refused key, a rate limit or an open
        circuit ends the run's asks, since the same provider serves every rule: the rules left are due in the next. Any
        other failure is the rule's own, which says it, and the next rule is read. What the rules may ask for by
        themselves is asked for once they are read, account by account.

        Returns:
            What the run did.
        """
        now = int(self._clock())
        matched = failed = requested = unread = 0
        with closing(self._open_store()) as store:
            store.rules.bring_back(now)
            due = store.rules.due(now - MIN_INTERVAL_S, now=now)
        there = {one: self._actor_of(AccountId(one)) is not None for one in {rule.account_id for rule in due}}
        read_for: dict[str, None] = {}
        for rule in [one for one in due if there[one.account_id]][:_MAX_RULES_PER_RUN]:
            assert rule.id is not None  # read from the store
            with closing(self._open_store()) as store:
                if not store.rules.claim(rule.id, now - MIN_INTERVAL_S, at=now):
                    continue  # another run took it, or it was paused or deleted meanwhile
            try:
                with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
                    unread += self._match_again(store, ownership, rule, now)
            except (*TRANSPORT_FAILURES, AppUnavailable) as exc:
                failed += 1
                with closing(self._open_store()) as store:
                    store.rules.record_failure(rule.id, _failure_of(exc), at=now)
                log.warning("app.follow_rules.match_failed", rule_id=rule.id, error=str(exc))
                if _stops_every_ask(exc):
                    break
                continue
            matched += 1
            read_for[rule.account_id] = None
        for account_id in read_for:
            try:
                requested += self._ask_by_itself(account_id, now)
            except Exception:  # one account's defect leaves the others their turn
                log.exception("app.follow_rules.auto_failed", account_id=account_id)
            self._announce(account_id)
        return RuleRefresh(matched, failed, requested, unread)

    def _match_again(self, store: AcquireStore, ownership: _LibraryReader, rule: FollowRule, now: int) -> int:
        """Read a rule's titles from the provider and store what is new.

        Args:
            store: The open store.
            ownership: What the library holds.
            rule: The rule.
            now: Epoch seconds.

        Returns:
            How many shows were left out, their record not read.
        """
        assert rule.id is not None
        known = {one.key: one for one in store.rules.matches(rule.id)}
        read_on = None if rule.matched_at is None else datetime.fromtimestamp(rule.matched_at).date()
        catalogue = self._client()
        found = {
            kind: find_matches(
                catalogue,
                rule.criterion,
                rule.value,
                kind,
                today=self._today(),
                since_year=rule.since_year,
                known=known,
                read_on=read_on,
            )
            for kind in kinds_of(rule.kinds)
        }
        # A STUDIO'S LATE READ COUNTS ITS LATE TITLES ONLY: the whole catalogue's count is the first read's.
        late = read_on is not None and rule.criterion == "studio"
        covering = (rule.kinds, rule.since_year)
        self._store_found(store, ownership, rule.id, found, now, counted=not late, covering=covering)
        return sum(answer.unread for answer in found.values())

    def _ask_by_itself(self, account_id: str, now: int) -> int:
        """Ask for the titles an account's rules may ask for by themselves, within its week.

        Args:
            account_id: The account; its rules are read again before anything is asked.
            now: Epoch seconds.

        Returns:
            How many were asked for.
        """
        actor = self._actor_of(AccountId(account_id))
        if actor is None or not _may_automate(actor):
            log.info("app.follow_rules.auto_not_allowed", account_id=account_id)
            return 0
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            standing = self._standing(actor, store, ownership)
            turn = self._turn(standing, store.rules.list_for(account_id), store.rules.matches_of(account_id))
        if standing.library.unknown is not None:
            log.warning("app.follow_rules.auto_library_unknown", account_id=account_id, reason=standing.library.unknown)
            return 0
        return self._ask_in_turn(actor, turn, standing.used, now)

    def _turn(
        self, standing: _Standing, rules: Sequence[FollowRule], found: Mapping[int, Sequence[RuleMatch]]
    ) -> list[tuple[FollowRule, MatchView]]:
        """Order the titles an account's rules may ask for by themselves, those that never fit in the week left out.

        Args:
            standing: What was read for the account.
            rules: Its standing rules.
            found: Their titles, by rule.

        Returns:
            Those that never failed first, then the ones that failed the longest ago; among them the oldest release
            first, a show with no id of the library's or none of whose seasons was out last, since it is asked for only
            once the provider gives one.
        """
        today = self._today()
        asking = [
            (rule, view)
            for rule in sorted(rules, key=lambda one: one.id or 0)
            if rule.auto_per_week is not None
            for view in self._states(standing, _covered(rule, found.get(rule.id or 0, [])))
            if view.state == "proposed"
            and view.match.places <= rule.auto_per_week
            and _asks_by_itself(rule, view.match, today)
        ]
        return sorted(
            asking,
            key=lambda one: (
                one[1].match.failed_at or 0,
                one[1].match.kind == "show" and (one[1].match.tvdb_id is None or one[1].match.seasons == 0),
                one[1].match.release_date or "",
            ),
        )

    def _ask_in_turn(self, actor: Actor, turn: Sequence[tuple[FollowRule, MatchView]], used: int, now: int) -> int:
        """Ask for titles in turn; one that does not fit in what is left of the week waits, and holds those after it.

        Passed over, a show of several seasons would never get its places. It holds the titles of every rule allowed no
        more a week than its own.

        Args:
            actor: The rules' account.
            turn: The rules' titles, in turn.
            used: The places taken.
            now: Epoch seconds.

        Returns:
            How many were asked for.
        """
        asked = tried = held = 0
        for rule, view in turn:
            week = rule.auto_per_week or 0
            assert rule.id is not None  # read from the store
            if tried == _MAX_TRIES:
                break
            if week <= held or view.match.places > week - used:
                held = max(held, week)
                continue
            tried += 1
            known, failure, stop = self._ready(actor, rule, view.match, now)
            if known is not None and known.match.places > week:
                log.info("app.follow_rules.auto_beyond_week", rule_id=rule.id, match=view.match_id)
            elif known is not None and known.match.places > week - used:
                held = week
            elif known is not None:
                result = self._ask(actor, rule.id, known, automatic=True, prime=False)
                failure = "request_failed" if result == "failed" else None
                if result == "requested":
                    asked, used = asked + 1, used + known.match.places
            self._keep_why(rule.id, view.match, failure, now)
            if stop:
                break
        return asked

    def _keep_why(self, rule_id: int, match: RuleMatch, failure: AskFailure | None, now: int) -> None:
        """Keep why a rule could not ask for a title by itself, or that nothing keeps it from it any more.

        Args:
            rule_id: The rule.
            match: The title, as it was read.
            failure: Why; ``None`` when nothing failed.
            now: Epoch seconds.
        """
        key = match.key
        if failure is None and match.failure is None:
            return
        with closing(self._open_store()) as store:
            if failure is None:
                store.rules.clear_failure(rule_id, key)
            else:
                store.rules.mark_failed(rule_id, key, failure, at=now)

    def _ready(
        self, actor: Actor, rule: FollowRule, match: RuleMatch, now: int
    ) -> tuple[MatchView | None, AskFailure | None, bool]:
        """Read what a title lacks to be asked for, a defect of ours kept from the titles after it.

        Args:
            actor: The rule's account.
            rule: The rule.
            match: The title.
            now: Epoch seconds.

        Returns:
            The title still proposed, or ``None``; why it cannot be asked for, or ``None``; and whether the provider
            stops every ask, the ones after it too.
        """
        try:
            read = self._identified(actor, rule, match, now)
        except (*TRANSPORT_FAILURES, AppUnavailable) as exc:
            log.warning("app.follow_rules.ids_unread", rule_id=rule.id, tmdb_id=match.tmdb_id, error=str(exc))
            return None, "ids_unread", _stops_every_ask(exc)
        except Exception:
            log.exception("app.follow_rules.auto_failed", rule_id=rule.id, tmdb_id=match.tmdb_id)
            return None, "request_failed", False
        return (None, read, False) if isinstance(read, str) else (read, None, False)

    def _identified(self, actor: Actor, rule: FollowRule, match: RuleMatch, now: int) -> MatchView | AskFailure | None:
        """Read the ids a title lacks, then place it again: held, asked for or refused under one of them, or not.

        What is out is read too, each time: a film's date may have been withdrawn or put off, which a studio's late
        reading leaves unsaid, and a season of a show may have started since.

        Args:
            actor: The rule's account.
            rule: The rule.
            match: The title.
            now: Epoch seconds.

        Returns:
            The title, still proposed and out; ``None`` when it is not, or when the library cannot be read; or why
            what is held cannot be told: the provider knows no TVDB id for a show, or its seasons could not be read.

        Raises:
            ApiError: The provider did not give the ids.
            CircuitOpenError: Its circuit is open.
            requests.RequestException: It could not be reached.
            AppUnavailable: Its client is not built.
        """
        assert rule.id is not None  # read from the store
        known = self._read_now(match)
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            if known != match:
                store.rules.set_facts(rule.id, known)
            standing = self._standing(actor, store, ownership)
            (view,) = self._states(standing, [known])
            if view.state == "held":
                store.rules.mark_held(rule.id, [known.key], at=now)
        if view.state != "proposed" or standing.library.unknown is not None:
            return None
        if not _asks_by_itself(rule, known, self._today()):
            log.info("app.follow_rules.auto_date_moved", rule_id=rule.id, tmdb_id=known.tmdb_id, on=known.release_date)
            return None
        if known.kind == "show" and known.tvdb_id is None:
            log.info("app.follow_rules.auto_no_tvdb_id", rule_id=rule.id, tmdb_id=known.tmdb_id)
            return "no_tvdb_id"
        return view if known.kind == "movie" else self._with_seasons(rule.id, view)

    def _read_now(self, match: RuleMatch) -> RuleMatch:
        """Read a title's own record: a film's ids and date, and a show's ids while the library's is missing.

        Args:
            match: The title, as the lists gave it.

        Returns:
            The title with what the provider says of it now.

        Raises:
            ApiError: The provider did not give them.
            CircuitOpenError: Its circuit is open.
            requests.RequestException: It could not be reached.
            AppUnavailable: Its client is not built.
        """
        if match.kind == "movie":
            film = self._client().film_facts(match.tmdb_id)
            tvdb = film.external_ids.get("tvdb", "")
            return replace(
                match,
                imdb_id=film.external_ids.get("imdb") or match.imdb_id,
                tvdb_id=int(tvdb) if tvdb.isdecimal() else match.tvdb_id,
                release_date=film.release_date,
            )
        if match.tvdb_id is not None:
            return match
        facts = self._client().show_facts(match.tmdb_id)
        tvdb = facts.external_ids.get("tvdb", "")
        return replace(
            match,
            tvdb_id=int(tvdb) if tvdb.isdecimal() else None,
            imdb_id=facts.external_ids.get("imdb") or match.imdb_id,
            episodes=facts.episodes or match.episodes,
        )

    def _with_seasons(self, rule_id: int, view: MatchView) -> MatchView | AskFailure | None:
        """Read how many seasons of a show its follow would ask for, and keep the number.

        Args:
            rule_id: The rule.
            view: The show.

        Returns:
            The show with its seasons; ``None`` when none is out: followed ahead, it would download the day it starts,
            whatever the week holds. Why not when they could not be read.
        """
        known = view.match
        seasons = self._seasons_out(known.ref, known.title, self._today())
        if seasons is None:
            log.warning("app.follow_rules.seasons_unread", rule_id=rule_id, tmdb_id=known.tmdb_id)
            return "seasons_unread"
        counted = replace(known, seasons=seasons)
        if counted != known:
            with closing(self._open_store()) as store:
                store.rules.set_facts(rule_id, counted)
        if seasons == 0:
            log.info("app.follow_rules.auto_not_out", rule_id=rule_id, tmdb_id=known.tmdb_id)
            return None
        return replace(view, match=counted)

    # ── pieces ───────────────────────────────────────────────────────────

    def _ask(
        self, actor: Actor, rule_id: int, view: MatchView, *, automatic: bool, prime: bool
    ) -> RequestResult | None:
        """Make the follow of one title and keep which rule asked for it, in one transaction.

        Args:
            actor: Whose follow it is.
            rule_id: The rule.
            view: The title and its state.
            automatic: The rule asks by itself.
            prime: Whether its first search is asked at once.

        Returns:
            What it came to; a failure is logged, and the title stays as it was. ``None`` when a rule asking by itself
            was changed, its week filled or the title refused meanwhile: nothing failed, and nothing was asked for.
        """
        if view.state in ("requested", "held"):
            return "already_requested" if view.state == "requested" else "held"
        match = view.match
        key = AcquisitionKey.of(match.ref, match.kind)
        now, today = int(self._clock()), self._today()

        def standing(store: AcquireStore, title: RuleMatch) -> bool:
            """Whether the account already asked for a title."""
            asked = {(one.kind, one.tmdb_id) for one in store.rules.requests_of(actor.account_id)}
            (rows,) = store.follow.find_all_by_refs([(title.ref, title.kind)])
            return title.key in asked or any(self._asked_by_hand(actor, store, row) for row in rows)

        def refused(title: RuleMatch) -> bool:
            """Whether the account refuses a title, under one of its ids."""
            return bool(Refusals(self._rejections.refusals(actor)).of(title))

        guard = _RuleGuard(rule_id, actor.account_id, match, automatic, now, today, standing, refused)
        try:
            self._follows.create(
                actor, key, title=match.title, kind=match.kind, year=match.year, prime=prime, guard=guard
            )
        except _Withheld as withheld:
            log.info("app.follow_rules.withheld", rule_id=rule_id, match=view.match_id, result=withheld.result)
            # CHANGED MEANWHILE IS NO FAILURE of a rule asking by itself: the rule, its week or its title moved.
            return None if automatic and withheld.result == "failed" else withheld.result
        except Exception as exc:
            # THE TITLES ALREADY ASKED FOR ARE TOLD, whatever this one ran into; and this one is asked for when its
            # follow was committed, though reading it back failed.
            if isinstance(exc, AppRefusal) and exc.code is RefusalCode.ACQUISITION_HELD:
                return "held"  # filed since the proposals were read
            expected = isinstance(exc, (AppRefusal, FollowAmbiguous))
            log.warning(
                "app.follow_rules.request_failed",
                rule_id=rule_id,
                match=view.match_id,
                error=str(exc),
                exc_info=not expected,
            )
            if not self._was_recorded(actor, guard):
                return "failed"
        if view.state == "refused":
            self._take_back(actor, match)  # asked for in spite of a refusal
        log.info("app.follow_rules.requested", rule_id=rule_id, match=view.match_id, automatic=automatic)
        return "requested"

    def _was_recorded(self, actor: Actor, guard: _RuleGuard) -> bool:
        """Whether the ask that failed had written its follow and its request.

        Args:
            actor: Whose ask it was.
            guard: What went with it.

        Returns:
            ``True`` when they are there; ``False`` too when the store cannot say, which is logged: asked for again, a
            title that was is answered « already asked for ».
        """
        if not guard.recorded:
            return False
        try:
            with closing(self._open_store()) as store:
                kept = store.rules.requests_of(actor.account_id)
        except sqlite3.Error:
            log.exception("app.follow_rules.request_unverified", rule_id=guard.rule_id, tmdb_id=guard.match.tmdb_id)
            return False
        return any(one.rule_id == guard.rule_id and (one.kind, one.tmdb_id) == guard.match.key for one in kept)

    def _take_back(self, actor: Actor, match: RuleMatch) -> bool:
        """Forget the account's refusals of a title, whichever of its ids each was made under; a namesake's stay.

        Args:
            actor: The account.
            match: The title.

        Returns:
            Whether it had refused it.
        """
        refused = Refusals(self._rejections.refusals(actor)).of(match)
        return any([self._rejections.undo(actor, key) for key in refused])

    def _today(self) -> date:
        """Today, on the machine's own calendar.

        Returns:
            The date.
        """
        return datetime.fromtimestamp(self._clock()).date()

    def _client(self) -> Catalogue:
        """The provider's client.

        Returns:
            The client.

        Raises:
            AppUnavailable: ``provider.unavailable`` when it is not built.
        """
        client = self._catalogue()
        if client is None:
            raise provider_refusal(_PROVIDER)
        return client

    def _find(
        self, criterion: Criterion, value: str, kinds: Sequence[FollowKind], since_year: int | None
    ) -> dict[FollowKind, Found]:
        """Read the titles a criterion matches, from the last answers when they are fresh.

        Args:
            criterion: The criterion.
            value: Its value.
            kinds: The kinds asked.
            since_year: The first year covered; asked of the provider for a studio alone.

        Returns:
            What each kind gave.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``value`` when the provider knows no such thing.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
        """
        first = since_year if criterion == "studio" else None
        answers: dict[FollowKind, Found] = {}
        for kind in kinds:
            key = (criterion, value, first, kind)
            found = self._cache.get(key, self._clock())
            if found is None:
                try:
                    found = find_matches(
                        self._client(), criterion, value, kind, today=self._today(), since_year=since_year
                    )
                except TRANSPORT_FAILURES as exc:
                    if _failure_of(exc) == "gone":
                        raise _invalid("value") from exc
                    raise provider_refusal(_PROVIDER, exc) from exc
                self._cache.put(key, found, self._clock())
            answers[kind] = found
        return answers

    @staticmethod
    def _store_found(
        store: AcquireStore,
        ownership: _LibraryReader,
        rule_id: int,
        found: Mapping[FollowKind, Found],
        now: int,
        *,
        whole: bool = True,
        counted: bool = True,
        restart: bool = False,
        covering: tuple[RuleKinds, int | None] | None = None,
    ) -> None:
        """Store what the provider gave, and remember what the library already holds of it.

        Args:
            store: The open store.
            ownership: What the library holds.
            rule_id: The rule.
            found: The provider's answer for each kind.
            now: Epoch seconds.
            whole: Every kind the rule covers was read: the next ask starts from here.
            counted: The answers count the whole catalogue; ``False`` leaves the numbers stored.
            restart: What the rule covers is to be read whole again, whatever was before.
            covering: The kinds and the first year the rule covered when it was read, if it may have changed since.
        """
        store.rules.record_matches(
            rule_id,
            [match for answer in found.values() for match in answer.matches],
            at=now,
            counts={kind: (answer.total, answer.read) for kind, answer in found.items()} if counted else {},
            whole=whole and not any(answer.unread for answer in found.values()),
            unread=found["show"].unread if "show" in found else None,
            restart=restart,
            covering=covering,
        )
        library = ownership.live_titles()
        held = [
            one.key for one in store.rules.matches(rule_id) if one.held_at is None and library.holds(one.kind, one.ref)
        ]
        store.rules.mark_held(rule_id, held, at=now)

    def _standing(self, actor: Actor, store: AcquireStore, ownership: _LibraryReader) -> _Standing:
        """Read what places any number of titles for an account.

        Args:
            actor: The reader: its own rejections, rules and the follows it reads.
            store: The open store.
            ownership: What the library holds.

        Returns:
            What was read.
        """
        follows: dict[tuple[str, str, str], list[FollowedSeries]] = {}
        for row in store.follow.list_all():
            for provider, one, kind in rejection_keys(row.media_ref, row.kind):
                follows.setdefault((kind, provider, one), []).append(row)
        read: dict[int, bool] = {}
        now = int(self._clock())

        def reads(row: FollowedSeries) -> bool:
            """Whether the account asked for, or reads, a follow; each asked of the open store once."""
            assert row.id is not None  # read from the store
            if row.id not in read:
                read[row.id] = self._asked_by_hand(actor, store, row)
            return read[row.id]

        return _Standing(
            refused=Refusals(self._rejections.refusals(actor)),
            asked={(one.kind, one.tmdb_id): one.automatic for one in store.rules.requests_of(actor.account_id)},
            follows=follows,
            library=ownership.live_titles(),
            used=store.rules.used_since(actor.account_id, now - _WEEK_S, now=now),
            reads=reads,
        )

    def _states(self, standing: _Standing, matches: Sequence[RuleMatch]) -> list[MatchView]:
        """Tell where each title stands for an account.

        Args:
            standing: What was read for it.
            matches: The titles.

        Returns:
            One view per title, in the order given.
        """
        views: list[MatchView] = []
        for match in matches:
            keys = rejection_keys(match.ref, match.kind)
            rows = [row for provider, one, kind in keys for row in standing.follows.get((kind, provider, one), ())]
            state: MatchState = "proposed"
            if match.key in standing.asked or any(standing.reads(row) for row in rows):
                state = "requested"
            elif match.held_at is not None or standing.library.holds(match.kind, match.ref):
                state = "held"
            elif standing.refused.of(match):
                state = "refused"
            views.append(MatchView(match, state, automatic=standing.asked.get(match.key, False)))
        return views

    def _told(
        self,
        actor: Actor,
        rule: FollowRule,
        views: Sequence[MatchView],
        turn: Sequence[tuple[FollowRule, MatchView]],
        standing: _Standing,
    ) -> list[MatchView]:
        """Say of each title a rule may ask for by itself why it has not: it waits, it is too much, or it failed.

        Args:
            actor: The rule's account.
            rule: The rule.
            views: Its titles.
            turn: The turn of the titles of all the account's rules.
            standing: What was read for the account.

        Returns:
            The same titles.
        """
        today, waiting, held = self._today(), set(), 0
        for one, view in turn:
            week = one.auto_per_week or 0
            if week <= held or view.match.places > week - standing.used:
                held = max(held, week)
                waiting.add((one.id, view.match.key))

        def told(view: MatchView) -> MatchView:
            """Say it of one title."""
            if view.state != "proposed" or not _asks_by_itself(rule, view.match, today):
                return view
            if not _may_automate(actor):
                return replace(view, auto_failure="not_allowed")
            if view.match.kind == "show" and view.match.seasons == 0 and view.match.failure is None:
                return replace(view, auto_failure="not_out")
            if view.match.places > (rule.auto_per_week or 0):
                return replace(view, seasons_beyond=view.match.places)
            return replace(view, waiting=(rule.id, view.match.key) in waiting, auto_failure=view.match.failure)

        return [told(one) for one in views]

    def _asked_by_hand(self, actor: Actor, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether the actor follows a title: standing, or one it left itself.

        ONE OTHERS FOLLOW IS STILL ITS OWN TO FOLLOW (the operator, 2026-12-31): its rule joins them, as a hand does.

        Args:
            actor: The rule's account; another account's follow says nothing to it.
            store: The open store.
            row: The follow's row; a one-off season request asks for no follow and never counts.

        Returns:
            ``True`` when the title was already asked for.
        """
        if row.id is None or row.scope != "follow":
            return False
        if row.removed_at is not None:
            left = store.requesters.left_ask(row.id)
            if left is not None:
                return left.account_id == actor.account_id or actor.holds(Right.ACQUISITION_SEE_OTHERS)
        follow = FollowRepository(store).get_by_id(FollowId(row.id))
        if follow is None:
            return False
        return any(one.account_id == actor.account_id for one in follow.requesters_or_owner(self._owner()))

    def _typical_sizes(self) -> tuple[int | None, int | None]:
        """What a film and an episode weigh, about, each held under the ceiling of its kind."""
        try:
            with self._open_index() as index:
                film, episode = index.typical_sizes()
        except IndexUnavailable:
            log.warning("app.follow_rules.sizes_unread")
            return None, None

        def bounded(size: int | None, ceiling: float | None) -> int | None:
            """Hold a size under the ceiling of its kind."""
            return size if size is None or ceiling is None else min(size, int(ceiling))

        return bounded(film, self._max_film_bytes), bounded(episode, self._max_episode_bytes)

    def _sized(self, views: Sequence[MatchView]) -> list[MatchView]:
        """Estimate what each proposal would weigh, from what the library's own titles weigh.

        Args:
            views: The titles.

        Returns:
            The same titles, the proposals with their estimate.
        """
        film, episode = self._typical_sizes()

        def estimate(match: RuleMatch) -> int | None:
            """Estimate one title."""
            if match.kind == "movie":
                return film
            return None if episode is None or match.episodes is None else episode * match.episodes

        return [replace(one, estimate=estimate(one.match)) if one.state == "proposed" else one for one in views]

    def _view(self, actor: Actor, store: AcquireStore, ownership: _LibraryReader, rule: FollowRule) -> RuleView:
        """Read a rule with its matches counted.

        Args:
            actor: The reader.
            store: The open store.
            ownership: What the library holds.
            rule: The rule.

        Returns:
            The view.
        """
        assert rule.id is not None
        standing = self._standing(actor, store, ownership)
        return self._counted(standing, rule, self._states(standing, _covered(rule, store.rules.matches(rule.id))))

    @staticmethod
    def _counted(standing: _Standing, rule: FollowRule, views: Sequence[MatchView]) -> RuleView:
        """Count a rule's titles by state.

        Args:
            standing: What was read for its account.
            rule: The rule.
            views: Its titles.

        Returns:
            The view.
        """
        counts: dict[MatchState, int] = {"proposed": 0, "requested": 0, "refused": 0, "held": 0}
        for view in views:
            counts[view.state] += 1
        return RuleView(rule, counts, standing.used, possession_unknown=standing.library.unknown is not None)

    def _own(self, actor: Actor, store: AcquireStore, rule_id: int) -> FollowRule:
        """Read a rule of the actor's.

        Args:
            actor: The account.
            store: The open store.
            rule_id: The rule.

        Returns:
            The rule.

        Raises:
            AppNotFound: ``rule.not_found``; another account's rule answers the same.
        """
        rule = store.rules.get(rule_id)
        if rule is None or rule.account_id != actor.account_id:
            raise _not_found()
        return rule

    @staticmethod
    def _existing(actor: Actor, store: AcquireStore, draft: RuleDraft) -> FollowRule | None:
        """Find the actor's standing rule on a draft's criterion and value.

        Args:
            actor: The account.
            store: The open store.
            draft: The draft, checked.

        Returns:
            The rule, or ``None``.
        """
        same = (draft.criterion, draft.value)
        return next((one for one in store.rules.list_for(actor.account_id) if (one.criterion, one.value) == same), None)

    def _require_room(self, actor: Actor, store: AcquireStore, draft: RuleDraft) -> None:
        """Refuse a rule the account already has, or one more than it may have.

        Args:
            actor: The account.
            store: The open store.
            draft: The draft, checked.

        Raises:
            AppConflict: ``rule.already_exists`` naming the standing rule; ``rule.too_many`` with the number.
        """
        standing = self._existing(actor, store, draft)
        if standing is not None:
            raise AppConflict(
                "The account already has this rule.",
                code=RefusalCode.RULE_ALREADY_EXISTS,
                params={"label": standing.label},
            )
        if len(store.rules.list_for(actor.account_id)) >= MAX_RULES:
            raise AppConflict(
                "The account has as many rules as one may.",
                code=RefusalCode.RULE_TOO_MANY,
                params={"count": MAX_RULES},
            )

    def _announce(self, account_id: str) -> None:
        """Say that an account's own proposals moved.

        Args:
            account_id: The account.
        """
        self._bus.emit(SuggestionsChanged(account_ids=(account_id,)))


def _not_found() -> AppNotFound:
    """Build the refusal of a rule, or a title of it, the account does not have.

    Returns:
        ``rule.not_found``.
    """
    return AppNotFound("This account has no such rule, or it matched no such title.", code=RefusalCode.RULE_NOT_FOUND)


def _match_key(match_id: str, field: str) -> tuple[FollowKind, int]:
    """Read a title's handle.

    Args:
        match_id: The handle a read gave.
        field: The field it came in, named by the refusal.

    Returns:
        Its kind and its TMDB id.

    Raises:
        AppBadRequest: ``request.invalid`` naming the field.
    """
    read = _MATCH_ID.fullmatch(match_id)
    if read is None:
        raise _invalid(field)
    return cast("FollowKind", read["kind"]), int(read["tmdb_id"])


class Refusals:
    """The titles an account refused, looked up by any id each is known by."""

    def __init__(self, refusals: Sequence[tuple[SuggestionKey, ...]]) -> None:
        """Index them.

        Args:
            refusals: The keys of each refused title, the one it was refused under first.
        """
        self._by_key: dict[SuggestionKey, list[tuple[SuggestionKey, ...]]] = {}
        for one in refusals:
            for key in one:
                self._by_key.setdefault(key, []).append(one)

    def of(self, match: RuleMatch) -> list[SuggestionKey]:
        """Find the refusals of a title.

        AN ID THAT DIFFERS SETTLES IT: two shows of one name share a slug, and refusing one refuses not the other.
        The slug Trakt makes of a title speaks only for a refusal no other id is known of.

        Args:
            match: The title.

        Returns:
            What each was refused under; empty when it is not refused.
        """
        if not self._by_key:
            return []
        ids = {provider: one for provider, one, _kind in rejection_keys(match.ref, match.kind)}
        found: dict[SuggestionKey, None] = {}
        for key in (*rejection_keys(match.ref, match.kind), *_slugs(match)):
            for refusal in self._by_key.get(key, ()):
                known = {provider: one for provider, one, _kind in refusal if provider in _NUMBERED_BY}
                shared = next((provider for provider in _NUMBERED_BY if provider in known and provider in ids), None)
                if ids[shared] == known[shared] if shared is not None else not known:
                    found[refusal[0]] = None
        return list(found)


def _slugs(match: RuleMatch) -> list[SuggestionKey]:
    """Name a title by the slugs Trakt makes of its titles.

    Args:
        match: The title.

    Returns:
        The keys a card refused before its other ids were kept beside it may be known by.
    """
    slugs = {"-".join(title_words(title)) for title in (match.title, match.original_title)} - {""}
    dated = {f"{slug}-{match.year}" for slug in slugs if match.year is not None}
    return [("trakt", slug, match.kind) for slug in sorted(dated | slugs if match.kind == "show" else dated)]


def _failure_of(failure: BaseException) -> RuleFailure:
    """Say why the provider gave nothing for a rule.

    Args:
        failure: What the ask raised.

    Returns:
        ``refused`` for a refused key, ``gone`` when it knows no such thing, ``unreachable`` for the rest.
    """
    if refuses_key(failure):
        return "refused"
    return "gone" if getattr(failure, "http_status", None) == 404 else "unreachable"


def _stops_every_ask(failure: BaseException) -> bool:
    """Whether what one rule ran into would stop the others too.

    Args:
        failure: What the ask raised.

    Returns:
        ``True`` for a refused key, a rate limit, an open circuit, or a client that is not built.
    """
    return isinstance(failure, AppUnavailable) or stops_every_ask(failure)


def _edited(rule: FollowRule, change: RuleChange) -> RuleDraft:
    """Read what a rule covers, and how much it may ask for, once an edit is made.

    Args:
        rule: The rule.
        change: The edit.

    Returns:
        The rule's statement, checked.

    Raises:
        AppBadRequest: ``request.invalid`` naming what cannot be read.
    """
    return _checked(
        RuleDraft(
            rule.criterion,
            rule.value,
            kinds=change.kinds if "kinds" in change.changed else rule.kinds,
            since_year=change.since_year if "since_year" in change.changed else rule.since_year,
            auto_per_week=change.auto_per_week if "auto_per_week" in change.changed else rule.auto_per_week,
        )
    )


def _covers_more(rule: FollowRule, asked: RuleDraft) -> bool:
    """Whether an edit has a rule cover a kind or years it did not.

    Args:
        rule: The rule as it was.
        asked: What it covers after.

    Returns:
        ``True`` when it does.
    """
    earlier = rule.since_year is not None and (asked.since_year is None or asked.since_year < rule.since_year)
    return earlier or not set(kinds_of(asked.kinds)) <= set(kinds_of(rule.kinds))


def _asks_by_itself(rule: FollowRule, match: RuleMatch, today: date) -> bool:
    """Whether a rule may ask for a title by itself, its week aside.

    Args:
        rule: The rule as it stands.
        match: The title.
        today: Today's date.

    Returns:
        ``True`` for a title it covers, released after the day it was allowed to and released by today.
    """
    if rule.paused or rule.auto_per_week is None or rule.auto_since is None or match.release_date is None:
        return False
    allowed_on = datetime.fromtimestamp(rule.auto_since).date().isoformat()
    return allowed_on < match.release_date <= today.isoformat() and bool(_covered(rule, [match]))


def _may_automate(actor: Actor) -> bool:
    """Whether an account may have a rule ask by itself: what it may do by hand, a follow of its own.

    Args:
        actor: The account.

    Returns:
        ``True`` when it may both ask for a medium and state a follow.
    """
    return actor.holds(Right.ACQUISITION_REQUEST) and actor.holds(Right.ACQUISITION_FOLLOW)


def _in_years(match: RuleMatch, since_year: int | None) -> bool:
    """Whether a title is of the years a rule covers; one with no date yet is.

    Args:
        match: The title.
        since_year: The first year, or ``None``.

    Returns:
        ``True`` when it is.
    """
    return since_year is None or match.year is None or match.year >= since_year


def _covered(rule: FollowRule, matches: Sequence[RuleMatch]) -> list[RuleMatch]:
    """Keep the titles a rule covers as it stands now.

    Args:
        rule: The rule.
        matches: Every title it ever matched.

    Returns:
        Those of its kinds and years.
    """
    kinds = kinds_of(rule.kinds)
    return [one for one in matches if one.kind in kinds and _in_years(one, rule.since_year)]


#: The order the states are read in: what waits for an answer first.
_STATE_ORDER: Final[dict[MatchState, int]] = {"proposed": 0, "requested": 1, "held": 2, "refused": 3}


def _laid(views: Sequence[MatchView], today: date) -> tuple[MatchView, ...]:
    """Lay titles out: by state, what waits for the week, then what is ahead from the soonest, then the most popular.

    Args:
        views: The titles.
        today: Today's date.

    Returns:
        The titles, ordered.
    """
    day = today.isoformat()

    def rank(view: MatchView) -> tuple[int, int, str, float]:
        """Rank one title."""
        released = view.match.release_date
        ahead = released is not None and released > day
        return (
            _STATE_ORDER[view.state],
            0 if view.waiting else 1 if ahead else 2,
            released or "" if ahead else "",
            -view.match.popularity,
        )

    return tuple(sorted(views, key=rank))


def _estimate_of(views: Sequence[MatchView]) -> SizeEstimate:
    """Sum what the proposals would weigh.

    Args:
        views: The titles, sized.

    Returns:
        The sum, and how many titles it leaves out.
    """
    proposed = [one.estimate for one in views if one.state == "proposed"]
    known = [one for one in proposed if one is not None]
    return SizeEstimate(sum(known), len(proposed) - len(known))
