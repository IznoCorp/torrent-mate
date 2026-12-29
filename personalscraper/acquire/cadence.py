"""Pure cadence value objects and predicates for the acquisition lobe (D2).

Defines the Hot/Warm/Cold backoff tiers and cutoff policy. Entirely pure:
imports ``core``/stdlib only — never ``scraper``, ``indexer``, ``store``, or
the event bus.

Logging: this module has no side-effects; callers log.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The search outcomes an OUTAGE leaves: a tracker, or all of them, did not answer, and nothing to take was
#: found at the others. What it holds was not searched, so the row is retried one hot interval later instead of
#: a whole tier later, :data:`MAX_OUTAGE_RETRIES` times in a row at most.
#:
#: ``trackers_degraded`` (one tracker failed while another answered « nothing ») is among them: the release may
#: be at the tracker that failed, and an old row waited a week for it. A tracker that fails for a week does not
#: put every empty search on the hot interval, on the healthy accounts as on the failing one: past the bound
#: the row waits its tier. A dead swarm (``no_seeders``) and
#: a refused key (``tracker_auth``) are inconclusive too but are no outage: asking again sooner changes
#: neither, and a refused key asked every pass is how an account gets banned.
OUTAGE_OUTCOMES: frozenset[str] = frozenset(
    {"trackers_unavailable", "trackers_degraded", "circuit_open", "search_api_error"}
)

#: How many times in a row a row is retried at the hot interval after an outage. Past it the outage is no
#: passing one: the row falls back to its own tier until a search every tracker answered (which ends the streak).
MAX_OUTAGE_RETRIES = 3

#: How long before its interval has passed a row is due: an hour. A search is stamped a few seconds after its pass
#: began, so a day or a week later to the minute the row was those seconds short, and waited for the pass after: a
#: daily tier searched every 36 hours, a weekly one every seven days and a half.
_EARLY_S = 3600

#: The shortest interval given that lead, the gap between two scheduled passes. A shorter one (the hot tier, an
#: outage's retry) is met by the next pass whatever its seconds.
_EARLY_FROM_S = 43_200


@dataclass(frozen=True)
class CadenceTier:
    """One tier in the Hot/Warm/Cold backoff ladder.

    Attributes:
        max_age_s: Upper bound (exclusive) of ages that fall in this tier,
            in seconds. Tiers must be ordered by max_age_s ascending.
        interval_s: Minimum gap between two searches while in this tier,
            in seconds.
    """

    max_age_s: int
    interval_s: int

    def __post_init__(self) -> None:
        """Validate the tier invariants once at construction time.

        Leaf-level guard making an illegal tier unrepresentable on its own,
        independent of any enclosing :class:`Cadence`. Fires before
        ``Cadence.__post_init__`` when a bad tier is nested in a Cadence (the
        tuple is built — hence each tier constructed — before the Cadence body
        runs), so the resulting ``ValueError`` names the offending tier field.

        Raises:
            ValueError: if ``max_age_s`` or ``interval_s`` is non-positive.
        """
        if self.max_age_s <= 0:
            raise ValueError(f"CadenceTier.max_age_s must be positive, got {self.max_age_s}")
        if self.interval_s <= 0:
            raise ValueError(f"CadenceTier.interval_s must be positive, got {self.interval_s}")


@dataclass(frozen=True)
class Cadence:
    """Complete cadence policy for a wanted item.

    Attributes:
        tiers: Ordered tuple of :class:`CadenceTier` (ascending max_age_s).
            Covers Hot, Warm, Cold in the canonical policy.
        cutoff_s: Age in seconds at or after which the item is abandoned
            (``is_past_cutoff`` returns True; ``is_due_by_cadence`` returns False).
    """

    tiers: tuple[CadenceTier, ...]
    cutoff_s: int

    def __post_init__(self) -> None:
        """Validate the cadence invariants once at construction time.

        Makes illegal states unrepresentable: every construction path
        (``cadence_from_config``, ``cadence_from_json``, direct) is
        self-validating, mirroring the ``CadenceConfig`` validator at the VO
        level. Runs once at build — the predicates stay branch-free.

        Raises:
            ValueError: if ``tiers`` is empty; any tier has a non-positive
                ``max_age_s`` or ``interval_s``; ``tiers`` are not strictly
                increasing by ``max_age_s``; or ``cutoff_s`` is below the last
                tier's ``max_age_s``.
        """
        if not self.tiers:
            raise ValueError("Cadence.tiers must not be empty")

        prev_max: int | None = None
        for tier in self.tiers:
            if tier.max_age_s <= 0:
                raise ValueError(f"CadenceTier.max_age_s must be positive, got {tier.max_age_s}")
            if tier.interval_s <= 0:
                raise ValueError(f"CadenceTier.interval_s must be positive, got {tier.interval_s}")
            if prev_max is not None and tier.max_age_s <= prev_max:
                raise ValueError(
                    f"Cadence.tiers must be strictly increasing by max_age_s, got {tier.max_age_s} after {prev_max}"
                )
            prev_max = tier.max_age_s

        if self.cutoff_s < self.tiers[-1].max_age_s:
            raise ValueError(
                "Cadence.cutoff_s must be >= the last tier's max_age_s, "
                f"got cutoff_s={self.cutoff_s} < {self.tiers[-1].max_age_s}"
            )


def is_due_by_cadence(
    cadence: Cadence,
    *,
    now: int,
    enqueued_at: int,
    last_search_at: int | None,
    last_outcome: str | None = None,
    outage_streak: int = 0,
) -> bool:
    """Return True iff the item should be (re)searched at ``now``.

    A never-searched item (``last_search_at is None``) is due immediately
    while inside the cadence window — that is the whole point of a fresh
    enqueue. Returns False when ``last_search_at`` is too recent for the
    current tier's interval. When no tier matches (age >= all tier
    max_age_s, cutoff included), the item keeps searching at the last
    (slowest/Cold) tier's interval: a request is never abandoned for its age
    (operator, 2026-12-12), only paused or removed by the operator.

    A search an outage left inconclusive (``last_outcome`` in
    :data:`OUTAGE_OUTCOMES`) said nothing about the medium: it is due one
    hot-tier interval after it, whatever the item's tier, so an outage costs
    hours and never a day or a week. Never sooner, and
    :data:`MAX_OUTAGE_RETRIES` times in a row at most: the trackers are not
    hammered, and an outage that lasts sends the item back to its own tier.

    An interval of half a day or more is met an hour before its end (:data:`_EARLY_S`), so the pass that
    runs at the same minute a day or a week later takes the row.

    Args:
        cadence: The effective cadence policy for this item.
        now: Current unix epoch seconds (injected — no hidden clock).
        enqueued_at: Unix epoch seconds when the item was enqueued (age origin).
        last_search_at: Unix epoch seconds of the last search attempt, or None
            if never searched (None → due now).
        last_outcome: The named outcome of the last search, or None.
        outage_streak: How many searches in a row an outage ended, the last
            one included (``WantedItem.outage_streak``).

    Returns:
        True iff the item is due for a (re)search.
    """
    if last_search_at is None:
        # Never searched → due now (within the window).
        return True

    tier = _tier_index_for_age(cadence, now - enqueued_at)
    return (now - last_search_at) >= _interval_s(cadence, tier, last_outcome, outage_streak)


def _tier_index_for_age(cadence: Cadence, age: int) -> int:
    """Return the index of the tier governing an item of the given age.

    Mirrors :func:`is_due_by_cadence`'s tier selection: the first tier whose
    ``max_age_s`` exceeds ``age``, else the last (slowest/Cold) tier.

    Args:
        cadence: The effective cadence policy.
        age: The item's age in seconds (``now - enqueued_at``).

    Returns:
        The 0-based tier index.
    """
    for i, tier in enumerate(cadence.tiers):
        if age < tier.max_age_s:
            return i
    return len(cadence.tiers) - 1


def _interval_s(cadence: Cadence, tier: int, last_outcome: str | None, outage_streak: int) -> int:
    """Return the gap to keep after the last search of an item a tier governs.

    The tier's own interval, or the hot tier's when the last search met an outage,
    that is shorter and the outage retries in a row are not spent; less the lead a
    pass is given (:data:`_EARLY_S`).

    Args:
        cadence: The effective cadence policy.
        tier: The governing tier's index (:func:`_tier_index_for_age`).
        last_outcome: The named outcome of the last search, or ``None``.
        outage_streak: How many searches in a row an outage ended, the last one included.

    Returns:
        The gap in seconds.
    """
    interval = cadence.tiers[tier].interval_s
    # The streak counts searches: the first outage is streak 1 and earns retry 1, so the retries are
    # spent once the streak passes the bound. A row written before the column reads 0 and is retried.
    if last_outcome in OUTAGE_OUTCOMES and outage_streak <= MAX_OUTAGE_RETRIES:
        interval = min(interval, cadence.tiers[0].interval_s)
    return interval - _EARLY_S if interval >= _EARLY_FROM_S else interval


def next_search_at(
    cadence: Cadence,
    *,
    now: int,
    enqueued_at: int,
    last_search_at: int | None,
    last_outcome: str | None = None,
    outage_streak: int = 0,
) -> int:
    """Return the first unix epoch, from ``now`` on, at which :func:`is_due_by_cadence` says yes.

    A never-searched item is due immediately (``now``). Otherwise it is due
    ``last_search_at + interval``, less the pass's lead (which may already be in the past, meaning
    "due now"), the interval being that of the tier the item will be in THEN:
    an item that leaves its tier before that tier's gap has passed waits the
    next tier's gap.

    Args:
        cadence: The effective cadence policy.
        now: Current unix epoch seconds.
        enqueued_at: Unix epoch seconds when the item was enqueued.
        last_search_at: Unix epoch seconds of the last search, or ``None``.
        last_outcome: The named outcome of the last search, or ``None``.
        outage_streak: How many searches in a row an outage ended, the last one included.

    Returns:
        The next-due unix epoch.
    """
    if last_search_at is None:
        return now
    tier = _tier_index_for_age(cadence, now - enqueued_at)
    due = last_search_at + _interval_s(cadence, tier, last_outcome, outage_streak)
    while due > now and tier < len(cadence.tiers) - 1 and due >= enqueued_at + cadence.tiers[tier].max_age_s:
        entered = enqueued_at + cadence.tiers[tier].max_age_s
        tier += 1
        due = max(entered, last_search_at + _interval_s(cadence, tier, last_outcome, outage_streak))
    return due


def is_past_cutoff(cadence: Cadence, *, now: int, enqueued_at: int) -> bool:
    """Return True iff the item's age has reached or exceeded the cutoff.

    Args:
        cadence: The effective cadence policy.
        now: Current unix epoch seconds.
        enqueued_at: Unix epoch seconds when the item was enqueued.

    Returns:
        True iff (now - enqueued_at) >= cadence.cutoff_s.
    """
    return (now - enqueued_at) >= cadence.cutoff_s


__all__ = [
    "MAX_OUTAGE_RETRIES",
    "OUTAGE_OUTCOMES",
    "Cadence",
    "CadenceTier",
    "is_due_by_cadence",
    "is_past_cutoff",
    "next_search_at",
]
