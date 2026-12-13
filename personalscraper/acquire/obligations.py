"""Seed-obligation sweep: the single writer of ``satisfied_at`` and ``released_at``.

Nothing in prod stamped the ledger: every obligation stayed open for ever, those
met and those whose torrent had left the client alike. One pass asks the torrent
client ONCE about every unreleased obligation (``released_at`` NULL, met or not):

* a torrent the client still holds, whose floor is reached (:func:`met_by`), gets
  ``satisfied_at`` (an obligation already satisfied is never re-stamped);
* a torrent the client does not hold is marked absent at the first pass and
  released once it has stayed absent for ``confirm_absent_after_s``, met or not
  (released means the torrent is gone, the reason logged as ``goneFromClient``). A
  client restarting and answering before its torrents are loaded must not release
  anything: a FALSE release lets the disk cleaner delete files a torrent still
  seeds (``DeleteAuthority`` stops vetoing a released row);
* a client error ends the pass with no write (fail-soft, logged).

``dry_run`` reads the same and writes nothing, counting what a real pass would do.
Pure of any clock: the caller passes ``now``. No event is emitted: the bus's
seed-obligation handlers post to Telegram, and a sweep announces nothing there.

Backport of develop's ``acquire/obligations.py`` (K0 sweep), without its cross-seed
pairs, client scope and events, which prod does not have.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import SeedObligation
    from personalscraper.api.torrent._base import TorrentItem

log = get_logger("acquire.obligations")

#: The reason a release is logged with: the sweep saw the torrent absent from the
#: client for the confirmation delay. Develop's ``released_by`` names it the same.
RELEASED_GONE_FROM_CLIENT = "goneFromClient"

#: How long a torrent must stay absent before its obligation is released (two hourly passes).
DEFAULT_CONFIRM_ABSENT_AFTER_S = 1800


class _SweepClient(Protocol):
    """The slice of a torrent client the sweep reads."""

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents matching *hashes* (any state)."""
        ...


@dataclass(frozen=True)
class SeedRule:
    """How « an obligation is met » is read (the operator's O4 ruling).

    Met when the seconds really seeded reach the floor, OR when the torrent's
    ratio reaches the floor plus a safety margin.

    Attributes:
        ratio_margin: Added to ``min_ratio`` on the ratio arm (0.1: C411's 1.0
            becomes 1.1), so a torrent counted as met is never one the tracker
            still sees just under its ratio.
    """

    ratio_margin: float


#: The rule the sweep applies (operator's O4 ruling, 2026-10-03, as on develop).
DEFAULT_SEED_RULE = SeedRule(ratio_margin=0.1)


def met_by(obligation: SeedObligation, item: TorrentItem, rule: SeedRule) -> Literal["seedTime", "ratio"] | None:
    """Say which arm of the rule *obligation* is met by, from what the client reports for *item*.

    Args:
        obligation: The obligation, carrying its snapshot floors.
        item: The client's view of the torrent.
        rule: The reading of « met ».

    Returns:
        ``"seedTime"`` when ``item.seeding_time_s >= min_seed_time_s`` (``None`` never
        counts), else ``"ratio"`` when ``item.ratio >= min_ratio + rule.ratio_margin``,
        else ``None``.
    """
    seeded = item.seeding_time_s
    if seeded is not None and seeded >= obligation.min_seed_time_s:
        return "seedTime"
    if item.ratio >= obligation.min_ratio + rule.ratio_margin:
        return "ratio"
    return None


@dataclass(frozen=True)
class ObligationSweepReport:
    """What one sweep pass did (or would do, under ``dry_run``).

    Attributes:
        open: Unreleased obligations at the start of the pass.
        satisfied: Obligations stamped ``satisfied_at``.
        marked_absent: Obligations whose torrent was seen missing for the first time.
        released: Obligations stamped ``released_at``.
        client_error: ``True`` when the client failed and nothing was written.
        dry_run: ``True`` when nothing was written by design.
    """

    open: int
    satisfied: int
    marked_absent: int
    released: int
    client_error: bool
    dry_run: bool = False


def sweep_obligations(
    store: AcquireStore,
    client: _SweepClient,
    *,
    now: int,
    rule: SeedRule = DEFAULT_SEED_RULE,
    confirm_absent_after_s: int = DEFAULT_CONFIRM_ABSENT_AFTER_S,
    dry_run: bool = False,
) -> ObligationSweepReport:
    """Run one sweep pass over the unreleased obligations.

    Args:
        store: The acquire store (``store.seed`` is read and written).
        client: A torrent client answering ``get_by_hashes``.
        now: Unix epoch seconds stamped on every write of this pass.
        rule: The reading of « met ».
        confirm_absent_after_s: How long a torrent must stay absent before its
            obligation is released.
        dry_run: Read and count, write nothing.

    Returns:
        The :class:`ObligationSweepReport` of the pass.
    """
    open_rows = store.seed.list_unreleased()
    if not open_rows:
        return ObligationSweepReport(0, 0, 0, 0, client_error=False, dry_run=dry_run)

    try:
        items = client.get_by_hashes({o.info_hash.lower() for o in open_rows})
    except Exception:  # fail-soft: a client failure ends the pass with no write, the next tick retries
        log.warning("acquire.obligations.client_error", open=len(open_rows), exc_info=True)
        return ObligationSweepReport(len(open_rows), 0, 0, 0, client_error=True, dry_run=dry_run)
    by_hash = {i.hash.lower(): i for i in items}

    satisfied = marked_absent = released = 0
    for obligation in open_rows:
        if obligation.id is None:  # list_unreleased always selects it
            continue
        item = by_hash.get(obligation.info_hash.lower())
        if item is not None:
            if obligation.absent_since is not None and not dry_run:
                store.seed.clear_absent(obligation.id)
            by = met_by(obligation, item, rule) if obligation.satisfied_at is None else None
            if by is not None and (dry_run or store.seed.mark_satisfied(obligation.id, now)):
                satisfied += 1
                log.info(
                    "acquire.obligations.satisfied",
                    info_hash=obligation.info_hash,
                    satisfied_by=by,
                    seeding_time_s=item.seeding_time_s,
                    ratio=item.ratio,
                    dry_run=dry_run,
                )
        elif obligation.absent_since is None:
            marked_absent += 1 if dry_run else store.seed.mark_absent(obligation.id, now)
        elif now - obligation.absent_since >= confirm_absent_after_s:
            if dry_run or store.seed.mark_released(obligation.id, now):
                released += 1
                log.info(
                    "acquire.obligations.released",
                    info_hash=obligation.info_hash,
                    reason=RELEASED_GONE_FROM_CLIENT,
                    was_satisfied=obligation.satisfied_at is not None,
                    dry_run=dry_run,
                )

    log.info(
        "acquire.obligations.swept",
        open=len(open_rows),
        satisfied=satisfied,
        marked_absent=marked_absent,
        released=released,
        dry_run=dry_run,
    )
    return ObligationSweepReport(len(open_rows), satisfied, marked_absent, released, False, dry_run)
