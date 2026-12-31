"""DETECT service — aired-episode / followed-film detection engine (ACQUIRE-03).

Stage A of the acquisition flow: polls the active followed set for aired
episodes, reconciles grabbed rows against the library, then decides — per
followed film and per aired episode — whether to enqueue a wanted item, skip it
(owned / duplicate), resurrect a wrongfully-abandoned row, or (for a film whose
media already landed) close it and retire the follow. The follow of a show its
provider announces ended leaves too, once held whole and shown by Plex
(:class:`EndsShows`); a show merely up to date stays.

This business logic used to live entirely in ``commands/follow.py``; unlike
``grab`` (:class:`~personalscraper.acquire.service.AcquisitionService`) and
``watch``, DETECT had no acquire engine. It is now a service (store, ownership,
metadata registry, bus, config injected) returning a per-item
:class:`DetectAction` list + a :class:`DetectSummary`, mirroring
``AcquisitionService`` / ``RunSummary``. The CLI keeps only table rendering,
run-row counts, and the redis-publisher lifecycle.

Import direction: acquire/ downward only — polls through the
``core``-agnostic metadata ``ProviderRegistry`` handed in by the composition
root, ownership through the ``core.ownership`` port, and emits acquire events on
the injected bus. Never imports triage packages.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING, Protocol, cast

from personalscraper.acquire.airing import REASON_SEASON_UNREAD, poll_catalog
from personalscraper.acquire.arriving import ArrivingRead, read_arriving
from personalscraper.acquire.domain import OPEN_WANTED_STATUSES, WantedItem, WantedKind, seasons_on_a_break
from personalscraper.acquire.events import FilmAcquired, SeasonAbsorbedEpisodes, WantedEnqueued
from personalscraper.acquire.film_release import film_release_of
from personalscraper.acquire.reconcile import owned_for, reconcile_wanted
from personalscraper.acquire.season import SeasonRecovery
from personalscraper.core.ownership import OWNERSHIP_UNKNOWN, reason_of
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import date

    from personalscraper.acquire._ports import AcquireStore, RequesterSubStore
    from personalscraper.acquire.arriving import ReadsArriving
    from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import Event, EventBus
    from personalscraper.core.identity import MediaRef
    from personalscraper.core.ownership import OwnershipChecker

log = get_logger("acquire.detect")

#: Max original-title heals per detect run (#435). The TMDB calls are
#: synchronous inside the pass, so the first run after migration 024 must not
#: stall behind one round-trip per legacy follow; the cron cadence drains the
#: backlog in waves of this size.
_ORIGINAL_TITLE_BACKFILL_CAP = 25

#: How many films have their release read from the provider per detect pass (the calls are synchronous).
_RELEASE_READ_CAP = 25

#: How long an unreleased film's release is kept before the provider is asked again: a day.
_RELEASE_REREAD_S = 24 * 3600

#: The original language stored when the provider answered with none: healed, and unknown.
_UNDETERMINED_LANGUAGE = "und"


def _healed_language(details: object) -> str:
    """Read the original language a provider's answer carries, for the follow row (row 857).

    Args:
        details: The provider's media details.

    Returns:
        The two-letter code; ``und`` when the answer carries none, so the row is healed (asked
        once) and still reads as unknown, which is not French.
    """
    language = getattr(details, "original_language", None)
    return language if isinstance(language, str) and language else _UNDETERMINED_LANGUAGE


def _attempt_rank(follow: FollowedSeries) -> tuple[bool, int]:
    """Rank a follow for the original-language back-fill: never tried first, then the longest untried.

    Args:
        follow: A follow read by ``list_active`` or ``list_requests``.

    Returns:
        ``(False, 0)`` for a follow never tried, ``(True, stamp)`` for one tried at ``stamp``.
    """
    stamp = follow.original_backfill_attempted_at
    return (stamp is not None, stamp or 0)


#: The statuses of a wanted row that count as « already wanted »: every one but ``done``. A ``done`` row
#: closed on the library's own answer (``mark_done`` is written only when the library owns the medium), so
#: once the library answers « not owned » it is history: the medium was acquired, then removed.
_DEDUP_STATUSES = frozenset(
    {"pending", "searching", "available", "grabbed", "abandoned", "absorbed", "fallback_episodes"}
)
MOVIE_DEDUP_STATUSES = _DEDUP_STATUSES
#: How long a reading shorter than the aired cache is refused: past it, the provider's shorter catalogue
#: is a correction and not a truncated answer.
_SHORTER_READING_GRACE_S = 7 * 86_400
#: The dedup statuses an episode row holds on its own account (``absorbed`` speaks for its season row).
_EPISODE_OWN_DEDUP_STATUSES = _DEDUP_STATUSES - {"absorbed"}
#: The closed statuses in which a row carried from v0 still stands (``WantedItem.carried``): « ``done`` is
#: history once the library answers not owned » holds for a row v1 closed on its own index's answer, never
#: for what v0 had ended, which the reprise carries precisely so that it is not asked again.
_CARRIED_STANDING_STATUSES = frozenset({"done", "absorbed", "fallback_episodes"})


class DetectStatus(str, Enum):
    """Top-level outcome of a detect run (drives the CLI's empty-set message)."""

    OK = "ok"
    NO_ACTIVE = "no_active"
    NO_MATCH = "no_match"


class DetectOutcome(str, Enum):
    """Per-item detect outcome — the CLI maps it to a table-cell label."""

    FILM_ACQUIRED = "film_acquired"
    #: A show its provider announces ended, held whole and shown by Plex: its follow ended (in a preview, would end;
    #: so for a film).
    SHOW_ENDED = "show_ended"
    SKIPPED_OWNED = "skipped_owned"
    SKIPPED_DUP = "skipped_dup"
    SKIPPED_COVERED = "skipped_covered"
    RESURRECTED = "resurrected"
    ENQUEUED = "enqueued"
    OWNERSHIP_UNKNOWN = "ownership_unknown"
    #: A show whose poll lost a season: read whole or not at all, it does nothing this pass.
    SKIPPED_PARTIAL = "skipped_partial"
    #: An episode a person stopped waiting for (``episode_set_aside``): neither written nor reopened.
    SKIPPED_SET_ASIDE = "skipped_set_aside"


@dataclass(frozen=True)
class DetectAction:
    """One detect decision, carrying the data the CLI renders as a table row.

    Attributes:
        kind: ``"movie"`` or ``"episode"`` (selects the column layout).
        title: Series/film title (column 1), its id's for one followed without a title.
        season: Season number, or ``None`` for a film row.
        episode: Episode number, or ``None`` for a film row.
        air_date: ISO air-date string, or ``None`` for a film row.
        episode_title: Episode title, or ``None`` for a film row.
        outcome: The decision — the CLI maps ``outcome`` (+ dry-run) to the
            exact rich-markup label used before the extraction.
        unread_seasons: The seasons a ``SKIPPED_PARTIAL`` show lost, empty for every other outcome.
        media_ref: The ids of the medium whose follow the pass ended, ``None`` for every other outcome.
    """

    kind: str
    title: str
    season: int | None
    episode: int | None
    air_date: str | None
    episode_title: str | None
    outcome: DetectOutcome
    unread_seasons: tuple[int, ...] = ()
    media_ref: MediaRef | None = None


@dataclass(frozen=True)
class DetectSummary:
    """Counts of one detect run (feeds the run row + CLI summary line).

    Attributes:
        enqueued: Wanted items newly enqueued (films + episodes). A season's row is not one: its episodes are
            counted each, and a pack that stands for them is no further medium.
        skipped_owned: Items skipped because the library owns them (includes
            retired films).
        skipped_dup: Items skipped because a live wanted row already exists.
        skipped_covered: Episodes not enqueued because an open season wanted
            covers their season (SR3) — counted, never written.
        resurrected: Abandoned film or episode rows of an active follow re-opened to pending (a season's row is
            not counted, as in :attr:`enqueued`).
        closed_owned: Grabbed rows closed ``done`` by the pre-pass reconcile.
        ownership_unknown: Items left untouched because the library could not say whether it owns
            them (its index cannot be read): nothing enqueued, resurrected, closed or absorbed.
        ownership_unknown_reason: Why the library could not answer (``OwnershipUnknown.reason``), the first
            met; empty when it always answered.
        skipped_partial: Shows withheld this pass because a season of their poll was unread. Not an
            item: it is not part of :attr:`detected`.
        skipped_set_aside: Episodes left alone because a person stopped waiting for them: no row written
            nor reopened until « Reprendre » lifts the mark.
        opened: The film and episode rows this run opened or reopened; empty for a dry run. The run's row keeps
            them, so what the search and grab passes do with them later can be told of this detection; an episode
            its season absorbed is read from the season's row.
        fresh: The rows that ask for nothing but what this run detected: :attr:`opened`, and the rows of the
            seasons it opened whose every episode is among them. A season the library holds in part, or that
            stands for an episode another run had already asked for, is left out: a check searches and grabs
            the fresh rows alone, and that season waits for the scheduled search like any older request.
    """

    enqueued: int = 0
    skipped_owned: int = 0
    skipped_dup: int = 0
    skipped_covered: int = 0
    resurrected: int = 0
    closed_owned: int = 0
    ownership_unknown: int = 0
    ownership_unknown_reason: str = ""
    skipped_partial: int = 0
    skipped_set_aside: int = 0
    opened: tuple[int, ...] = ()
    fresh: tuple[int, ...] = ()

    @property
    def detected(self) -> int:
        """Total items considered (enqueued + owned + dup + covered + resurrected + unknown + set aside)."""
        return (
            self.enqueued
            + self.skipped_owned
            + self.skipped_dup
            + self.skipped_covered
            + self.resurrected
            + self.ownership_unknown
            + self.skipped_set_aside
        )


@dataclass(frozen=True)
class DetectResult:
    """Full result of a detect run: status + per-item actions + counts."""

    status: DetectStatus
    actions: list[DetectAction]
    summary: DetectSummary


@dataclass
class _Asked:
    """What the original-title heal asked TMDB in one pass.

    Attributes:
        calls: How many follows TMDB was asked about, answered or failed.
        films: The ids of the film follows among them.
    """

    calls: int = 0
    films: set[int] = field(default_factory=set)


class FilmJourneys(Protocol):
    """What the journeys say of a followed film (``app/tunnels/film_ending.py``); a question unread raises."""

    def on_their_way(self, film: FollowedSeries) -> bool:
        """Say whether an open journey still carries a film to its Plex check.

        Args:
            film: The film's follow.

        Returns:
            Whether one does.
        """
        ...

    def filed_at(self, film: FollowedSeries) -> int | None:
        """Say when a journey last filed a film into the library.

        Args:
            film: The film's follow.

        Returns:
            Epoch seconds; ``None`` when none did.
        """
        ...

    def answered_by(self, film: FollowedSeries) -> str | None:
        """Name the other film a film's request brought, corrected or identified since.

        Args:
            film: The film's follow.

        Returns:
            Its title; ``None`` when what was filed last is the film asked for.
        """
        ...


class EndsShows(Protocol):
    """What ends the follow of a show that is over (``app/tunnels/show_ending.py``)."""

    def end(
        self,
        store: AcquireStore,
        show: FollowedSeries,
        bus: EventBus,
        *,
        today: date,
        now: int,
        polled: SeriesCatalog | None = None,
    ) -> bool:
        """Remove a show's follow when the show is over, held whole and shown by Plex; it never raises.

        Args:
            store: The open acquire store.
            show: The show's follow.
            bus: Where its removal is announced.
            today: The reference date.
            now: The instant, epoch seconds.
            polled: What the provider answered in this pass.

        Returns:
            Whether the follow ended.
        """
        ...

    def would_end(self, store: AcquireStore, show: FollowedSeries, *, today: date, polled: SeriesCatalog) -> bool:
        """Say whether a detection would end a show's follow, writing nothing; it never raises.

        Args:
            store: The open acquire store.
            show: The show's follow.
            today: The reference date.
            polled: What the provider answered in this pass.

        Returns:
            Whether the follow would end.
        """
        ...


def filed_since_asked(journeys: FilmJourneys, requesters: RequesterSubStore, film: FollowedSeries) -> bool:
    """Whether a journey filed a film since its follow was asked: what it asked was done.

    THE ONE RULE of a film that is not asked again once deleted: the detection obeys it, and a follow says it
    before the deletion. A follow removed then taken again is asked from that day.

    Args:
        journeys: What the journeys say of a film.
        requesters: Who asked for a follow, and since when.
        film: The film's follow.

    Returns:
        Whether one did.

    Raises:
        Exception: The journeys cannot be read.
    """
    if film.id is None or (filed_at := journeys.filed_at(film)) is None:
        return False
    # The first of its requesters: a follow taken again has only those of its return.
    asks = requesters.list_for(film.id)
    return filed_at >= max([film.added_at, *(ask.since for ask in asks[:1])])


class DetectService:
    """Detect aired episodes / followed films and enqueue them as wanted items.

    Mirrors :class:`~personalscraper.acquire.service.AcquisitionService`: the
    store, ownership port, metadata registry, event bus, and config are injected
    once; :meth:`run` performs one detection pass and returns a structured
    result the CLI renders. A provider poll is fail-soft (a failure is logged and
    treated as "no episodes"). An ownership check that cannot answer raises
    ``OwnershipUnknown``: that medium is left untouched and reported, never read as
    "not owned", and the run goes on with the next one.
    """

    def __init__(
        self,
        *,
        store: AcquireStore,
        ownership: OwnershipChecker,
        registry: ProviderRegistry,
        event_bus: EventBus,
        config: Config,
        journeys: FilmJourneys | None = None,
        ended_shows: EndsShows | None = None,
        on_its_way: ReadsArriving | None = None,
    ) -> None:
        """Store the injected collaborators.

        Args:
            store: The acquire store (single-writer discipline via its sub-stores).
            ownership: The library ownership port (RP6).
            registry: The metadata provider registry ``poll_known`` polls.
            event_bus: The bus on which ``WantedEnqueued`` / ``FilmAcquired`` fire.
            config: The validated config (read for the cadence default).
            journeys: What the journeys say of a film: one on its way to its Plex check keeps its follow to
                that journey's end, and one filed then deleted is not asked again. ``None`` for a caller that
                knows no journey.
            ended_shows: Ends the follow of a show that is over; ``None`` ends no show's.
            on_its_way: Reads what comes already, a torrent added by hand included: no request is opened for it.
                ``None`` for a caller that knows no journey.
        """
        self._on_its_way = on_its_way
        self._ended_shows = ended_shows
        self._journeys = journeys
        self._store = store
        self._ownership = ownership
        self._registry = registry
        self._event_bus = event_bus
        self._config = config
        self._season_recovery = SeasonRecovery(store)

    def run(
        self,
        *,
        series: str | None,
        dry_run: bool,
        today: date,
        now: int,
        followed_ids: frozenset[int] | None = None,
    ) -> DetectResult:
        """Run one detect pass over the active followed set.

        Args:
            series: Optional filter — an integer ``followed_id`` or a
                case-insensitive title substring.
            dry_run: When ``True`` no writes or events happen; the returned
                actions still reflect what would occur.
            today: The reference date for the airing poll.
            now: Unix-epoch timestamp stamped on new/resurrected rows.
            followed_ids: The only follows the pass looks at (an account's own); ``None`` for every one.

        Returns:
            A :class:`DetectResult` — ``NO_ACTIVE`` / ``NO_MATCH`` (empty
            actions) or ``OK`` with the per-item actions and counts.
        """
        active = self._store.follow.list_active()
        # A one-off request (DESIGN O-2 A) is polled for its aired cache and series status and
        # never enqueued: it is no follow, and its season wanted row is its whole work.
        requests = self._store.follow.list_requests()
        if followed_ids is not None:
            active = [s for s in active if s.id in followed_ids]
            requests = [s for s in requests if s.id in followed_ids]
        if not active and not requests:
            return DetectResult(DetectStatus.NO_ACTIVE, [], DetectSummary())

        if series is not None:
            try:
                filter_id = int(series)
                active = [s for s in active if s.id == filter_id]
                requests = [s for s in requests if s.id == filter_id]
            except ValueError:
                active = [s for s in active if series.lower() in s.shown_title.lower()]
                requests = [s for s in requests if series.lower() in s.shown_title.lower()]
            if not active and not requests:
                return DetectResult(DetectStatus.NO_MATCH, [], DetectSummary())

        # §5 films produce ONE WantedItem(kind='movie') with no airing poll; a
        # movie follow has no episode schedule and would be silently skipped by
        # the poller, so split the set.
        movie_follows = [s for s in active if s.kind == "movie"]
        show_follows = [s for s in active if s.kind != "movie"]
        by_ref = {s.media_ref: s for s in show_follows}
        # A request of a medium a follow already holds adds nothing to the poll: the follow's
        # own pass covers it.
        request_by_ref = {s.media_ref: s for s in requests if s.kind != "movie" and s.media_ref not in by_ref}

        # ONE poll per series (episode-states D1 + ACC-04): the catalogue poll
        # returns every known-date episode, futures included, plus the series'
        # production status — the same single provider poll, nothing added.
        catalogs = self._poll([*show_follows, *request_by_ref.values()], today=today)
        # A show whose poll lost a season is read whole or not at all: it feeds neither the cache, nor
        # the enqueue, nor the season mint this pass, and is read again at the next.
        partial = {c.media_ref: c for c in catalogs if not c.complete}
        # The seasons a provider lists an undated episode of, and those it leaves unfinished (row 706).
        undated = {c.media_ref: c.undated_seasons for c in catalogs if c.undated_seasons}
        on_a_break = {c.media_ref: seasons_on_a_break(c.undated_seasons, c.series_status) for c in catalogs}
        known = [
            ep
            for catalog in catalogs
            for ep in catalog.episodes
            if ep.media_ref not in request_by_ref and ep.media_ref not in partial
        ]
        request_known = [
            ep
            for catalog in catalogs
            for ep in catalog.episodes
            if ep.media_ref in request_by_ref and ep.media_ref not in partial
        ]
        if not dry_run:
            # The cache stores EVERY known episode — the future ones are what the
            # completeness matrix reads as ``announced``.
            self._persist_aired_cache(known, by_ref, now=now, today=today, undated=undated)
            self._persist_aired_cache(request_known, request_by_ref, now=now, today=today, undated=undated)
            self._persist_series_status(catalogs)

        closed_owned = 0
        if not dry_run:
            # P0-B.3 — reconcile grabbed rows against the library BEFORE the
            # enqueue pass (detect has no torrent client, so the vanished-torrent
            # requeue — like the download-event emission — is left to the grab cron).
            try:
                sweep = reconcile_wanted(self._store, self._ownership, client_items=None, event_bus=self._event_bus)
                closed_owned = sweep.closed_owned
            except Exception as exc:  # noqa: BLE001 — reconciliation must never abort detect
                log.warning("acquire.detect.reconcile_failed", error=str(exc))

        if not dry_run:
            # #435 — heal follows created before migration 024 (or whose add
            # path could not reach a provider): resolve the original title the
            # identity filter (movies) and the original-title retry query
            # (movies AND shows) need. Fail-soft and one-shot per row — a
            # persisted value is non-NULL and is never refetched. A one-off request is healed
            # too: its season row is searched, and with no original language its untagged
            # releases would be refused for ever (row 857).
            asked = self._backfill_original_titles([*active, *requests], now=now)
            # Row 813 — a film's release date, read for the rows that never had it and again, a day
            # apart, for a film still ahead of its release (a date moves).
            # ONE PROVIDER BUDGET PER PASS: the heal above and this read share the cap, so a pass
            # never asks the provider more than it did before the release was read. A film the heal
            # just asked about is not asked a second time: its answer kept the release too, and a
            # failed call is retried at a next pass.
            self._read_film_releases(
                [s for s in active if s.kind == "movie" and s.id not in asked.films],
                now=now,
                today=today,
                places=max(0, min(_RELEASE_READ_CAP, _ORIGINAL_TITLE_BACKFILL_CAP - asked.calls)),
            )

        actions: list[DetectAction] = []
        counts = _MutableCounts()
        for ref, catalog in partial.items():
            fs = by_ref.get(ref) or request_by_ref[ref]
            log.warning(
                "acquire.detect.show_withheld",
                reason=REASON_SEASON_UNREAD,
                title=fs.shown_title,
                unread_seasons=list(catalog.unread_seasons),
            )
            actions.append(
                DetectAction(
                    kind="show",
                    title=fs.shown_title,
                    season=None,
                    episode=None,
                    air_date=None,
                    episode_title=None,
                    outcome=DetectOutcome.SKIPPED_PARTIAL,
                    unread_seasons=catalog.unread_seasons,
                )
            )
        for mf in movie_follows:
            self._detect_movie(mf, actions, counts, dry_run=dry_run, now=now)
        by_show: dict[MediaRef, list[AiredEpisode]] = {}
        for ep in known:
            by_show.setdefault(ep.media_ref, []).append(ep)
        for episodes in by_show.values():
            self._detect_show(
                episodes, by_ref, actions, counts, dry_run=dry_run, now=now, today=today, on_a_break=on_a_break
            )
        if self._ended_shows is not None:
            # AFTER THE SHOWS WERE DETECTED: an episode this pass has just asked for keeps its show.
            for catalog in catalogs:
                show = by_ref.get(catalog.media_ref)
                if show is None:
                    continue
                if (
                    self._ended_shows.would_end(self._store, show, today=today, polled=catalog)
                    if dry_run
                    else self._ended_shows.end(self._store, show, self._event_bus, today=today, now=now, polled=catalog)
                ):
                    ended = DetectAction("show", show.shown_title, None, None, None, None, DetectOutcome.SHOW_ENDED)
                    actions.append(replace(ended, media_ref=show.media_ref))

        summary = DetectSummary(
            enqueued=counts.enqueued,
            skipped_owned=counts.skipped_owned,
            skipped_dup=counts.skipped_dup,
            skipped_covered=counts.skipped_covered,
            resurrected=counts.resurrected,
            closed_owned=closed_owned,
            ownership_unknown=counts.ownership_unknown,
            ownership_unknown_reason=counts.ownership_unknown_reason,
            skipped_partial=len(partial),
            skipped_set_aside=counts.skipped_set_aside,
            opened=() if dry_run else tuple(counts.opened),
            fresh=() if dry_run else (*counts.opened, *counts.whole_seasons),
        )
        return DetectResult(DetectStatus.OK, actions, summary)

    def _detect_show(
        self,
        episodes: list[AiredEpisode],
        by_ref: dict[MediaRef, FollowedSeries],
        actions: list[DetectAction],
        counts: _MutableCounts,
        *,
        dry_run: bool,
        now: int,
        today: date,
        on_a_break: Mapping[MediaRef, frozenset[int]],
    ) -> None:
        """Decide one show's episodes, then its seasons, and write both as ONE unit.

        The season pass absorbs what the episode pass has just opened. Committed row by row, a long show stood
        in the queue with every episode of its finished seasons, then with its seasons beside them, until the
        absorption was written: a reader of the queue sees the show as it was, or as the pass leaves it. The
        library is read before the writer lock is taken, and the events leave after the commit, so a screen
        that hears one reads what it says.

        Args:
            episodes: Every known-date episode of the show, futures included.
            by_ref: Followed-series lookup by MediaRef.
            actions: Output list (mutated).
            counts: Running counters (mutated).
            dry_run: When True, no writes or events happen.
            now: Unix epoch seconds.
            today: The reference date.
            on_a_break: The seasons of each show that still await an episode with no date.
        """
        # THE INVARIANT (episode-states D1): a future episode is cached but is NOT searchable on trackers, so it
        # never enters the enqueue pass: it can never become a ``wanted`` row. The <= today filter is applied
        # HERE, in memory, over the single ``poll_known`` result (no re-poll).
        aired = [ep for ep in episodes if ep.aired(today)]
        # Read before the writer lock is taken, as the library is.
        counts.arriving = read_arriving(self._store, self._on_its_way, self._ownership)
        counts.held = {(ep.season, ep.episode): self._held_answer(ep) for ep in aired}
        counts.said = []
        with nullcontext() if dry_run else self._store.transaction():
            for ep in aired:
                self._detect_episode(ep, by_ref, actions, counts, dry_run=dry_run, now=now)
            # The UNFILTERED list on purpose (review F2): the season gate needs to SEE announced future episodes
            # to refuse a mid-season mint.
            self._detect_seasons(
                episodes, by_ref, actions, counts, dry_run=dry_run, now=now, today=today, on_a_break=on_a_break
            )
        for event in counts.said:
            self._event_bus.emit(event)

    def _held_answer(self, ep: AiredEpisode) -> bool | Exception:
        """Read whether the library holds an episode; its failure to answer is an answer too.

        Args:
            ep: The episode.

        Returns:
            Whether it is held, or what the ownership port raised.
        """
        try:
            return self._ownership.owns(ep.media_ref, kind="episode", season=ep.season, episode=ep.episode)
        except Exception as exc:  # noqa: BLE001 — kept, and raised where the answer is asked
            return exc

    def _keep_opened_season(
        self, season_id: int, followed_id: int, season: int, eps: list[AiredEpisode], counts: _MutableCounts
    ) -> None:
        """Keep a season row this run opened among the fresh ones, when its pack brings only what the run opened.

        A pack brings every episode of its season: one the library holds, one already waiting or taken under a row
        this run did not open, would come with it.

        Args:
            season_id: The season's row.
            followed_id: Its follow.
            season: Its number.
            eps: Every episode of the season, all aired.
            counts: Running counters (mutated).
        """
        mine = set(counts.opened)
        rows = [
            one for one in self._store.wanted.list_for_followed(followed_id, kind="episode") if one.season == season
        ]
        opened = {one.episode for one in rows if one.id in mine}
        # A row still open for an episode the catalogue no longer lists is an older request too.
        older = any(one.status in OPEN_WANTED_STATUSES and one.id not in mine for one in rows)
        if older or not {ep.episode for ep in eps} <= opened:
            log.info("acquire.detect.season_covers_more", season_wanted_id=season_id, season=season)
            return
        counts.whole_seasons.append(season_id)

    def _poll(self, show_follows: list[FollowedSeries], *, today: date) -> list[SeriesCatalog]:
        """Poll every active show's catalogue (fail-soft → empty).

        Uses ``poll_catalog`` (futures included, production status carried) so
        the cache learns announced episodes AND the card can tell « À jour » from
        « Terminé »; the caller applies the ``air_date <= today`` filter before
        the enqueue pass so a future never becomes a ``wanted`` row.
        """
        if not show_follows:
            return []
        try:
            return poll_catalog(show_follows, self._registry, today=today)
        except Exception as exc:  # noqa: BLE001 — defensive; poll_catalog is already fail-soft per series
            log.warning("acquire.detect.poll_failed", error=str(exc))
            return []

    def _persist_series_status(self, catalogs: list[SeriesCatalog]) -> None:
        """Record each polled series' production status (best-effort).

        Only a NAMED status is written. A provider that returns none leaves the
        stored value alone rather than overwriting it with ``NULL``: the card
        reads ``NULL`` as « not known to have ended », so blanking a known
        « Ended » on one silent poll would silently demote « Terminé » back to
        « À jour ». A series the poll never reached is simply absent from
        ``catalogs`` and is not touched either.
        """
        for catalog in catalogs:
            if catalog.followed_id is None or catalog.series_status is None:
                continue
            try:
                self._store.follow.set_series_status(catalog.followed_id, catalog.series_status)
            except Exception as exc:  # noqa: BLE001 — a status is never worth aborting detect
                log.warning(
                    "acquire.detect.series_status_write_failed",
                    followed_id=catalog.followed_id,
                    error=str(exc),
                )

    def _year_owed(self, followed_id: int, details: object) -> int | None:
        """Read from a provider's answer the year a follow lacks.

        A film's is the identity filter's discriminator (row 851); a show's tells two shows of one name apart on
        its card. The row is read whole: the active listing omits the year.

        Args:
            followed_id: The follow's id.
            details: The provider's answer for the medium.

        Returns:
            The year to store, or ``None`` when the row holds one or the answer names none.
        """
        row = self._store.follow.get(followed_id)
        year = getattr(details, "year", None)
        return year if row is not None and row.year is None and isinstance(year, int) else None

    def _backfill_original_titles(self, follows: list[FollowedSeries], *, now: int) -> _Asked:
        """Resolve + persist the missing original title of follows (#435).

        A media followed under its localized display title is commonly released
        under its ORIGINAL title; the movie identity filter matches against
        both, and the search chain retries a fruitless display-title query in
        the original language for movies AND shows. TMDB carries the original
        title for both kinds and is queried with its OWN id only (strict
        provider separation: ``get_movie`` for a movie follow, ``get_tv`` —
        whose parser maps ``original_name`` — for a show) — a follow with no
        ``tmdb_id`` is left alone.

        Best-effort, ``_persist_series_status`` pattern: a provider outage, a
        malformed payload, or a write failure logs a WARNING and never aborts
        detect. Any SUCCESSFUL provider answer persists a non-NULL value — the
        display title itself when the record carries no usable original title —
        so a row is fetched at most once after TMDB has answered for it; only
        a failed call (outage, 404) leaves it NULL for the next run to retry.
        At most :data:`_ORIGINAL_TITLE_BACKFILL_CAP` rows are healed per run
        (the calls are synchronous inside detect — an unbounded first run after
        migration 024 would stall the pass behind N provider round-trips); the
        cron cadence heals the backlog in waves. The rows to heal are taken least recently
        attempted first (row 950): the ones never tried, then the one tried longest ago, ties
        in id order. Every attempt stamps its row before the provider is asked, answered or
        failed, so a row that fails for good goes to the back of the line instead of holding a
        place of the cap at every pass.
        Scope note: the heal covers the follows and the one-off requests THIS
        run detects — an ``--series``-filtered or dry-run invocation heals accordingly less, and
        a paused follow heals on its first detect after reactivation (always
        before that same run's enqueue pass).

        A show keyed on TVDB alone heals through TVDB instead (One Punch Man,
        2026-09-29): the web add-by-search stored the TVDB card's ``name``, which
        is in the ORIGINAL language (« ワンパンマン »), so every search ran in
        Japanese and the season guard dropped the real « One.Punch.Man » packs.
        See :meth:`_heal_tvdb_only_show`.

        A film's answer carries its release too (row 813): it is kept from the same call, so the
        release read of this pass does not ask the provider again for the same film.

        Returns:
            What TMDB was asked in this pass, answered or failed.
        """
        asked = _Asked()
        # A row heals its original title and, with the same answer, its original language (row 857):
        # one missing is enough to ask the provider.
        unhealed = [
            mf for mf in follows if (mf.original_title is None or mf.original_language is None) and mf.id is not None
        ]
        # Least recently attempted first (row 950): the sort is stable, so the ties keep the id order.
        unhealed.sort(key=_attempt_rank)
        tvdb_only = [
            mf
            for mf in unhealed
            if mf.kind == "show" and mf.media_ref.tmdb_id is None and mf.media_ref.tvdb_id is not None
        ]
        for mf in tvdb_only[:_ORIGINAL_TITLE_BACKFILL_CAP]:
            self._stamp_backfill_attempt(mf, now)
            self._heal_tvdb_only_show(mf)
        unhealed = [mf for mf in unhealed if mf.media_ref.tmdb_id is not None]
        if not unhealed:
            return asked
        try:
            tmdb = cast("TMDBClient", self._registry.get("tmdb"))
        except Exception:  # noqa: BLE001 — no TMDB in the chain: nothing to heal with
            # WARNING, not debug: with no TMDB registered the cross-language
            # identity fix silently never heals a single row — the operator
            # must be able to see WHY from the default log level.
            log.warning("acquire.detect.original_title_no_tmdb", unhealed=len(unhealed))
            return asked
        if len(unhealed) > _ORIGINAL_TITLE_BACKFILL_CAP:
            log.info(
                "acquire.detect.original_title_backfill_capped",
                unhealed=len(unhealed),
                cap=_ORIGINAL_TITLE_BACKFILL_CAP,
            )
            unhealed = unhealed[:_ORIGINAL_TITLE_BACKFILL_CAP]
        for mf in unhealed:
            self._stamp_backfill_attempt(mf, now)
            asked.calls += 1
            if mf.kind == "movie" and mf.id is not None:
                asked.films.add(mf.id)
            try:
                assert mf.media_ref.tmdb_id is not None  # filtered above
                method = tmdb.get_movie if mf.kind == "movie" else tmdb.get_tv
                details = method(mf.media_ref.tmdb_id)
                if mf.kind == "movie" and mf.id is not None:
                    self._keep_film_release(mf.id, details, now=now)
                original = getattr(details, "original_title", None)
                if mf.original_title is not None:
                    original = None  # healed already: COALESCE keeps it
                elif not (isinstance(original, str) and original.strip()):
                    # A successful answer with no usable original title heals
                    # with the display title (VERBATIM rule): staying NULL
                    # would refetch this row on every detect run forever.
                    original = mf.title
                assert mf.id is not None  # filtered above; narrows for mypy
                language = _healed_language(details)
                self._store.follow.merge_metadata(
                    mf.id,
                    poster_url=None,
                    overview=None,
                    year=self._year_owed(mf.id, details),
                    original_title=original,
                    original_language=language,
                )
                log.info(
                    "acquire.detect.original_title_backfilled",
                    followed_id=mf.id,
                    title=mf.shown_title,
                    original_title=original,
                    original_language=language,
                )
            except Exception as exc:  # noqa: BLE001 — a nicety is never worth aborting detect
                log.warning(
                    "acquire.detect.original_title_backfill_failed",
                    followed_id=mf.id,
                    title=mf.shown_title,
                    error=str(exc),
                )
        return asked

    def _keep_film_release(self, followed_id: int, details: object, *, now: int) -> None:
        """Keep the release a film's provider answer carries (row 813).

        Args:
            followed_id: The film follow.
            details: The provider's answer for the film.
            now: The run's Unix epoch seconds.
        """
        release = film_release_of(details)
        self._store.follow.set_release(
            followed_id, release_date=release.release_date, unreleased=release.unreleased, read_at=now
        )
        log.info(
            "acquire.detect.film_release_read",
            followed_id=followed_id,
            release_date=release.release_date,
            unreleased=release.unreleased,
        )

    def _read_film_releases(self, films: list[FollowedSeries], *, now: int, today: date, places: int) -> None:
        """Read from the provider the release of the films that need it, and keep it (row 813).

        A film needs it when its release was never read, or when it is still unreleased (a date ahead,
        or announced with no date) and the last answer is older than :data:`_RELEASE_REREAD_S`. TMDB is
        asked with the film's own TMDB id; a film with none is left as it is. Best-effort like the other
        heals: a provider that fails logs a WARNING, the row keeps what it had and is asked again at a
        next pass. At most *places* films are read per pass, the never-read first, then the longest
        unread. The places are what the original-title heal left of the pass's provider budget: while a
        backlog of unhealed rows fills it, the releases wait (a film's release is read at its follow
        too, so a new follow does not depend on this pass).

        Args:
            films: The active film follows of this pass.
            now: The run's Unix epoch seconds.
            today: The reference day.
            places: How many films this pass may ask the provider about.
        """
        if places <= 0:
            return
        due: list[tuple[int, FollowedSeries]] = []
        for mf in films:
            if mf.id is None or mf.media_ref.tmdb_id is None:
                continue
            card = self._store.follow.card(mf.id)
            if card is None:
                continue
            if card.release_read_at is None:
                due.append((0, mf))
            elif card.unreleased and now - card.release_read_at >= _RELEASE_REREAD_S:
                due.append((card.release_read_at, mf))
        if not due:
            return
        due.sort(key=lambda one: one[0])
        try:
            tmdb = cast("TMDBClient", self._registry.get("tmdb"))
        except Exception:  # noqa: BLE001 — no TMDB in the chain: nothing to read the date from
            log.warning("acquire.detect.film_release_no_tmdb", unread=len(due))
            return
        for _, mf in due[:places]:
            assert mf.id is not None and mf.media_ref.tmdb_id is not None  # filtered above
            try:
                details = tmdb.get_movie(mf.media_ref.tmdb_id)
                self._keep_film_release(mf.id, details, now=now)
            except Exception as exc:  # noqa: BLE001 — a date is never worth aborting detect
                log.warning("acquire.detect.film_release_read_failed", followed_id=mf.id, error=str(exc))

    def _stamp_backfill_attempt(self, mf: FollowedSeries, now: int) -> None:
        """Record that the back-fill is about to ask a provider for a follow (row 950).

        Written BEFORE the call, so an answer, a failure and a crash all count as an attempt.
        Best-effort like the heal itself: a write failure logs a WARNING and the heal goes on.

        Args:
            mf: The follow about to be healed; its ``id`` is set (filtered by the caller).
            now: The run's Unix epoch seconds.
        """
        assert mf.id is not None  # filtered by the caller
        try:
            self._store.follow.mark_original_backfill_attempt(mf.id, at=now)
        except Exception as exc:  # noqa: BLE001 — a stamp is never worth aborting detect
            log.warning("acquire.detect.original_backfill_stamp_failed", followed_id=mf.id, error=str(exc))

    def _heal_tvdb_only_show(self, mf: FollowedSeries) -> None:
        """Give a TVDB-only show its configured-language title, keeping the stored one.

        TVDB's by-id details come back in the configured language. When that
        name differs from the stored title, the stored one (the search card's
        original-language ``name``) becomes ``original_title`` and the localized
        name becomes the title: the first query then uses the name releases
        carry, the original-title retry keeps the other, and the season and
        episode identity guards accept both. When the names agree, only
        ``original_title`` is written (VERBATIM rule: non-NULL means healed).
        The add screen now posts the TRANSLATED title, so the stored one may be
        the localized name already: ``original_title`` is then TVDB's default
        name (``MediaDetails.default_title``) when it differs, so the retry
        and the guards still know the name releases may carry.
        Fail-soft like every heal here: a failure logs and leaves the row NULL
        for the next run.

        Args:
            mf: An active show follow with a ``tvdb_id``, no ``tmdb_id`` and a
                NULL ``original_title`` or ``original_language``. The same answer
                heals the original language (row 857); a show whose title is healed
                already keeps its titles.
        """
        assert mf.id is not None and mf.media_ref.tvdb_id is not None  # filtered by the caller
        try:
            details = cast("TVDBClient", self._registry.get("tvdb")).get_tv(mf.media_ref.tvdb_id)
            language = _healed_language(details)
            self._store.follow.merge_metadata(
                mf.id,
                poster_url=None,
                overview=None,
                year=self._year_owed(mf.id, details),
                original_language=language,
            )
            if mf.original_title is not None:
                log.info("acquire.detect.original_language_healed", followed_id=mf.id, original_language=language)
                return
            localized = getattr(details, "title", None)
            if not (isinstance(localized, str) and localized.strip() and localized != mf.title):
                localized = mf.title
            # The name releases may carry: TVDB's default name when the stored title is already the
            # localized one (the add screen posts it translated), else the stored title, as before.
            default = getattr(details, "default_title", "")
            original = default if isinstance(default, str) and default.strip() and default != localized else mf.title
            if localized != mf.title:
                self._store.follow.set_titles(mf.id, title=localized, original_title=original)
            else:
                self._store.follow.merge_metadata(
                    mf.id, poster_url=None, overview=None, year=None, original_title=original
                )
            log.info(
                "acquire.detect.tvdb_title_healed",
                followed_id=mf.id,
                title=localized,
                original_title=original,
            )
        except Exception as exc:  # noqa: BLE001 — a nicety is never worth aborting detect
            log.warning(
                "acquire.detect.tvdb_title_heal_failed",
                followed_id=mf.id,
                title=mf.shown_title,
                error=str(exc),
            )

    def _persist_aired_cache(
        self,
        aired: list[AiredEpisode],
        by_ref: dict[MediaRef, FollowedSeries],
        *,
        now: int,
        today: date,
        undated: Mapping[MediaRef, tuple[int, ...]] | None = None,
    ) -> None:
        """P0-B.1 — persist the polled aired catalog per followed series (best-effort).

        Skipped for a series whose poll came back empty: an outage or an empty
        catalog must never wipe a previously good cache.

        Args:
            aired: Every episode the poll returned, futures included.
            by_ref: The polled series by media reference.
            now: Unix epoch seconds.
            today: The pass's day (what « aired » is judged against).
            undated: The seasons of each show with an undated episode, written with its catalogue.
        """
        aired_by_id: dict[int, list[tuple[int, int, str | None, str]]] = {}
        undated_by_id: dict[int, tuple[int, ...]] = {}
        for ep in aired:
            fs = by_ref.get(ep.media_ref)
            if fs is not None and fs.id is not None:
                aired_by_id.setdefault(fs.id, []).append((ep.season, ep.episode, ep.title or None, ep.said_date or ""))
                undated_by_id[fs.id] = (undated or {}).get(ep.media_ref, ())
        for fid, episodes in aired_by_id.items():
            try:
                if self._shorter_reading_kept(fid, episodes, now=now, today=today):
                    continue
                self._store.aired.replace_for_followed(fid, episodes, now=now, undated_seasons=undated_by_id[fid])
            except Exception as exc:  # noqa: BLE001 — cache is best-effort enrichment
                log.warning("acquire.detect.aired_cache_failed", followed_id=fid, error=str(exc))

    def _shorter_reading_kept(
        self, followed_id: int, episodes: list[tuple[int, int, str | None, str]], *, now: int, today: date
    ) -> bool:
        """Say whether a reading holds fewer aired episodes than the cache, which then stays as it is.

        Only episodes aired by ``today`` are counted: an announced episode a provider withdraws or
        un-dates is a correction, not a truncation, and must not hold back the rest of the reading.

        Every season answered, yet with fewer aired episodes than the last reading: a provider that
        truncates an answer raises nothing, and replacing the cache whole by it makes the season
        fallback and the completeness read a season that lost its episodes. The cache is kept and
        the reading logged. A real correction is believed in the end: a cache that no reading has
        matched for :data:`_SHORTER_READING_GRACE_S` gives way (every replacement re-stamps it).

        Args:
            followed_id: The follow's rowid.
            episodes: The reading, ``(season, episode, title, air_date)`` tuples.
            now: Unix epoch seconds.
            today: The pass's day.

        Returns:
            ``True`` when the cache is kept and nothing must be written this pass.
        """
        day = today.isoformat()  # ISO dates order as text
        # A SHOW THAT RUNS AGAIN loses the undated episodes it was given while it was over: that is no truncation.
        undated = any(not air_date for *_, air_date in episodes)
        cached = [
            row
            for row in self._store.aired.list_for_followed(followed_id)
            if row.air_date <= day and (undated or row.air_date)
        ]
        read = len({(season, episode) for season, episode, _title, air_date in episodes if air_date <= day})
        if read >= len(cached):
            return False
        if now - max(row.updated_at for row in cached) >= _SHORTER_READING_GRACE_S:
            log.warning(
                "acquire.detect.aired_cache_shorter_reading_taken",
                followed_id=followed_id,
                cached=len(cached),
                read=read,
            )
            return False
        log.warning(
            "acquire.detect.aired_cache_shorter_reading_kept", followed_id=followed_id, cached=len(cached), read=read
        )
        return True

    def _standing_episode_row(self, followed_id: int, season: int, episode: int) -> WantedItem | None:
        """Return the wanted row that still speaks for an episode the library does not hold, or ``None``.

        A ``done`` row never does: it closed on the library's own answer, so an episode that reads
        « not owned » afterwards was acquired, then removed, and is asked again. An ``absorbed`` row
        speaks for the season row that absorbed it: it stands only while that season row is open. A
        season row that closed is history, and its absorbed episodes with it: ``done`` was held
        whole, ``fallback_episodes`` handed its episodes to fresh rows (found above while they are
        open), ``abandoned`` asks nothing any more.

        A closed row carried from v0 always stands (:data:`_CARRIED_STANDING_STATUSES`).

        Args:
            followed_id: The follow's rowid.
            season: Season number.
            episode: Episode number.

        Returns:
            The oldest standing row, or ``None`` when the episode has no row or only history.
        """
        wanted = self._store.wanted
        own = wanted.find(
            followed_id=followed_id,
            kind="episode",
            season=season,
            episode=episode,
            statuses=tuple(sorted(_EPISODE_OWN_DEDUP_STATUSES)),
        )
        if own is not None:
            return own
        # The rows of THIS episode, never the show's whole list: read once per episode, a daily show of 1600
        # episodes read four million rows a pass, a minute of processor for a queue that had nothing to open.
        for row in wanted.list_for_episode(followed_id, season=season, episode=episode):
            if row.carried and row.status in _CARRIED_STANDING_STATUSES:
                return row
            if row.status != "absorbed":
                continue
            season_row = wanted.get(row.absorbed_by) if row.absorbed_by is not None else None
            # A season row that cannot be read is no proof of history: the row keeps standing.
            if season_row is None or season_row.status in OPEN_WANTED_STATUSES:
                return row
        return None

    def _abandoned_to_reopen(
        self,
        existing: WantedItem | None,
        *,
        followed_id: int,
        kind: WantedKind,
        season: int | None,
        episode: int | None,
    ) -> WantedItem | None:
        """Return the ``abandoned`` row of a request to reopen, or ``None``.

        A request with no OPEN row but an abandoned one was dropped without the
        operator's word (2026-12-12: only pausing or removing a follow stops a
        request), so its abandoned row is reopened. The status-agnostic
        ``existing`` lookup returns the OLDEST row, which can be an older closed
        one (an episode ``absorbed`` by a season that later fell back): the
        abandoned row is looked up on its own.

        Args:
            existing: The status-agnostic dedup lookup's row, or ``None``.
            followed_id: The follow's rowid.
            kind: ``"movie"``, ``"episode"`` or ``"season"``.
            season: Season number, or ``None``.
            episode: Episode number, or ``None``.

        Returns:
            The abandoned row to reopen, or ``None`` when there is none or the
            request already has an open row.
        """
        if existing is None:
            return None
        wanted = self._store.wanted
        open_statuses = tuple(sorted(OPEN_WANTED_STATUSES))
        live = wanted.find(followed_id=followed_id, kind=kind, season=season, episode=episode, statuses=open_statuses)
        if live is not None:
            return None
        row = wanted.find(followed_id=followed_id, kind=kind, season=season, episode=episode, statuses=("abandoned",))
        return row if row is not None and row.id is not None else None

    @staticmethod
    def _record_unknown(
        action: DetectAction, actions: list[DetectAction], counts: _MutableCounts, exc: Exception
    ) -> None:
        """Say that the library could not answer for one item, which is then left untouched.

        Args:
            action: The item's action, outcome ``OWNERSHIP_UNKNOWN``.
            actions: Output list (mutated).
            counts: Running counters (mutated).
            exc: What the ownership port raised (its reason is logged).
        """
        actions.append(action)
        counts.ownership_unknown += 1
        counts.ownership_unknown_reason = counts.ownership_unknown_reason or reason_of(exc)
        log.warning(
            "acquire.detect.ownership_unknown",
            reason=OWNERSHIP_UNKNOWN,
            kind=action.kind,
            title=action.title,
            season=action.season,
            episode=action.episode,
            detail=reason_of(exc),
            error=str(exc),
        )

    def _film_want(self, followed_id: int, media_ref: MediaRef, now: int) -> WantedItem:
        """The film's open want, or the one detect would write, for the ownership predicate.

        Args:
            followed_id: The follow's rowid.
            media_ref: The film's provider ids.
            now: The pass's clock.

        Returns:
            The open movie row of the follow, else a pending row not yet written (it holds no release).
        """
        live = self._store.wanted.find(
            followed_id=followed_id,
            kind="movie",
            season=None,
            episode=None,
            statuses=tuple(sorted(OPEN_WANTED_STATUSES)),
        )
        if live is not None:
            return live
        return WantedItem(media_ref=media_ref, kind="movie", status="pending", enqueued_at=now, followed_id=followed_id)

    def _awaits_plex(self, film: FollowedSeries) -> bool:
        """Whether an owned film's journey is still on its way to its Plex check (the ruling of 2026-09-15).

        Args:
            film: The film's follow.

        Returns:
            Whether it is; ``True`` too when the journeys cannot be read, which proves no confirmation: the follow
            is left as it is, and the next detection asks again.
        """
        if self._journeys is None:
            return False
        try:
            return self._journeys.on_their_way(film)
        except Exception as exc:  # noqa: BLE001 — fail-soft: one unread journey never stops the pass
            log.warning("acquire.detect.film_journey_unread", series=film.shown_title, error=str(exc))
            return True

    def _filed_since_asked(self, film: FollowedSeries) -> bool:
        """Whether a journey filed a film since its follow was asked: the film was brought, then deleted.

        Read of a film the library does not hold and no request seeks. Its follow stands only because its
        journey had not passed its Plex check when it was deleted: what it asked was done, and nothing asks
        it again but a person. A follow removed then taken again is asked from that day, and is not this.

        Args:
            film: The film's follow.

        Returns:
            Whether one did; ``True`` too when the journeys cannot be read: a film is not downloaded a second
            time on a guess, and the next detection asks again.
        """
        if self._journeys is None:
            return False
        try:
            return filed_since_asked(self._journeys, self._store.requesters, film)
        except Exception as exc:  # noqa: BLE001 — fail-soft: one unread journey never stops the pass
            log.warning("acquire.detect.film_journey_unread", series=film.shown_title, error=str(exc))
            return True

    def _detect_movie(
        self, mf: FollowedSeries, actions: list[DetectAction], counts: _MutableCounts, *, dry_run: bool, now: int
    ) -> None:
        """Decide the action for one followed film and record it."""
        if mf.id is None:
            return
        try:
            # THE one predicate (row 1012): a film under a replacement reads owned only once the release of its
            # own want reached the library, so the open want deduplicates below and the flag stays raised.
            owned = owned_for(self._store, self._ownership, self._film_want(mf.id, mf.media_ref, now))
        except Exception as exc:  # noqa: BLE001 — a library that cannot answer is no « not owned »
            self._record_unknown(
                DetectAction("movie", mf.shown_title, None, None, None, None, DetectOutcome.OWNERSHIP_UNKNOWN),
                actions,
                counts,
                exc,
            )
            return
        if not owned and mf.replace_owned:
            log.info("acquire.detect.film_replacement_authorised", series=mf.shown_title)

        if owned:
            if self._awaits_plex(mf):
                actions.append(
                    DetectAction("movie", mf.shown_title, None, None, None, None, DetectOutcome.SKIPPED_OWNED)
                )
                counts.skipped_owned += 1
                return
            if not dry_run:
                try:
                    # §5 closure: the film is IN the library — close its live
                    # wanted row (done) and REMOVE the follow, with a visible trace.
                    live = self._store.wanted.find(followed_id=mf.id, kind="movie", season=None, episode=None)
                    with self._store.transaction():
                        if live is not None and live.id is not None and live.status != "done":
                            self._store.wanted.set_status(live.id, "done")
                        if mf.replace_owned:  # a landed replacement ends with its want (row 1012)
                            self._store.follow.clear_replace_owned(mf.id)
                    # REMOVED, not paused. Deactivating wrote the exact state a
                    # manual « Mettre en pause » writes, so an acquired film and
                    # a film the operator set aside became indistinguishable —
                    # and the acquired one then read « pas encore acquis » in
                    # « En pause » (their report, 2026-08-08). The gate above is
                    # the confirmation this needs: ownership.owns() means a LIVE
                    # file is in the library.
                    self._store.follow.delete(mf.id)
                    self._event_bus.emit(FilmAcquired(media_ref=mf.media_ref, title=mf.shown_title, followed_id=mf.id))
                    log.info("acquire.detect.film_acquired_unfollowed", series=mf.shown_title)
                    ended = DetectAction("movie", mf.shown_title, None, None, None, None, DetectOutcome.FILM_ACQUIRED)
                    actions.append(replace(ended, media_ref=mf.media_ref))
                    counts.skipped_owned += 1
                    return
                except Exception as exc:  # noqa: BLE001 — fail-soft; retried next run
                    log.warning("acquire.detect.film_unfollow_failed", error=str(exc))
            # A preview says the follow would end; a real pass that comes here failed to end it.
            outcome = DetectOutcome.FILM_ACQUIRED if dry_run else DetectOutcome.SKIPPED_OWNED
            actions.append(DetectAction("movie", mf.shown_title, None, None, None, None, outcome))
            counts.skipped_owned += 1
            return

        # Dedup: one live wanted row per movie follow (NULL season/episode). A ``done`` row is
        # history, not a request, once the library has answered « not owned »: an acquired film's
        # follow stays (removed) under it (k9 P17b), and following the film again revives that
        # follow — it must be wanted again.
        existing = self._store.wanted.find(
            followed_id=mf.id,
            kind="movie",
            season=None,
            episode=None,
            statuses=tuple(sorted(MOVIE_DEDUP_STATUSES)),
        )
        # A followed film is wanted until it is acquired (§5): a row the cadence
        # cutoff abandoned (typically followed while only CAMs existed) is
        # reopened with a fresh clock, never left to skip the film for life.
        reopen = self._abandoned_to_reopen(existing, followed_id=mf.id, kind="movie", season=None, episode=None)
        if (existing is None or reopen is not None) and read_arriving(
            self._store, self._on_its_way, self._ownership
        ).holds_back(reopen or self._film_want(mf.id, mf.media_ref, now)):
            # ADDED BY HAND, still in the staging: neither held nor asked, and coming. Asked, it came twice.
            actions.append(DetectAction("movie", mf.shown_title, None, None, None, None, DetectOutcome.SKIPPED_DUP))
            counts.skipped_dup += 1
            log.info("acquire.detect.already_coming", series=mf.shown_title, kind="movie")
            return
        if reopen is not None and reopen.id is not None and (dry_run or self._store.wanted.resurrect(reopen.id, now)):
            actions.append(DetectAction("movie", mf.shown_title, None, None, None, None, DetectOutcome.RESURRECTED))
            counts.resurrected += 1
            counts.opened.append(reopen.id)
            log.info("acquire.detect.resurrected", series=mf.shown_title, kind="movie", dry_run=dry_run)
            return
        if existing is not None:
            actions.append(DetectAction("movie", mf.shown_title, None, None, None, None, DetectOutcome.SKIPPED_DUP))
            counts.skipped_dup += 1
            return

        if not mf.replace_owned and self._filed_since_asked(mf):
            actions.append(DetectAction("movie", mf.shown_title, None, None, None, None, DetectOutcome.SKIPPED_DUP))
            counts.skipped_dup += 1
            if not dry_run and not self._awaits_plex(mf):
                try:
                    # What it asked was done, and its journey is over: the follow ends, as its filing's end has it.
                    self._store.follow.delete(mf.id)
                    log.info("acquire.detect.deleted_film_unfollowed", series=mf.shown_title)
                except Exception as exc:  # noqa: BLE001 — fail-soft; retried next run
                    log.warning("acquire.detect.film_unfollow_failed", error=str(exc))
            return

        actions.append(DetectAction("movie", mf.shown_title, None, None, None, None, DetectOutcome.ENQUEUED))
        counts.enqueued += 1
        if not dry_run:
            opened = self._store.wanted.add(
                WantedItem(
                    media_ref=mf.media_ref,
                    kind="movie",
                    status="pending",
                    enqueued_at=now,
                    followed_id=mf.id,
                    trigger="automatic",
                )
            )
            counts.opened.append(opened)
            self._event_bus.emit(
                WantedEnqueued(media_ref=mf.media_ref, kind="movie", season=None, episode=None, trigger="automatic")
            )
            log.info("acquire.detect.enqueued", series=mf.shown_title, kind="movie")

    def _detect_episode(
        self,
        ep: AiredEpisode,
        by_ref: dict[MediaRef, FollowedSeries],
        actions: list[DetectAction],
        counts: _MutableCounts,
        *,
        dry_run: bool,
        now: int,
    ) -> None:
        """Decide the action for one aired episode and record it."""
        fs = by_ref.get(ep.media_ref)
        if fs is None or fs.id is None:
            return

        try:
            owned = counts.holds(ep)
        except Exception as exc:  # noqa: BLE001 — a library that cannot answer is no « not owned »
            self._record_unknown(
                DetectAction(
                    "episode",
                    fs.shown_title,
                    ep.season,
                    ep.episode,
                    ep.said_date,
                    ep.title,
                    DetectOutcome.OWNERSHIP_UNKNOWN,
                ),
                actions,
                counts,
                exc,
            )
            return

        if owned:
            actions.append(
                DetectAction(
                    "episode",
                    fs.shown_title,
                    ep.season,
                    ep.episode,
                    ep.said_date,
                    ep.title,
                    DetectOutcome.SKIPPED_OWNED,
                )
            )
            counts.skipped_owned += 1
            # A mark the library answered: the episode is held (a download in flight when it was set
            # aside landed, or it was filed by hand), so nothing of it is set aside any more. Left
            # standing, the mark showed nowhere (the sheet counts no held episode as set aside, so
            # « Reprendre » was not offered) while it kept its season from being asked whole.
            if not dry_run and self._store.set_aside.lift_episode(fs.id, ep.season, ep.episode):
                log.info(
                    "acquire.detect.set_aside_lifted_owned", followed_id=fs.id, season=ep.season, episode=ep.episode
                )
            return

        # A PERSON STOPPED WAITING FOR IT (« Ne plus attendre cet épisode »): the mark is their word against
        # the reopening below, which holds for a row nobody closed by hand. No row is written nor reopened
        # until « Reprendre » lifts it.
        if self._store.set_aside.holds(fs.id, ep.season, ep.episode):
            actions.append(
                DetectAction(
                    "episode",
                    fs.shown_title,
                    ep.season,
                    ep.episode,
                    ep.said_date,
                    ep.title,
                    DetectOutcome.SKIPPED_SET_ASIDE,
                )
            )
            counts.skipped_set_aside += 1
            return

        # Dedup against the wanted queue — with the B.4 exception: an
        # ``abandoned`` aired-but-unowned episode of an active follow is
        # resurrected to pending whatever its age (operator, 2026-12-12: only
        # pausing or removing the follow stops a request).
        # A ``done`` row is history once the library has answered « not owned » (the episode was
        # acquired, then deleted): like the film's, it does not stop a new ask.
        existing = self._standing_episode_row(fs.id, ep.season, ep.episode)
        # SR3 — while a season wanted is open, no episode of that season goes on
        # its own: neither a new row nor a resurrected one. A live row stays a
        # duplicate (the passes absorb it); only a write is refused here.
        cover = self._season_recovery.covering(fs.id, ep.season)
        if existing is not None:
            reopen = self._abandoned_to_reopen(
                existing, followed_id=fs.id, kind="episode", season=ep.season, episode=ep.episode
            )
            # The guard judges the row a reopen would write: ``existing`` is the OLDEST row, which
            # can be an older closed one while the abandoned row sits behind it.
            if cover is not None and reopen is not None:
                self._record_covered(ep, fs, cover, actions, counts)
                return
            if reopen is not None and counts.arriving is not None and counts.arriving.holds_back(reopen):
                self._record_coming(ep, fs, actions, counts)
                return
            if (
                reopen is not None
                and reopen.id is not None
                and (dry_run or self._store.wanted.resurrect(reopen.id, now))
            ):
                actions.append(
                    DetectAction(
                        "episode",
                        fs.shown_title,
                        ep.season,
                        ep.episode,
                        ep.said_date,
                        ep.title,
                        DetectOutcome.RESURRECTED,
                    )
                )
                counts.resurrected += 1
                counts.opened.append(reopen.id)
                log.info(
                    "acquire.detect.resurrected",
                    series=fs.shown_title,
                    season=ep.season,
                    episode=ep.episode,
                    dry_run=dry_run,
                )
                return
            actions.append(
                DetectAction(
                    "episode",
                    fs.shown_title,
                    ep.season,
                    ep.episode,
                    ep.said_date,
                    ep.title,
                    DetectOutcome.SKIPPED_DUP,
                )
            )
            counts.skipped_dup += 1
            return

        if cover is not None:
            # Including an episode that never had a row (SR3's letter).
            self._record_covered(ep, fs, cover, actions, counts)
            return

        want = WantedItem(
            media_ref=ep.media_ref,
            kind="episode",
            status="pending",
            enqueued_at=now,
            followed_id=fs.id,
            season=ep.season,
            episode=ep.episode,
            trigger="automatic",
        )
        if counts.arriving is not None and counts.arriving.holds_back(want):
            self._record_coming(ep, fs, actions, counts)
            return

        actions.append(
            DetectAction(
                "episode", fs.shown_title, ep.season, ep.episode, ep.said_date, ep.title, DetectOutcome.ENQUEUED
            )
        )
        counts.enqueued += 1
        if not dry_run:
            # No ``criteria_json`` set: DESIGN §6's mapping reduces to None at D2
            # since FollowedSeries has no per-series source-criteria field yet.
            opened = self._store.wanted.add(want)
            counts.opened.append(opened)
            counts.said.append(
                WantedEnqueued(
                    media_ref=ep.media_ref,
                    kind="episode",
                    season=ep.season,
                    episode=ep.episode,
                    trigger="automatic",
                )
            )
            log.info("acquire.detect.enqueued", series=fs.shown_title, season=ep.season, episode=ep.episode)

    @staticmethod
    def _record_coming(
        ep: AiredEpisode, fs: FollowedSeries, actions: list[DetectAction], counts: _MutableCounts
    ) -> None:
        """Record an episode a journey or a release taken brings already: no request is opened beside it.

        Args:
            ep: The aired episode.
            fs: Its follow.
            actions: Output list (mutated).
            counts: Running counters (mutated).
        """
        outcome = DetectOutcome.SKIPPED_DUP
        actions.append(DetectAction("episode", fs.shown_title, ep.season, ep.episode, ep.said_date, ep.title, outcome))
        counts.skipped_dup += 1
        log.info("acquire.detect.already_coming", series=fs.shown_title, season=ep.season, episode=ep.episode)

    @staticmethod
    def _record_covered(
        ep: AiredEpisode,
        fs: FollowedSeries,
        cover: WantedItem,
        actions: list[DetectAction],
        counts: _MutableCounts,
    ) -> None:
        """Record an episode left to the open season wanted covering it (SR3) — no write.

        Args:
            ep: The aired episode.
            fs: Its follow.
            cover: The open season row covering it.
            actions: Output list (mutated).
            counts: Running counters (mutated).
        """
        actions.append(
            DetectAction(
                "episode",
                fs.shown_title,
                ep.season,
                ep.episode,
                ep.said_date,
                ep.title,
                DetectOutcome.SKIPPED_COVERED,
            )
        )
        counts.skipped_covered += 1
        log.info(
            "acquire.season.covered_skip",
            series=fs.shown_title,
            season=ep.season,
            episode=ep.episode,
            season_wanted_id=cover.id,
        )

    def _detect_seasons(
        self,
        known: list[AiredEpisode],
        by_ref: dict[MediaRef, FollowedSeries],
        actions: list[DetectAction],
        counts: _MutableCounts,
        *,
        dry_run: bool,
        now: int,
        today: date,
        on_a_break: Mapping[MediaRef, frozenset[int]],
    ) -> None:
        """Post-pass: group KNOWN episodes by season and enqueue season wanteds (R1).

        Runs AFTER the per-episode pass so episode wanteds exist when absorption
        runs. One season wanted per follow+season — same dedup rule as movies.

        Receives the UNFILTERED known list — futures included — because R1
        requires the season's LAST episode to have aired: a known future
        episode is proof the season is still running, and it must block the
        mint (review F2). Gate (a) below drops such seasons first, so every
        later gate operates over a complete, all-aired episode list.

        Args:
            known: Every known-date episode of the poll (futures INCLUDED).
            by_ref: Followed-series lookup by MediaRef.
            actions: Output list (mutated).
            counts: Running counters (mutated).
            dry_run: When True, no writes or events happen.
            now: Unix epoch seconds (stamps enqueued_at).
            today: The reference date (for the all-aired + 7-day gates).
            on_a_break: The seasons of each show that still await an episode with no date: not
                finished, whatever the dated ones say (row 706).
        """
        from datetime import timedelta

        # Group known episodes by (followed_id, season).
        season_eps: dict[tuple[int, int], list[AiredEpisode]] = {}
        for ep in known:
            fs = by_ref.get(ep.media_ref)
            if fs is None or fs.id is None:
                continue
            key = (fs.id, ep.season)
            season_eps.setdefault(key, []).append(ep)

        cutoff = today - timedelta(days=7)

        for (followed_id, season_num), eps in season_eps.items():
            # (a) ALL episodes must have aired — a known future episode means
            # the season is still running (mid-season break included): never
            # mint a season wanted, never absorb the live episode wanteds.
            if not all(ep.aired(today) for ep in eps):
                continue
            # (a') An episode listed with no date is one too while the show runs (row 706): the cache holds
            # the dated episodes alone, and a season on a break read as one whose every episode aired.
            if season_num in on_a_break.get(eps[0].media_ref, ()):
                continue

            # A season holding an episode a person stopped waiting for is never asked whole: its pack
            # would bring that episode back. Its other episodes go on, one by one.
            if self._store.set_aside.holds(followed_id, season_num, None):
                continue

            total = len(eps)

            # (b) Last aired date must be >= 7 days ago; a season with no date at all is one of a show that is over.
            last_air = max((ep.air_date for ep in eps if ep.air_date is not None), default=None)
            if last_air is not None and last_air > cutoff:
                continue

            said_last = None if last_air is None else last_air.isoformat()

            # (c) Count owned episodes, and those that come already: they are as good as held.
            owned = 0
            try:
                for ep in eps:
                    if counts.holds(ep) or counts.comes(ep, followed_id):
                        owned += 1
            except Exception as exc:  # noqa: BLE001 — a blind index counts no episode: it mints and absorbs nothing
                title = by_ref[eps[0].media_ref].shown_title
                self._record_unknown(
                    DetectAction("season", title, season_num, None, said_last, None, DetectOutcome.OWNERSHIP_UNKNOWN),
                    actions,
                    counts,
                    exc,
                )
                continue

            # (e) Not fully owned.
            if owned == total:
                continue

            # (c) Owned <= total/2.
            if owned > total / 2:
                continue

            # (d) Dedup: one live season wanted per follow+season. An abandoned
            # one is reopened (operator, 2026-12-12: only pausing or removing
            # the follow stops a request).
            # A ``done`` season row closed on a season the library held whole: with half of it or more
            # gone since, it is history and does not stop a new ask.
            existing = self._store.wanted.find(
                followed_id=followed_id,
                kind="season",
                season=season_num,
                episode=None,
                statuses=tuple(sorted(_DEDUP_STATUSES)),
            )
            reopen = self._abandoned_to_reopen(
                existing, followed_id=followed_id, kind="season", season=season_num, episode=None
            )
            if (
                reopen is not None
                and reopen.id is not None
                and (dry_run or self._store.wanted.resurrect(reopen.id, now))
            ):
                fs_title = next((s.shown_title for s in by_ref.values() if s.id == followed_id), "")
                actions.append(
                    DetectAction("season", fs_title, season_num, None, said_last, None, DetectOutcome.RESURRECTED)
                )
                if not dry_run:
                    self._keep_opened_season(reopen.id, followed_id, season_num, eps, counts)
                    # Reopened, it carries its episodes as a new one does: left live, each was asked beside it.
                    self._absorb_season(reopen.id, followed_id, season_num, eps, counts)
                log.info("acquire.detect.resurrected", series=fs_title, season=season_num, kind="season")
                continue
            if existing is None:
                # A season v0 had ended is not asked again, whatever the library holds of it.
                existing = next(
                    (
                        row
                        for row in self._store.wanted.list_for_followed(followed_id, kind="season")
                        if row.season == season_num and row.carried and row.status in _CARRIED_STANDING_STATUSES
                    ),
                    None,
                )
            if existing is not None:
                continue

            # Locate the FollowedSeries for title/events.
            fs = next((s for s in by_ref.values() if s.id == followed_id), None)
            if fs is None:
                continue

            # --- Enqueue the season wanted ---
            actions.append(
                DetectAction(
                    "season",
                    fs.shown_title,
                    season_num,
                    None,
                    said_last,
                    None,
                    DetectOutcome.ENQUEUED,
                )
            )

            if dry_run:
                continue

            season_wid = self._store.wanted.add(
                WantedItem(
                    media_ref=fs.media_ref,
                    kind="season",
                    status="pending",
                    enqueued_at=now,
                    followed_id=followed_id,
                    season=season_num,
                    episode=None,
                    trigger="automatic",
                )
            )
            self._keep_opened_season(season_wid, followed_id, season_num, eps, counts)
            counts.said.append(
                WantedEnqueued(
                    media_ref=fs.media_ref,
                    kind="season",
                    season=season_num,
                    episode=None,
                    trigger="automatic",
                )
            )
            log.info(
                "acquire.detect.season_enqueued",
                series=fs.shown_title,
                season=season_num,
                aired=total,
                owned=owned,
                last_air=said_last,
            )

            self._absorb_season(season_wid, followed_id, season_num, eps, counts)

    def _absorb_season(
        self, season_id: int, followed_id: int, season: int, eps: list[AiredEpisode], counts: _MutableCounts
    ) -> None:
        """Absorb a season's live episode rows into the season row just written or reopened (R5).

        A sibling already holding a torrent (grabbed, or live with a hash) is not absorbed: it runs to its end
        and only receives the season pointer (SR2 under Q9).

        Args:
            season_id: The season's row.
            followed_id: Its follow.
            season: Its number.
            eps: Every episode of the season, all aired.
            counts: Running counters (mutated): the event is said once the show is written.
        """
        live_ids: list[int] = []
        pointed_ids: list[int] = []
        aired = {ep.episode for ep in eps}
        for row in self._store.wanted.list_for_followed(followed_id, kind="episode"):
            if row.id is None or row.season != season or row.episode not in aired:
                continue
            live = row.status in ("pending", "searching", "available")
            if live and row.grabbed_hash is None:
                live_ids.append(row.id)
            elif live or row.status == "grabbed":
                pointed_ids.append(row.id)
        if not live_ids and not pointed_ids:
            return
        # The event names what the STORE absorbed: a sibling held for a person's choice is left live by it.
        absorbed_ids = self._store.wanted.absorb_episodes(season_id, (*live_ids, *pointed_ids))
        if pointed_ids:
            log.info(
                "acquire.detect.season_pointed_grabbed", season_wanted_id=season_id, pointed_count=len(pointed_ids)
            )
        if absorbed_ids:
            counts.said.append(
                SeasonAbsorbedEpisodes(
                    season_wanted_id=season_id,
                    media_ref=eps[0].media_ref,
                    season=season,
                    absorbed_ids=absorbed_ids,
                )
            )
            log.info("acquire.detect.season_absorbed", season_wanted_id=season_id, absorbed_count=len(absorbed_ids))


@dataclass
class _MutableCounts:
    """Running per-run counters mutated across the movie + episode passes."""

    enqueued: int = 0
    skipped_owned: int = 0
    skipped_dup: int = 0
    skipped_covered: int = 0
    resurrected: int = 0
    ownership_unknown: int = 0
    ownership_unknown_reason: str = ""
    skipped_set_aside: int = 0
    opened: list[int] = field(default_factory=list)
    whole_seasons: list[int] = field(default_factory=list)
    #: What the library answered of the show under decision, by season and episode, and what is to be said of it.
    held: dict[tuple[int, int], bool | Exception] = field(default_factory=dict)
    said: list[Event] = field(default_factory=list)
    #: What comes already, read for the show under decision.
    arriving: ArrivingRead | None = None

    def comes(self, ep: AiredEpisode, followed_id: int) -> bool:
        """Say whether an episode of the show under decision comes already.

        Args:
            ep: The episode, aired.
            followed_id: The show's follow.

        Returns:
            Whether it does; ``True`` too when what comes is unread.
        """
        return self.arriving is not None and self.arriving.holds_back(
            WantedItem(
                media_ref=ep.media_ref,
                kind="episode",
                status="pending",
                enqueued_at=0,
                followed_id=followed_id,
                season=ep.season,
                episode=ep.episode,
            )
        )

    def holds(self, ep: AiredEpisode) -> bool:
        """Say whether the library holds an episode of the show under decision.

        Args:
            ep: The episode, aired.

        Returns:
            Whether it does.

        Raises:
            Exception: What the ownership port raised when it was asked.
        """
        answer = self.held[ep.season, ep.episode]
        if isinstance(answer, Exception):
            raise answer
        return answer


__all__ = [
    "DetectAction",
    "DetectOutcome",
    "DetectResult",
    "DetectService",
    "DetectStatus",
    "DetectSummary",
]
