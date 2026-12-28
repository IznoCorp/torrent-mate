"""``FollowRules``: the rules an account states, the titles they propose, and what the account accepts of them.

A rule (``acquire/follow_rules.py``) names a studio, a director, a collection, words of a title or an IMDb id. It is
its account's alone. Its matches are PROPOSALS: the account asks for them one by one or several at once, after
reading how many there are and about what they would weigh. A title's state is derived at each read, never kept:

* ``requested``: a rule of the account asked for it, or a follow the account reads holds it, standing or removed;
* ``held``: the library holds it, or was once seen holding it;
* ``refused``: the account rejected it, here or among the suggestions (one store of rejections, O-9 A);
* ``proposed``: none of these.

So matching again never proposes a second time what was refused, asked for or held.

A rule allowed to ask by itself does so for FUTURE releases only (dated after the day it was allowed), at most
``auto_per_week`` in any seven days, as its own account and with that account's rights. What a rule asks for is an
ordinary follow, made by :class:`~personalscraper.app.acquisition.follows.FollowService`: the size ceiling, the
freeleech-only trackers, the ratio's standing and the French audio filter hold it as they hold any other.

Several proposals accepted at once, and what a rule asks for by itself, are not primed: the scheduled passes detect
and search them, under their own pace. One proposal accepted alone is primed as « Suivre » is.
"""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Collection, Sequence
from contextlib import AbstractContextManager, closing
from dataclasses import dataclass, replace
from datetime import date, datetime
from sqlite3 import IntegrityError
from typing import TYPE_CHECKING, Final, Literal, Protocol, cast

from personalscraper.acquire.events import SuggestionsChanged
from personalscraper.acquire.follow_rules import (
    FILM_ONLY,
    TRANSPORT_FAILURES,
    Catalogue,
    Criterion,
    FollowRule,
    Found,
    RuleKinds,
    RuleMatch,
    RuleRequest,
    find_matches,
    kinds_of,
    title_words,
)
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.follow_repository import FollowAmbiguous, FollowRepository
from personalscraper.app.acquisition.model import AcquisitionKey, FollowId
from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppNotFound,
    AppRefusal,
    AppUnavailable,
    RefusalCode,
    provider_refusal,
    refuses_key,
)
from personalscraper.indexer.library_view import IndexUnavailable
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries, FollowKind
    from personalscraper.api.metadata._tmdb_catalogue import NamedSubject
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.acquisition.completeness import OwnershipReader
    from personalscraper.app.acquisition.follows import FollowService
    from personalscraper.app.acquisition.suggestions import RejectionStore, SuggestionKey
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.acquisition.follow_rules")

__all__ = [
    "MAX_AUTO_PER_WEEK",
    "MAX_REQUESTS_PER_CALL",
    "MIN_INTERVAL_S",
    "FollowRules",
    "MatchView",
    "RequestOutcome",
    "RuleChange",
    "RuleDraft",
    "RuleMatches",
    "RuleRefresh",
    "RuleView",
    "SizeEstimate",
]

type MatchState = Literal["proposed", "requested", "refused", "held"]

#: What asking for one proposal came to.
type RequestResult = Literal["requested", "already_requested", "held", "failed"]

#: The most a rule may be allowed to ask for by itself in a week.
MAX_AUTO_PER_WEEK: Final[int] = 10

#: The most proposals one call asks for: each reads its release from the provider.
MAX_REQUESTS_PER_CALL: Final[int] = 10

#: A rule asked of the provider less than this long ago is not asked again by the daily job.
MIN_INTERVAL_S: Final[int] = 20 * 3600

#: The most rules one run of the daily job matches again; the others come first in the next.
_MAX_RULES_PER_RUN: Final[int] = 50

_WEEK_S: Final[int] = 7 * 86400

#: How long, and how many, answers of the provider are kept for the preview, the creation and the edits.
_CACHE_TTL_S: Final[int] = 600
_CACHE_ENTRIES: Final[int] = 32

_IMDB_ID = re.compile(r"tt\d{5,12}")
_NUMBER = re.compile(r"[1-9]\d{0,11}")
_MATCH_ID = re.compile(r"(?P<kind>movie|show):tmdb:(?P<tmdb_id>[1-9]\d{0,11})")
_LABEL_MAX: Final[int] = 120
_WORDS_MIN: Final[int] = 3
_FIRST_YEAR: Final[int] = 1888
_LAST_YEAR: Final[int] = 2100

_PROVIDER: Final = "tmdb"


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
        estimate: The bytes it would weigh, about; ``None`` when nothing tells.
    """

    match: RuleMatch
    state: MatchState
    automatic: bool = False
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
class RuleView:
    """A rule as its account reads it.

    Attributes:
        rule: The rule.
        counts: How many of its matches stand at each state.
        automatic_this_week: How many it asked for by itself in the last seven days.
    """

    rule: FollowRule
    counts: dict[MatchState, int]
    automatic_this_week: int


@dataclass(frozen=True)
class RuleMatches:
    """A rule's titles, or a draft's.

    Attributes:
        matches: The titles: the proposals first, then those already asked for, held and refused.
        total: How many the provider counts, read or not.
        estimate: What the proposals would weigh together.
        view: The rule; ``None`` for a draft.
        existing: The account's standing rule on the same criterion and value, for a draft.
    """

    matches: tuple[MatchView, ...]
    total: int
    estimate: SizeEstimate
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
    """

    matched: int = 0
    failed: int = 0
    requested: int = 0


class _FoundCache:
    """The provider's last answers, so that a preview, its variants and the creation cost one ask."""

    def __init__(self) -> None:
        """Start empty."""
        self._held: OrderedDict[tuple[Criterion, str, FollowKind], tuple[float, Found]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple[Criterion, str, FollowKind], now: float) -> Found | None:
        """Return an answer still fresh.

        Args:
            key: The criterion, its value and the kind.
            now: The clock.

        Returns:
            The answer, or ``None``.
        """
        with self._lock:
            held = self._held.get(key)
            return held[1] if held is not None and now - held[0] < _CACHE_TTL_S else None

    def put(self, key: tuple[Criterion, str, FollowKind], found: Found, now: float) -> None:
        """Keep an answer read whole.

        Args:
            key: The criterion, its value and the kind.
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


class FollowRules:
    """The follow rules' use cases, for a signed-in actor, and their daily matching."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        open_ownership: Callable[[], OwnershipReader],
        open_index: Callable[[], AbstractContextManager[_SizeReader]],
        catalogue: Callable[[], Catalogue | None],
        follows: FollowService,
        rejections: RejectionStore,
        actor_of: Callable[[AccountId], Actor | None],
        owner: Callable[[], AccountId],
        bus: EventBus,
        max_release_bytes: float | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold the seams; nothing is opened and no provider asked yet.

        Args:
            open_store: Opens the acquire store for one call (closed after it).
            open_ownership: Opens the library's ownership reader for one call (closed after it).
            open_index: Opens a reader of the library index; raises ``IndexUnavailable`` when it cannot be read.
            catalogue: The provider's client, ``None`` when it is not built (no key).
            follows: Makes the follow of a title asked for.
            rejections: The titles each account rejected, the ones the suggestions read.
            actor_of: The actor an account is now, ``None`` when it is gone.
            owner: The account a follow with no requester is the ask of (ruling 9).
            bus: The process's bus, where an account's own rules moving is published.
            max_release_bytes: The size ceiling of a release, which bounds an estimate too; ``None`` for none.
            clock: The epoch clock.
        """
        self._open_store = open_store
        self._open_ownership = open_ownership
        self._open_index = open_index
        self._catalogue = catalogue
        self._follows = follows
        self._rejections = rejections
        self._actor_of = actor_of
        self._owner = owner
        self._bus = bus
        self._max_release_bytes = max_release_bytes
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
            return [self._view(actor, store, ownership, rule) for rule in store.rules.list_for(actor.account_id)]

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
            views = self._sized(self._states(actor, store, ownership, _covered(rule, store.rules.matches(rule_id))))
            return RuleMatches(
                _laid(views, self._today()),
                rule.catalogue_total,
                _estimate_of(views),
                view=self._counted(store, rule, views),
            )

    @requires("searchRuleSubjects")
    def find_subjects(self, actor: Actor, criterion: str, name: str) -> list[NamedSubject]:
        """Find the studios, directors or collections a name names.

        Args:
            actor: Who asks.
            criterion: ``studio``, ``director`` or ``collection``.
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
        found = self._find(stated.criterion, stated.value, kinds_of(stated.kinds))
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            matches = [one for one in found.matches if _in_years(one, stated.since_year)]
            views = self._sized(self._states(actor, store, ownership, matches))
            existing = self._standing(actor, store, stated)
        return RuleMatches(
            _laid(views, self._today()),
            found.total,
            _estimate_of(views),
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
            AppConflict: ``rule.already_exists`` when the account has a standing rule on the same thing.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``; nothing is stored.
        """
        stated = _checked(draft)
        found = self._find(stated.criterion, stated.value, kinds_of(stated.kinds))
        label = stated.label
        if stated.criterion == "imdb" and found.matches and label == stated.value:
            label = found.matches[0].title  # an id names nothing a person reads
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
            try:
                rule_id = store.rules.add(rule)
            except IntegrityError as exc:
                raise self._already(actor, store, stated) from exc
            self._store_found(store, ownership, rule_id, found, now)
            stored = store.rules.get(rule_id)
            assert stored is not None  # written above, by this very call
            view = self._view(actor, store, ownership, stored)
        log.info("app.follow_rules.created", rule_id=rule_id, criterion=rule.criterion, matches=len(found.matches))
        self._announce(actor.account_id)
        return view

    @requires("updateFollowRule")
    def update(self, actor: Actor, rule_id: int, change: RuleChange) -> RuleView:
        """Pause or resume a rule, change what it covers, or whether it may ask by itself.

        What it matches on is the rule itself and never changes: another studio is another rule. Allowing it to ask
        by itself starts from now, and so does resuming it: a title released until today, or during the pause, is
        never asked automatically.

        Args:
            actor: Whose rule it is.
            rule_id: The rule.
            change: What changes.

        Returns:
            The rule as it now stands.

        Raises:
            AppBadRequest: ``request.invalid`` naming what cannot be read.
            AppNotFound: ``rule.not_found`` when the account has no such rule.
            AppUnavailable: The rule covers one kind more and the provider did not answer; nothing is written.
        """
        now = int(self._clock())
        with closing(self._open_store()) as store:
            rule = self._own(actor, store, rule_id)
        asked = _checked(
            RuleDraft(
                rule.criterion,
                rule.value,
                kinds=change.kinds if "kinds" in change.changed else rule.kinds,
                since_year=change.since_year if "since_year" in change.changed else rule.since_year,
                auto_per_week=change.auto_per_week if "auto_per_week" in change.changed else rule.auto_per_week,
            )
        )
        added = [kind for kind in kinds_of(asked.kinds) if kind not in kinds_of(rule.kinds)]
        # The provider is asked before anything is written, and never under the writer lock.
        found = self._find(rule.criterion, rule.value, added) if added else None
        paused = change.paused if "paused" in change.changed else rule.paused
        kept_since = None if rule.paused and not paused else rule.auto_since
        auto_since = None if asked.auto_per_week is None else (kept_since or now)
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            written = store.rules.update(
                rule_id,
                kinds=asked.kinds,
                since_year=asked.since_year,
                paused=paused,
                auto_per_week=asked.auto_per_week,
                auto_since=auto_since,
            )
            if not written:
                raise _not_found()
            if found is not None:
                self._store_found(
                    store, ownership, rule_id, replace(found, total=found.total + rule.catalogue_total), now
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
            views = self._states(actor, store, ownership, [by_key[key] for key in keys])
        outcomes = [
            RequestOutcome(view.match_id, self._ask(actor, rule_id, view, automatic=False, prime=len(views) == 1))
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
            if key not in {one.key for one in store.rules.matches(rule_id)}:
                raise _not_found()
        if self._rejections.reject(actor, _rejection_of(key)):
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
        if not self._rejections.undo(actor, _rejection_of(key)):
            raise _not_found()
        self._announce(actor.account_id)

    # ── the daily matching ───────────────────────────────────────────────

    def refresh(self) -> RuleRefresh:
        """Match the rules due again, and ask for what those allowed to may ask for by themselves.

        The rules last tried the longest ago come first. A provider that refuses our key, asks us to slow down or is
        held off ends the run's asks: the rules left are due in the next.

        Returns:
            What the run did.
        """
        now = int(self._clock())
        matched = failed = requested = 0
        with closing(self._open_store()) as store:
            due = store.rules.due(now - MIN_INTERVAL_S, _MAX_RULES_PER_RUN)
        for rule in due:
            assert rule.id is not None  # read from the store
            try:
                with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
                    self._match_again(store, ownership, rule, now)
            except (*TRANSPORT_FAILURES, AppUnavailable) as exc:
                failed += 1
                refused = refuses_key(exc)
                with closing(self._open_store()) as store:
                    store.rules.record_failure(rule.id, "refused" if refused else "unreachable", at=now)
                log.warning("app.follow_rules.match_failed", rule_id=rule.id, error=str(exc))
                break  # the same provider serves every rule: asking on would only hammer it
            matched += 1
            requested += self._ask_by_itself(rule, now)
            self._announce(rule.account_id)
        return RuleRefresh(matched, failed, requested)

    def _match_again(self, store: AcquireStore, ownership: OwnershipReader, rule: FollowRule, now: int) -> None:
        """Read a rule's titles from the provider and store what is new.

        Args:
            store: The open store.
            ownership: What the library holds.
            rule: The rule.
            now: Epoch seconds.
        """
        assert rule.id is not None
        known = {one.key: one for one in store.rules.matches(rule.id)}
        lately = rule.matched_at is not None
        catalogue = self._client()
        found = [
            find_matches(catalogue, rule.criterion, rule.value, kind, today=self._today(), known=known, lately=lately)
            for kind in kinds_of(rule.kinds)
        ]
        merged = _merged(found)
        # A STUDIO'S LATE READ COUNTS ITS LATE TITLES ONLY: the whole catalogue's count is the first read's.
        keep_total = lately and rule.criterion == "studio"
        self._store_found(store, ownership, rule.id, merged, now, total=None if keep_total else merged.total)

    def _ask_by_itself(self, rule: FollowRule, now: int) -> int:
        """Ask for a rule's new titles released after the day it was allowed to, within its week's bound.

        Args:
            rule: The rule.
            now: Epoch seconds.

        Returns:
            How many were asked for.
        """
        if rule.auto_per_week is None or rule.auto_since is None or rule.id is None:
            return 0
        actor = self._actor_of(AccountId(rule.account_id))
        if actor is None or not (actor.holds(Right.ACQUISITION_REQUEST) and actor.holds(Right.ACQUISITION_FOLLOW)):
            log.info("app.follow_rules.auto_not_allowed", rule_id=rule.id, account_id=rule.account_id)
            return 0
        allowed_on = datetime.fromtimestamp(rule.auto_since).date().isoformat()
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            left = rule.auto_per_week - _automatic_since(store, rule, now - _WEEK_S)
            if left <= 0:
                return 0
            views = self._states(actor, store, ownership, _covered(rule, store.rules.matches(rule.id)))
        ahead = sorted(
            (view for view in views if view.state == "proposed" and (view.match.release_date or "") > allowed_on),
            key=lambda view: view.match.release_date or "",
        )
        asked = 0
        for view in ahead[:left]:
            if self._ask(actor, rule.id, view, automatic=True, prime=False) == "requested":
                asked += 1
        return asked

    # ── pieces ───────────────────────────────────────────────────────────

    def _ask(self, actor: Actor, rule_id: int, view: MatchView, *, automatic: bool, prime: bool) -> RequestResult:
        """Make the follow of one title and keep which rule asked for it.

        Args:
            actor: Whose follow it is.
            rule_id: The rule.
            view: The title and its state.
            automatic: The rule asks by itself.
            prime: Whether its first search is asked at once.

        Returns:
            What it came to; a failure is logged, and the title stays proposed.
        """
        if view.state in ("requested", "held"):
            return "already_requested" if view.state == "requested" else "held"
        match = view.match
        key = AcquisitionKey.of(match.ref, match.kind)
        try:
            if view.state == "refused":
                self._rejections.undo(actor, _rejection_of(match.key))  # asked for in spite of a refusal
            self._follows.create(actor, key, title=match.title, kind=match.kind, year=match.year, prime=prime)
            with closing(self._open_store()) as store:
                follow = FollowRepository(store).get(key, match.kind)
                if follow is not None:
                    store.rules.record_request(
                        RuleRequest(rule_id, match.kind, match.tmdb_id, automatic, int(self._clock())), int(follow.id)
                    )
        except (AppRefusal, FollowAmbiguous) as exc:
            log.warning("app.follow_rules.request_failed", rule_id=rule_id, match=view.match_id, error=str(exc))
            return "failed"
        log.info("app.follow_rules.requested", rule_id=rule_id, match=view.match_id, automatic=automatic)
        return "requested"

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

    def _find(self, criterion: Criterion, value: str, kinds: Sequence[FollowKind]) -> Found:
        """Read the titles a criterion matches, from the last answers when they are fresh.

        Args:
            criterion: The criterion.
            value: Its value.
            kinds: The kinds asked.

        Returns:
            The matches of every kind together.

        Raises:
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
        """
        answers: list[Found] = []
        for kind in kinds:
            key = (criterion, value, kind)
            found = self._cache.get(key, self._clock())
            if found is None:
                try:
                    found = find_matches(self._client(), criterion, value, kind, today=self._today())
                except TRANSPORT_FAILURES as exc:
                    raise provider_refusal(_PROVIDER, exc) from exc
                self._cache.put(key, found, self._clock())
            answers.append(found)
        return _merged(answers)

    @staticmethod
    def _store_found(
        store: AcquireStore,
        ownership: OwnershipReader,
        rule_id: int,
        found: Found,
        now: int,
        *,
        total: int | None = -1,
    ) -> None:
        """Store what the provider gave, and remember what the library already holds of it.

        Args:
            store: The open store.
            ownership: What the library holds.
            rule_id: The rule.
            found: The provider's answer.
            now: Epoch seconds.
            total: The count to store, ``None`` to leave the stored one; the answer's own by default.
        """
        store.rules.record_matches(
            rule_id, found.matches, at=now, total=found.total if total == -1 else total, whole=found.unread == 0
        )
        held = [one.key for one in store.rules.matches(rule_id) if one.held_at is None and _is_held(ownership, one)]
        store.rules.mark_held(rule_id, held, at=now)

    def _states(
        self, actor: Actor, store: AcquireStore, ownership: OwnershipReader, matches: Sequence[RuleMatch]
    ) -> list[MatchView]:
        """Tell where each title stands for the actor.

        Args:
            actor: The reader: its own rejections, rules and the follows it reads.
            store: The open store.
            ownership: What the library holds.
            matches: The titles.

        Returns:
            One view per title, in the order given.
        """
        rejected = set(self._rejections.rejected(actor, [_rejection_of(one.key) for one in matches]))
        asked = {(one.kind, one.tmdb_id): one.automatic for one in store.rules.requests_of(actor.account_id)}
        follows = store.follow.find_all_by_refs([(one.ref, one.kind) for one in matches])
        views: list[MatchView] = []
        for match, rows in zip(matches, follows, strict=True):
            state: MatchState = "proposed"
            if match.key in asked or any(self._asked_by_hand(actor, store, row) for row in rows):
                state = "requested"
            elif match.held_at is not None or _is_held(ownership, match):
                state = "held"
            elif _rejection_of(match.key) in rejected:
                state = "refused"
            views.append(MatchView(match, state, automatic=asked.get(match.key, False)))
        return views

    def _asked_by_hand(self, actor: Actor, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether a follow the actor reads holds a title: standing, or one it left itself.

        Args:
            actor: The reader; another account's follow says nothing to it.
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
        return follow is not None and follow.readable_by(actor, self._owner())

    def _sized(self, views: Sequence[MatchView]) -> list[MatchView]:
        """Estimate what each proposal would weigh, from what the library's own titles weigh.

        Args:
            views: The titles.

        Returns:
            The same titles, the proposals with their estimate.
        """
        try:
            with self._open_index() as index:
                film, episode = index.typical_sizes()
        except IndexUnavailable:
            log.warning("app.follow_rules.sizes_unread")
            film = episode = None

        def bounded(size: int | None) -> int | None:
            """Hold a size under the release's ceiling."""
            if size is None or self._max_release_bytes is None:
                return size
            return min(size, int(self._max_release_bytes))

        film, episode = bounded(film), bounded(episode)

        def estimate(match: RuleMatch) -> int | None:
            """Estimate one title."""
            if match.kind == "movie":
                return film
            return None if episode is None or match.episodes is None else episode * match.episodes

        return [replace(one, estimate=estimate(one.match)) if one.state == "proposed" else one for one in views]

    def _view(self, actor: Actor, store: AcquireStore, ownership: OwnershipReader, rule: FollowRule) -> RuleView:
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
        return self._counted(
            store, rule, self._states(actor, store, ownership, _covered(rule, store.rules.matches(rule.id)))
        )

    def _counted(self, store: AcquireStore, rule: FollowRule, views: Sequence[MatchView]) -> RuleView:
        """Count a rule's titles by state.

        Args:
            store: The open store.
            rule: The rule.
            views: Its titles.

        Returns:
            The view.
        """
        counts: dict[MatchState, int] = {"proposed": 0, "requested": 0, "refused": 0, "held": 0}
        for view in views:
            counts[view.state] += 1
        return RuleView(rule, counts, _automatic_since(store, rule, int(self._clock()) - _WEEK_S))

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
    def _standing(actor: Actor, store: AcquireStore, draft: RuleDraft) -> FollowRule | None:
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

    def _already(self, actor: Actor, store: AcquireStore, draft: RuleDraft) -> AppConflict:
        """Build the refusal of a second rule on the same thing.

        Args:
            actor: The account.
            store: The open store.
            draft: The draft.

        Returns:
            ``rule.already_exists`` naming the standing rule.
        """
        standing = self._standing(actor, store, draft)
        return AppConflict(
            "The account already has this rule.",
            code=RefusalCode.RULE_ALREADY_EXISTS,
            params={"label": draft.label if standing is None else standing.label},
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


def _rejection_of(key: tuple[FollowKind, int]) -> SuggestionKey:
    """Name a title as the account's rejections do.

    Args:
        key: Its kind and its TMDB id.

    Returns:
        ``("tmdb", id, kind)``, the key of the same title among the suggestions.
    """
    kind, tmdb_id = key
    return (_PROVIDER, str(tmdb_id), kind)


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


def _merged(answers: Sequence[Found]) -> Found:
    """Put the answers of several kinds together.

    Args:
        answers: One per kind.

    Returns:
        Their matches and their counts.
    """
    return Found(
        tuple(match for answer in answers for match in answer.matches),
        sum(answer.total for answer in answers),
        sum(answer.unread for answer in answers),
    )


def _is_held(ownership: OwnershipReader, match: RuleMatch) -> bool:
    """Whether the library holds a title: a live film, or any live episode of a show.

    Args:
        ownership: What the library holds.
        match: The title.

    Returns:
        ``True`` when it does.
    """
    return ownership.owns(match.ref, kind="movie") if match.kind == "movie" else bool(ownership.owned_pairs(match.ref))


def _automatic_since(store: AcquireStore, rule: FollowRule, since: int) -> int:
    """Count what a rule asked for by itself since a time.

    Args:
        store: The open store.
        rule: The rule.
        since: Epoch seconds.

    Returns:
        The count.
    """
    return sum(
        1
        for one in store.rules.requests_of(rule.account_id)
        if one.rule_id == rule.id and one.automatic and one.requested_at > since
    )


#: The order the states are read in: what waits for an answer first.
_STATE_ORDER: Final[dict[MatchState, int]] = {"proposed": 0, "requested": 1, "held": 2, "refused": 3}


def _laid(views: Sequence[MatchView], today: date) -> tuple[MatchView, ...]:
    """Lay titles out: by state, what is ahead first and the soonest of it, then the most popular.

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
            0 if ahead else 1,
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
