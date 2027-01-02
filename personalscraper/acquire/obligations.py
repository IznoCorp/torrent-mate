"""Seed-obligation sweep: the single writer of ``satisfied_at`` and ``released_at``.

One pass asks the torrent client ONCE about every unreleased obligation
(``released_at`` NULL, met or not):

* a torrent the client still holds, whose floor is reached under the row's own rule
  (:func:`judge`, under the stricter of its written rule and today's: a ``time_only`` row is never met by ratio, an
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
  removed outside the application does not come back by itself. A row known owed when the torrent
  left (:func:`owed_now`: a pass saw it seed, it was never stamped met, and the wall clock misses its
  floor) is stamped broken with that release and announced (``SeedObligationBreached``): seeding
  stopped while it was owed. A row whose rules are not written, and one no pass ever saw seeding (its
  download may never have completed), are unknown, never stamped;
* a running pair whose entry has no unreleased obligation is looked up in the same call
  and confirmed gone the same way, on its own ``absent_since``. An entry with an
  obligation is timed by the obligation alone;
* a torrent the client lists while its files left the disk is judged by the table of
  :mod:`personalscraper.acquire.lost_files`: its row is broken once the loss is confirmed, and runs again once
  the client seeds the files put back. The row stays unreleased, the torrent and the files untouched;
* a client error ends the pass with no write (fail-soft, logged).

Pure of any clock: the caller passes ``now``. After each write that changed a row
it emits ``SeedObligationSatisfied`` / ``SeedObligationBreached`` / ``SeedObligationReleased`` on the bus (never
before the write, never for a pass that wrote nothing).

Import direction: acquire/ only; the client arrives through the narrow
:class:`_SweepClient` port.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Literal, Protocol, cast

from personalscraper.acquire.events import (
    LostSeedMoved,
    SeedObligationBreached,
    SeedObligationReleased,
    SeedObligationSatisfied,
)
from personalscraper.acquire.grab_obligation import confirm, unconfirmed, withdraw
from personalscraper.acquire.lost_files import Disk, Loss, LossMarks, client_says, disk_says, judge_loss
from personalscraper.api.torrent._base import lookup_scoped
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from pathlib import Path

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


#: How strict each rule is: nothing meets ``unknown``, seed time alone is stricter than seed time or ratio.
_STRICTNESS: dict[SeedRuleName, int] = {"time_or_ratio": 0, "time_only": 1, "unknown": 2}

#: Which rule a row is judged under, as the panel says it (row 960): the written one and today's are the same,
#: today's is the stricter, the written one is, or each is stricter on one floor (the max per floor mixes them).
RuleShown = Literal["same", "today", "written", "mixed"]


@dataclass(frozen=True)
class RuleTerms:
    """One rule: what meets it, and its floors.

    Attributes:
        seed_rule: What meets it (:data:`~personalscraper.acquire.domain.SeedRuleName`).
        min_seed_time_s: The seed-time floor, in seconds.
        min_ratio: The per-torrent ratio floor (the margin not added).
    """

    seed_rule: SeedRuleName
    min_seed_time_s: int
    min_ratio: float


@dataclass(frozen=True)
class BindingRule:
    """The rule a row is judged under: the STRICTER of the one written on it and its tracker's today (row 960).

    Attributes:
        binding: The rule that judges: per floor the higher, and the stricter kind.
        written: The rule written on the row (its kind read from today's economy when the row records none).
        today: The tracker's rule today; ``None`` when it declares no economy, or the row is not judged again.
        shown: Which of them the binding rule is (:data:`RuleShown`).
    """

    binding: RuleTerms
    written: RuleTerms
    today: RuleTerms | None
    shown: RuleShown


@dataclass(frozen=True)
class Figures:
    """What the torrent has done: its own ratio and seed time, as the client reports them.

    Attributes:
        ratio: The torrent's ratio; ``None`` when not read.
        seeding_time_s: The seconds it has seeded; ``None`` when not read.
    """

    ratio: float | None
    seeding_time_s: int | None


@dataclass(frozen=True)
class Verdict:
    """Whether a row is met: THE one answer every reader that frees files or says « met » takes (row 960).

    Attributes:
        met: The row owes nothing more.
        by: The arm that holds: the stamp's while it stands, else the one today's rule is met by; ``None`` when
            unmet, met by the wall clock, or stamped with no cause recorded.
        stamp_holds: Met, and the sweep's stamp (``satisfied_at``) stands as the moment it was met.
        met_earlier: Stamped met under the rule written on the row, owed under the binding one.
        unwritten: The row's rules are not written (:func:`rules_unwritten`): it frees nothing.
        rule: The rule it was judged under.
        nothing_owed: The row is a cross-seed's: it owes nothing at all (``met`` is then ``True``, by no arm).
    """

    met: bool
    by: SatisfiedBy | None
    stamp_holds: bool
    met_earlier: bool
    unwritten: bool
    rule: BindingRule
    nothing_owed: bool = False


def _stricter(left: SeedRuleName, right: SeedRuleName) -> SeedRuleName:
    """Return the stricter of two rules.

    Args:
        left: One rule.
        right: The other.

    Returns:
        The one fewer things meet; *left* on a tie.
    """
    return right if _STRICTNESS[right] > _STRICTNESS[left] else left


def _compared(terms: RuleTerms, kind: SeedRuleName) -> tuple[int, int, float | None]:
    """The parts of *terms* that judge under a rule of *kind*: a ratio floor no ratio meets is no part.

    Args:
        terms: A rule.
        kind: The binding rule's kind.

    Returns:
        Its strictness, seed-time floor, and ratio floor (``None`` unless *kind* counts the ratio).
    """
    return _STRICTNESS[terms.seed_rule], terms.min_seed_time_s, terms.min_ratio if kind == "time_or_ratio" else None


def _shown(written: RuleTerms, today: RuleTerms, binding: RuleTerms) -> RuleShown:
    """Say which rule *binding* is.

    Args:
        written: The rule written on the row.
        today: The tracker's rule today.
        binding: Their stricter, floor by floor.

    Returns:
        ``same`` when the two judge alike, else ``today``, ``written`` or ``mixed``.
    """
    kind = binding.seed_rule
    said, now, held = _compared(written, kind), _compared(today, kind), _compared(binding, kind)
    if said == now:
        return "same"
    if held == now:
        return "today"
    return "written" if held == said else "mixed"


def binding_rule(obligation: SeedObligation, economies: Mapping[str, TrackerEconomyConfig] | None) -> BindingRule:
    """Read the rule *obligation* is judged under: the stricter of its written one and today's (row 960).

    The row keeps the floors it was written with (an audit); its tracker's rule today is read beside them, and
    the higher of each floor and the stricter kind judge: a row is never read met under a floor lower than
    today's rule, nor today's under one lower than the row's. A row that records no rule takes today's kind
    (:func:`rule_of`). A released or breached row is a done act, never judged again: its written rule stands.

    Args:
        obligation: The row.
        economies: Each tracker's economy now; ``None`` for a reader that reads none (its rule stays the row's).

    Returns:
        The binding rule; ``shown`` is ``same`` whenever no rule of today is read beside the row's, or the
        binding one is ``unknown`` (the screens say the rules are not written).
    """
    today_economy = None if economies is None else economies.get(obligation.source_tracker)
    written_kind = obligation.seed_rule or (written_rule(today_economy) if economies is not None else "time_or_ratio")
    written = RuleTerms(written_kind, obligation.min_seed_time_s, obligation.min_ratio)
    done = obligation.released_at is not None or obligation.breached_at is not None
    if economies is None or done:
        return BindingRule(written, written, None, "same")
    if today_economy is None:
        # No economy today: the rules are not written (operator ruling O-3 B), nothing meets the row.
        return BindingRule(replace(written, seed_rule="unknown"), written, None, "same")
    today = RuleTerms(written_rule(today_economy), today_economy.min_seed_time, today_economy.min_ratio)
    binding = RuleTerms(
        _stricter(written.seed_rule, today.seed_rule),
        max(written.min_seed_time_s, today.min_seed_time_s),
        max(written.min_ratio, today.min_ratio),
    )
    shown: RuleShown = "same" if binding.seed_rule == "unknown" else _shown(written, today, binding)
    return BindingRule(binding, written, today, shown)


def _arm(terms: RuleTerms, figures: Figures, margins: SeedRule) -> SatisfiedBy | None:
    """Say which arm of *terms* the figures meet; seed time is judged first.

    Args:
        terms: The rule.
        figures: What the torrent has done.
        margins: The margins of « met » (see :class:`SeedRule`).

    Returns:
        ``"seedTime"`` when the seconds seeded reach the floor plus the grace (``None`` never does), else
        ``"ratio"`` when the rule and the margins count the ratio and it reaches the floor plus the margin,
        else ``None``. An ``unknown`` rule is met by nothing.
    """
    if terms.seed_rule == "unknown":
        return None
    seeded = figures.seeding_time_s
    if seeded is not None and seeded >= terms.min_seed_time_s + margins.grace_s:
        return "seedTime"
    counts = margins.count_ratio and terms.seed_rule == "time_or_ratio"
    if counts and figures.ratio is not None and figures.ratio >= terms.min_ratio + margins.ratio_margin:
        return "ratio"
    return None


def _stamp_holds(obligation: SeedObligation, rule: BindingRule) -> bool:
    """Say whether the sweep's stamp proves the row met under the binding rule too.

    Args:
        obligation: A stamped row.
        rule: Its binding rule.

    Returns:
        For a stamp by seed time, whether the written seed-time floor is no lower than the binding one; by
        ratio, whether the binding rule counts the ratio and the written ratio floor is no lower; with no
        cause recorded (met before migration 029), whether the binding rule is the written one.
    """
    binding, written = rule.binding, rule.written
    if obligation.satisfied_by == "seedTime":
        return written.min_seed_time_s >= binding.min_seed_time_s
    if obligation.satisfied_by == "ratio":
        return binding.seed_rule == "time_or_ratio" and written.min_ratio >= binding.min_ratio
    return binding == written


def _observed(obligation: SeedObligation) -> Figures | None:
    """The torrent's figures as the sweep last read them, when they still say what it does.

    Args:
        obligation: The row.

    Returns:
        ``None`` when the sweep never read them (a row the reprise carried) or the torrent has since left the
        client (``absent_since``): stale figures prove nothing, and the row can then only keep.
    """
    if obligation.observed_at is None or obligation.absent_since is not None:
        return None
    return Figures(obligation.observed_ratio, obligation.observed_seed_time_s)


def judge(
    obligation: SeedObligation,
    economies: Mapping[str, TrackerEconomyConfig] | None,
    *,
    figures: Figures | None = None,
    now: int | None = None,
    margins: SeedRule = DEFAULT_SEED_RULE,
) -> Verdict:
    """Say whether *obligation* is met: THE one judgement of a row (row 960), the sweep's and every reader's.

    * A cross-seed's row (``cross_seed_of``) owes nothing, whatever it holds: it downloaded nothing (operator
      ruling 2027-01-01). How long its files are kept for being shared is :func:`files_hold`'s question.
    * A row whose rules are not written (:func:`rules_unwritten`) frees nothing; its stamp is said as it is,
      and each reader keeps on ``unwritten``.
    * A released or breached row, or one read with no economy, is not judged again: its stamp stands, and an
      unstamped one is met only by the wall clock on its written seed-time floor (when *now* is given).
    * A stamped row is met while its stamp holds under the binding rule (:func:`_stamp_holds`); otherwise it is
      judged again on *figures*, or the sweep's last fresh reading of them, under the binding rule, and owed
      when they miss it or are stale (``met_earlier``).
    * An unstamped row is met when *figures* (the sweep's live reading) meet the binding rule, or, with no
      figures, *now* given and a row no sweep ever read, when the binding seed-time floor has elapsed since
      it was written (K5 O-13). A row whose torrent has left the client (``absent_since``) is NOT met by the
      wall clock (row 976): the sweep settles it once the absence is confirmed (released, or stamped
      broken), and until then the permit freed its files while Trackers said it owed. The settlement itself
      (:func:`owed_now`) reads the wall clock on a copy of the row with no absence. A row the sweep
      reads is never met by the wall clock: its torrent may have seeded less than the time elapsed since its
      writing (its download took a part of it), and the permit would free files the panel says owed.

    Args:
        obligation: The row.
        economies: Each tracker's economy now; ``None`` reads the row's own rule alone.
        figures: What the client reports of the torrent now; ``None`` reads the row's last observation.
        now: Unix epoch seconds for the wall-clock arm; ``None`` reads no wall clock.
        margins: The margins of « met » (see :class:`SeedRule`).

    Returns:
        The :class:`Verdict`.
    """
    rule = binding_rule(obligation, economies)
    if obligation.cross_seed_of is not None:
        return Verdict(True, None, False, met_earlier=False, unwritten=False, rule=rule, nothing_owed=True)
    stamped = obligation.satisfied_at is not None
    if economies is not None and rules_unwritten(obligation, economies):
        by = obligation.satisfied_by if stamped else None
        return Verdict(stamped, by, stamped, met_earlier=False, unwritten=True, rule=rule)
    # A released or breached row, and a reader that reads no economy, keep the written rule: no rule of today.
    rejudged = rule.today is not None
    if stamped and (not rejudged or _stamp_holds(obligation, rule)):
        return Verdict(True, obligation.satisfied_by, True, met_earlier=False, unwritten=False, rule=rule)
    read = _observed(obligation)
    seen = figures if figures is not None else (read if stamped else None)
    arm = None if seen is None else _arm(rule.binding, seen, margins)
    if stamped:
        return Verdict(arm is not None, arm, False, met_earlier=arm is None, unwritten=False, rule=rule)
    if arm is None and figures is None and now is not None and read is None and obligation.absent_since is None:
        elapsed = now - obligation.added_at >= rule.binding.min_seed_time_s
        return Verdict(elapsed, None, False, met_earlier=False, unwritten=False, rule=rule)
    return Verdict(arm is not None, arm, False, met_earlier=False, unwritten=False, rule=rule)


def files_hold(
    obligation: SeedObligation, economies: Mapping[str, TrackerEconomyConfig] | None, *, now: int | None = None
) -> Verdict:
    """Say how long *obligation*'s files are kept: the delete authority's reading of a row.

    A row that is not a cross-seed's keeps them while it owes (:func:`judge`). A cross-seed's owes nothing, but
    its torrent seeds files it shares with its origin: they are kept, as shared, exactly as long as its row
    would have held them, its rules and the figures the sweep last read of it deciding (it is never stamped).
    ``met`` false or ``unwritten`` true keeps.

    Args:
        obligation: The row.
        economies: Each tracker's economy now; ``None`` reads the row's own rule alone.
        now: Unix epoch seconds for the wall-clock arm; ``None`` reads no wall clock.

    Returns:
        The :class:`Verdict` that keeps or frees the files, never one to say what is owed.
    """
    if obligation.cross_seed_of is None:
        return judge(obligation, economies, now=now)
    # The sweep stamps no cross-seed's row: what it would have stamped is read from its figures. A row stamped
    # already keeps its files by its stamp, a broken one included: its figures free nothing.
    stamped = obligation.satisfied_at is not None or obligation.breached_at is not None
    figures = None if stamped else _observed(obligation)
    return judge(replace(obligation, cross_seed_of=None), economies, figures=figures, now=now)


def deadline_of(obligation: SeedObligation, owed_s: int) -> int | None:
    """Date an unmet row: THE one deadline the card, the deletion dialog and the refusal serve.

    A row no sweep ever read is judged by the wall clock on its writing (:func:`judge`), so that instant
    dates it: dated from ``seeding_since``, the refusal named an instant later than the one the permit
    frees the files at. A row whose torrent left the client has no date: the sweep settles it (row 976). A
    row a sweep reads seeding is dated from ``seeding_since``, written once (migration 050): the date does
    not move with the client's seed counter, which an idle torrent does not run with the wall clock. A row
    read while its torrent had not seeded yet has no date: its seeding starts when its download ends.

    Args:
        obligation: The row.
        owed_s: The binding seed time it owes.

    Returns:
        Unix epoch seconds, or ``None`` when no instant can be named.
    """
    if obligation.absent_since is not None:
        # Its torrent left the client: the sweep settles the row once the absence is confirmed, and the
        # permit keeps its files until then (row 976). No instant can be named for that.
        return None
    if _observed(obligation) is None:
        return obligation.added_at + owed_s
    if obligation.seeding_since is not None:
        return obligation.seeding_since + owed_s
    return None


def seeding_since_to_write(obligation: SeedObligation, owed_s: int, seeded: int | None, now: int) -> int | None:
    """Say the ``seeding_since`` a sweep writes on a row it has just read unmet, if any.

    Args:
        obligation: The row, unmet after this pass's judgement.
        owed_s: The binding seed time it owes.
        seeded: The torrent's seed time as this pass read it; ``None`` when the client reports none.
        now: The pass's instant.

    Returns:
        ``now - seeded`` for a row with none yet whose torrent seeds, and for one whose deadline has passed
        while it is still unmet (its torrent did not seed without a break: the date is said again, once);
        ``None`` when the stored instant stands or nothing can be written.
    """
    if seeded is None or seeded <= 0:
        return None
    if obligation.seeding_since is None or obligation.seeding_since + owed_s <= now:
        return now - seeded
    return None


@dataclass(frozen=True)
class Leaving:
    """What the client said of a torrent at the moment the application removed it.

    Attributes:
        completed: Whether its download ever completed.
        share: The part of it downloaded, 1.0 being the whole: what a tracker that counts a download never
            completed reads (:func:`download_owes`).
        figures: Its own ratio and seed time then.
    """

    completed: bool
    share: float
    figures: Figures


def leaving_of(item: TorrentItem) -> Leaving:
    """Read what the client says of *item*, the entry a removal is about to take out.

    Args:
        item: The entry, as the client lists it.

    Returns:
        Whether its download completed (its progress is whole, or the client dates its completion), the
        part downloaded, and its ratio and seed time.
    """
    completed = item.progress >= 1.0 or item.completion_on is not None
    # The larger of the two readings: a torrent whose files left reads 0 % though the tracker counted its bytes.
    share = item.progress
    if item.downloaded_bytes and item.size_bytes > 0:
        share = max(share, item.downloaded_bytes / item.size_bytes)
    return Leaving(completed=completed, share=share, figures=Figures(item.ratio, item.seeding_time_s))


def download_owes(economy: TrackerEconomyConfig | None, leaving: Leaving) -> bool:
    """Say whether a download got far enough for its tracker to count seeding on it: THE one answer.

    A completed one always did. One never completed did from the part its tracker writes
    (``hit_and_run_min_downloaded``); a tracker that writes none counts completed downloads alone.

    Args:
        economy: The tracker's rules, ``None`` when none is written.
        leaving: What the client says of the torrent.

    Returns:
        Whether seeding is counted on it.
    """
    if leaving.completed:
        return True
    least = None if economy is None else economy.hit_and_run_min_downloaded
    return least is not None and leaving.share >= least


#: Why a torrent that received data may not be taken out of the client by the application itself.
type SeedHold = Literal["seeding_owed", "rules_unknown"]


def seed_hold(
    rows: Sequence[SeedObligation],
    tracker: str | None,
    economies: Mapping[str, TrackerEconomyConfig],
    leaving: Leaving,
) -> SeedHold | None:
    """Say why a torrent that received data must stay in the client, ``None`` when taking it out breaks nothing.

    Args:
        rows: Its unreleased obligations.
        tracker: The tracker it runs on, ``None`` when none is resolved.
        economies: Each tracker's economy now.
        leaving: What the client says of it.

    Returns:
        ``rules_unknown`` when no tracker is known for it or one's rules are not written, ``seeding_owed``
        when its download counts (:func:`download_owes`) and an obligation is not met or none was written,
        else ``None``.
    """
    names = {row.source_tracker for row in rows} | ({tracker} if tracker is not None else set())
    if not names or not names <= economies.keys() or any(rules_unwritten(row, economies) for row in rows):
        return "rules_unknown"
    if not any(download_owes(economies[name], leaving) for name in names):
        return None
    if rows and all(judge(row, economies, figures=leaving.figures).met for row in rows):
        return None
    return "seeding_owed"


def _seen_seeding(obligation: SeedObligation) -> bool:
    """Say whether a sweep ever read *obligation*'s torrent with a seed time above zero.

    Args:
        obligation: The row.

    Returns:
        ``False`` for a row no pass observed, or observed only while its torrent had not seeded (it was
        still downloading): nothing then says its download ever completed.
    """
    return obligation.observed_at is not None and (obligation.observed_seed_time_s or 0) > 0


def owed_now(
    obligation: SeedObligation,
    economies: Mapping[str, TrackerEconomyConfig],
    now: int,
    *,
    leaving: Leaving | None = None,
) -> bool:
    """Say whether *obligation* is KNOWN owed at *now*: what a tracker counts broken when the torrent leaves.

    The answer a breach is stamped on. ``True`` only when every one of these holds:

    * the row is open, not broken already, and its rules are written (unknown is never stamped broken);
    * the sweep never stamped it met: a met row stays met, whatever rule its tracker has written since (a
      rule tightened afterwards binds what is kept, :func:`judge`, never what was broken);
    * its download counts. With *leaving*, it completed or reached the part its tracker counts
      (:func:`download_owes`); with none (the torrent is already gone), a sweep must have read it seeding
      (:func:`_seen_seeding`), as nothing then says how much of it was downloaded;
    * its figures miss the binding rule: *leaving*'s own ratio and seed time when the removal has them,
      else, or when the client reports no seed time, the wall clock on the binding seed floor
      (:func:`judge`, K5 O-13).

    Args:
        obligation: The row.
        economies: Each tracker's economy now (``acquire.standing.tracker_economies``).
        now: Unix epoch seconds for the wall-clock arm: when the torrent stopped seeding.
        leaving: What the client said of the torrent as it was removed; ``None`` when nobody read it then.

    Returns:
        ``True`` only for an open row positively known unmet on a torrent known to have seeded, completed or
        reached the part its tracker counts.
    """
    if obligation.released_at is not None or obligation.breached_at is not None:
        return False
    if obligation.satisfied_at is not None:
        return False
    if leaving is None:
        if not _seen_seeding(obligation):
            return False
        # Nobody read the torrent as it left: the wall clock stands for its seed time, never the sweep's
        # last reading, which is up to one sweep old and would stamp broken a row met since.
        verdict = judge(replace(obligation, observed_at=None, absent_since=None), economies, now=now)
        return not verdict.unwritten and not verdict.met
    if not download_owes(economies.get(obligation.source_tracker), leaving):
        return False
    verdict = judge(obligation, economies, figures=leaving.figures)
    if verdict.unwritten or verdict.met:
        return False
    if leaving.figures.seeding_time_s is None:
        # No seed time reported: the wall clock stands for it, as for a row the sweep has not judged.
        return not judge(replace(obligation, observed_at=None, absent_since=None), economies, now=now).met
    return True


def _follow_loss(
    store: AcquireStore,
    marks: LossMarks,
    obligation: SeedObligation,
    item: TorrentItem,
    economies: Mapping[str, TrackerEconomyConfig],
    *,
    met: bool,
    now: int,
    confirm_after_s: int,
    event_bus: EventBus,
) -> bool:
    """Write what :data:`~personalscraper.acquire.lost_files.JUDGEMENT` says of one listed torrent's files.

    A row met, or not known owed, has nothing to lose: its files are not read, and a doubt it had is dropped. A
    row this loss broke is judged whatever its figures say, so it is never met while it is broken.

    Args:
        store: The acquire store.
        marks: The stages of the rows, as this pass found them.
        obligation: The unreleased row.
        item: Its torrent, as the client lists it.
        economies: Each tracker's economy now.
        met: Whether the row is met, now or before.
        now: Unix epoch seconds of the pass.
        confirm_after_s: How long the files must stay absent before the row is broken.
        event_bus: Where what changed is said.

    Returns:
        Whether the disk could not say.
    """
    assert obligation.id is not None  # a row read back from the store always has one
    stage, since = marks.stage_of(obligation), marks.doubted_since(obligation)
    if stage in (Loss.NONE, Loss.DOUBTED) and (
        met or not owed_now(obligation, economies, now if since is None else since, leaving=leaving_of(item))
    ):
        marks.write(obligation, Loss.NONE, now)
        return False
    disk = disk_says(item)
    if disk is Disk.UNKNOWN:
        log.info("acquire.obligations.files_unknown", info_hash=obligation.info_hash, stage=stage.value)
        return True
    confirmed = since is not None and now - since >= confirm_after_s
    after = judge_loss(stage, client_says(item), disk, confirmed=confirmed)
    if after is stage:
        return False
    if stage in (Loss.BROKEN, Loss.BACK) and after is Loss.NONE:
        store.seed.clear_breach(obligation.id)
    marks.write(obligation, after, now)
    log.info("acquire.obligations.files_read", info_hash=obligation.info_hash, stage=after.value, previous=stage.value)
    if stage is Loss.DOUBTED and after is Loss.BROKEN:
        store.seed.mark_breached(obligation.id, now)
        event_bus.emit(
            SeedObligationBreached(
                info_hash=obligation.info_hash,
                source_tracker=obligation.source_tracker,
                dispatched_path=obligation.dispatched_path,
                cause="filesGone",
            )
        )
    elif stage in (Loss.BROKEN, Loss.BACK):
        event_bus.emit(
            LostSeedMoved(info_hash=obligation.info_hash, source_tracker=obligation.source_tracker, files=_FILES[after])
        )
    return False


#: What :class:`LostSeedMoved` says of each stage a broken row moves to.
_FILES: Final[Mapping[Loss, Literal["gone", "back", "seeding"]]] = {
    Loss.BROKEN: "gone",
    Loss.BACK: "back",
    Loss.NONE: "seeding",
}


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
        backfill_error: ``True`` when the back-fill failed (the client did not list its torrents, a store read
            raised, or a row it owed could not be written): it wrote what it had written, and the pass judged the rows
            as before.
        files_unknown: Obligations whose files could not be told there or gone (a volume not mounted, a save
            folder gone, a listing refused, a lost seed the client did not list): left as they were.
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
    files_unknown: int = 0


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
    folders_holding: Callable[[Collection[int]], Mapping[int, Collection[Path]]] | None = None,
) -> ObligationSweepReport:
    """Run one sweep pass over the unreleased obligations and the running cross-seed pairs.

    Args:
        store: The acquire store (``store.seed`` and ``store.cross_seed_pairs`` are read and written).
        client: A torrent client answering ``get_by_hashes``.
        now: Unix epoch seconds stamped on every write of this pass.
        rule: The margins of « met »; each row is judged by :func:`judge`.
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
        folders_holding: The media folders of the library holding a video of each of these exact sizes, by which the
            same back-fill finds where a torrent added by hand was filed; ``None`` looks for none.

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
                store,
                cast("BackfillClient", client),
                now=now,
                scope=scope,
                tracker_of=tracker_of,
                economies=economies,
                folders_holding=folders_holding,
            )
        except Exception:  # noqa: BLE001 — fail-soft: a back-fill that fails leaves the sweep's own work to run
            log.warning("acquire.obligations.backfill_error", exc_info=True)
            backfill_error = True
    # Read before the rows: a mark whose row is not listed below has none left, whatever a grab writes meanwhile.
    marked = unconfirmed(store)
    open_rows = store.seed.list_unreleased()
    pairs = _running_pairs(store)
    obliged = {o.info_hash.lower() for o in open_rows}
    confirm(store, *(marked.keys() - obliged))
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
        backfill_error=backfill_error or backfill.failed > 0 or backfill.unread,
    )
    marks = LossMarks(store)
    marks.forget_closed([row.id for row in open_rows if row.id is not None])
    if not wanted:
        return tally

    try:
        items, foreign = lookup_scoped(client, wanted, scope)
    except Exception:  # fail-soft: a client failure ends the pass with no write, the next tick retries
        log.warning("acquire.obligations.client_error", open=len(open_rows), exc_info=True)
        return replace(tally, open=len(open_rows), client_error=True)
    by_hash = {i.hash.lower(): i for i in items}
    # Listed: these torrents did enter the client, their rows are obligations like any other.
    confirm(store, *(marked.keys() & by_hash.keys()))

    satisfied = marked_absent = released = files_unknown = withdrawn = 0
    for obligation in open_rows:
        if obligation.id is None:  # a row read back from the store always has one
            continue
        if marks.stage_of(obligation) is not Loss.NONE and obligation.info_hash.lower() not in by_hash:
            # Not listed by this pass, or under another category: nothing is known of its files.
            log.info("acquire.obligations.files_unknown", info_hash=obligation.info_hash, stage="unlisted")
            files_unknown += 1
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
            if obligation.cross_seed_of is not None:
                # Nothing owed: never met, dated nor broken. Its rules are still adopted, and its figures
                # read above: they say how long its shared files are kept (``files_hold``).
                _adopt_written_rules(store, obligation, economies)
                continue
            # An unmet row is judged under the rule and floors it holds once adoption had its say, and under
            # today's rule where it is stricter (row 960); a stamped row is never stamped again.
            verdict = judge(
                _adopt_written_rules(store, obligation, economies),
                economies,
                figures=Figures(item.ratio, item.seeding_time_s),
                margins=rule,
            )
            # A broken row is judged under the rule written on it: once its breach is withdrawn, the next pass
            # judges it under the tracker's rule of today, and only that one may say it met.
            by = verdict.by if obligation.satisfied_at is None and obligation.breached_at is None else None
            if not verdict.met and not verdict.unwritten:
                # The one deadline's origin (migration 050): written once, and again only when the date it
                # gives has passed with the row still owed (a row stamped under a looser rule included).
                since = seeding_since_to_write(
                    obligation, verdict.rule.binding.min_seed_time_s, item.seeding_time_s, now
                )
                if since is not None:
                    store.seed.set_seeding_since(obligation.id, since)
            # The files first, so that no row is both broken and met.
            files_unknown += _follow_loss(
                store,
                marks,
                obligation,
                item,
                economies,
                met=by is not None or obligation.satisfied_at is not None,
                now=now,
                confirm_after_s=confirm_absent_after_s,
                event_bus=event_bus,
            )
            if by is not None and store.seed.mark_satisfied(obligation.id, now, by):
                satisfied += 1
                event_bus.emit(
                    SeedObligationSatisfied(
                        info_hash=obligation.info_hash, source_tracker=obligation.source_tracker, satisfied_by=by
                    )
                )
            continue
        if obligation.absent_since is None:
            marked_absent += store.seed.mark_absent(obligation.id, now)
        elif now - obligation.absent_since >= confirm_absent_after_s:
            # Written before an add that never landed (a crash, an answer lost): nothing left the client, so
            # nothing is released nor said broken. The row goes, unless the same release is being added again.
            if obligation.info_hash.lower() in marked:
                withdrawn += withdraw(store, obligation.info_hash, marked[obligation.info_hash.lower()])
                continue
            # The torrent is confirmed gone. Owed at the moment it left (the wall clock read up to the first
            # pass that missed it), its obligation was broken: stamped before the release closes the row, so
            # Trackers, the push and the journal say so. Unknown rules, a row never seen seeding and a row
            # already met are never stamped.
            broken = owed_now(obligation, economies, obligation.absent_since)
            if broken:
                store.seed.mark_breached(obligation.id, now)
                event_bus.emit(
                    SeedObligationBreached(
                        info_hash=obligation.info_hash,
                        source_tracker=obligation.source_tracker,
                        dispatched_path=obligation.dispatched_path,
                        cause="goneFromClient",
                    )
                )
            if store.seed.release(obligation.id, now, "goneFromClient"):
                released += 1
                # Before the event: whoever reads on hearing it sees the pair stopped.
                _stop_released_pairs(store, obligation.info_hash, now)
                event_bus.emit(
                    SeedObligationReleased(
                        info_hash=obligation.info_hash,
                        source_tracker=obligation.source_tracker,
                        released_by="goneFromClient",
                        breached=broken,
                        cross_seed=obligation.cross_seed_of is not None,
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
        files_unknown=files_unknown,
        withdrawn=withdrawn,
    )
    return replace(
        tally,
        open=len(open_rows),
        satisfied=satisfied,
        marked_absent=marked_absent,
        released=released,
        files_unknown=files_unknown,
    )
