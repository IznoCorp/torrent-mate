"""Seed-obligation sweep: the single writer of ``satisfied_at`` and ``released_at``.

One pass asks the torrent client ONCE about every unreleased obligation
(``released_at`` NULL, met or not):

* a torrent the client still holds, whose floor is reached (:func:`met_by`),
  gets ``satisfied_at`` and ``satisfied_by``, the arm that was met (an obligation already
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

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire.events import SeedObligationReleased, SeedObligationSatisfied
from personalscraper.api.torrent._base import lookup_scoped
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import CrossSeedPair, SatisfiedBy, SeedObligation
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.conf.models.api_config import TorrentScope
    from personalscraper.core.event_bus import EventBus

log = get_logger("acquire.obligations")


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
    """

    open: int
    satisfied: int
    marked_absent: int
    released: int
    client_error: bool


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
    scope: TorrentScope | None,
    confirm_absent_after_s: int = 1800,
) -> ObligationSweepReport:
    """Run one sweep pass over the unreleased obligations and the running cross-seed pairs.

    Args:
        store: The acquire store (``store.seed`` and ``store.cross_seed_pairs`` are read and written).
        client: A torrent client answering ``get_by_hashes``.
        now: Unix epoch seconds stamped on every write of this pass.
        rule: The reading of « met ».
        event_bus: Bus the ``SeedObligationSatisfied`` / ``SeedObligationReleased``
            events are emitted on, one per write that changed a row.
        confirm_absent_after_s: How long a torrent must stay absent before its
            obligation is released, or its pair stopped.
        scope: REQUIRED — what this instance owns in a shared client, or ``None`` (the whole
            client, as before); never defaulted, so a caller
            cannot silently act unscoped. Under a scope an obligation whose torrent sits in
            another category is left alone — neither settled, marked absent nor
            released — because that torrent is not ours to judge.

    Returns:
        The :class:`ObligationSweepReport` of the pass.
    """
    open_rows = store.seed.list_unreleased()
    pairs = _running_pairs(store)
    obliged = {o.info_hash.lower() for o in open_rows}
    wanted = obliged | {p.entry_hash for p in pairs if p.entry_hash is not None}
    if not wanted:
        return ObligationSweepReport(0, 0, 0, 0, client_error=False)

    try:
        items, foreign = lookup_scoped(client, wanted, scope)
    except Exception:  # fail-soft: a client failure ends the pass with no write, the next tick retries
        log.warning("acquire.obligations.client_error", open=len(open_rows), exc_info=True)
        return ObligationSweepReport(len(open_rows), 0, 0, 0, client_error=True)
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
            by = met_by(obligation, item, rule) if obligation.satisfied_at is None else None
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
    )
    return ObligationSweepReport(len(open_rows), satisfied, marked_absent, released, client_error=False)
