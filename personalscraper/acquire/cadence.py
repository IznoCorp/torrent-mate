"""Pure cadence value objects and predicates for the acquisition lobe (D2).

Defines the Hot/Warm/Cold backoff tiers and cutoff policy. Entirely pure:
imports ``core``/stdlib only — never ``scraper``, ``indexer``, ``store``, or
the event bus.

Logging: this module has no side-effects; callers log.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The search outcomes an OUTAGE leaves (the trackers or the search API did not answer): the search said
#: nothing about the medium, so it is retried one hot interval later instead of a whole tier later. A dead
#: swarm (``no_seeders``) and a refused key (``tracker_auth``) are inconclusive too but are no outage:
#: asking again sooner changes neither, and a refused key asked every pass is how an account gets banned.
OUTAGE_OUTCOMES: frozenset[str] = frozenset(
    {"trackers_unavailable", "trackers_degraded", "circuit_open", "search_api_error"}
)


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
    hours and never a day or a week. Never sooner: the trackers are not hammered.

    Args:
        cadence: The effective cadence policy for this item.
        now: Current unix epoch seconds (injected — no hidden clock).
        enqueued_at: Unix epoch seconds when the item was enqueued (age origin).
        last_search_at: Unix epoch seconds of the last search attempt, or None
            if never searched (None → due now).
        last_outcome: The named outcome of the last search, or None.

    Returns:
        True iff the item is due for a (re)search.
    """
    if last_search_at is None:
        # Never searched → due now (within the window).
        return True

    return (now - last_search_at) >= _interval_s(cadence, now - enqueued_at, last_outcome)


#: Human temperature names for tier positions (Hot → Warm → Cold); any tier
#: beyond the third keeps the coldest name. Past cutoff is reported separately.
TIER_NAMES: tuple[str, ...] = ("hot", "warm", "cold")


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


def _interval_s(cadence: Cadence, age: int, last_outcome: str | None) -> int:
    """Return the gap to keep after the last search of an item of the given age.

    The governing tier's interval (the last, slowest tier beyond every
    ``max_age_s``, cutoff included: a request is searched for as long as its
    follow is active), or the hot tier's when the last search met an outage and
    that is shorter.

    Args:
        cadence: The effective cadence policy.
        age: The item's age in seconds (``now - enqueued_at``).
        last_outcome: The named outcome of the last search, or ``None``.

    Returns:
        The gap in seconds.
    """
    interval = cadence.tiers[_tier_index_for_age(cadence, age)].interval_s
    if last_outcome in OUTAGE_OUTCOMES:
        return min(interval, cadence.tiers[0].interval_s)
    return interval


def tier_name(cadence: Cadence, *, now: int, enqueued_at: int) -> str:
    """Return the temperature name of the tier governing an item.

    ``"hot"``/``"warm"``/``"cold"`` by tier position; an item past the last
    tier, cutoff included, keeps the coldest name (it is still searched).

    Args:
        cadence: The effective cadence policy.
        now: Current unix epoch seconds.
        enqueued_at: Unix epoch seconds when the item was enqueued.

    Returns:
        One of ``"hot"``, ``"warm"``, ``"cold"``.
    """
    idx = _tier_index_for_age(cadence, now - enqueued_at)
    return TIER_NAMES[min(idx, len(TIER_NAMES) - 1)]


def next_search_at(
    cadence: Cadence,
    *,
    now: int,
    enqueued_at: int,
    last_search_at: int | None,
    last_outcome: str | None = None,
) -> int:
    """Return the unix epoch at which an item next becomes due.

    A never-searched item is due immediately (``now``). Otherwise the next-due is
    ``last_search_at + interval`` for the current tier (which may already be in
    the past, meaning "due now"), or one hot-tier interval when the last search
    met an outage: the same gap :func:`is_due_by_cadence` keeps.

    Args:
        cadence: The effective cadence policy.
        now: Current unix epoch seconds.
        enqueued_at: Unix epoch seconds when the item was enqueued.
        last_search_at: Unix epoch seconds of the last search, or ``None``.
        last_outcome: The named outcome of the last search, or ``None``.

    Returns:
        The next-due unix epoch.
    """
    if last_search_at is None:
        return now
    return last_search_at + _interval_s(cadence, now - enqueued_at, last_outcome)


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
    "OUTAGE_OUTCOMES",
    "TIER_NAMES",
    "Cadence",
    "CadenceTier",
    "is_due_by_cadence",
    "is_past_cutoff",
    "next_search_at",
    "tier_name",
]
