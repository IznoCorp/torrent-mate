"""Grab orchestrator — search pass + grab pass (acq-states phase 2).

``GrabOrchestrator.search(item, profile)`` runs the search→filter→rank chain
and returns a :class:`SearchVerdict` — a pure verdict with NO side effects
(no torrent-client use, no add, no event emit). The :meth:`grab` method
re-uses the same chain then proceeds to resolve_source + add + event emission.

The split (DESIGN §3.3–§3.4) is the heart of the acq-states feature: before it,
« À récupérer » existed for milliseconds inside a single function call and the
operator could never see what was available but not yet taken.

Shared chain: :meth:`_search_chain` runs query build → search_candidates →
filter_to_episode → apply_hard_filters → dedup → rank and returns a
:class:`_SearchChainResult` both public methods consume.

It does **not** touch the store or the wanted state machine — the
``AcquisitionService`` (phase 4b) owns the atomic claim, the status
transitions and ``mark_grabbed``. The orchestrator returns typed dispositions
the service maps onto statuses.

Emission asymmetry (DESIGN §15 / §11(d)): the orchestrator emits the FAILURE
events (``GrabFailed`` / ``TrackerAuthFailed``) itself but NOT ``GrabSucceeded``.
Success is special — the torrent ``add()`` is an irreversible external
side-effect that precedes persistence, so emitting before ``mark_grabbed`` left
a double-emit window (a ``mark_grabbed`` crash kept the row 'searching', and
stale-recovery re-grabbed (idempotent ``add``) then emitted a SECOND
``GrabSucceeded``). The orchestrator therefore carries the success payload on
``GrabOutcome`` (``info_hash`` / ``category`` / ``tags``) and the SERVICE emits
``GrabSucceeded`` only AFTER ``mark_grabbed`` persists — exactly-once.

Failure routing is a first-class taxonomy (DESIGN §6.2), not a flat
``GrabFailed``:

- **RETRYABLE** → ``GrabFailed(reason)``, ``disposition="retryable"`` (the
  service resets ``searching → pending``, item retried next run).
- **TERMINAL**  → ``TrackerAuthFailed``, ``disposition="terminal"`` (the
  service records the reason and sets ``searching → pending``: only the
  operator drops a request).
- **Success**   → ``disposition="success"`` (the service emits
  ``GrabSucceeded`` after persisting — DESIGN §15 / §11(d)).

``CircuitOpenError`` is a *sibling* of ``ApiError`` (NOT a subclass — see
``core/_contracts.py``), so it is caught in a SEPARATE ``except`` clause. A
bare ``except ApiError`` would miss it and crash the whole batch.

NEGATIVE invariant (DESIGN §9, load-bearing): the orchestrator NEVER writes a
seed obligation (``record_dispatch`` / ``seed.add``) at grab time — it has no
store/seed dependency at all. Seed obligations are a dispatch-time concern.

Dep injection: narrow constructor (NOT ``AppContext`` — boundary rule). The
orchestrator holds the ``TrackerRegistry`` and resolves transports FRESH at
grab time (``tracker_registry.transports()``), NOT from a boot snapshot. This
matters for a login-style tracker whose ``_transport`` materializes lazily on
first access (none is wired today): by grab time it has already logged in during
that same grab's ``search()`` (search precedes resolve in the chain), so its
authed transport is present — and a transient boot-time login blip can no longer
strand it in a stale snapshot for the process lifetime.

Import direction: ``acquire/`` imports ``api/`` / ``core/`` / ``conf/`` /
``events/`` downward only — never the triage packages (layering guard).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Final, Literal, TypedDict

from personalscraper.acquire._dedup import CopyChoice, SearchOutcome, dedup
from personalscraper.acquire._filters import (
    DEFAULT_ACCEPTED_AUDIO,
    Screened,
    apply_hard_filters,
    audio_tier_of,
    filter_to_episode,
    filter_to_movie,
    filter_to_season,
    refusal_of,
    screen,
    season_year_window,
    states_a_year,
    takeable_films,
    undersized,
    unmarked_language,
    was_tried,
    without_shows,
)
from personalscraper.acquire._query import build_glued_search_query, build_search_query, search_spellings
from personalscraper.acquire._resolve_walk import resolve_first_available
from personalscraper.acquire.cadence import KEY_REFUSED_OUTCOME, OUTAGE_OUTCOMES
from personalscraper.acquire.cost_limits import NO_ASK_LIMITS, NO_COST_LIMITS, AskLimits, CostLimits
from personalscraper.acquire.cost_order import cheapest_first, order_by_cost
from personalscraper.acquire.desired import ProfileOverride, asked_resolution_of, held_copy_of
from personalscraper.acquire.domain import (
    CHOSEN_RELEASE_GONE,
    CHOSEN_RELEASE_NOT_BETTER,
    CHOSEN_RELEASE_NOT_FREELEECH,
    CHOSEN_RELEASE_OFF_PROFILE,
    CHOSEN_RELEASE_OVER_SIZE,
    release_handle,
    unhashable_token,
)
from personalscraper.acquire.episode_names import episodes_listed
from personalscraper.acquire.events import GrabFailed, TrackerAuthFailed
from personalscraper.acquire.film_year import FilmYearUnresolved
from personalscraper.acquire.held_copy import above_held, is_held_release, serving_trackers
from personalscraper.acquire.namesake_shows import ShowJudge
from personalscraper.acquire.profile_override import language_scored, ranking_for
from personalscraper.acquire.refusals import TAKEN_CAUSES, RefusalCause, WantedKind
from personalscraper.acquire.show_length import SeasonLength, longest_held
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.torrent._base import (
    TorrentLimits,
    category_refusal,
    in_sandbox,
    is_ratio,
    lookup_scoped,
    whole_hashes,
)
from personalscraper.api.torrent._contracts import GlobalRateLimiter, HeldCategoryReader, TorrentLimiter, TorrentLister
from personalscraper.api.torrent._errors import TORRENT_LISTING_ERRORS, add_refused
from personalscraper.api.tracker._errors import TorrentFetchError, TrackerAuthError
from personalscraper.api.tracker._language import AudioTier
from personalscraper.api.tracker._ranking import quality_of, rank
from personalscraper.conf.models.api_config import ProductionScope, TorrentScope
from personalscraper.core._contracts import CircuitOpenError
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from personalscraper.acquire.desired import QualityProfile
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.api.torrent._base import TorrentSource
    from personalscraper.api.torrent._contracts import TorrentAdder
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.api.tracker._ranking import RankingConfig
    from personalscraper.api.tracker._registry import TrackerRegistry
    from personalscraper.conf.models.acquire import BandwidthConfig
    from personalscraper.conf.models.api_config import ClientScope
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import MediaRef

log = get_logger("acquire.orchestrator")

#: The demands of an acquisition's own profile a listed release may stop meeting: the floor, the audio, the override.
_OFF_PROFILE: frozenset[RefusalCause] = frozenset(
    {
        RefusalCause.LANGUAGE,
        RefusalCause.RESOLUTION,
        RefusalCause.SOURCE,
        RefusalCause.CODEC,
        RefusalCause.TRACK,
    }
)

#: Named outcomes a search pass can conclude with. The service's status mapping
#: must cover EXACTLY this set (set-equality test) — a new outcome added here
#: without a service mapping fails the exhaustiveness test.
SEARCH_OUTCOMES: frozenset[str] = frozenset(
    {
        "available",
        "no_candidates",
        "no_matching_episode",
        "no_matching_season",
        "all_filtered",
        "trackers_unavailable",
        "trackers_degraded",
        "circuit_open",
        "search_api_error",
        "no_seeders",
        "tracker_auth",
    }
)

#: Outcomes meaning « the search did NOT conclude » — outage/circuit/dead swarm,
#: or every tracker refusing its credential (the row stays queued since
#: 2026-12-12, so its searches must not count as concluded ones).
#: Reporting these as « En attente » would claim knowledge we do not have.
INCONCLUSIVE_OUTCOMES: frozenset[str] = OUTAGE_OUTCOMES | {"no_seeders", KEY_REFUSED_OUTCOME}


UnreadCause = Literal["no_seeders", "key_refused", "not_asked", "silent", "partly", "failed"]
"""What stopped a search that did not conclude, as a person is told it.

``no_seeders``: releases were found, nobody shares one; ``key_refused``: every tracker refused its key; ``not_asked``:
no tracker was asked (none has a client, or each is held off); ``silent``: the trackers did not answer; ``partly``: some
were not read and the others had nothing; ``failed``: another failure (a title's year unread, trackers failing each its
own way).
"""

#: The cause each inconclusive outcome says by itself; ``trackers_unavailable`` may have a nearer one, which
#: the chain names (:func:`_unread_cause`).
CAUSE_OF_OUTCOME: Final[Mapping[str, UnreadCause]] = {
    "no_seeders": "no_seeders",
    "tracker_auth": "key_refused",
    "circuit_open": "not_asked",
    "trackers_unavailable": "silent",
    "trackers_degraded": "partly",
    "search_api_error": "failed",
}


def _unread_cause(outcome: SearchOutcome) -> UnreadCause | None:
    """Name what kept a search from reading any tracker, where its exit path alone does not say it.

    Args:
        outcome: The search nobody answered.

    Returns:
        The cause; ``None`` when the exit path says it.
    """
    if outcome.trackers_queried == 0:
        return "not_asked"
    # Refused keys and trackers held off, together: none was asked in vain, and no one cause says it.
    return "failed" if set(outcome.errors.values()) == {"auth", "circuit"} else None


def _tells_the_film(result: TrackerResult, item: WantedItem, titles: tuple[str | None, ...]) -> bool:
    """Tell whether a film's release says which film it is, beyond its title.

    Args:
        result: The release.
        item: The wanted film.
        titles: Its known titles.

    Returns:
        ``True`` when its name states a year, or its tracker files it under the film's TMDB id.
    """
    by_id = result.tmdb_id is not None and result.tmdb_id == item.media_ref.tmdb_id
    return by_id or states_a_year(result.title, titles)


def sure_first(
    ranked: list[tuple[TrackerResult, int]], item: WantedItem, titles: tuple[str | None, ...]
) -> tuple[list[tuple[TrackerResult, int]], int]:
    """Put a film's releases that say which film they are before those that do not, each group in its rank order.

    Args:
        ranked: The ranked ``(release, score)`` pairs.
        item: The wanted item; another kind than a film is left as it is, every release sure.
        titles: The film's known titles.

    Returns:
        ``(pairs, how many are sure)``: the sure ones are the first.
    """
    if item.kind != "movie":
        return ranked, len(ranked)
    sure = [pair for pair in ranked if _tells_the_film(pair[0], item, titles)]
    return [*sure, *(pair for pair in ranked if pair not in sure)], len(sure)


def may_be_another(
    ranked: list[tuple[TrackerResult, int]], item: WantedItem, names: Collection[str]
) -> list[tuple[TrackerResult, int]]:
    """Tell the ranked releases that may be another film's: the catalogue did not judge their longer title.

    Args:
        ranked: The releases of a film with their scores.
        item: The wanted film.
        names: The names the identity filter kept unjudged.

    Returns:
        Those of *ranked*, one its tracker files under the film's own TMDB id left out.
    """
    return [
        pair
        for pair in ranked
        if pair[0].title in names and (pair[0].tmdb_id is None or pair[0].tmdb_id != item.media_ref.tmdb_id)
    ]


def light_ones(
    ranked: list[tuple[TrackerResult, int]],
    kind: str,
    length_of: Callable[[], int | SeasonLength | None],
    aired_count: int | None = None,
) -> list[tuple[TrackerResult, int]] | None:
    """Tell the releases too light to be whole (:func:`undersized`), the length read only for a doubt.

    A film is judged by its length, an episode and a season's pack by those of the episodes they hold.

    Args:
        ranked: The releases of what is wanted, best first, with their scores.
        kind: What is wanted: ``"movie"``, ``"episode"`` or ``"season"``.
        length_of: Reads the film's minutes, or the season's lengths; 0, or lengths that say nothing, when unknown,
            ``None`` when they could not be read.
        aired_count: How many episodes of the season are out; ``None`` when unknown, or for a film.

    Returns:
        Those of *ranked* that are; ``None`` when one is to be doubted and the length could not be read.
    """

    def at_most(release: TrackerResult) -> int | None:
        """The minutes past which a release is not doubted: a film's own limit, or that of the episodes it holds."""
        return None if kind == "movie" else longest_held(release.title, aired_count)

    film = kind == "movie"
    if not any(undersized(one, at_most(one), film=film) for one, _score in ranked):
        return []
    length = length_of()
    if length is None:
        return None

    def minutes(release: TrackerResult) -> int:
        """The minutes a release is to hold."""
        if not isinstance(length, SeasonLength):
            return length
        return length.minutes_of(episodes_listed(release.title, bare_numbers=True))

    light = [pair for pair in ranked if undersized(pair[0], minutes(pair[0]), film=film)]
    if light:
        log.info(
            "acquire.search.undersized",
            kind=kind,
            releases=[{"title": one.title, "minutes": minutes(one)} for one, _score in light],
        )
    return light


def _all_errored_exit_path(outcome: SearchOutcome) -> str:
    """Name the verdict of a search where EVERY queried tracker failed (D4).

    Reads the per-tracker taxa the registry recorded. Only a UNANIMOUS failure
    mode earns a specific name — a mixed set is not a diagnosis, so it keeps the
    historical ``trackers_unavailable``.

    Args:
        outcome: The all-errored :class:`SearchOutcome`.

    Returns:
        ``"tracker_auth"`` (every tracker's key is broken — permanent),
        ``"circuit_open"`` (every breaker is open), else
        ``"trackers_unavailable"``.
    """
    taxa = set(outcome.errors.values())
    if taxa == {"auth"}:
        return "tracker_auth"
    if taxa == {"circuit"}:
        return "circuit_open"
    return "trackers_unavailable"


class _CostContext(TypedDict):
    """What words the cost refusals of one search, as :class:`_SearchChainResult` carries it.

    Attributes:
        max_release_size_gb: The size ceiling, when it refused a release; ``None`` otherwise.
        max_release_size_for: What it is the ceiling of.
        not_freeleech_on: The trackers the freeleech-only limit refused a release of, sorted.
    """

    max_release_size_gb: float | None
    max_release_size_for: WantedKind | None
    not_freeleech_on: tuple[str, ...]


@dataclass(frozen=True)
class _SearchChainResult:
    """Intermediate of the shared search→filter→rank pipeline.

    Produced by :meth:`GrabOrchestrator._search_chain` and consumed by both
    :meth:`search` (→ :class:`SearchVerdict`) and :meth:`grab` (→
    :class:`GrabOutcome`).  Encodes the exit path so the two callers can map
    it onto their respective outcome types without duplicating the chain
    logic.

    Attributes:
        exit_path: Named outcome — one of the :data:`SEARCH_OUTCOMES` values.
        ranked: Ranked ``(result, score)`` pairs as returned by
            :func:`personalscraper.api.tracker._ranking.rank` (integer scores).
            Empty on every path except ``"available"``, and ``"all_filtered"`` when the releases left are
            kept for a person's pick alone (``refusals.PICK_CAUSES``).
        top: Top-ranked ``(result, score)`` pair, or ``None`` when no candidate
            survived.
        offered: What the trackers offered of the wanted item, before the hard filters and the dedup.
            Set on the ``"available"`` and ``"all_filtered"`` paths, where a person's picked release is
            looked for.
        raw_count: How many releases of the item the trackers returned for the query that stood, before any
            filter; ``None`` on a path where the search did not conclude.
        refusals: How many results each cause refused; empty on ``"no_candidates"`` when the trackers returned none.
        accepted_audio: The audio the hard filters accepted (the profile's, else the overlay's).
        max_release_size_gb: The size ceiling, when it refused a release; ``None`` otherwise.
        max_release_size_for: What it is the ceiling of.
        not_freeleech_on: The trackers the freeleech-only limit refused a release of, sorted.
        sure: How many of the ranked releases say which film they are, the first ones (:func:`sure_first`).
        unread_cause: What kept the trackers from being read, where the exit path alone does not say it.
        unanswered_on: The trackers that did not answer the search that chose ``top``, sorted.
        answers: On a season's search, every release the trackers answered, its episodes among them.
    """

    exit_path: str
    ranked: list[tuple[TrackerResult, int]]
    top: tuple[TrackerResult, int] | None
    offered: tuple[TrackerResult, ...] = ()
    raw_count: int | None = None
    refusals: Mapping[RefusalCause, int] = field(default_factory=dict)
    accepted_audio: frozenset[str] = frozenset()
    max_release_size_gb: float | None = None
    max_release_size_for: WantedKind | None = None
    not_freeleech_on: tuple[str, ...] = ()
    sure: int = 0
    unread_cause: UnreadCause | None = None
    unanswered_on: tuple[str, ...] = ()
    answers: tuple[TrackerResult, ...] = ()


#: How many of the releases a search set aside whole are named in the log.
_NAMED_IN_THE_LOG: Final = 40


def _of_other_films(first: _QueryAttempt, later: _QueryAttempt) -> _SearchChainResult | None:
    """State the first spelling's verdict over the releases of other films a later spelling returned.

    Args:
        first: The attempt that returned no release.
        later: The attempt that returned releases, none of the wanted film.

    Returns:
        The first attempt's verdict with their count; ``None`` when it stated none.
    """
    if first.empty_verdict is None or not later.identity_dropped:
        return first.empty_verdict
    return replace(first.empty_verdict, refusals={RefusalCause.TITLE: later.identity_dropped})


def _release_key(release: TrackerResult) -> tuple[str, str, str]:
    """Say which release of which tracker one result is, whatever the query that found it.

    Args:
        release: The tracker's result.

    Returns:
        The tracker, its id of the release, and the release's name.
    """
    return (release.provider, release.tracker_id, release.title)


@dataclass(frozen=True)
class _QueryAttempt:
    """Outcome of ONE tracker query + kind-specific narrowing (#435).

    Produced by :meth:`GrabOrchestrator._query_and_narrow`; the three shapes
    and their retry semantics are documented on that method.

    Attributes:
        hard_stop: A verdict a retry must not overwrite (outage/auth/circuit/
            degraded), or ``None``.
        empty_verdict: The fully-healthy « nothing matched » verdict to state
            when no retry rescues the query, or ``None``.
        results: The narrowed candidates (possibly empty — for a movie whose
            identity filter dropped everything, both verdict fields are
            ``None`` and the empty list flows on to ``rank_candidates``).
        raw_hits: How many releases the tracker returned for the query, before
            any identity narrowing (``0`` when the query never got an answer).
        identity_dropped: How many of them the film-identity filter dropped for naming another film
            (row 970); ``0`` for every kind but a film.
        maybe_another: The names of the releases kept whose longer title may be another film's own: the catalogue
            did not answer.
        partly_unread: A tracker of the query errored or is held off while another answered
            (row 709): what the query holds is known in part only.
        unanswered: The names of the trackers whose releases the query never saw: errored, or held off.
        raw: The releases the trackers returned, before any narrowing (``raw_hits`` counts them).
        answered: The names of the trackers that were asked and answered, errored ones left out.
    """

    hard_stop: _SearchChainResult | None = None
    empty_verdict: _SearchChainResult | None = None
    results: list[TrackerResult] = field(default_factory=list)
    raw_hits: int = 0
    identity_dropped: int = 0
    maybe_another: frozenset[str] = frozenset()
    partly_unread: bool = False
    unanswered: frozenset[str] = frozenset()
    raw: tuple[TrackerResult, ...] = ()
    answered: frozenset[str] = frozenset()

    def joined(self, later: _QueryAttempt) -> _QueryAttempt:
        """Add a later spelling's answer to this one's, each release counted once.

        Args:
            later: The attempt made with another spelling.

        Returns:
            Both attempts' releases together, with the counts that go with them.
        """
        kept = {_release_key(one) for one in self.results}
        results = [*self.results, *(one for one in later.results if _release_key(one) not in kept)]
        seen = {_release_key(one) for one in self.raw}
        raw = (*self.raw, *(one for one in later.raw if _release_key(one) not in seen))
        named_other = self.identity_dropped or later.identity_dropped
        return _QueryAttempt(
            results=results,
            raw_hits=len(raw),
            identity_dropped=len(raw) - len(results) if named_other else 0,
            maybe_another=self.maybe_another | later.maybe_another,
            partly_unread=self.partly_unread or later.partly_unread,
            unanswered=self.unanswered | later.unanswered,
            raw=raw,
            answered=self.answered | later.answered,
        )

    @property
    def own_hits(self) -> int:
        """How many releases are of this request's own medium, those of another film counted under ``title``.

        A show's query brings back its other episodes, which answer other requests: no filter is asked about
        them, so counted here they hid the one cause that refused every release of THIS episode.
        """
        return len(self.results) + self.identity_dropped


#: High-level bucket a search verdict falls into. Kept as a named alias so the
#: exit-path mapping table in :meth:`GrabOrchestrator.search` is typed against
#: the SAME literals as :attr:`SearchVerdict.disposition` (a typo in either
#: place is then a type error, not a runtime surprise).
SearchDisposition = Literal["available", "not_found", "retryable", "terminal"]


@dataclass(frozen=True)
class SearchVerdict:
    """Verdict of one search pass for one wanted item (no side effects).

    Returned by :meth:`GrabOrchestrator.search`.  The orchestrator never
    touches the torrent client, never emits events, and never writes to the
    store on this path — the verdict is a pure data object the service maps
    onto a wanted status via :func:`personalscraper.acquire.service.SEARCH_OUTCOME_STATUS`.

    Attributes:
        disposition: High-level bucket the service uses for summary counting.
        outcome: Named outcome — a member of :data:`SEARCH_OUTCOMES`.
        found: Number of takeable candidates that survived every filter,
            including the ``min_seeders`` floor.  ``None`` when the search
            did NOT conclude (outage / circuit open / dead swarm): zero would
            falsely claim « I looked, there is nothing » (panne ≠ absence).
        chosen: The top-ranked candidate, for logging only — the grab pass
            re-searches rather than re-using a stored reference.
        ranked: Every ranked ``(result, score)`` pair, best first — the survivors of the hard
            filters, the dedup and the ``min_seeders`` floor. The search pass stores the best
            of them as the row's candidates (K3 P9b); the grab pass still re-searches and
            takes the first, so the ranking is read, never changed. Empty off the
            ``available`` outcome.
    """

    disposition: SearchDisposition
    outcome: str  # member of SEARCH_OUTCOMES
    found: int | None  # takeable count; None = not concluded (NEVER 0 on outage)
    chosen: TrackerResult | None = None  # top-ranked candidate, for logging only
    ranked: tuple[tuple[TrackerResult, int], ...] = ()
    raw_count: int | None = None
    """How many releases the trackers returned for the query that stood, before any filter.

    ``0`` when they returned nothing; ``None`` when the search did not conclude (row 857).
    """
    refusals: Mapping[RefusalCause, int] = field(default_factory=dict)
    """How many releases each profile demand refused, on ``all_filtered`` alone (row 857).

    A release dropped by a filter that names no cause yet is in ``raw_count`` and in no count.
    """
    accepted_audio: frozenset[str] = frozenset()
    """The audio the search accepted, the profile's or the overlay's: what the refusal's sentence names."""
    max_release_size_gb: float | None = None
    """The size ceiling the search ran under, when it refused a release for its size; ``None`` otherwise."""
    max_release_size_for: WantedKind | None = None
    """What that ceiling is the ceiling of: an episode, a film or a season."""
    not_freeleech_on: tuple[str, ...] = ()
    """The trackers whose releases the freeleech-only limit refused, sorted; empty when it refused none."""
    unread_cause: UnreadCause | None = None
    """What stopped the search, when it did not conclude; ``None`` when it did."""
    unanswered_on: tuple[str, ...] = ()
    """The trackers that did not answer the search that found a release to take, sorted; empty when all did."""
    answers: tuple[TrackerResult, ...] = ()
    """On a season's search, every release the trackers answered, its episodes among them."""


def _with_ratio_standing(results: list[TrackerResult], standing_of: Callable[[str], str | None]) -> list[TrackerResult]:
    """Return *results* each carrying its tracker's ratio standing.

    The standing is read once per tracker, not once per result: one search holds many
    results of the same few trackers. The inputs are left untouched (copies are returned).

    Args:
        results: The candidates, one or more per tracker.
        standing_of: Tracker name → its standing, or ``None``.

    Returns:
        The same candidates, in the same order, with ``tracker_ratio_state`` set.
    """
    standings: dict[str, str | None] = {}
    out: list[TrackerResult] = []
    for result in results:
        if result.provider not in standings:
            standings[result.provider] = standing_of(result.provider)
        out.append(replace(result, tracker_ratio_state=standings[result.provider]))
    return out


def rank_candidates(
    results: list[TrackerResult],
    profile: QualityProfile,
    media_ref: MediaRef | None,
    ranking: RankingConfig,
    *,
    exclude_hashes: frozenset[str] = frozenset(),
    media_kind: str | None = None,
    tracker_ratio_state_of: Callable[[str], str | None] | None = None,
    original_language: str | None = None,
    accepted_audio: frozenset[str] = DEFAULT_ACCEPTED_AUDIO,
    cost_limits: AskLimits = NO_ASK_LIMITS,
    seed_time_of: Callable[[str], int | None] | None = None,
) -> tuple[list[TrackerResult], list[tuple[TrackerResult, int]]]:
    """Run the hard-filter → dedup → rank tail of the grab chain (DESIGN §15).

    Of the copies of one release, the dedup keeps the one ``rank()`` puts first (the
    operator's ruling A of 2026-12-23): the ranking runs over every survivor, then once more
    over the copies kept. A copy it would drop (``min_seeders``, ``exclude_hashes``) never
    stands for one it would keep; what it leaves equal falls to
    :meth:`~personalscraper.acquire._dedup.CopyChoice.key`.

    Shared by :meth:`GrabOrchestrator.grab` (the real acquisition path) and the
    ``grab --dry-run`` preview so both consume the SAME ranked result — F4: a
    preview that ranks differently from the run is a lie (a lying preview once
    surfaced a 3D SBS release as "top"), which the operator's dry-run-first rule
    exists to prevent. It returns BOTH intermediate lists so callers can
    distinguish the two empty cases the grab failure taxonomy separates:

    - empty ``representatives`` ⇒ every candidate failed the hard profile
      (``all_filtered``);
    - non-empty ``representatives`` but empty ``ranked`` ⇒ nothing met
      ``ranking.min_seeders`` (``no_seeders``).

    ``dedup([])`` is ``[]``, so ``not representatives`` is exactly
    ``not apply_hard_filters(...)`` — the orchestrator's original
    ``if not survivors`` guard is preserved bit-for-bit.

    Args:
        results: Candidate results from the search (already narrowed to the
            exact episode for TV items — see :func:`filter_to_episode`).
        profile: Effective quality profile for the hard-filter stage.
        media_ref: The wanted item's provider IDs (TMDB-identity filter seam);
            ``None`` for a manual CLI grab with no wanted item.
        ranking: Ranking configuration for the soft-score sort.
        exclude_hashes: Lowercase info-hashes to exclude from ranking — releases
            already grabbed-and-failed for this item (reswitch #342). Empty by
            default, so the ordinary grab and the dry-run preview are unchanged.
        media_kind: The wanted item's kind (``"movie"``, ``"episode"``, ``"season"``): the fakes are told
            among a film's releases alone. ``None`` (default) judges none.
        tracker_ratio_state_of: Resolves a tracker's name to its ratio standing
            (:class:`personalscraper.acquire.standing.RatioStanding`), or ``None``
            for no standing. When set, every hard-filter survivor carries its
            tracker's standing in ``tracker_ratio_state`` before ``dedup()``, so
            a criterion naming that field scores it, between two copies of one
            release too. Ignored (not even called) when no
            criterion of ``ranking`` names the field. ``None`` (default) leaves the
            field ``None``, and the dedup and ``rank()`` ignore the standing.
        original_language: The medium's original language, ``None`` when unknown: the
            audio filter takes an untagged release only for a French-original medium.
        accepted_audio: The overlay's accepted audio, in force when the profile lists none.
        cost_limits: The size ceiling of what is asked and the freeleech-only trackers (``acquire/cost_limits.py``),
            hard filters like the others; none by default.
        seed_time_of: Tracker name → the seeding time its written rule asks, in seconds
            (:func:`personalscraper.acquire.standing.seed_time_resolver`): between two copies
            the ranking leaves equal, the shorter is taken. ``None`` (default) knows no rule.

    Returns:
        ``(representatives, ranked)`` — the deduped post-hard-filter survivors
        and the scored, sub-``min_seeders``-dropped ``(result, score)`` list, the one to
        take first: the best quality, the lightest of it (``rank()``).
    """
    survivors = apply_hard_filters(
        results,
        profile,
        media_ref,
        original_language=original_language,
        accepted_audio=accepted_audio,
        cost_limits=cost_limits,
        takeable=takeable_films(media_kind, ranking.min_seeders, exclude_hashes),
    )
    # What this acquisition prefers edits the operator's ranking for it alone; the formula stays rank()'s.
    ranking = ranking_for(ranking, profile.override)

    # Read the standings only when a criterion scores them: with none configured (the shipped
    # template, every prod config) the store is not touched and the results are not copied.
    # Before dedup: the copy it keeps of a release must already know its tracker's standing.
    scored_standing = any(c.field == "tracker_ratio_state" for c in ranking.criteria)
    if tracker_ratio_state_of is not None and scored_standing:
        survivors = _with_ratio_standing(survivors, tracker_ratio_state_of)

    if exclude_hashes:
        # A release with no published hash whose payload yielded none either is remembered by its
        # tracker and id (:func:`unhashable_token`): it has no hash the ranking could exclude it on.
        survivors = [
            one
            for one in survivors
            if one.info_hash or unhashable_token(one.provider, one.tracker_id) not in exclude_hashes
        ]

    # A FRENCH VERSION ALWAYS GOES BEFORE A SUBTITLED ONE, taken because no French one is offered: whatever the two
    # score, and whoever accepts it, this acquisition or the configuration.
    french_first = (profile.required_audio or accepted_audio) != {AudioTier.FRENCH.value}

    def is_french(result: TrackerResult) -> bool:
        return audio_tier_of(result, original_language) is AudioTier.FRENCH

    def language_of(result: TrackerResult) -> str | None:
        return language_scored(
            result, profile.override, result.language or unmarked_language(result, original_language)
        )

    def ranked_of(releases: list[TrackerResult]) -> list[tuple[TrackerResult, int]]:
        ranked = rank(
            releases,
            ranking,
            exclude_hashes=exclude_hashes,
            language_of=language_of,
            cost_apart=cost_limits.prefer_low_ratio_cost,
            preferred=profile.override.prefers,
        )
        # A stable sort keeps the ranking within each group.
        return sorted(ranked, key=lambda one: not is_french(one[0])) if french_first else ranked

    # Read by identity: rank() hands its inputs back, and one it dropped has no score.
    scores = {id(result): (int(french_first and is_french(result)), score) for result, score in ranked_of(survivors)}
    copies: dict[int, list[TrackerResult]] = {}
    representatives = dedup(
        survivors,
        CopyChoice(score_of=lambda result: scores.get(id(result)), seed_time_of=seed_time_of),
        copies=copies,
    )
    ranked = ranked_of(representatives)
    if not (cost_limits.prefer_low_ratio_cost and ranked):
        return representatives, ranked

    # THE RANKING SAID THE QUALITIES, its freeleech points left out (``cost_apart``). Here the cheaper copy of each
    # release is taken and its quality marked; the releases are ordered by cost LAST, by the caller
    # (:func:`~personalscraper.acquire.cost_order.order_by_cost`), once every filter and reordering is done.
    def standing_of(tracker: str) -> str | None:
        return None if tracker_ratio_state_of is None else tracker_ratio_state_of(tracker)

    def quality(result: TrackerResult) -> tuple[object, ...]:
        return (is_french(result), *quality_of(result, ranking, language_of, profile.override.prefers))

    def cheapest_copy(kept: TrackerResult) -> tuple[TrackerResult, int]:
        offered = [
            one
            for one in copies[id(kept)]
            if id(one) in scores and (one.seeders > 0 or kept.seeders <= 0) and quality(one) == quality(kept)
        ]
        copy = cheapest_first(offered, quality_of=quality, standing_of=standing_of, copies=True)[0]
        marked = replace(copy, cost_quality=quality(copy), instead_of=None if copy is kept else kept)
        # Each copy shows its own score.
        return marked, scores[id(copy)][1]

    return representatives, [cheapest_copy(one) for one, _score in ranked]


def _handle_on(wanted_id: int, result: TrackerResult) -> str:
    """Name what a tracker offers the way a stored candidate of the row *wanted_id* is named.

    Args:
        wanted_id: The wanted row.
        result: The release offered.

    Returns:
        Its handle.
    """
    return release_handle(
        wanted_id,
        provider=result.provider,
        title=result.title,
        info_hash=result.info_hash,
        size_bytes=result.size.bytes,
    )


@dataclass(frozen=True, kw_only=True)
class GrabOutcome:
    """Result of one :meth:`GrabOrchestrator.grab` call.

    The orchestrator is store-agnostic: it returns this typed disposition and
    the ``AcquisitionService`` (phase 4b) maps it onto a wanted status —
    ``"success"`` → grabbed, ``"retryable"`` → pending, ``"terminal"`` →
    pending with its reason recorded. The orchestrator never writes a status itself.

    Emission asymmetry (DESIGN §15 / §11(d)): the orchestrator emits
    ``GrabFailed`` / ``TrackerAuthFailed`` on the failure paths itself (no
    external side-effect precedes them, so there is no persist-then-crash
    window). ``GrabSucceeded`` is the exception — the orchestrator does NOT
    emit it; it carries the payload fields (``info_hash`` / ``category`` /
    ``tags``) on this outcome and the service emits ``GrabSucceeded`` only
    AFTER ``mark_grabbed`` persists. Success is special because the torrent
    ``add()`` is an irreversible external side-effect that precedes
    persistence; deferring the emit closes the §11(d) double-emit window.

    Attributes:
        disposition: ``"success"`` (torrent added — the service emits
            ``GrabSucceeded`` after persisting), ``"retryable"`` (transient
            failure — orchestrator already emitted ``GrabFailed``, retry next
            run and counts toward the attempts cap), ``"not_found"`` (clean
            search but nothing usable on the trackers yet — retry under
            cadence pacing WITHOUT counting toward the attempts cap), or
            ``"terminal"`` (broken credential — orchestrator already emitted
            ``TrackerAuthFailed``).
        info_hash: Torrent info-hash on success, otherwise ``None``.
        reason: Machine-readable failure/abandonment reason, ``None`` on success.
        chosen: The ranked top :class:`TrackerResult` that was acted on, or
            ``None`` when the chain failed before a candidate was picked.
        category: Category passed to ``add()`` (carried for the service's
            ``GrabSucceeded`` payload). ``None`` off the success path.
        tags: Tags passed to ``add()`` (carried for the service's
            ``GrabSucceeded`` payload). Empty off the success path.
        found: Number of takeable candidates that survived the search→filter→rank
            chain. Populated with ``len(ranked)`` on the success path and ``0``
            on the ``not_found`` paths (the grab's own re-search concluded with
            nothing). ``None`` everywhere else (retryable/terminal — the search
            did not conclude).
        already_held: On the success path, whether the client held the torrent before the add, which then
            downloaded nothing (a duplicate add is an idempotent success); ``None`` when the client could
            not say, and off the success path. Read by the ratio cost's record alone.
        not_added: On a failure path, whether the client is KNOWN not to hold the torrent an add was tried
            for: it answered the add with a refusal and does not list it. ``False`` when nothing was tried,
            or when nothing proves it (an add whose answer never came may still land).
    """

    disposition: Literal["success", "retryable", "not_found", "terminal"]
    info_hash: str | None = None
    reason: str | None = None
    chosen: TrackerResult | None = None
    category: str | None = None
    tags: tuple[str, ...] = ()
    found: int | None = None
    already_held: bool | None = None
    not_added: bool = False
    searched: SearchVerdict | None = None
    """What the grab's own re-search concluded, on a ``not_found`` path and on success: recorded as a search
    pass's verdict is."""


def _already_held(client: TorrentAdder, source: TorrentSource) -> bool | None:
    """Say whether the client holds a torrent before it is added.

    A duplicate add answers the hash like a real one, so only a reading made before it tells the two apart.
    The answer decides nothing about the add: a client that cannot be read never fails a grab here.

    Args:
        client: The torrent client.
        source: The resolved torrent.

    Returns:
        ``True`` held, ``False`` not held, ``None`` when the client could not say.
    """
    try:
        info_hash = source.info_hash.lower()
        # Past what the client's own listings hide, like the guard above the add (:func:`_sandbox_refusal`).
        if isinstance(client, HeldCategoryReader):
            return client.held_category(info_hash) is not None
        if isinstance(client, TorrentLister):
            return any(item.hash.lower() == info_hash for item in client.get_by_hashes({info_hash}))
    except Exception as exc:  # noqa: BLE001 — a measure's reading: the add that follows meets the error itself
        log.warning("acquire.grab.held_unread", error=type(exc).__name__)
    return None


def _in_client(client: TorrentAdder, info_hash: str, scope: ClientScope | None) -> bool | None:
    """Say whether the client holds a torrent of this instance, after its add failed.

    Args:
        client: The torrent client.
        info_hash: The torrent's info-hash.
        scope: What this instance owns in the client: a hash held for another one is not ours.

    Returns:
        ``True`` held, ``False`` not held, ``None`` when the client could not say.
    """
    if not isinstance(client, TorrentLister):
        return None
    try:
        own, _foreign = lookup_scoped(client, {info_hash.lower()}, scope)
        return any(item.hash.lower() == info_hash.lower() for item in own)
    except Exception as exc:  # noqa: BLE001 — the add already failed: that it cannot be read back is « unknown »
        log.warning("acquire.grab.add_unread", info_hash=info_hash, error=type(exc).__name__)
        return None


def _scope_refusal(client: TorrentAdder, source: TorrentSource, scope: TorrentScope) -> str | None:
    """Say why a downloaded torrent must not be added under the instance's scope.

    The client is shared with another instance, so the hash is checked before
    anything is added: a hash already present is never added (the add would be
    idempotent and the torrent would stay in the other instance's category and
    tags). Every case that cannot PROVE the hash free refuses (fail-closed).
    The hash is the payload's own (``source.info_hash``, what the client will
    compute), never the tracker's, which may be absent or wrong.

    Args:
        client: The torrent client.
        source: The resolved torrent.
        scope: What this instance owns in the client.

    Returns:
        ``None`` when the add may proceed, else the refusal reason:
        ``scope_unverifiable`` (the client cannot list its hashes),
        ``hash_underivable`` (the source yields no hash) or ``shared_hash``
        (the hash is already in the client).
    """
    if not isinstance(client, TorrentLister):
        log.warning("acquire.grab.scope_unverifiable", client_type=type(client).__name__)
        return "scope_unverifiable"
    try:
        info_hash = source.info_hash.lower()
    except ValueError:
        log.warning("acquire.grab.hash_underivable", category=scope.category)
        return "hash_underivable"
    # The WHOLE client, not a sandbox's own torrents: the hash another instance holds is as present (audit OR-3).
    if info_hash in {h.lower() for h in whole_hashes(client)}:
        log.info("acquire.grab.shared_hash", info_hash=info_hash, category=scope.category)
        return "shared_hash"
    return None


def taken_before(
    item: WantedItem, releases: Sequence[TrackerResult], exclude_hashes: frozenset[str]
) -> dict[RefusalCause, int]:
    """Count the releases a former grab of the item took, those somebody removed apart from those that failed.

    Args:
        item: The item, which knows what was removed.
        releases: What every filter kept.
        exclude_hashes: What its grabs took.

    Returns:
        How many each of :data:`TAKEN_CAUSES` counts; a cause that counts none is absent.
    """
    taken = [one for one in releases if was_tried(one, exclude_hashes)]
    removed = sum(one.info_hash is not None and one.info_hash.lower() in item.removed_hashes for one in taken)
    counts = {RefusalCause.TRIED: len(taken) - removed, RefusalCause.REMOVED: removed}
    return {cause: count for cause, count in counts.items() if count}


def _payload_tried(source: TorrentSource, exclude_hashes: frozenset[str]) -> bool:
    """Say whether the payload in hand is a release already tried (audit 5 G-2).

    The ranking excludes a tried release on its tracker-published hash, which a tracker
    may not publish (digitalcore, a Torznab result without one): the fetched payload's
    own hash is compared too, before the add.

    Args:
        source: The resolved torrent.
        exclude_hashes: Lowercase info-hashes already tried for this row.

    Returns:
        ``True`` when the payload's hash is one of *exclude_hashes*.
    """
    if not exclude_hashes:
        return False
    try:
        info_hash = source.info_hash.lower()
    except ValueError:
        return False  # No hash to compare: the scope guards that refuse on it still run.
    if info_hash in exclude_hashes:
        log.info("acquire.grab.tried_hash", info_hash=info_hash)
        return True
    return False


def _ratio_held(client: object, source: TorrentSource) -> bool:
    """Say whether the client already holds a release's payload as one of RWK's ratio torrents.

    Args:
        client: The torrent client.
        source: The resolved torrent.

    Returns:
        ``True`` when a torrent of that hash carries a ``rwk-`` tag; ``False`` when none does, or when the
        client cannot be asked (the scope checks and the add then answer).
    """
    if not isinstance(client, TorrentLister):
        return False
    try:
        info_hash = source.info_hash.lower()
    except ValueError:
        return False
    try:
        held = client.get_by_hashes({info_hash})
    except TORRENT_LISTING_ERRORS:
        return False
    return any(item.hash.lower() == info_hash and is_ratio(item) for item in held)


def _sandbox_refusal(client: TorrentAdder, source: TorrentSource, sandbox_categories: tuple[str, ...]) -> str | None:
    """Say why prod must not add a torrent a sandbox already holds.

    Prod's counterpart (production's scope, or unscoped) of :func:`_scope_refusal`: an add of a hash a sandbox holds is
    idempotent, and prod would then treat the sandbox's torrent as its own. Only a hash held under
    a sandbox category, or a subcategory of one, is refused (a hash prod itself holds keeps today's
    add). The decision rests on the torrent's own category, looked up by hash: a category filter
    returns ``c/x`` under ``c`` only when the client's subcategories setting is on. Every case that
    cannot PROVE the hash is not a sandbox's refuses (fail-closed).

    Args:
        client: The torrent client.
        source: The resolved torrent.
        sandbox_categories: The categories that belong to the sandboxes.

    Returns:
        ``None`` when the add may proceed, else the refusal reason: ``scope_unverifiable`` (the
        client cannot look a hash up), ``hash_underivable`` (the source yields no hash) or
        ``sandbox_hash`` (a sandbox category or subcategory holds the hash).
    """
    if not isinstance(client, TorrentLister):
        log.warning("acquire.grab.scope_unverifiable", client_type=type(client).__name__)
        return "scope_unverifiable"
    try:
        info_hash = source.info_hash.lower()
    except ValueError:
        log.warning("acquire.grab.hash_underivable", category=None)
        return "hash_underivable"
    # The listings of prod's client hide the sandboxes' torrents: the category is read past them.
    if isinstance(client, HeldCategoryReader):
        held = [client.held_category(info_hash)]
    else:
        held = [item.category for item in client.get_by_hashes({info_hash}) if item.hash.lower() == info_hash]
    for category in held:
        if in_sandbox(category, sandbox_categories):
            log.info("acquire.grab.sandbox_hash", info_hash=info_hash, category=category)
            return "sandbox_hash"
    return None


def _add_marks(scope: ClientScope | None, provider: str) -> tuple[str | None, list[str]]:
    """Say where an add is filed and what it is tagged.

    Args:
        scope: What this instance owns in the client, or ``None``.
        provider: The tracker the release came from.

    Returns:
        ``(category, tags)``: no category and the provider alone unscoped; a sandbox's category with
        its tags; production's tags under no category.
    """
    if scope is None:
        return None, [provider]
    category = scope.category if isinstance(scope, TorrentScope) else None
    return category, [provider, *scope.grab_tags]


def _add_in_scope(
    client: TorrentAdder,
    source: TorrentSource,
    *,
    provider: str,
    scope: ClientScope | None,
    limits: TorrentLimits | None,
) -> str:
    """Add a torrent, inside the instance's scope when one is configured.

    ``scope`` ``None`` is today's add, verbatim. Under a scope the add carries
    the marks :func:`_add_marks` gives; the caller has already passed
    :func:`_scope_refusal` or :func:`_sandbox_refusal`.

    The check-then-add is not atomic: another instance could add the same hash
    between the listing and the add. That residue is accepted — one instance
    per client scope is the supported topology.

    Args:
        client: The torrent client.
        source: The resolved torrent.
        provider: The tracker the release came from (first tag).
        scope: What this instance owns in the client, or ``None``.
        limits: Per-torrent limits, or ``None``.

    Returns:
        The client's info hash.
    """
    category, tags = _add_marks(scope, provider)
    return client.add(source, category=category, tags=tags, limits=limits)


def _build_limits(bw: BandwidthConfig, *, client_is_limiter: bool) -> TorrentLimits | None:
    """Build per-torrent limits from bandwidth config (O4).

    Returns ``None`` when no caps are configured or the client lacks
    :class:`TorrentLimiter` support — the caller handles the unsupported
    warning (D4: one-shot logging at the grab site).

    Args:
        bw: Bandwidth config carrying per-torrent caps.
        client_is_limiter: Whether the torrent client satisfies
            :class:`TorrentLimiter` (``isinstance`` check already done).

    Returns:
        A :class:`TorrentLimits` instance, or ``None``.
    """
    if bw.per_torrent_down is None and bw.per_torrent_up is None:
        return None
    if not client_is_limiter:
        return None
    return TorrentLimits(
        down_bytes_per_s=bw.per_torrent_down,
        up_bytes_per_s=bw.per_torrent_up,
    )


class GrabOrchestrator:
    """Single-item grab chain (DESIGN §1) — narrow deps, no AppContext.

    Executes profile → search → hard-filter → dedup → rank → resolve_source →
    add → emit for ONE ``WantedItem`` and returns a :class:`GrabOutcome`. The
    wanted state machine (claim / status transitions / ``mark_grabbed``) is the
    ``AcquisitionService``'s concern (phase 4b) — this class only reads the
    item and fires exactly one event.

    Attributes:
        _tracker_registry: Multi-tracker search coordinator
            (``search_candidates``). Also the source of the per-grab transport
            map: ``resolve_source`` reads ``tracker_registry.transports()``
            FRESH at grab time rather than a boot snapshot, so a lazy tracker
            that logs in during the same grab's search is present.
        _torrent_client: Active :class:`TorrentAdder`, or ``None`` when no
            torrent client is configured (search-only / dry-run) — a ``None``
            client routes to a RETRYABLE ``no_torrent_client`` rather than a
            crash.
        _event_bus: In-process event bus (fire-and-forget).
        _ranking: Ranking configuration for the soft-score sort.
        _bandwidth: Per-torrent and global bandwidth caps (O4). Applied at
            :meth:`grab` add-time (per-torrent) and at run start (global).
        _limits_unsupported_warned: One-shot gate — set to ``True`` after
            the first ``limits_unsupported`` warning so the log is not
            flooded on every grab (D4).
    """

    def __init__(
        self,
        *,
        tracker_registry: TrackerRegistry,
        torrent_client: TorrentAdder | None,
        event_bus: EventBus,
        ranking: RankingConfig,
        title_resolver: Callable[[WantedItem], str | None] | None = None,
        year_resolver: Callable[[WantedItem], int | None] | None = None,
        original_title_resolver: Callable[[WantedItem], str | None] | None = None,
        episode_count_resolver: Callable[[WantedItem], int | None] | None = None,
        season_years_resolver: Callable[[WantedItem], tuple[int, int] | None] | None = None,
        bandwidth: BandwidthConfig,
        scope: ClientScope | None = None,
        sandbox_categories: tuple[str, ...] = (),
        tracker_ratio_state_resolver: Callable[[str], str | None] | None = None,
        original_language_resolver: Callable[[WantedItem], str | None] | None = None,
        accepted_audio: frozenset[str] = DEFAULT_ACCEPTED_AUDIO,
        cost_limits: CostLimits = NO_COST_LIMITS,
        other_series_resolver: Callable[[WantedItem, str], bool | None] | None = None,
        known_titles_resolver: Callable[[WantedItem], tuple[str, ...]] | None = None,
        other_film_named_resolver: Callable[[WantedItem, str], bool | None] | None = None,
        seed_time_resolver: Callable[[str], int | None] | None = None,
        other_film_resolver: Callable[[WantedItem], bool | None] | None = None,
        film_length_resolver: Callable[[WantedItem], int | None] | None = None,
        show_length_resolver: Callable[[WantedItem], SeasonLength | None] | None = None,
        namesake_shows_resolver: Callable[[WantedItem], tuple[int | None, ...] | None] | None = None,
    ) -> None:
        """Initialise the orchestrator with injected narrow deps.

        No transport snapshot is taken at construction: ``resolve_source`` reads
        ``tracker_registry.transports()`` FRESH at grab time (see
        :meth:`grab`), so a lazy tracker that materializes its authed transport
        during the grab's own ``search()`` is present, and a transient boot
        login blip can't leave a stale snapshot for the process lifetime.

        Args:
            tracker_registry: Multi-tracker search coordinator; also the source
                of the per-grab transport map (read fresh in :meth:`grab`).
            torrent_client: Torrent add capability, or ``None`` (search-only).
            event_bus: In-process event bus.
            ranking: Ranking configuration applied after dedup.
            title_resolver: Follow D3 seam — resolves a claimed
                ``WantedItem`` to its series/movie title (from the followed-series
                row) so the tracker query is ``"{title} SxxEyy"`` rather than the
                bare provider ID. ``None`` (or a resolver miss) falls back to the
                ID query (legacy behavior). See :func:`build_search_query`.
            year_resolver: Resolves a claimed ``WantedItem`` to its release year
                (from the followed-series row) — disambiguates an ambiguous movie
                title (#28). ``None`` (or a miss) leaves the query yearless and
                the movie identity filter inert on the year axis. A resolver that
                raises :class:`~personalscraper.acquire.film_year.FilmYearUnresolved`
                stops the search (row 851).
            original_title_resolver: Resolves a claimed ``WantedItem`` to the
                movie's ORIGINAL-language title (from the followed-series row,
                #435) so the identity filter accepts releases named in the
                original language (« Avant d'aller dormir » vs
                `Before.I.Go.To.Sleep...`). ``None`` (or a miss) leaves the
                filter on the display title alone (pre-#435 behavior).
            episode_count_resolver: Resolves a claimed SEASON ``WantedItem`` to
                the number of aired episodes in its season (from the aired
                catalog cache) so ``filter_to_season`` can verify a pack's
                coverage (review F4). ``None`` (or a miss) makes the filter
                reject any episode-marker release conservatively.
            season_years_resolver: Resolves a claimed EPISODE or SEASON
                ``WantedItem`` to its season's year window (from the aired
                catalog cache, :func:`season_year_window`) so the identity
                filters drop a release of another season (``Les.Groos.2026.S01``
                is not the 2022 season 1). ``None`` (or a miss) leaves the
                release year unchecked.
            bandwidth: Per-torrent and global bandwidth caps for seed safety
                (O4). Carries per-torrent limits applied at add time and
                global limits re-asserted at run start.
            scope: What this instance owns in a shared torrent client. ``None``
                (the default, v0 prod) = the whole client: no category, no
                instance tags, global caps applied. A sandbox's = adds land in its
                category with its tags, a hash already in the client is refused, and
                the global caps are left to the other instance. Production's = adds
                carry its tags under no category, its list of sandboxes applies, and
                the global caps stay its own.
            sandbox_categories: Unscoped instance only: the categories that belong to the
                sandboxes sharing the client. A hash held under one is refused, never adopted.
                Production's scope carries its own list.
            tracker_ratio_state_resolver: Tracker name → its ratio standing
                (:meth:`personalscraper.acquire.standing.RatioStanding.of`), a seam like the
                title resolvers so the orchestrator keeps no store dependency. The standing is
                put on each candidate before ``rank()``. ``None`` (default; every caller before
                K3 P10) fills nothing.
            original_language_resolver: Resolves a claimed ``WantedItem`` to its medium's
                original language (from the followed-series row, row 857): an untagged
                release is French only for a French-original medium. ``None`` (or a miss)
                is unknown, which is not French.
            accepted_audio: The overlay's ``acquire.accepted_audio``, the audio a follow
                whose profile lists none accepts. French alone by default.
            cost_limits: The overlay's size ceilings and freeleech-only trackers
                (``acquire/cost_limits.py``): hard
                filters of the search, of the grab's own choice and of a release a person
                names. None by default.
            other_film_named_resolver: Tells, for a claimed FILM ``WantedItem`` and a release's parsed title, whether
                that title is another film's own: the release is then refused. ``None`` refuses nothing.
            known_titles_resolver: Reads, for a claimed ``WantedItem``, the other titles the provider knows its
                medium by, English first: a release that bears one is its own. ``None`` knows none.
            other_series_resolver: Tells, for a claimed EPISODE or SEASON ``WantedItem`` and a
                release's title, whether that title is the exact title of ANOTHER series the
                provider knows (row 798): ``True`` refuses the release, ``False`` and ``None``
                (the catalogue could not be read) keep it. ``None`` asks nothing.
            seed_time_resolver: Tracker name → the seeding time its written rule asks, for the
                copy taken of a release several trackers hold (:func:`rank_candidates`).
            other_film_resolver: Tells, for a claimed FILM ``WantedItem``, whether another film bears its title.
                Asked when no release left states a year: ``True`` leaves them to a person's pick, ``None`` (the
                catalogue could not be read) concludes nothing. No resolver asks nothing.
            film_length_resolver: Reads how many minutes a claimed FILM ``WantedItem`` lasts, 0 when unknown. Asked
                only when a release is light enough to be doubted; ``None`` (it could not be read) concludes nothing.
                No resolver doubts none.
            show_length_resolver: Reads how long the episodes of a claimed EPISODE or SEASON ``WantedItem``'s season
                last, as ``film_length_resolver`` does a film's: asked for the same doubt, with the same answers.
            namesake_shows_resolver: Names, for a claimed EPISODE or SEASON ``WantedItem``, the years of the other
                shows of its title that hold the season (:class:`~personalscraper.acquire.namesake_shows.ShowJudge`).
                Asked only for a show whose title carries a year. ``None`` (the catalogue could not be read) concludes
                nothing. No resolver asks nothing.
        """
        self._namesake_shows_resolver = namesake_shows_resolver
        self._seed_time_resolver = seed_time_resolver
        self._other_film_resolver = other_film_resolver
        self._film_length_resolver = film_length_resolver
        self._show_length_resolver = show_length_resolver
        self._other_series_resolver = other_series_resolver
        self._known_titles_resolver = known_titles_resolver
        self._other_film_named_resolver = other_film_named_resolver
        self._cost_limits = cost_limits
        self._tracker_ratio_state_resolver = tracker_ratio_state_resolver
        self._original_language_resolver = original_language_resolver
        self._accepted_audio = accepted_audio
        self._scope = scope
        self._last_scope_refusal: str | None = None
        if isinstance(scope, ProductionScope):
            sandbox_categories = scope.sandbox_categories
        self._sandbox_categories = () if isinstance(scope, TorrentScope) else sandbox_categories
        self._tracker_registry = tracker_registry
        self._torrent_client = torrent_client
        self._event_bus = event_bus
        self._ranking = ranking
        self._title_resolver = title_resolver
        self._year_resolver = year_resolver
        self._original_title_resolver = original_title_resolver
        self._episode_count_resolver = episode_count_resolver
        self._season_years_resolver = season_years_resolver
        self._bandwidth = bandwidth
        self._limits_unsupported_warned = False

    def apply_global_caps(self) -> None:
        """Re-assert global transfer limits from config (O4/D5).

        No-op when no global cap is configured or the client is absent /
        lacks :class:`GlobalRateLimiter`. Fail-soft on :exc:`ApiError`: warn
        and continue — a dead client must never block the run.
        """
        bw = self._bandwidth
        if bw.global_down is None and bw.global_up is None:
            return
        if isinstance(self._scope, TorrentScope):
            # The client is shared: a global cap would throttle the other
            # instance's torrents too.
            log.info("acquire.global_limits_skipped", category=self._scope.category)
            return
        tc = self._torrent_client
        if tc is None or not isinstance(tc, GlobalRateLimiter):
            return
        try:
            tc.apply_global_limits(
                down_bytes_per_s=bw.global_down,
                up_bytes_per_s=bw.global_up,
            )
        except ApiError as exc:
            log.warning("acquire.global_limits.failed", error=str(exc))

    def scope_allows_grab(self) -> bool:
        """Say whether a grab pass may run: the scope's category is fit to receive adds.

        Checked ONCE per grab run, before any tracker search: under a scope the
        category must exist and file its torrents under the scope's
        ``download_root`` (an add under an unknown category lands in the client's
        default save path, in the other instance's area). A refusal skips the whole
        pass with one log event naming the cause — checking per item would cost a
        tracker search and a ``GrabFailed`` per item per tick. Fail closed: a client
        that cannot be read refuses too. Nothing is created.

        Always ``True`` without a scope, without a client, or with a client that
        defines no categories (see :func:`category_refusal`). The refusal's reason is
        kept for :attr:`scope_refusal`, so the pass can say why it did not run.

        Returns:
            ``True`` when the pass may proceed, ``False`` when it must be skipped.
        """
        self._last_scope_refusal = None
        if not isinstance(self._scope, TorrentScope) or self._torrent_client is None:
            return True
        try:
            reason = category_refusal(self._torrent_client, self._scope)
            error = None
        except ApiError as exc:
            reason, error = "category_check_failed", str(exc)
        if reason is None:
            return True
        log.warning(
            "acquire.grab_pass.scope_refused",
            reason=reason,
            category=self._scope.category,
            error=error,
        )
        self._last_scope_refusal = reason
        return False

    @property
    def scope_refusal(self) -> str | None:
        """Why the last :meth:`scope_allows_grab` refused the pass.

        Returns:
            ``category_missing``, ``category_save_path`` or ``category_check_failed`` (the client could
            not be read); ``None`` when the last check allowed the pass or none was made.
        """
        return self._last_scope_refusal

    @property
    def scope_category(self) -> str | None:
        """The torrent category this instance downloads under; ``None`` when its scope holds none."""
        return self._scope.category if isinstance(self._scope, TorrentScope) else None

    # ------------------------------------------------------------------
    # Shared search→filter→rank chain
    # ------------------------------------------------------------------

    def _query_and_narrow(
        self,
        item: WantedItem,
        query: str,
        title: str | None,
        original_title: str | None,
        year: int | None,
        *,
        only: frozenset[str] | None = None,
        answers: tuple[TrackerResult, ...] | None = None,
    ) -> _QueryAttempt:
        """Run ONE tracker query and the kind-specific identity narrowing.

        The seam that lets :meth:`_search_chain` play the same
        search→narrow stage once per spelling (:func:`search_spellings`) — without duplicating the exit
        taxonomy. Three shapes come back:

        * ``hard_stop`` set — outage/auth/circuit/degraded: a verdict that a
          retry with another spelling must NOT overwrite;
        * empty ``results`` with ``empty_verdict`` set — a fully-healthy
          « nothing matched » conclusion (``no_candidates`` /
          ``no_matching_episode`` / ``no_matching_season``), the retry
          trigger, and the verdict to state if the retry finds nothing;
        * empty ``results`` with NO ``empty_verdict`` — the movie identity
          filter dropped everything: the caller lets the empty list flow to
          :func:`rank_candidates` so the historical ``all_filtered`` verdict
          is preserved bit-for-bit.

        Args:
            item: The claimed ``WantedItem``.
            query: The exact ``q=`` to send (already year-narrowed).
            title: The follow's display title (movie identity filter).
            original_title: The follow's original-language title (idem).
            year: The follow's release year.
            only: The trackers to ask, or ``None`` for every one.
            answers: Releases already read, narrowed in place of asking any tracker.

        Returns:
            The :class:`_QueryAttempt` for this query.
        """
        media_type = MediaType.TV if item.kind in ("episode", "season") else MediaType.MOVIE

        # CircuitOpenError is NOT an ApiError → needs its own clause;
        # TrackerAuthError IS an ApiError → must precede its base clause. Both
        # cover a raise OUTSIDE the registry's per-tracker loop; inside it, the
        # failures come back as taxa on the outcome — see _search_chain.
        try:
            outcome: SearchOutcome = (
                SearchOutcome(results=list(answers), trackers_queried=1)
                if answers is not None
                else self._tracker_registry.search_candidates(query, media_type, year)
                if only is None
                else self._tracker_registry.search_candidates(query, media_type, year, only=only)
            )
        except CircuitOpenError:
            return _QueryAttempt(hard_stop=_SearchChainResult(exit_path="circuit_open", ranked=[], top=None))
        except TrackerAuthError:
            return _QueryAttempt(hard_stop=_SearchChainResult(exit_path="tracker_auth", ranked=[], top=None))
        except ApiError:
            return _QueryAttempt(hard_stop=_SearchChainResult(exit_path="search_api_error", ranked=[], top=None))

        if outcome.all_errored:
            return _QueryAttempt(
                hard_stop=_SearchChainResult(
                    exit_path=_all_errored_exit_path(outcome), ranked=[], top=None, unread_cause=_unread_cause(outcome)
                ),
                unanswered=outcome.unanswered_names,
            )
        if outcome.trackers_queried == 0:
            # No tracker was asked (none has a client, or every one is held off): an empty list
            # here says nothing of what the trackers hold — panne ≠ absence (row 393).
            return _QueryAttempt(
                hard_stop=_SearchChainResult(
                    exit_path="trackers_unavailable", ranked=[], top=None, unread_cause=_unread_cause(outcome)
                ),
                unanswered=outcome.unanswered_names,
            )
        if not outcome.results:
            # A PARTIAL outage is not an absence. ``all_errored`` (handled above)
            # only catches a unanimous failure; with one tracker rate-limited and
            # the other legitimately empty, the empty set used to be persisted as
            # « I looked, there is nothing » — false, and it burned an attempt.
            # Only a fully-healthy, fully-empty search may conclude no_candidates.
            # A tracker the engine holds off was not asked: what it holds is as unknown (row 709).
            if outcome.partly_unread:
                return _QueryAttempt(
                    hard_stop=_SearchChainResult(exit_path="trackers_degraded", ranked=[], top=None),
                    unanswered=outcome.unanswered_names,
                )
            return _QueryAttempt(
                empty_verdict=_SearchChainResult(exit_path="no_candidates", ranked=[], top=None),
                answered=frozenset(outcome.queried_names),
            )

        # --- Kind-specific identity narrowing (BEFORE hard-filter): the title
        # query returns fuzzy matches (other episodes, season packs, other
        # « Wicker* » films); keep only releases naming the wanted identity so
        # ranking cannot pick the wrong one. ---
        results = outcome.results
        raw_hits = len(results)
        raw = tuple(results)
        answered = frozenset(outcome.queried_names) - frozenset(outcome.errored_names)
        partly_unread = outcome.partly_unread
        unanswered = outcome.unanswered_names
        year_window = (
            self._season_years_resolver(item)
            if self._season_years_resolver is not None and item.kind in ("episode", "season")
            else None
        )
        other_series = (
            (lambda release_title: resolver(item, release_title))
            if (resolver := self._other_series_resolver) is not None
            else None
        )
        other_titles = self._other_titles_of(item)
        judge = self._judge_of(item, title, original_title)
        if item.kind == "episode" and item.season is not None and item.episode is not None:
            results = filter_to_episode(
                results,
                item.season,
                item.episode,
                titles=[title, original_title],
                year_window=year_window,
                other_series=other_series,
                other_titles=other_titles,
            )
            results = judge.without_another_s(results)
            if not results:
                return _QueryAttempt(
                    empty_verdict=_SearchChainResult(
                        exit_path="no_matching_episode",
                        ranked=[],
                        top=None,
                        refusals={RefusalCause.NOT_THE_EPISODE: raw_hits},
                    ),
                    raw_hits=raw_hits,
                    partly_unread=partly_unread,
                    unanswered=unanswered,
                    raw=raw,
                    answered=answered,
                )
        elif item.kind == "season" and item.season is not None:
            # F4 — coverage against the aired-episode count; None rejects any episode-marker release.
            expected_count = self._episode_count_resolver(item) if self._episode_count_resolver is not None else None
            results = filter_to_season(
                results,
                item.season,
                expected_count=expected_count,
                titles=[title, original_title],
                year_window=year_window,
                other_series=other_series,
                other_titles=other_titles,
            )
            results = judge.without_another_s(results)
            if not results:
                # A SEASON row's fruitless search states its own outcome —
                # 'no_matching_episode' on a season row would surface a lie in
                # the row's last_search_outcome (review F12).
                return _QueryAttempt(
                    empty_verdict=_SearchChainResult(
                        exit_path="no_matching_season",
                        ranked=[],
                        top=None,
                        refusals={RefusalCause.NOT_THE_SEASON: raw_hits},
                    ),
                    raw_hits=raw_hits,
                    partly_unread=partly_unread,
                    unanswered=unanswered,
                    raw=raw,
                    answered=answered,
                )
        elif item.kind == "movie" and title is not None:
            # #28 — a movie title query pulls the WRONG « Wicker* » films; keep
            # only releases whose parsed title+year match the wanted movie so
            # ranking cannot pick a different film (§5/§7 identity). An empty
            # result flows to rank_candidates → all_filtered (honest « rien de
            # conforme »), never a wrong-movie grab. The filter gets EVERY
            # known title (#435): releases are commonly named in the original
            # language while the follow carries the localized display title.
            named = self._other_film_named_resolver
            unread: set[str] = set()
            narrowed = filter_to_movie(
                without_shows(results, [title, original_title]),
                [title, original_title],
                year,
                other_titles=other_titles,
                unread=unread,
                other_film=None if named is None else lambda release_title: named(item, release_title),
            )
            # What the filter dropped named another film: counted, so the refusal can say it (row 970).
            return _QueryAttempt(
                results=narrowed,
                raw_hits=raw_hits,
                identity_dropped=len(results) - len(narrowed),
                maybe_another=frozenset(unread),
                partly_unread=partly_unread,
                unanswered=unanswered,
                raw=raw,
                answered=answered,
            )

        return _QueryAttempt(
            results=results,
            raw_hits=raw_hits,
            partly_unread=partly_unread,
            unanswered=unanswered,
            raw=raw,
            answered=answered,
        )

    def _search_chain(
        self,
        item: WantedItem,
        profile: QualityProfile,
        *,
        exclude_hashes: frozenset[str] = frozenset(),
        picked: bool = False,
        answers: tuple[TrackerResult, ...] | None = None,
    ) -> _SearchChainResult:
        """Run the chain, and never conclude « nothing » from a search read in part (row 709).

        A release to take stands whatever else failed. A search that found none concluded
        only when every tracker of every query answered: with a tracker in error or held off
        beside a healthy one, or a retry query that could not be read, « nothing to take »
        is not known. Recording it as a concluded miss (``found = 0``) counted toward the two
        misses that arm the season-pack escalation; the verdict is then the inconclusive one.

        Args:
            item: The claimed ``WantedItem`` to search for.
            profile: The effective :class:`QualityProfile`.
            exclude_hashes: Lowercase info-hashes to drop from ranking.
            picked: Whether a person named the release: a name that states no year is then theirs to judge.
            answers: Releases already read, chosen from in place of asking any tracker.

        Returns:
            The chain's result, or the inconclusive verdict of what could not be read. A season's carries what the
            trackers answered, its episodes among them.
        """
        unread: list[_SearchChainResult] = []
        unanswered: set[str] = set()
        seen: list[TrackerResult] = []
        result = self._search_chain_read(
            item,
            profile,
            exclude_hashes=exclude_hashes,
            unread=unread,
            unanswered=unanswered,
            picked=picked,
            answers=answers,
            seen=seen,
        )
        if item.kind == "season":
            result = replace(result, answers=tuple({_release_key(one): one for one in seen}.values()))
        if result.top is not None and unread:
            # The best of what was READ: a better release may be at the tracker that did not answer. The release is
            # taken at once, and the verdict names the trackers for the screens to say.
            log.warning(
                "acquire.search.chosen_without_every_tracker",
                kind=item.kind,
                stated=unread[0].exit_path,
                raw_hits=result.raw_count,
                trackers=sorted(unanswered),
            )
            return replace(result, unanswered_on=tuple(sorted(unanswered)))
        if result.top is not None or result.exit_path in INCONCLUSIVE_OUTCOMES or not unread:
            return result
        log.info(
            "acquire.search.partly_unread",
            kind=item.kind,
            concluded=result.exit_path,
            stated=unread[0].exit_path,
            raw_hits=result.raw_count,
        )
        return unread[0]

    def _search_chain_read(
        self,
        item: WantedItem,
        profile: QualityProfile,
        *,
        exclude_hashes: frozenset[str] = frozenset(),
        unread: list[_SearchChainResult],
        unanswered: set[str],
        picked: bool = False,
        answers: tuple[TrackerResult, ...] | None = None,
        seen: list[TrackerResult],
    ) -> _SearchChainResult:
        """Run the shared search→filter→rank pipeline and return the exit path.

        Both :meth:`search` and :meth:`grab` call this private method.  It
        executes the full chain — query build → search_candidates →
        filter_to_episode → apply_hard_filters → dedup → rank — catches
        operational exceptions, and encodes the result as a
        :class:`_SearchChainResult` whose ``exit_path`` the two callers map
        onto their respective outcome types.

        The torrent client is never touched and no events are emitted here.
        Catch order is load-bearing: :exc:`CircuitOpenError` first (it is a
        *sibling* of :exc:`ApiError`, ``core/_contracts.py`` — a bare
        ``except ApiError`` would miss it), then :exc:`TrackerAuthError`
        (a *subclass*, so it must precede its base to reach its own exit
        path), then :exc:`ApiError` for everything else (including
        :exc:`TorrentFetchError`).

        The ``"tracker_auth"`` exit path exists for :meth:`search`, which
        must state a TERMINAL verdict on a broken passkey.  :meth:`grab`
        deliberately folds it back into its historical retryable
        ``search_api_error`` bucket, so this extraction leaves grab's
        behaviour and reason strings byte-identical.

        The registry swallows every per-tracker exception (fail-soft: one
        broken tracker must not erase the results the healthy ones returned),
        so the ``except`` clauses above only ever fire for a raise OUTSIDE that
        loop. What the loop DOES report is the failure taxon per tracker
        (``SearchOutcome.errors``: ``auth`` / ``circuit`` / ``api``), and that is
        what makes the all-errored verdict honest (D4):

        * every queried tracker in ``auth`` ⇒ ``tracker_auth`` — a broken key is
          permanent, so :meth:`search` states a TERMINAL verdict (the service
          records it and keeps the item queued until the key is fixed);
        * every queried tracker in ``circuit`` ⇒ ``circuit_open`` — the breakers
          are open, which is a real outage that names itself;
        * anything else (mixed taxa, or any ``api``) ⇒ ``trackers_unavailable``,
          the historical label, unchanged.

        Unanimity is the rule because a partial failure is not a diagnosis: one
        broken key among two working trackers is not « the trackers are broken »,
        it is a degraded search, and the results that came back still stand.

        WHAT MAKES THE ``auth`` TAXON REACHABLE. It is not automatic, and it was
        not always true: :exc:`TrackerAuthError` used to be raised in exactly one
        place — ``fetch_torrent_source``, on the GRAB stage's ``.torrent``
        download — so a broken key during a SEARCH surfaced as a plain
        :exc:`ApiError`, taxon ``api``, verdict ``trackers_unavailable``, retried
        forever. The registry's ``except TrackerAuthError`` clause was dead code.
        ``TorznabClient`` now classifies its own auth failures (HTTP 401/403 and
        the Torznab 100-102 error codes) so the search path raises it too. The
        two paths stay distinct and both matter:

        * SEARCH (``TorznabClient._request`` / ``_parse_rss``) ⇒ the ``auth``
          taxon ⇒ this method's terminal ``tracker_auth`` verdict;
        * GRAB (``fetch_torrent_source``) ⇒ the ``except TrackerAuthError``
          clause in :meth:`grab`, which is where a download-time 401/403 is
          caught — outside any registry loop.

        A test that proves the first path MUST drive a real tracker client: a
        stub whose ``search()`` raises :exc:`TrackerAuthError` asserts the
        classification of an exception nothing produced.

        BLAST RADIUS. The search pass records the verdict and keeps the row
        queued (``_search_pass.SEARCH_OUTCOME_STATUS``): only the operator
        drops a request (2026-12-12), and a passkey rotation heals by itself.
        This method states the verdict; the service decides what to do with it.

        :meth:`grab` folds ``tracker_auth`` back into its historical retryable
        ``search_api_error`` bucket, so a search-stage auth failure NEVER
        abandons at grab time — the grab dispositions are unchanged by this.

        Args:
            item: The claimed ``WantedItem`` to search for.
            profile: The effective :class:`QualityProfile` for the hard-filter
                stage.
            exclude_hashes: Lowercase info-hashes to drop from ranking — releases
                already grabbed-and-failed for this item (reswitch #342). Empty
                by default, so the search path is unchanged.
            unread: Receives the inconclusive verdict of each query read in part (a tracker
                in error or held off beside a healthy one) or not at all (a retry's outage).
            unanswered: Receives the names of the trackers those queries were not answered by.
            picked: Whether a person named the release (:meth:`grab`).
            answers: Releases already read, chosen from in place of asking any tracker.
            seen: Receives every release the trackers answered, before any narrowing.

        Returns:
            A :class:`_SearchChainResult` whose ``exit_path`` is one of the
            :data:`SEARCH_OUTCOMES` values.
        """
        degraded = _SearchChainResult(exit_path="trackers_degraded", ranked=[], top=None)
        media_ref = item.media_ref
        title = self._title_resolver(item) if self._title_resolver is not None else None
        # #28 — resolve the follow's release year to narrow an ambiguous movie
        # title (« Wicker » → every « Wicker* » film) in BOTH the query and the
        # identity filter below.
        try:
            year = self._year_resolver(item) if self._year_resolver is not None else None
        except FilmYearUnresolved:
            # A film whose year could not be read is not searched (row 851): an outage is
            # not an answer, so the verdict is the retryable one and the row stays queued.
            return _SearchChainResult(exit_path="search_api_error", ranked=[], top=None)
        original_title = self._original_title_resolver(item) if self._original_title_resolver is not None else None
        original_language = self._original_language_of(item)
        accepted_audio = profile.required_audio or self._accepted_audio

        # --- First attempt: the display-title query. Hard failures (outage,
        # auth, circuit, degraded) state their verdict immediately — retrying
        # them with another spelling would muddle an honest diagnosis. ---
        judge = self._judge_of(item, title, original_title)
        spellings = search_spellings(item, title, original_title, year, other_titles=self._other_titles_of(item))
        first_query = spellings[0][1]
        first = self._query_and_narrow(item, first_query, title, original_title, year, answers=answers)
        seen.extend(first.raw)
        if first.hard_stop is not None:
            return first.hard_stop
        if first.partly_unread:
            unread.append(degraded)
            unanswered |= first.unanswered

        def _rank(attempt: _QueryAttempt) -> tuple[list[TrackerResult], list[tuple[TrackerResult, int]]]:
            # Hard-filter → dedup → rank (DESIGN §15 stage order), delegated to
            # the module-level :func:`rank_candidates` seam so the search pass,
            # the grab pass AND the ``grab --dry-run`` preview all consume the
            # SAME ranked result (solidify F4 — a preview that ranks differently
            # from the run is a lie). Empty ``representatives`` ⇔ empty
            # hard-filter survivors (``dedup([])`` is ``[]``).
            return rank_candidates(
                attempt.results,
                profile,
                media_ref,
                self._ranking,
                exclude_hashes=exclude_hashes,
                media_kind=item.kind,
                tracker_ratio_state_of=self._tracker_ratio_state_resolver,
                original_language=original_language,
                accepted_audio=self._accepted_audio,
                cost_limits=self._cost_limits.asked(item.kind),
                seed_time_of=self._seed_time_resolver,
            )

        def _served(attempt: _QueryAttempt) -> frozenset[str]:
            # The trackers that hold a release this want could take. One whose every release is the copy in
            # place, was tried already or has too few seeders holds nothing: its next spelling may. Read before
            # the dedup, which keeps one tracker's copy and would call the others unserved. Nor does one that may be
            # another show's of the title, unless a person named it.
            screened = screen(
                attempt.results if picked else judge.own(attempt.results),
                profile,
                media_ref,
                original_language=original_language,
                accepted_audio=self._accepted_audio,
                cost_limits=self._cost_limits.asked(item.kind),
                takeable=takeable_films(item.kind, self._ranking.min_seeders, exclude_hashes),
            )
            return serving_trackers(
                screened.survivors,
                held_copy_of(item.criteria_json),
                self._ranking,
                asked=asked_resolution_of(item.criteria_json),
                exclude_hashes=exclude_hashes,
            )

        # EVERY TRACKER HAS ITS CHANCE BEFORE THE SEARCH CONCLUDES (the replay of 2026-12-28). A spelling one
        # tracker answers another does not (« dAlfred »: c411 yes, v3x no), and a search that stopped at the
        # first takeable release never let the ranking see the copy of the tracker the operator prefers. A
        # tracker is sent the next spelling while it holds nothing to take, one that errored excepted once
        # another answered: at most :func:`search_spellings`' queries each, what a fruitless search
        # already sent. A failure of a later spelling never overwrites the first attempt's honest verdict.
        chosen = first
        served = _served(first)
        answered = first.answered
        for kind, retry_query in spellings[1:] if answers is None else []:
            waiting = answered - served
            if served and not waiting:
                break
            log.info(
                f"acquire.search.retry_{kind}",
                kind=item.kind,
                title=title,
                original_title=original_title,
                first_query=first_query,
                first_raw_hits=first.raw_hits,
                query=retry_query,
                trackers=sorted(waiting) if served else None,
            )
            retried = self._query_and_narrow(
                item, retry_query, title, original_title, year, only=waiting if served else None
            )
            seen.extend(retried.raw)
            if retried.hard_stop is not None:
                # The retry could not be read: the first attempt's verdict is not overwritten, and
                # what this spelling holds is not known either (row 709).
                unread.append(retried.hard_stop)
                # A failure raised outside the registry's loop names no tracker: every one asked went unanswered.
                unanswered |= retried.unanswered or waiting
                continue
            if retried.partly_unread:
                unread.append(degraded)
                unanswered |= retried.unanswered
            answered |= retried.answered
            if retried.results:
                chosen = chosen.joined(retried) if chosen.results else retried
                served |= _served(retried)
            elif retried.raw_hits and not chosen.raw_hits:
                # The spellings before returned no release at all, this one did: what it found is counted, and
                # « nothing found » would be false. A film goes on waiting as one nothing was found of.
                chosen = replace(retried, empty_verdict=retried.empty_verdict or _of_other_films(chosen, retried))
        chosen_rank = _rank(chosen) if chosen.results else None

        if chosen_rank is None:
            if chosen.empty_verdict is not None:
                if chosen.raw_hits:
                    # What came back is named: a release wrongly set aside is then seen in the log.
                    log.info(
                        "acquire.search.none_of_the_wanted",
                        kind=item.kind,
                        season=item.season,
                        episode=item.episode,
                        title=title,
                        raw_hits=chosen.raw_hits,
                        releases=[one.title for one in chosen.raw[:_NAMED_IN_THE_LOG]],
                    )
                return replace(chosen.empty_verdict, raw_count=chosen.raw_hits, accepted_audio=accepted_audio)
            # The movie identity filter dropped everything: the empty list
            # flows to the hard-filter stage → all_filtered (#28).
            chosen_rank = _rank(chosen)
        results = chosen.results
        representatives, ranked = chosen_rank
        # The two guards below keep the all_filtered / no_seeders taxonomy bit-for-bit.
        if not representatives:
            # Said once, with its cause: a search that found releases and kept none
            # used to leave only « dedup_complete input_count 0 » — the raw hit count
            # and the stage that emptied the list were nowhere (prod, 2026-12-20).
            # An empty narrowed list here can only be the movie identity filter (the
            # episode and season filters state their own verdict above).
            log.info(
                "acquire.search.all_filtered",
                kind=item.kind,
                raw_hits=chosen.raw_hits,
                narrowed_hits=len(chosen.results),
                emptied_by="hard_filters" if chosen.results else "movie_identity",
                title=title,
                original_title=original_title,
                year=year,
            )
            # Which profile demand refused them, counted over what the identity filter kept; the
            # releases the identity filter dropped for naming another film are the ``title`` cause,
            # present only when there was one (row 970).
            screened = self._screened(item, profile, results, original_language, exclude_hashes)
            refusals = dict(screened.refusals)
            # What the hard filters kept, with nothing left to rank, was tried already and publishes no hash.
            refusals |= taken_before(item, screened.survivors, exclude_hashes)
            if chosen.identity_dropped:
                refusals = {RefusalCause.TITLE: chosen.identity_dropped, **refusals}
            return _SearchChainResult(
                exit_path="all_filtered",
                ranked=[],
                top=None,
                offered=tuple(results),
                raw_count=chosen.own_hits,
                refusals=refusals,
                accepted_audio=accepted_audio,
                **self._cost_context(item, screened),
            )
        if not ranked:
            # A dead swarm says so, with its count (row 857): the releases the hard filters kept and the
            # seeders minimum dropped, beside what the hard filters refused. Counted before the dedup, like
            # every other cause, so the counts add up to what the trackers returned.
            screened = self._screened(item, profile, results, original_language, exclude_hashes)
            # THE COPY IN PLACE, found alone, is no dead swarm (the replay of 2026-12-28): its hash is excluded, and
            # the replacement's search said « no seeders » of a release eighty people shared.
            in_place = self._held_among(item, screened.survivors)
            others = [survivor for survivor in screened.survivors if survivor not in in_place]
            dead_swarms = [survivor for survivor in others if survivor.seeders < self._ranking.min_seeders]
            # Nor is one a former grab took: removed by hand and shared by fifty, it was said shared by nobody.
            taken = taken_before(item, [one for one in others if one not in dead_swarms], exclude_hashes)
            refusals = dict(screened.refusals)
            if dead_swarms:
                refusals[RefusalCause.SEEDERS] = len(dead_swarms)
            refusals |= taken
            if in_place:
                refusals[RefusalCause.HELD_COPY] = len(in_place)
            if chosen.identity_dropped:
                refusals = {RefusalCause.TITLE: chosen.identity_dropped, **refusals}
            return _SearchChainResult(
                exit_path="all_filtered" if (in_place or taken) and not dead_swarms else "no_seeders",
                ranked=[],
                top=None,
                raw_count=chosen.own_hits,
                refusals=refusals,
                accepted_audio=accepted_audio,
                **self._cost_context(item, screened),
            )

        # A REPLACEMENT TAKES ONLY WHAT IS BETTER THAN THE COPY IN PLACE (row 1012): its want carries the held
        # copy's facts, and a release the ranking does not score strictly above that copy is refused here,
        # for the search and for the grab alike. Nothing better: the search concluded, with its cause.
        held_ranked = len(self._held_among(item, [one for one, _score in ranked]))
        ranked, not_better = self._above_held(item, ranked)
        # The copy in place itself is counted apart: it is not a worse release, it is the same one.
        not_better -= held_ranked
        if not ranked:
            log.info("acquire.search.nothing_above_held", kind=item.kind, raw_hits=chosen.raw_hits, refused=not_better)
            # The cost limits filtered before the floor: what they refused is counted beside it, with its figure.
            screened = self._screened(item, profile, results, original_language, exclude_hashes)
            refusals = dict(screened.refusals)
            if not_better:
                refusals[RefusalCause.NOT_BETTER] = not_better
            if in_place := self._held_among(item, screened.survivors):
                refusals[RefusalCause.HELD_COPY] = len(in_place)
            if chosen.identity_dropped:
                refusals = {RefusalCause.TITLE: chosen.identity_dropped, **refusals}
            return _SearchChainResult(
                exit_path="all_filtered",
                ranked=[],
                top=None,
                offered=tuple(results),
                raw_count=chosen.own_hits,
                refusals=refusals,
                accepted_audio=accepted_audio,
                **self._cost_context(item, screened),
            )

        # A FAKE ALONE is told by the length of what it is to hold, no other release being there to compare it with: the
        # film's, or its episodes'. The others go first; where none is left, the engine takes none and a person judges.
        # An outage is no answer; a provider that gives no length judges nothing.
        light: list[tuple[TrackerResult, int]] = []
        length_of = self._film_length_resolver if item.kind == "movie" else self._show_length_resolver
        if not picked and length_of is not None:
            count_of = self._episode_count_resolver
            aired_count = count_of(item) if count_of is not None and item.kind == "season" else None
            told = light_ones(ranked, item.kind, partial(length_of, item), aired_count)
            if told is None:
                return _SearchChainResult(exit_path="search_api_error", ranked=[], top=None)
            light = told
        alone = bool(light) and len(light) == len(ranked)
        if light and not alone:
            ranked = [pair for pair in ranked if pair not in light]

        # A LONGER TITLE THE CATALOGUE COULD NOT JUDGE (« L'Odyssée de Céleste » for « L'Odyssée ») is never taken for
        # sure: it goes after every other one, out of the grab's reach, and alone it waits for the next search.
        unjudged = [] if picked or alone else may_be_another(ranked, item, chosen.maybe_another)
        if unjudged:
            log.info("acquire.search.maybe_another_film", title=title, releases=[one.title for one, _s in unjudged])
            ranked = [pair for pair in ranked if pair not in unjudged]
            if not ranked:
                return _SearchChainResult(exit_path="search_api_error", ranked=[], top=None)

        # A FILM'S NAME THAT STATES NO YEAR MAY BE ANOTHER FILM'S (« Mulan », 1998 or 2020). One that does state it goes
        # first. Where none does, the catalogue is asked whether another film bears the title: the engine then takes
        # none, and keeps them for a person to pick from. Its outage is no answer: the row is searched again.
        ranked, sure = sure_first(ranked, item, (title, original_title))
        doubtful = 0
        # The same of a show whose title carries its year, others bearing it (« Doctor Who », 1963, 2005 or 2023).
        if item.kind != "movie" and not picked and not alone:
            ranked, sure, of_the_title = judge.own_first(ranked)
            if of_the_title is None:
                return _SearchChainResult(exit_path="search_api_error", ranked=[], top=None)
            doubtful = len(ranked) if of_the_title else 0
        if item.kind == "movie" and not sure and not picked and not alone and self._other_film_resolver is not None:
            namesake = self._other_film_resolver(item)
            if namesake is None:
                return _SearchChainResult(exit_path="search_api_error", ranked=[], top=None)
            doubtful = len(ranked) if namesake else 0
        # COST ORDERS LAST, once nothing more moves a release: the reason it states is that of the one put first.
        ranked = order_by_cost(ranked, sure, standing_of=self._tracker_ratio_state_resolver)
        if unjudged:
            sure = sure or len(ranked)
            ranked = [*ranked, *unjudged]

        # WHAT THE SEARCH LEFT BESIDE THE RELEASES IT KEPT, counted as on every other exit: a search that took
        # the one release under the size ceiling said nothing of the others, on no screen (film journey).
        screened = self._screened(item, profile, results, original_language, exclude_hashes)
        refusals = dict(screened.refusals)
        starved = sum(1 for survivor in screened.survivors if survivor.seeders < self._ranking.min_seeders)
        if starved:
            refusals[RefusalCause.SEEDERS] = starved
        if not_better:
            refusals[RefusalCause.NOT_BETTER] = not_better
        if in_place := self._held_among(item, screened.survivors):
            refusals[RefusalCause.HELD_COPY] = len(in_place)
        if doubtful:
            log.info("acquire.search.no_year_stated", title=title, kept_for_a_pick=doubtful)
            refusals[RefusalCause.YEAR] = doubtful
        if light:
            cause = RefusalCause.UNDERSIZED if alone else RefusalCause.TOO_SMALL
            refusals[cause] = refusals.get(cause, 0) + len(light)
        if chosen.identity_dropped:
            refusals = {RefusalCause.TITLE: chosen.identity_dropped, **refusals}
        return _SearchChainResult(
            exit_path="all_filtered" if doubtful or alone else "available",
            ranked=ranked,
            top=None if doubtful or alone else ranked[0],
            sure=sure,
            offered=tuple(results),
            raw_count=chosen.own_hits,
            refusals=refusals,
            accepted_audio=accepted_audio,
            **self._cost_context(item, screened),
        )

    def _screened(
        self,
        item: WantedItem,
        profile: QualityProfile,
        results: list[TrackerResult],
        original_language: str | None,
        exclude_hashes: frozenset[str],
    ) -> Screened:
        """Run the hard filters over what a search found, for the causes it says.

        A RELEASE BETTER THAN THE COPY IN PLACE THAT ONLY THE ACQUISITION'S PROFILE REFUSED is counted as such
        (``better_off_profile``), never under the floor or the list that refused it: beside releases that are no
        better, the search said « none better » of a film whose own profile had set the better one aside.

        Args:
            item: The wanted item; its criteria name the held copy when it is a replacement's.
            profile: The effective quality profile.
            results: The releases of the search, identity filtered.
            original_language: The medium's original language, ``None`` when unknown.
            exclude_hashes: The releases its grab tried already.

        Returns:
            The survivors and the causes.
        """

        def screened_under(asked: QualityProfile) -> Screened:
            """Run the hard filters under one profile.

            Args:
                asked: The profile.

            Returns:
                The survivors and the causes.
            """
            return screen(
                results,
                asked,
                item.media_ref,
                original_language=original_language,
                accepted_audio=self._accepted_audio,
                cost_limits=self._cost_limits.asked(item.kind),
                takeable=takeable_films(item.kind, self._ranking.min_seeders, exclude_hashes),
            )

        def cause_of(release: TrackerResult) -> RefusalCause | None:
            """Name what refuses a release under the item's profile.

            Args:
                release: The release.

            Returns:
                The cause; ``None`` when it is kept.
            """
            return refusal_of(
                release,
                profile,
                item.media_ref,
                original_language=original_language,
                accepted_audio=self._accepted_audio,
                cost_limits=self._cost_limits.asked(item.kind),
            )

        screened = screened_under(profile)
        plain = replace(profile, min_resolution=None, override=ProfileOverride())
        if held_copy_of(item.criteria_json) is None or profile == plain:
            return screened
        # Screened together: a fake is told by the other releases, whatever the profile refuses of it.
        set_aside = [one for one in screened_under(plain).survivors if cause_of(one) in _OFF_PROFILE]
        takeable = rank(set_aside, self._ranking, exclude_hashes=exclude_hashes)
        better = [one for one, _score in self._above_held(item, takeable)[0]]
        if not better:
            return screened
        refusals = Counter(screened.refusals)
        refusals.subtract(cause for one in better if (cause := cause_of(one)) is not None)
        causes = {cause: count for cause, count in refusals.items() if count > 0}
        return replace(screened, refusals={**causes, RefusalCause.BETTER_OFF_PROFILE: len(better)})

    def _cost_context(self, item: WantedItem, screened: Screened) -> _CostContext:
        """Say what words the cost refusals of one screening: the ceiling in force, the trackers that refused.

        Args:
            item: The wanted item, whose kind has its own ceiling.
            screened: The hard filters' answer over the releases found.

        Returns:
            The ceiling when a release was refused for its size, and the trackers the
            freeleech-only limit refused a release of; neither when no cost limit refused any.
        """
        over_size, asked = RefusalCause.OVER_SIZE in screened.refusals, self._cost_limits.asked(item.kind)
        return {
            "max_release_size_gb": asked.max_size_gb if over_size else None,
            "max_release_size_for": asked.kind if over_size else None,
            "not_freeleech_on": tuple(sorted(screened.not_freeleech_on)),
        }

    def _refusal_of_pick(self, item: WantedItem, profile: QualityProfile, named: list[TrackerResult]) -> str | None:
        """Name what refuses the release a person picked, a cost limit or the profile, when it is still offered.

        Args:
            item: The wanted item the pick was made on.
            profile: The effective quality profile.
            named: The offered releases the pick names: the very release by its handle, or every
                release of the name.

        Returns:
            ``chosen_release_over_size`` or ``chosen_release_not_freeleech`` when a cost limit is
            what refuses every one of them (the size when both do); ``chosen_release_off_profile`` when
            the acquisition's profile refuses one of them and nothing else but a cost limit the others;
            ``None`` when none is offered, or when one of them is refused by another filter or by none
            (the pick was not taken for another reason).
        """
        causes = {
            refusal_of(
                one,
                profile,
                item.media_ref,
                original_language=self._original_language_of(item),
                accepted_audio=self._accepted_audio,
                cost_limits=self._cost_limits.asked(item.kind),
            )
            for one in named
        }
        costs = {RefusalCause.OVER_SIZE, RefusalCause.NOT_FREELEECH}
        if not causes or not causes <= costs | _OFF_PROFILE:
            return None
        if not causes <= costs:
            return CHOSEN_RELEASE_OFF_PROFILE
        return CHOSEN_RELEASE_OVER_SIZE if RefusalCause.OVER_SIZE in causes else CHOSEN_RELEASE_NOT_FREELEECH

    def _held_among(
        self, item: WantedItem, releases: list[TrackerResult] | tuple[TrackerResult, ...]
    ) -> list[TrackerResult]:
        """The releases that are the very copy a replacement would replace.

        Args:
            item: The wanted item; its criteria name the held copy when it is a replacement's.
            releases: The releases found.

        Returns:
            Those that are the copy in place, on whatever tracker; none for a want that replaces nothing.
        """
        held = held_copy_of(item.criteria_json)
        return [] if held is None else [one for one in releases if is_held_release(one, held)]

    def _above_held(
        self, item: WantedItem, ranked: list[tuple[TrackerResult, int]]
    ) -> tuple[list[tuple[TrackerResult, int]], int]:
        """Keep, of a replacement's ranked releases, those scored strictly above the copy in place (row 1012).

        Args:
            item: The wanted item; its criteria name the held copy when it is a replacement's.
            ranked: The ranked ``(release, score)`` pairs.

        Returns:
            ``(kept, refused)``; every pair and ``0`` for a want that replaces nothing, or whose held copy
            the library could not describe (the person confirmed knowing it).
        """
        held = held_copy_of(item.criteria_json)
        if held is None:
            return ranked, 0
        return above_held(ranked, held, self._ranking, asked=asked_resolution_of(item.criteria_json))

    def _judge_of(self, item: WantedItem, title: str | None, original_title: str | None) -> ShowJudge:
        """Tell the wanted show's releases from those of the other shows of its title.

        Args:
            item: The claimed wanted item.
            title: The follow's title.
            original_title: Its original title.

        Returns:
            The judge; every release is the show's when its title carries no year or no resolver is wired.
        """
        resolver = self._namesake_shows_resolver
        return ShowJudge(item, (title, original_title), None if resolver is None else lambda: resolver(item))

    def _other_titles_of(self, item: WantedItem) -> Callable[[], tuple[str, ...]] | None:
        """Give the identity filters the reader of the medium's other titles, asked only when they need it.

        Args:
            item: The claimed wanted item.

        Returns:
            The reader, or ``None`` when no resolver is wired.
        """
        resolver = self._known_titles_resolver
        return None if resolver is None else lambda: resolver(item)

    def _original_language_of(self, item: WantedItem) -> str | None:
        """Read the medium's original language through the resolver, when one is wired.

        Args:
            item: The claimed wanted item.

        Returns:
            Its original language, ``None`` when unknown or no resolver is wired.
        """
        return self._original_language_resolver(item) if self._original_language_resolver is not None else None

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    def search(
        self,
        item: WantedItem,
        profile: QualityProfile,
        *,
        exclude_hashes: frozenset[str] = frozenset(),
    ) -> SearchVerdict:
        """State availability for one wanted item — NEVER downloads.

        Runs the full search→filter→rank chain and returns a pure
        :class:`SearchVerdict`.  This method has **no side effects**: it
        never touches the torrent client, never emits events (logging only),
        and never writes to the store.  The verdict is a data object the
        service maps onto a wanted status.

        Exit mapping (exhaustive — every path returns a verdict):

        ============================= =============== ===================== =====
        Condition                      Disposition     Outcome               Found
        ============================= =============== ===================== =====
        ``CircuitOpenError``           ``retryable``   ``circuit_open``      None
        ``TrackerAuthError``           ``terminal``    ``tracker_auth``      None
        ``ApiError``                   ``retryable``   ``search_api_error``  None
        ``all_errored``                ``retryable``   ``trackers_unavail.`` None
        Empty + SOME tracker errored   ``retryable``   ``trackers_degraded`` None
        No results                     ``not_found``   ``no_candidates``     0
        ``filter_to_episode`` empty    ``not_found``   ``no_matching_ep.``   0
        ``filter_to_season`` empty     ``not_found``   ``no_matching_sea.``  0
        ``apply_hard_filters`` empty   ``not_found``   ``all_filtered``      0
        ``rank`` empty (min_seeders)   ``retryable``   ``no_seeders``        None
        Ranked non-empty               ``available``   ``available``         len(ranked)
        ============================= =============== ===================== =====

        ``found`` is ``None`` on every path where the search did NOT conclude
        (panne ≠ absence): zero would claim « I looked, there is nothing »,
        which is false during an outage — the founding lie this feature removes.

        One row of that table is currently UNREACHABLE from the search stage:
        ``TrackerAuthError`` → ``tracker_auth``. The registry swallows
        per-tracker exceptions and reports only tracker NAMES, so a broken
        passkey arrives here as ``trackers_unavailable`` (or is silently absent
        from the results). The mapping is kept — it is correct, and the clause
        that feeds it still guards auth failures raised outside that loop — but
        it must not be read as « a broken passkey abandons the item today ».
        See :meth:`_search_chain` for what surfacing it would cost.

        Args:
            item: The wanted item to search for (read-only).
            profile: The effective :class:`QualityProfile` for the hard-filter
                stage.
            exclude_hashes: Lowercase info-hashes to drop from ranking — releases
                already grabbed-and-failed for this item (reswitch #342), so the
                availability verdict never counts a known-dead release as takeable
                (review M1). Empty by default, so the ordinary search is unchanged.

        Returns:
            A :class:`SearchVerdict` describing availability.
        """
        return self._verdict_of(item, self._search_chain(item, profile, exclude_hashes=exclude_hashes))

    def search_among(
        self,
        item: WantedItem,
        profile: QualityProfile,
        answers: tuple[TrackerResult, ...],
        *,
        exclude_hashes: frozenset[str] = frozenset(),
    ) -> SearchVerdict:
        """State what :meth:`search` would take for a want among releases already read. Asks no tracker.

        Args:
            item: The wanted item.
            profile: The effective quality profile.
            answers: The releases read, by another search.
            exclude_hashes: Lowercase info-hashes to drop from ranking.

        Returns:
            The verdict, by the chain :meth:`search` runs.
        """
        return self._verdict_of(item, self._search_chain(item, profile, exclude_hashes=exclude_hashes, answers=answers))

    @staticmethod
    def _verdict_of(item: WantedItem, result: _SearchChainResult) -> SearchVerdict:
        """State what a run of the shared chain concluded, by the table of :meth:`search`.

        Args:
            item: The wanted item searched.
            result: The chain's result.

        Returns:
            The verdict.
        """
        mapping: dict[str, tuple[SearchDisposition, str, int | None]] = {
            "circuit_open": ("retryable", "circuit_open", None),
            "tracker_auth": ("terminal", "tracker_auth", None),
            "search_api_error": ("retryable", "search_api_error", None),
            "trackers_unavailable": ("retryable", "trackers_unavailable", None),
            "trackers_degraded": ("retryable", "trackers_degraded", None),
            "no_candidates": ("not_found", "no_candidates", 0),
            "no_matching_episode": ("not_found", "no_matching_episode", 0),
            "no_matching_season": ("not_found", "no_matching_season", 0),
            "all_filtered": ("not_found", "all_filtered", 0),
            "no_seeders": ("retryable", "no_seeders", None),
            "available": ("available", "available", len(result.ranked)),
        }
        disposition, outcome, found = mapping[result.exit_path]

        chosen = result.top[0] if result.top is not None else None
        log.debug(
            "acquire.search.verdict",
            disposition=disposition,
            outcome=outcome,
            found=found,
            kind=item.kind,
        )
        return SearchVerdict(
            disposition=disposition,
            outcome=outcome,
            found=found,
            chosen=chosen,
            ranked=tuple(result.ranked),
            # Only a search the trackers answered states what they returned (panne ≠ absence): a concluded
            # one, and a dead swarm, whose releases were read and counted though none can be taken.
            raw_count=result.raw_count if found is not None or outcome == "no_seeders" else None,
            refusals=dict(result.refusals),
            accepted_audio=result.accepted_audio,
            max_release_size_gb=result.max_release_size_gb,
            max_release_size_for=result.max_release_size_for,
            not_freeleech_on=result.not_freeleech_on,
            unread_cause=result.unread_cause or CAUSE_OF_OUTCOME.get(outcome),
            unanswered_on=result.unanswered_on,
            answers=result.answers,
        )

    def grab(
        self,
        item: WantedItem,
        profile: QualityProfile,
        *,
        on_intent: Callable[[str, str], None] | None = None,
        exclude_hashes: frozenset[str] = frozenset(),
        release: str | None = None,
        release_id: str | None = None,
    ) -> GrabOutcome:
        """Execute the full grab chain for one claimed ``WantedItem``.

        The item is assumed already claimed (``status='searching'``) by the
        service. This method performs NO store writes of its own — it returns a
        :class:`GrabOutcome` whose ``disposition`` the service maps onto a
        status. The ONE persistence point it reaches is the caller-supplied
        ``on_intent`` hook (D2), invoked with the chosen info-hash
        immediately before ``add()`` so the orchestrator keeps no store
        dependency while the window still closes. On a FAILURE path it emits exactly one event (``GrabFailed`` /
        ``TrackerAuthFailed``); on SUCCESS it emits nothing and instead carries
        the ``GrabSucceeded`` payload on the outcome — the service emits
        ``GrabSucceeded`` after ``mark_grabbed`` persists (DESIGN §15 /
        §11(d), emit-after-persist).

        The search→filter→rank chain is delegated to :meth:`_search_chain`;
        this method adds the grab-only stages (resolve_source → add → event
        emission) on top.

        Failure routing (DESIGN §6.2), in catch order — ``CircuitOpenError``
        is a sibling of ``ApiError`` (caught FIRST and SEPARATELY, else a bare
        ``except ApiError`` misses it and crashes the batch):

        - ``CircuitOpenError`` → RETRYABLE ``circuit_open``.
        - ``TrackerAuthError`` (401/403, passkey broken) → TERMINAL
          ``tracker_auth``. This applies to the resolve/add stage only: a
          SEARCH-stage auth failure keeps its historical RETRYABLE
          ``search_api_error`` classification (see the exit-path fold below),
          so the chain extraction changed no grab behaviour.
        - ``TorrentFetchError`` → RETRYABLE ``fetch_failed``.
        - other ``ApiError`` (add failure / transient) → RETRYABLE
          ``add_failed``.

        Args:
            item: The claimed ``WantedItem`` to grab (read-only here).
            profile: The effective :class:`QualityProfile` for the hard-filter
                stage (resolved by the service before dispatch).
            on_intent: Optional pre-add hook (D2) called with the chosen
                release's info-hash and its tracker right before ``add()``. The
                service writes the intent hash onto the still-'searching' row and
                the release's seeding obligation there, so a crash
                in the add→confirm window leaves a row that can be REPLAYED
                (confirmed against the client) instead of an orphan torrent.
                Skipped when the chosen result carries no info-hash; a raise
                propagates (the add does NOT run — no orphan).
            exclude_hashes: Lowercase info-hashes to exclude from ranking —
                releases already grabbed-and-failed for this item (reswitch
                #342), so a re-grab after an auto-reswitch never re-picks the
                same dead release. Empty by default (the ordinary first grab).
            release: The name of a release a PERSON chose (K3 P9c, DESIGN O-14). The grab still
                re-searches and keeps every filter and the ranking, but takes only a release of that
                name: if the re-search offers releases but not that one, nothing is added and the
                outcome is a retryable ``chosen_release_gone``, never a substitute. A release still
                offered that a cost limit refuses is not said gone: the outcome names the limit
                (``chosen_release_over_size``, ``chosen_release_not_freeleech``). A re-search that
                concludes nothing is offered at all keeps its ``not_found`` mapping (the service
                records the verdict, clears the candidates and holds the row).
                ``None`` (default) is the engine's own choice: the best-ranked release
                of the re-search, whatever the search pass ranked first earlier.
            release_id: The handle of the very release the person picked
                (:func:`~personalscraper.acquire.domain.release_handle` on this item's row), beside
                *release*. Only that release is taken, never another published under its name: it is
                looked for in what the trackers offer BEFORE the dedup, so a copy the dedup now ranks
                behind another is still the one added, and it keeps the hard filters and the seeders
                floor. Not offered: ``chosen_release_gone``. ``None`` matches by *release*'s name.

        Returns:
            The :class:`GrabOutcome` describing success / retryable / terminal.
        """
        media_ref = item.media_ref

        # --- Shared search→filter→rank chain ---
        # reswitch #342: exclude releases already grabbed-and-failed for this item
        # so a re-grab after a dead-swarm stall never re-picks the same release.
        result = self._search_chain(item, profile, exclude_hashes=exclude_hashes, picked=release is not None)

        # Map each exit path to the same disposition + event the inline chain
        # produced before the extraction (outcome.reason strings unchanged).
        if result.exit_path == "circuit_open":
            return self._retryable(media_ref, "circuit_open")
        if result.exit_path in ("search_api_error", "tracker_auth"):
            # A search-time auth failure keeps grab's HISTORICAL classification
            # (retryable ``search_api_error``): before the chain extraction the
            # single ``except ApiError`` swallowed TrackerAuthError here. Only
            # ``search()`` states the TERMINAL ``tracker_auth`` verdict; grab's
            # terminal auth path stays the post-search resolve/add one below.
            return self._retryable(media_ref, "search_api_error")
        if result.exit_path == "trackers_unavailable":
            return self._retryable(media_ref, "trackers_unavailable")
        if result.exit_path == "trackers_degraded":
            # A partial outage: the search did not conclude, so it is retried like the unanimous one.
            return self._retryable(media_ref, "trackers_degraded")
        if result.exit_path in ("no_candidates", "no_matching_episode", "no_matching_season"):
            return self._not_found(media_ref, result.exit_path, self._verdict_of(item, result))
        if result.exit_path == "all_filtered":
            if release is not None:
                # The release a person picked is still offered and a cost limit is what refuses it: the search
                # kept none because of the limit, so the pick is not « gone », the reason names the limit.
                if release_id is None:
                    picked = [one for one in result.offered if one.title == release]
                else:
                    assert item.id is not None  # a handle names the claimed row
                    picked = [one for one in result.offered if _handle_on(item.id, one) == release_id]
                refused_by = self._refusal_of_pick(item, profile, picked)
                if refused_by is not None:
                    return self._retryable(media_ref, refused_by)
                if picked and not self._above_held(item, [(one, 0) for one in picked])[0]:
                    return self._retryable(media_ref, CHOSEN_RELEASE_NOT_BETTER)
                if TAKEN_CAUSES & result.refusals.keys():
                    return self._retryable(media_ref, "all_filtered")  # still offered: the pick failed, it is not gone
            return self._not_found(media_ref, "all_filtered", self._verdict_of(item, result))
        if result.exit_path == "no_seeders":
            return self._retryable(media_ref, "no_seeders")

        # --- Available: proceed to the grab-only stages ---
        # The chain only reaches "available" with a non-empty ``ranked`` list, so
        # ``top`` is guaranteed present here; assert it so the invariant is
        # checked rather than implied by the exit-path chain above.
        assert result.top is not None  # "available" always carries a top
        ranked = result.ranked
        if release is None:
            top, _score = result.top
            # The walk below tries the next ones: never a film's release that says no year behind one that does.
            ranked = ranked[: result.sure] or ranked
        else:
            if release_id is not None:
                assert item.id is not None  # a handle names the claimed row
                named = [one for one in result.offered if _handle_on(item.id, one) == release_id]
            else:
                # Only the release a person named, by its exact name: any other name is a substitute.
                named = [one for one in result.offered if one.title == release]
            # Ranked by itself: the copy several trackers hold under one name is the one the ranking prefers, and
            # a named release is not lost for being, in the whole search, a copy of another name.
            _, ranked = rank_candidates(
                named,
                profile,
                media_ref,
                self._ranking,
                exclude_hashes=exclude_hashes,
                media_kind=item.kind,
                tracker_ratio_state_of=self._tracker_ratio_state_resolver,
                original_language=self._original_language_of(item),
                accepted_audio=self._accepted_audio,
                cost_limits=self._cost_limits.asked(item.kind),
                seed_time_of=self._seed_time_resolver,
            )
            # A person's pick meets the replacement's floor as the engine's own choice does (row 1012).
            ranked, not_better = self._above_held(item, ranked)
            ranked = order_by_cost(ranked, len(ranked), standing_of=self._tracker_ratio_state_resolver)
            if not_better and not ranked:
                return self._retryable(media_ref, CHOSEN_RELEASE_NOT_BETTER)
            if not ranked:
                # Still offered and refused by a cost limit is not « no longer offered »: the reason names the limit.
                return self._retryable(media_ref, self._refusal_of_pick(item, profile, named) or CHOSEN_RELEASE_GONE)
            top = ranked[0][0]

        # --- No torrent client → cannot add (search-only / dry-run). RETRYABLE. ---
        if self._torrent_client is None:
            return self._retryable(media_ref, "no_torrent_client", chosen=top)

        # --- Resolve source then add (taxonomy: §6.2 catch order) ---
        # No torrent-client category (labels[0]) — the grab tags the release
        # with its source tracker only. The provider tag is carried ATOMICALLY
        # by add(), which sets native tags inline: it round-trips to
        # (category=None, tags=[provider]), with no second add_tags call and no category forced to
        # dodge a gap, and a torrent is never added-but-untagged.
        intent_hash: str | None = None
        not_added = False
        try:
            # A fetch failure is CANDIDATE-specific, so the walk tries a few
            # ranked siblings rather than starving the item on one dead
            # release; it also attributes a tracker-wide failure to the
            # tracker that raised it (see `_resolve_walk`).
            # Transports read FRESH (never a boot snapshot): by here the
            # tracker has already run its search() in THIS grab, so a
            # login-style tracker's authed transport exists — a transient boot
            # login blip can no longer strand it for the process lifetime.
            # Under a scope (or, unscoped, a sandbox's hash) a candidate whose hash is shared gives way to the
            # next ranked one within this grab: the next pass would re-pick the
            # same top (only failed hashes are excluded), starving the item.
            # The check runs BEFORE ``on_intent``: an intent, once reserved, is
            # never rewritten, so it must name the candidate that is added.
            remaining = ranked
            while True:
                attempt = resolve_first_available(remaining, self._tracker_registry.transports(), top=top)
                if attempt.source is None:
                    break
                if _payload_tried(attempt.source, exclude_hashes):
                    refusal: str | None = "tried_hash"
                elif _ratio_held(self._torrent_client, attempt.source):
                    # RWK's torrent is never filed: taken as this request's, it would wait for ever.
                    refusal = "ratio_hash"
                elif isinstance(self._scope, TorrentScope):
                    refusal = _scope_refusal(self._torrent_client, attempt.source, self._scope)
                elif self._sandbox_categories:
                    refusal = _sandbox_refusal(self._torrent_client, attempt.source, self._sandbox_categories)
                else:
                    break
                if refusal is None:
                    break
                if refusal not in ("shared_hash", "sandbox_hash", "tried_hash", "ratio_hash"):
                    return self._retryable(media_ref, refusal, chosen=attempt.chosen)
                remaining = [pair for pair in remaining if pair[0] is not attempt.chosen]
                if not remaining:
                    if refusal == "tried_hash":
                        # Every payload in hand was tried: the verdict the ranking gives when it excludes them all.
                        return self._not_found(media_ref, "all_filtered")
                    return self._retryable(media_ref, refusal, chosen=attempt.chosen)
                top = remaining[0][0]
            if attempt.source is None:
                # Nothing resolved: conclude on the candidate the walk blames,
                # so the operator alert names the tracker that broke rather
                # than the ranked top.
                chosen = attempt.chosen
                if isinstance(attempt.error, CircuitOpenError):
                    return self._retryable(media_ref, "circuit_open", chosen=chosen)
                if isinstance(attempt.error, TrackerAuthError):
                    self._event_bus.emit(
                        TrackerAuthFailed(
                            tracker=chosen.provider,
                            http_status=attempt.error.http_status,
                            media_ref=media_ref,
                        )
                    )
                    return self._terminal(media_ref, "tracker_auth", chosen=chosen)
                # Fetch failure, or any other transport error DURING the fetch
                # (add() was never reached, so never « add_failed »).
                return self._retryable(media_ref, "fetch_failed", chosen=chosen)
            source, top = attempt.source, attempt.chosen
            # D2 — reserve the hash BEFORE handing the torrent to the client.
            # A raise here means the intent could not be persisted: the add is
            # skipped on purpose (an unrecorded add is exactly the orphan this
            # closes).
            #
            # The hash is the PAYLOAD's own, the very one the client will
            # report, never the tracker's: a tracker may publish none, or one in
            # base32, in capitals or plainly wrong (the cross-check of
            # ``resolve_source`` skips a value it cannot read). An intent and an
            # obligation under any other spelling name no torrent of the client:
            # the sweep would withdraw the row while the torrent seeds. With no
            # hash derivable the add does not run, whatever the tracker says.
            if on_intent is not None:
                try:
                    intent_hash = source.info_hash
                except ValueError:
                    log.warning("acquire.grab.hash_underivable", provider=top.provider)
                    return self._retryable(media_ref, "hash_underivable", chosen=top)
                on_intent(intent_hash, top.provider)
            # --- Apply per-torrent caps when configured (O4) ---
            limits = _build_limits(
                self._bandwidth,
                client_is_limiter=isinstance(self._torrent_client, TorrentLimiter),
            )
            if (
                limits is None
                and (self._bandwidth.per_torrent_down is not None or self._bandwidth.per_torrent_up is not None)
                and not self._limits_unsupported_warned
            ):
                self._limits_unsupported_warned = True
                log.warning(
                    "acquire.grab.limits_unsupported",
                    client_type=type(self._torrent_client).__name__,
                )
            # A sandbox's add is refused on a hash already present: the guard above proved this one free.
            scoped = isinstance(self._scope, TorrentScope)
            already_held = False if scoped else _already_held(self._torrent_client, source)
            try:
                info_hash = _add_in_scope(
                    self._torrent_client,
                    source,
                    provider=top.provider,
                    scope=self._scope,
                    limits=limits,
                )
            except (ApiError, CircuitOpenError) as exc:
                # A failed add is not a torrent that is not there: an answer lost on the way leaves it in the
                # client, seeding for a request that would take another one. The client itself says.
                landed = None if intent_hash is None else _in_client(self._torrent_client, intent_hash, self._scope)
                if landed is not True:
                    not_added = landed is False and add_refused(exc)
                    raise
                assert intent_hash is not None  # only a known hash is looked up
                log.warning("acquire.grab.add_failed_but_held", info_hash=intent_hash, error=str(exc))
                info_hash = intent_hash
        except CircuitOpenError:
            # Sibling of ApiError — MUST precede the ApiError clause.
            return replace(self._retryable(media_ref, "circuit_open", chosen=top), not_added=not_added)
        except TrackerAuthError as exc:
            # 401/403: passkey/config broken — won't self-heal by retrying now.
            # Emit the operator-routable signal (follows the
            # orchestrator's self-emit-on-failure convention; correlation_id
            # propagates via the Event base ContextVar).
            self._event_bus.emit(
                TrackerAuthFailed(
                    tracker=top.provider,
                    http_status=exc.http_status,
                    media_ref=media_ref,
                )
            )
            return replace(self._terminal(media_ref, "tracker_auth", chosen=top), not_added=not_added)
        except TorrentFetchError:
            # Download/validation failure — transient, retry next run.
            return replace(self._retryable(media_ref, "fetch_failed", chosen=top), not_added=not_added)
        except ApiError:
            # Any other add/transport failure (incl. idempotent Conflict that a
            # client surfaces as the existing hash on return, not a raise).
            return replace(self._retryable(media_ref, "add_failed", chosen=top), not_added=not_added)

        # --- Success: return the outcome; the SERVICE emits GrabSucceeded
        # AFTER a successful mark_grabbed (emit-after-persist — DESIGN §15 /
        # §11(d)). The orchestrator does NOT emit here: emitting before the
        # status write opened a double-emit window — a mark_grabbed crash left
        # the row 'searching', and stale-recovery re-grabbed (idempotent add)
        # then emitted a SECOND GrabSucceeded. By deferring the emit to follow
        # persistence, a mark_grabbed crash means NO emit happened and the
        # single re-grab emits exactly once.
        log.info(
            "acquire.grab.succeeded",
            info_hash=info_hash,
            provider=top.provider,
            kind=item.kind,
        )
        added_category, added_tags = _add_marks(self._scope, top.provider)
        return GrabOutcome(
            disposition="success",
            info_hash=info_hash,
            chosen=top,
            category=added_category,
            tags=tuple(added_tags),
            found=len(result.ranked),
            already_held=already_held,
            searched=self._verdict_of(item, result),
        )

    def _retryable(
        self,
        media_ref: MediaRef | None,
        reason: str,
        *,
        chosen: TrackerResult | None = None,
    ) -> GrabOutcome:
        """Emit ``GrabFailed`` and return a RETRYABLE outcome (DESIGN §6.2).

        Args:
            media_ref: The item's provider-ID key (carried into the event).
            reason: Machine-readable failure reason.
            chosen: The ranked top result, if one was picked before failing.

        Returns:
            A :class:`GrabOutcome` with ``disposition="retryable"``.
        """
        source_tracker = chosen.provider if chosen is not None else None
        self._event_bus.emit(GrabFailed(media_ref=media_ref, source_tracker=source_tracker, reason=reason, code=reason))
        log.warning("acquire.grab.retryable", reason=reason, source_tracker=source_tracker)
        return GrabOutcome(disposition="retryable", reason=reason, chosen=chosen, found=None)

    def _not_found(
        self,
        media_ref: MediaRef | None,
        reason: str,
        searched: SearchVerdict | None = None,
    ) -> GrabOutcome:
        """Emit ``GrabFailed`` and return a NOT-FOUND outcome (B.4).

        A clean search that found nothing usable is not an abandonment: the
        release may simply not be on the trackers yet. The service keeps the
        row ``pending`` (cadence-paced, cutoff-bounded) and the cap does not
        apply — abandoning after one 03:20 search 20 minutes post-detect was
        the released-but-never-grabbed bug.

        Args:
            media_ref: The item's provider-ID key (carried into the event).
            reason: Machine-readable reason (``no_candidates`` /
                ``no_matching_episode`` / ``all_filtered``).
            searched: What the re-search concluded, when it is what found nothing.

        Returns:
            A :class:`GrabOutcome` with ``disposition="not_found"``.
        """
        self._event_bus.emit(GrabFailed(media_ref=media_ref, source_tracker=None, reason=reason, code=reason))
        log.info("acquire.grab.not_found", reason=reason)
        return GrabOutcome(disposition="not_found", reason=reason, found=0, searched=searched)

    def _terminal(
        self,
        media_ref: MediaRef | None,
        reason: str,
        *,
        chosen: TrackerResult | None = None,
    ) -> GrabOutcome:
        """Return a TERMINAL outcome (DESIGN §6.2) — the grab cannot proceed now.

        No ``WantedAbandoned`` is emitted: the grab pass keeps the row queued
        (only the operator drops a request, 2026-12-12), and the cause already
        went out as ``TrackerAuthFailed``.

        Args:
            media_ref: The item's provider-ID key.
            reason: Machine-readable reason.
            chosen: The ranked top result, if one was picked before stopping.

        Returns:
            A :class:`GrabOutcome` with ``disposition="terminal"``.
        """
        assert media_ref is not None  # every WantedItem has a MediaRef
        log.warning("acquire.grab.terminal", reason=reason)
        return GrabOutcome(disposition="terminal", reason=reason, chosen=chosen, found=None)


__all__ = [
    "CHOSEN_RELEASE_GONE",
    "DEFAULT_ACCEPTED_AUDIO",
    "GrabOrchestrator",
    "build_glued_search_query",
    "build_search_query",
    "search_spellings",
    "GrabOutcome",
    "SearchDisposition",
    "SearchVerdict",
    "SEARCH_OUTCOMES",
    "INCONCLUSIVE_OUTCOMES",
    "filter_to_episode",
    "filter_to_movie",
    "without_shows",
    "filter_to_season",
    "rank_candidates",
    "season_year_window",
    "states_a_year",
    "sure_first",
]
