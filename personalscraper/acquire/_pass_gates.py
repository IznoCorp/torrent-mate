"""Pre-claim gates shared by the two acquisition passes (D6 split).

Extracted VERBATIM from ``acquire/service.py`` — behaviour, log events and
return values are unchanged; only the module boundary moved. The gates are the
work both passes do BEFORE claiming a row:

- :meth:`PassGatesMixin._apply_cutoff_gate` — recover a stale 'searching' claim,
  then fall a season pack past the cadence cutoff back to its episodes. Both
  passes run it. No item is ever abandoned for its age.
- :meth:`PassGatesMixin._apply_cadence_gates` — the cutoff gate PLUS the
  cadence-due check. The SEARCH pass alone runs it: cadence spaces the
  re-verification of an unavailable item, while an already-available item is
  taken at the next tick whatever its tier.

Mixed into :class:`~personalscraper.acquire.service.AcquisitionService` rather
than injected, so the extraction is a pure move: every ``self.`` reference in
the moved bodies still resolves to the same object it did inline.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from personalscraper.acquire._season_fallback import fall_back_to_episodes
from personalscraper.acquire.arriving import read_arriving
from personalscraper.acquire.cadence import is_due_by_cadence, is_past_cutoff
from personalscraper.acquire.cost_limits import cost_limits_of
from personalscraper.acquire.desired import (
    QualityProfile,
    effective_quality,
    quality_profile_from_json,
    source_criteria_from_json,
)
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.film_release import followed_film_released_at
from personalscraper.acquire.reconcile import season_ownership
from personalscraper.core.ownership import OwnershipUnknown, reason_of
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.arriving import ReadsArriving
    from personalscraper.acquire.cadence import Cadence
    from personalscraper.acquire.service import _GateVerdict
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.ownership import OwnershipChecker

log = get_logger("acquire.service")

#: Stale-searching threshold: items stuck in 'searching' longer than this are
#: eligible for recovery (a process killed mid-grab before any status write).
#:
#: SINGLE definition on purpose. Two consumers read it and they MUST agree:
#: ``AcquisitionService._build_queue`` uses it to SELECT the stale rows
#: (``list_stale_searching(older_than=now - _STALE_THRESHOLD_S)``) and
#: :meth:`PassGatesMixin._apply_cutoff_gate` uses it to RECOVER them
#: (``reclaim_stale_searching(id, now - _STALE_THRESHOLD_S)``). The D6 split
#: briefly left a copy in each module; a drift between them would list rows the
#: recovery then refuses — every one of them silently skipped.
_STALE_THRESHOLD_S = 3600  # 1 hour


#: How many times one pass starts a row over because its profile moved: a profile changed again and again would hold
#: the pass, and ask the trackers, without end. The next pass takes the row, which stays due.
MOST_PROFILE_MOVES: Final = 3


class PassGatesMixin:
    """The pre-claim gates, shared by the search and grab passes."""

    _store: AcquireStore
    _event_bus: EventBus
    _config: Config
    #: What the library holds; ``None`` when the caller has no reader of it.
    _ownership: OwnershipChecker | None
    #: What comes already; ``None`` when the caller knows no journey.
    _on_its_way: ReadsArriving | None

    def _comes_already(self, item: WantedItem, *, door: str) -> bool:
        """Say whether what a request asks comes already, so that no pass searches it nor takes a release for it.

        Asked just before the row is claimed: a torrent added by hand arrives while a pass runs. The row is left as
        it is; the sweep closes it once the library holds its medium, and a later pass takes it should the journey
        end without filing it. A row holding a torrent is the reconciliation's.

        Args:
            item: The queued row.
            door: The pass that asks (``"search"`` or ``"grab"``), logged.

        Returns:
            Whether it does; ``True`` too when what comes could not be read.
        """
        if self._on_its_way is None or item.grabbed_hash is not None:
            return False
        lacking = self._missing_of(item) if item.kind == "season" else None
        if not read_arriving(self._store, self._on_its_way).holds_back(item, lacking=lacking):
            return False
        log.info("acquire.service.already_coming", door=door, wanted_id=item.id, kind=item.kind, season=item.season)
        return True

    def _apply_cutoff_gate(self, item: WantedItem, now: int, *, cadence: Cadence) -> _GateVerdict:
        """Recover a stale claim, then fall a season past the cutoff back (BOTH passes).

        This is the gate the GRAB pass keeps. It recovers a stale 'searching'
        row back to 'pending' (its claim would otherwise fail), then, for a
        season pack past the cadence cutoff (keyed on its age from
        ``enqueued_at``), falls back to its episodes. No item is abandoned for
        its age: a request of an active follow is searched until it is acquired,
        paused or removed (operator, 2026-12-12). A season holding an episode a
        person set aside falls back the same way, whatever its age: no claim
        takes its row, and its other episodes go on one by one.

        Args:
            item: The queued item (``item.id`` non-None).
            now: Unix epoch seconds — the cadence reference clock (also the
                staleness reference for the atomic recovery, so both passes use
                the SAME snapshot the queue was built from).
            cadence: Effective cadence policy for this item.

        Returns:
            ``"proceed"`` when the item may be claimed, ``"abandoned"`` for a
            season that fell back to its episodes, or ``"skipped"`` when a
            stale 'searching' row could not be
            recovered (it is no longer stale, or it holds a grabbed hash).

        Raises:
            sqlite3.OperationalError: On a DB lock during a status write (the
                callers' per-item isolation handles it).
        """
        assert item.id is not None  # ensured by the SELECTs in the callers
        wanted_id = item.id

        # A stale 'searching' row is not 'pending', so its claim would fail.
        # Recover it ATOMICALLY first (one rowcount-gated UPDATE, same shape as
        # the claims), then re-claim — the re-claim re-stamps attempts /
        # last_search_at and re-serialises. The row read here was listed at the
        # top of the pass, so a get-then-set recovery would blindly overwrite
        # whatever a concurrent runner did in between: it reverted COMPLETED
        # grabs back to 'pending' (losing the 'grabbed' status) and handed the
        # same item to two passes at once. Losing the recovery = skip.
        if item.status == "searching" and not self._store.wanted.reclaim_stale_searching(
            wanted_id, now - _STALE_THRESHOLD_S
        ):
            log.debug("acquire.service.stale_recovery_lost", wanted_id=wanted_id)
            return "skipped"

        # --- CUTOFF CHECK (DESIGN §7) ---
        # Past the cadence cutoff a season pack falls back to its episodes (R6):
        # the request goes on, episode by episode. Any other item is NEVER
        # abandoned (operator, 2026-12-12: only pausing or removing the follow
        # stops a request) — it keeps being searched at the coldest tier's
        # interval (see ``is_due_by_cadence``).
        #
        # --- A SEASON HOLDING AN EPISODE SET ASIDE ---
        # No pass claims a season row under a mark of its season (its pack would bring the episode back),
        # while the open row still covers the season: the detection writes no episode row under it and
        # both passes absorb the ones that exist. Left open it froze every OTHER episode of the season,
        # unsearched and ungrabbed, until the cutoff above. Its bet is over the day the mark is written:
        # it falls back to its episodes at once, the ones set aside excepted (``_reenqueue_episodes``).
        # A season set aside whole hands nothing on and keeps its row, which no claim takes.
        if self._falls_back(item, now, cadence=cadence):
            return self._fallback_season(item, now)

        return "proceed"

    def _falls_back(self, item: WantedItem, now: int, *, cadence: Cadence) -> bool:
        """Tell whether a pass sends a season back to its episodes instead of taking it; writes nothing.

        Args:
            item: The queued item.
            now: Unix epoch seconds.
            cadence: Effective cadence policy for this item.

        Returns:
            ``True`` for a season past the cutoff, or holding an episode set aside (:meth:`_apply_cutoff_gate`).
        """
        return (
            item.kind == "season"
            and item.season is not None
            and (
                is_past_cutoff(cadence, now=now, enqueued_at=item.enqueued_at)
                or self._store.set_aside.holds(item.followed_id, item.season, None)
            )
        )

    # ------------------------------------------------------------------
    # R6: Season Cutoff Fallback
    # ------------------------------------------------------------------

    def _fallback_season(self, item: WantedItem, now: int) -> _GateVerdict:
        """R6: season cutoff → re-enqueue missing episodes, set ``fallback_episodes``.

        Reads the aired catalog to know which episodes exist and the library
        to know which are held, re-enqueues each missing one that has no OPEN
        wanted row yet (a live row is reused as-is
        — never duplicated), transitions the season row to
        ``fallback_episodes``, and emits :class:`SeasonFellBackToEpisodes`
        whose ``reenqueued_count`` is the number of rows actually created.
        The transition itself lives in
        :func:`~personalscraper.acquire._season_fallback.fall_back_to_episodes`
        — shared with the landed-but-incomplete trigger in ``reconcile``, which
        is the same transition reached by a different route.

        An episode the library holds is left out: its row would be searched in
        the same pass, before any sweep could close it. A library that cannot
        answer leaves the whole aired season re-enqueued, as « not held » would.

        The season row is terminal (``fallback_episodes``) while the request
        goes on through its episodes, so no ``WantedAbandoned`` is emitted.

        Args:
            item: The season ``wanted`` row past its cutoff.
            now: Unix epoch seconds (stamps ``enqueued_at`` on the
                re-enqueued rows).

        Returns:
            ``"abandoned"`` — the season row is terminal; the gate outcome
            maps to abandoned for the caller's counter.
        """
        assert item.id is not None
        assert item.season is not None
        fallback = fall_back_to_episodes(
            self._store, item, now=now, event_bus=self._event_bus, episodes=self._missing_of(item)
        )
        if fallback.kept:
            # No episode to hand the request to: the season row lives on and is searched as a season, at
            # the coldest tier like any other row past the cutoff.
            return "proceed"
        log.info(
            "acquire.service.season_fallback",
            wanted_id=item.id,
            season=item.season,
            reenqueued=fallback.reenqueued,
        )
        return "abandoned"

    def _missing_of(self, item: WantedItem) -> tuple[int, ...] | None:
        """Name the aired episodes of a season row the library does not hold.

        Args:
            item: The season ``wanted`` row.

        Returns:
            Their numbers; ``None`` when the library or the aired catalogue has no answer, which
            stands for the whole aired season.
        """
        if self._ownership is None:
            return None
        try:
            return season_ownership(self._store, self._ownership, item).missing
        except OwnershipUnknown as exc:
            log.warning("acquire.service.season_fallback_library_unread", wanted_id=item.id, reason=reason_of(exc))
            return None

    def _apply_cadence_gates(
        self, item: WantedItem, now: int, *, cadence: Cadence, at_once: bool = False
    ) -> _GateVerdict:
        """Run the pre-claim gates of the SEARCH pass (DESIGN §7).

        The cutoff gate (shared, see :meth:`_apply_cutoff_gate`) followed by the
        cadence gate, which belongs to this pass ALONE: cadence is what spaces
        the re-verification of an episode the trackers do not have yet. The grab
        pass never calls this — an item already known available is taken at the
        next tick whatever its tier says.

        - CUTOFF: a season past the cadence cutoff falls back to its episodes
          → ``"abandoned"``, NO claim. Any other item proceeds.
        - CADENCE: not yet due for its tier interval → stays 'pending' and is
          re-listed next pass → ``"skipped"``, NO claim, NO attempts increment.
          It spaces what the schedule asks: a person's ask is searched at once, and so is a row a cost
          limit refused once that limit is raised.

        Args:
            item: The queued item (``item.id`` non-None).
            now: Unix epoch seconds — the cadence reference clock.
            cadence: Effective cadence policy for this item.
            at_once: The pass was asked for this item's follow: its cadence holds nothing back.

        Returns:
            ``"proceed"`` when the item may be claimed, else the outcome tag the
            caller returns as-is.

        Raises:
            sqlite3.OperationalError: On a DB lock during a status write (the
                callers' per-item isolation handles it).
        """
        assert item.id is not None  # ensured by the SELECTs in the callers
        wanted_id = item.id

        gate = self._apply_cutoff_gate(item, now, cadence=cadence)
        if gate != "proceed":
            return gate

        # --- CADENCE CHECK (DESIGN §7) ---
        # Not yet due for its tier interval → stays 'pending' and is re-listed
        # next run. No claim, no attempts increment.
        refused = item.last_search_refusals
        raised = refused is not None and cost_limits_of(self._config.acquire).raised_since(refused, item.kind)
        if at_once or raised:
            return "proceed"
        if not is_due_by_cadence(
            cadence,
            now=now,
            enqueued_at=item.enqueued_at,
            last_search_at=item.last_search_at,
            last_outcome=item.last_search_outcome,
            outage_streak=item.outage_streak,
            released_at=followed_film_released_at(self._store, item),
        ):
            log.debug("acquire.service.cadence_not_due", wanted_id=wanted_id)
            return "skipped"

        return "proceed"

    def _resolve_profile(self, item: WantedItem) -> QualityProfile:
        """Resolve the effective :class:`QualityProfile` for one item.

        Thin instance wrapper over :func:`resolve_effective_profile` so the
        real grab and the ``grab --dry-run`` preview resolve the profile
        IDENTICALLY (no divergence — §9 quality on the whole grab path).

        Args:
            item: The claimed item to resolve a profile for.

        Returns:
            The effective :class:`QualityProfile` for the grab attempt.
        """
        return resolve_effective_profile(self._store, item)

    def _due_if_profile_moved(self, item: WantedItem, profile: QualityProfile) -> bool:
        """Make a row due again when its profile changed while a pass worked on it, and refused it under the old one.

        The write that changed the profile clears the rows that WAIT; this one was claimed, and its verdict,
        written since, answered the profile the pass had read. Called after the row was handed back: a change
        made before that instant is seen here, one made after it found the row waiting. A ROW HELD FOR A PICK STAYS
        HELD: the pass does not know whose change it was, and a pick is let go by its own picker's alone.

        Args:
            item: The row (``item.id`` non-None).
            profile: The profile the pass read.

        Returns:
            Whether the row is due again.
        """
        if self._resolve_profile(item) == profile:
            return False
        again = bool(self._store.follow.search_refused_again(item.followed_id, item.id))
        if again:
            log.info("acquire.service.profile_moved_meanwhile", wanted_id=item.id, followed_id=item.followed_id)
        return again


def resolve_effective_profile(store: AcquireStore, item: WantedItem) -> QualityProfile:
    """Resolve the effective :class:`QualityProfile` for one wanted item.

    Precedence (DESIGN §1, §3): the series-level profile (from
    ``FollowedSeries.quality_profile_json`` of its follow, the permissive
    default when no row is read) is overlaid with the per-item
    ``SourceCriteria`` decoded from ``item.criteria_json``. Shared by the real
    grab (:class:`AcquisitionService`) and the ``grab --dry-run`` preview so the
    preview never diverges from the run (a series ``exclude_3d=False`` /
    ``min_resolution`` must show in both).

    Args:
        store: The acquire store (for the followed-series lookup).
        item: The wanted item to resolve a profile for.

    Returns:
        The effective :class:`QualityProfile` for the grab attempt.
    """
    series_profile = QualityProfile()
    followed = store.follow.get(item.followed_id)
    if followed is not None:
        series_profile = quality_profile_from_json(followed.quality_profile_json)
    criteria = source_criteria_from_json(item.criteria_json)
    return effective_quality(series_profile, criteria)


__all__ = ["PassGatesMixin", "resolve_effective_profile"]
