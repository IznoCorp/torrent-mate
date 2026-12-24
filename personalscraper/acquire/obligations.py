"""Seed-obligation sweep: the single writer of ``satisfied_at`` and ``released_at``.

One pass asks the torrent client ONCE about every unreleased obligation
(``released_at`` NULL, met or not):

* a torrent the client still holds, whose floor is reached under the row's own rule
  (:func:`rule_of`, then :func:`met_by`: a ``time_only`` row is never met by ratio, an
  ``unknown`` one never at all), gets ``satisfied_at`` and ``satisfied_by``, the arm that was met (an obligation already
  satisfied is never re-stamped); the torrent's own ratio and seeding time are kept as
  ``observed_*`` on every pass that reads it (O-12);
* a torrent the client does not hold is marked absent at the first pass and
  released (``released_by = goneFromClient``) once it has stayed absent for
  ``confirm_absent_after_s``, whether or not its obligation was met (released means
  the torrent is gone) — a client
  restarting and answering before its torrents are loaded must not release
  anything, because a FALSE release lets the disk cleaner delete files a
  torrent still seeds (``DeleteAuthority`` stops vetoing a released row). A cross-seed
  pair running that torrent is excluded and stopped (``gone``) with the release: what was
  removed outside the application does not come back by itself;
* a running pair whose entry has no unreleased obligation is looked up in the same call
  and confirmed gone the same way, on its own ``absent_since``. An entry with an
  obligation is timed by the obligation alone;
* a client error ends the pass with no write (fail-soft, logged).

Pure of any clock: the caller passes ``now``. After each write that changed a row
it emits ``SeedObligationSatisfied`` / ``SeedObligationReleased`` on the bus (never
before the write, never for a pass that wrote nothing).

Import direction: acquire/ only; the client arrives through the narrow
:class:`_SweepClient` port.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol, cast

from personalscraper.acquire.events import SeedObligationReleased, SeedObligationSatisfied
from personalscraper.api.torrent._base import lookup_scoped
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import CrossSeedPair, SatisfiedBy, SeedObligation, SeedRuleName
    from personalscraper.acquire.obligation_backfill import BackfillClient
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.conf.models.api_config import ClientScope, TrackerEconomyConfig
    from personalscraper.core.event_bus import EventBus

log = get_logger("acquire.obligations")

#: How long a torrent must stay absent from the client before it is read gone: its obligation released, its pair
#: stopped, and its wanted row requeued (row 705: one rule for both sides).
DEFAULT_CONFIRM_ABSENT_AFTER_S = 1800


class _SweepClient(Protocol):
    """The slice of a torrent client the sweep reads."""

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents matching *hashes* (any state)."""
        ...


@dataclass(frozen=True)
class SeedRule:
    """How « an obligation is met » is read (the operator's O4 ruling).

    An obligation is met when the seconds really seeded reach the floor, OR when
    the torrent's ratio reaches the floor plus a safety margin.

    Attributes:
        count_ratio: Whether the ratio arm counts at all.
        grace_s: Seconds added to the seed-time floor. Always 0 from callers:
            C411's ``hit_and_run_grace`` delays the H&R clock, it is no extra
            seed time.
        ratio_margin: Added to ``min_ratio`` on the ratio arm (callers pass 0.1:
            C411's 1.0 becomes 1.1). The operator takes a margin so a torrent
            counted as met is never one the tracker still sees just under its
            ratio; the snapshot floors in ``seed_obligation`` and
            ``tracker.json5`` keep the tracker's true value.
    """

    count_ratio: bool
    grace_s: int
    ratio_margin: float


#: The rule the scheduled sweep applies (operator's O4 ruling, 2026-10-03): the
#: ratio arm counts, no grace is added to the seed-time floor, and the ratio
#: needs a 0.1 margin over the tracker's floor.
DEFAULT_SEED_RULE = SeedRule(count_ratio=True, grace_s=0, ratio_margin=0.1)


def written_rule(economy: TrackerEconomyConfig | None) -> SeedRuleName:
    """The rule an obligation written now snapshots from its tracker's economy (migration 041).

    Args:
        economy: The tracker's ``economy`` block, ``None`` when it declares none.

    Returns:
        ``"unknown"`` with no economy (the rules are not written, operator ruling O-3 B);
        ``"time_only"`` when the economy says ``seed_time_only``; else ``"time_or_ratio"``.
    """
    if economy is None:
        return "unknown"
    return "time_only" if economy.seed_time_only else "time_or_ratio"


def rule_of(obligation: SeedObligation, economies: Mapping[str, TrackerEconomyConfig]) -> SeedRuleName:
    """Read the rule that meets *obligation*: THE one resolver, the sweep's and the screen's.

    A row carries the rule it was written under. A row written before the rule was recorded
    (``seed_rule`` NULL, migration 041) has none to contradict: it is read from its tracker's
    economy now — ``time_only`` when it says so, ``time_or_ratio`` otherwise, and ``unknown`` when
    its tracker declares no economy any more (the rules are not written, operator ruling O-3 B).

    Args:
        obligation: The obligation row.
        economies: Each tracker's economy now (``acquire.standing.tracker_economies``).

    Returns:
        ``"time_or_ratio"``, ``"time_only"`` or ``"unknown"``.
    """
    if obligation.seed_rule is not None:
        return obligation.seed_rule
    return written_rule(economies.get(obligation.source_tracker))


def rules_unwritten(obligation: SeedObligation, economies: Mapping[str, TrackerEconomyConfig]) -> bool:
    """Say whether *obligation*'s seeding rules are not written: the row's arm of « unknown » (row 832).

    The deciders that free files read it (``acquire.delete_authority``: the shared predicate and the
    delete permit), with the row's own tracker: a row of a tracker that declares no economy now (a
    cross-seed's, one whose economy was removed, one written before migration 041), or whose rule
    reads ``unknown`` (:func:`rule_of`): nothing is known of what it owes, so it frees nothing.

    Args:
        obligation: The obligation row.
        economies: Each tracker's economy now (``acquire.standing.tracker_economies``).

    Returns:
        ``True`` when the row's tracker declares no economy or its rule reads ``unknown``.
    """
    return obligation.source_tracker not in economies or rule_of(obligation, economies) == "unknown"


def met_under(
    obligation: SeedObligation, item: TorrentItem, rule: SeedRule, economies: Mapping[str, TrackerEconomyConfig]
) -> SatisfiedBy | None:
    """Say which arm *obligation* is met by under its own rule (:func:`rule_of`).

    Args:
        obligation: The obligation, carrying its snapshot floors and rule.
        item: The client's view of the torrent.
        rule: The margins of « met » (see :class:`SeedRule`).
        economies: Each tracker's economy now.

    Returns:
        ``None`` for an ``unknown`` row (nothing meets a rule that is not written); for a
        ``time_only`` row, :func:`met_by` with the ratio arm off; else :func:`met_by`.
    """
    kind = rule_of(obligation, economies)
    if kind == "unknown":
        return None
    if kind == "time_only":
        rule = replace(rule, count_ratio=False)
    return met_by(obligation, item, rule)


def _adopt_written_rules(
    store: AcquireStore, obligation: SeedObligation, economies: Mapping[str, TrackerEconomyConfig]
) -> SeedObligation:
    """Give an ``unknown`` row its tracker's rule and floors, once that tracker's rules are written.

    A row written while its tracker declared no economy (a cross-seed's, migration 041) is met by
    nothing; it is not stuck for ever: the first pass that finds an economy for its tracker writes
    that rule and those floors on the row, ONCE (the store only rewrites an ``unknown`` row), and
    the row carries them from then on.

    Args:
        store: The acquire store.
        obligation: An unreleased row read at the start of the pass, with an id.
        economies: Each tracker's economy now.

    Returns:
        The row as the pass must judge it: with the adopted rule and floors when they were written
        by this call, else unchanged.
    """
    economy = economies.get(obligation.source_tracker)
    if obligation.seed_rule != "unknown" or economy is None or obligation.id is None:
        return obligation
    adopted_rule = written_rule(economy)
    adopted = replace(
        obligation,
        seed_rule=adopted_rule,
        min_seed_time_s=economy.min_seed_time,
        min_ratio=economy.min_ratio,
    )
    if not store.seed.adopt_rule(obligation.id, adopted_rule, adopted.min_seed_time_s, adopted.min_ratio):
        return obligation
    log.info(
        "acquire.obligations.rule_adopted",
        info_hash=obligation.info_hash,
        tracker=obligation.source_tracker,
        rule_before=obligation.seed_rule,
        rule_after=adopted.seed_rule,
        min_seed_time_s_before=obligation.min_seed_time_s,
        min_seed_time_s_after=adopted.min_seed_time_s,
        min_ratio_before=obligation.min_ratio,
        min_ratio_after=adopted.min_ratio,
    )
    return adopted


def met_by(obligation: SeedObligation, item: TorrentItem, rule: SeedRule) -> SatisfiedBy | None:
    """Say which arm of the rule *obligation* is met by, from what the client reports for *item*.

    Seed time is judged first: a torrent that clears both arms is met ``"seedTime"``.

    Args:
        obligation: The obligation, carrying its snapshot floors.
        item: The client's view of the torrent.
        rule: The reading of « met » (see :class:`SeedRule`).

    Returns:
        ``"seedTime"`` when ``item.seeding_time_s >= min_seed_time_s + grace_s`` (``None`` seeding
        time never counts), else ``"ratio"`` when ``rule.count_ratio`` and
        ``item.ratio >= min_ratio + rule.ratio_margin``, else ``None``.
    """
    seeded = item.seeding_time_s
    if seeded is not None and seeded >= obligation.min_seed_time_s + rule.grace_s:
        return "seedTime"
    if rule.count_ratio and item.ratio >= obligation.min_ratio + rule.ratio_margin:
        return "ratio"
    return None


def is_met(obligation: SeedObligation, item: TorrentItem, rule: SeedRule) -> bool:
    """Say whether *obligation* is met by what the client reports for *item*.

    Args:
        obligation: The obligation, carrying its snapshot floors.
        item: The client's view of the torrent.
        rule: The reading of « met » (see :class:`SeedRule`).

    Returns:
        ``True`` when :func:`met_by` names an arm.
    """
    return met_by(obligation, item, rule) is not None


@dataclass(frozen=True)
class ObligationSweepReport:
    """What one sweep pass did.

    Attributes:
        open: Unreleased obligations at the start of the pass.
        satisfied: Obligations stamped ``satisfied_at``.
        marked_absent: Obligations whose torrent was seen missing for the first time.
        released: Obligations stamped ``released_at``.
        client_error: ``True`` when the client failed and nothing was written.
        backfilled: Rows the back-fill wrote for a torrent the client holds (row 873).
        written_absent: ``unknown`` rows the back-fill wrote, marked absent, for a filed torrent gone
            from the client.
        backfill_skipped: Torrents held with no row possible (tracker unresolved, no ``added_on``).
        backfill_error: ``True`` when the back-fill failed (a store read raised): it wrote what it
            had written, and the pass judged the rows as before.
    """

    open: int
    satisfied: int
    marked_absent: int
    released: int
    client_error: bool
    backfilled: int = 0
    written_absent: int = 0
    backfill_skipped: int = 0
    backfill_error: bool = False


def _running_pairs(store: AcquireStore) -> list[CrossSeedPair]:
    """Return the active pairs that name a client entry.

    Fail-soft: the obligations are settled whatever the pair table answers.

    Args:
        store: The acquire store.

    Returns:
        The pairs, empty when the table cannot be read.
    """
    try:
        return [p for p in store.cross_seed_pairs.all() if p.state == "active" and p.entry_hash is not None]
    except Exception:  # fail-soft: the next pass reads them again
        log.warning("acquire.obligations.pairs_unreadable", exc_info=True)
        return []


def _stop_gone(store: AcquireStore, pair: CrossSeedPair, now: int) -> None:
    """Exclude and stop one running pair whose cross-seed left the client outside the application.

    Args:
        store: The acquire store.
        pair: The pair whose entry is confirmed gone.
        now: Unix epoch seconds of the pass.
    """
    # Excluded first: a stop that then fails leaves a pair the engine will not put back.
    store.cross_seed_pairs.exclude_pair(pair.source_hash, pair.tracker)
    store.cross_seed_pairs.stop(pair.source_hash, pair.tracker, "gone", now)
    log.info("acquire.obligations.pair_gone", info_hash=pair.source_hash, tracker=pair.tracker)


def _stop_released_pairs(store: AcquireStore, entry_hash: str, now: int) -> None:
    """Stop the running pairs of an entry whose obligation was just released as gone.

    Fail-soft: the release stands whatever the pair table answers. A pair left running has no
    obligation any more, so its own clock takes it from the next pass.

    Args:
        store: The acquire store.
        entry_hash: The info-hash of the entry confirmed gone.
        now: Unix epoch seconds of the pass.
    """
    try:
        for pair in store.cross_seed_pairs.by_entry(entry_hash):
            if pair.state == "active":
                _stop_gone(store, pair, now)
    except Exception:  # fail-soft: the release is written; the pass goes on
        log.warning("acquire.obligations.pair_stop_failed", info_hash=entry_hash, exc_info=True)


def _time_pairs(
    store: AcquireStore,
    pairs: Sequence[CrossSeedPair],
    *,
    obliged: Collection[str],
    held: Collection[str],
    now: int,
    confirm_absent_after_s: int,
) -> None:
    """Run the absence clock of the running pairs whose entry has no obligation of its own.

    Fail-soft, pair by pair: a write that fails is retried by the next pass.

    Args:
        store: The acquire store.
        pairs: The running pairs read at the start of the pass.
        obliged: The lower-case hashes with an unreleased obligation: timed there, never here.
        held: The lower-case hashes the client holds, in this instance's scope or not.
        now: Unix epoch seconds of the pass.
        confirm_absent_after_s: How long an entry must stay absent before its pair is stopped.
    """
    for pair in pairs:
        try:
            if pair.entry_hash in obliged or pair.entry_hash in held:
                if pair.absent_since is not None:
                    store.cross_seed_pairs.clear_absent(pair.source_hash, pair.tracker)
            elif pair.absent_since is None:
                store.cross_seed_pairs.mark_absent(pair.source_hash, pair.tracker, now)
            elif now - pair.absent_since >= confirm_absent_after_s:
                _stop_gone(store, pair, now)
        except Exception:  # fail-soft: one pair's write never ends the pass
            log.warning("acquire.obligations.pair_stop_failed", info_hash=pair.entry_hash, exc_info=True)


def sweep_obligations(
    store: AcquireStore,
    client: _SweepClient,
    *,
    now: int,
    rule: SeedRule,
    event_bus: EventBus,
    scope: ClientScope | None,
    economies: Mapping[str, TrackerEconomyConfig],
    confirm_absent_after_s: int = DEFAULT_CONFIRM_ABSENT_AFTER_S,
    tracker_of: Callable[[TorrentItem], str | None] | None = None,
) -> ObligationSweepReport:
    """Run one sweep pass over the unreleased obligations and the running cross-seed pairs.

    Args:
        store: The acquire store (``store.seed`` and ``store.cross_seed_pairs`` are read and written).
        client: A torrent client answering ``get_by_hashes``.
        now: Unix epoch seconds stamped on every write of this pass.
        rule: The margins of « met »; each row is read under its own rule (:func:`met_under`).
        event_bus: Bus the ``SeedObligationSatisfied`` / ``SeedObligationReleased``
            events are emitted on, one per write that changed a row.
        confirm_absent_after_s: How long a torrent must stay absent before its
            obligation is released, or its pair stopped.
        scope: REQUIRED — what this instance owns in a shared client, or ``None`` (the whole
            client, as before); never defaulted, so a caller
            cannot silently act unscoped. Under a scope an obligation whose torrent sits in
            another category is left alone — neither settled, marked absent nor
            released — because that torrent is not ours to judge.
        economies: Each tracker's economy now (``acquire.standing.tracker_economies``): read for a
            row that records no rule (:func:`rule_of`), and to give an ``unknown`` row the rules its
            tracker has since written (:func:`_adopt_written_rules`).
        tracker_of: The tracker resolver (:meth:`EntryTracker.of`): given, the pass first writes the
            rows no writer recorded (:func:`~personalscraper.acquire.obligation_backfill.backfill_obligations`,
            row 873), so this very pass judges them; ``None`` writes none (a caller with no
            configuration to resolve trackers from).

    Returns:
        The :class:`ObligationSweepReport` of the pass.
    """
    # Imported here: the back-fill module imports this one's rule writer.
    from personalscraper.acquire.obligation_backfill import BackfillReport, backfill_obligations  # noqa: PLC0415

    backfill = BackfillReport()
    backfill_error = False
    if tracker_of is not None:
        try:
            backfill = backfill_obligations(
                store, cast("BackfillClient", client), now=now, scope=scope, tracker_of=tracker_of, economies=economies
            )
        except Exception:  # noqa: BLE001 — fail-soft: a back-fill that fails leaves the sweep's own work to run
            log.warning("acquire.obligations.backfill_error", exc_info=True)
            backfill_error = True
    open_rows = store.seed.list_unreleased()
    pairs = _running_pairs(store)
    obliged = {o.info_hash.lower() for o in open_rows}
    wanted = obliged | {p.entry_hash for p in pairs if p.entry_hash is not None}
    # The back-fill's counts, carried by every report the pass returns.
    tally = ObligationSweepReport(
        0,
        0,
        0,
        0,
        client_error=False,
        backfilled=backfill.backfilled,
        written_absent=backfill.written_absent,
        backfill_skipped=backfill.skipped,
        backfill_error=backfill_error,
    )
    if not wanted:
        return tally

    try:
        items, foreign = lookup_scoped(client, wanted, scope)
    except Exception:  # fail-soft: a client failure ends the pass with no write, the next tick retries
        log.warning("acquire.obligations.client_error", open=len(open_rows), exc_info=True)
        return replace(tally, open=len(open_rows), client_error=True)
    by_hash = {i.hash.lower(): i for i in items}

    satisfied = marked_absent = released = 0
    for obligation in open_rows:
        if obligation.id is None:  # a row read back from the store always has one
            continue
        if obligation.info_hash.lower() in foreign:
            continue
        item = by_hash.get(obligation.info_hash.lower())
        if item is not None:
            if obligation.absent_since is not None:
                store.seed.clear_absent(obligation.id)
            # The torrent's own figures, as this pass read them (O-12). A client that does not
            # report a seeding time leaves the previous read: 0 would be a false figure.
            if item.seeding_time_s is not None:
                store.seed.record_observed(obligation.id, item.ratio, item.seeding_time_s, now)
            # An unmet row is judged under the rule and floors it holds once adoption had its say.
            by = (
                met_under(_adopt_written_rules(store, obligation, economies), item, rule, economies)
                if obligation.satisfied_at is None
                else None
            )
            if by is not None and store.seed.mark_satisfied(obligation.id, now, by):
                satisfied += 1
                event_bus.emit(
                    SeedObligationSatisfied(
                        info_hash=obligation.info_hash, source_tracker=obligation.source_tracker, satisfied_by=by
                    )
                )
        elif obligation.absent_since is None:
            marked_absent += store.seed.mark_absent(obligation.id, now)
        elif now - obligation.absent_since >= confirm_absent_after_s:
            if store.seed.release(obligation.id, now, "goneFromClient"):
                released += 1
                # Before the event: whoever reads on hearing it sees the pair stopped.
                _stop_released_pairs(store, obligation.info_hash, now)
                event_bus.emit(
                    SeedObligationReleased(
                        info_hash=obligation.info_hash,
                        source_tracker=obligation.source_tracker,
                        released_by="goneFromClient",
                    )
                )

    _time_pairs(
        store,
        pairs,
        obliged=obliged,
        held=by_hash.keys() | foreign,
        now=now,
        confirm_absent_after_s=confirm_absent_after_s,
    )

    log.info(
        "acquire.obligations.swept",
        open=len(open_rows),
        satisfied=satisfied,
        marked_absent=marked_absent,
        released=released,
        backfilled=tally.backfilled,
        written_absent=tally.written_absent,
        backfill_skipped=tally.backfill_skipped,
        backfill_error=tally.backfill_error,
    )
    return replace(tally, open=len(open_rows), satisfied=satisfied, marked_absent=marked_absent, released=released)
