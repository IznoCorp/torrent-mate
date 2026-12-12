"""Cron expressions: :func:`next_fire`, the next minute a 5-field expression matches.

Read by the supervisor's scheduler, the system's reads and the configuration's schedules.
"""

from __future__ import annotations

from datetime import datetime, timedelta

#: (low, high) bounds of the five cron fields: minute, hour, day of month, month, day of week.
#: Day of week accepts 0-7 (0 and 7 are Sunday).
_BOUNDS: tuple[tuple[int, int], ...] = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))

#: A search for the next minute gives up after this many days (a Feb 30 never matches).
_HORIZON_DAYS = 366 * 5


def _parse_field(field: str, low: int, high: int) -> frozenset[int]:
    """Expand one cron field to the set of values it matches.

    Args:
        field: One field: ``*``, ``N``, ``N-M``, ``*/S``, ``N-M/S`` or a comma list of those.
        low: Lowest legal value.
        high: Highest legal value.

    Returns:
        The matching values.

    Raises:
        ValueError: If the field is malformed or out of bounds.
    """
    values: set[int] = set()
    for part in field.split(","):
        body, _, step_text = part.partition("/")
        step = int(step_text) if step_text else 1
        if step < 1:
            raise ValueError(f"cron step must be >= 1, got {part!r}")
        if body == "*":
            first, last = low, high
        elif "-" in body:
            first_text, _, last_text = body.partition("-")
            first, last = int(first_text), int(last_text)
        else:
            first = int(body)
            last = high if step_text else first
        if not (low <= first <= last <= high):
            raise ValueError(f"cron field {part!r} out of bounds {low}-{high}")
        values.update(range(first, last + 1, step))
    return frozenset(values)


def _parse(cron: str) -> tuple[frozenset[int], ...]:
    """Parse a 5-field cron expression into its five value sets.

    Args:
        cron: ``minute hour day-of-month month day-of-week``.

    Returns:
        The five sets, day of week folded to 0-6 (Sunday = 0).

    Raises:
        ValueError: If the expression is not five valid fields.
    """
    fields = cron.split()
    if len(fields) != 5:
        raise ValueError(f"cron expression needs 5 fields, got {cron!r}")
    try:
        sets = [_parse_field(f, lo, hi) for f, (lo, hi) in zip(fields, _BOUNDS, strict=True)]
    except ValueError as exc:
        raise ValueError(f"invalid cron expression {cron!r}: {exc}") from exc
    sets[4] = frozenset(v % 7 for v in sets[4])
    return tuple(sets)


def next_fire(cron: str, after: datetime) -> datetime:
    """Return the first minute matching ``cron`` strictly after ``after``.

    Day of month and day of week combine as classic cron does: when both are
    restricted, a day matching EITHER fires.

    Args:
        cron: A 5-field cron expression, in the clock's local time.
        after: The instant to search from (exclusive; sub-minute parts are dropped).

    Returns:
        The matching minute, seconds and microseconds zero.

    Raises:
        ValueError: If the expression is malformed or never matches.
    """
    minutes, hours, days, months, weekdays = _parse(cron)
    day_restricted = cron.split()[2] != "*"
    weekday_restricted = cron.split()[4] != "*"
    candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = candidate + timedelta(days=_HORIZON_DAYS)
    while candidate < limit:
        if candidate.month not in months:
            candidate = (candidate.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
            continue
        weekday = (candidate.weekday() + 1) % 7  # Monday=0 → cron's Sunday=0
        if day_restricted and weekday_restricted:
            day_ok = candidate.day in days or weekday in weekdays
        else:
            day_ok = candidate.day in days and weekday in weekdays
        if not day_ok:
            candidate = candidate.replace(hour=0, minute=0) + timedelta(days=1)
            continue
        if candidate.hour not in hours:
            candidate = candidate.replace(minute=0) + timedelta(hours=1)
            continue
        if candidate.minute not in minutes:
            candidate += timedelta(minutes=1)
            continue
        return candidate
    raise ValueError(f"cron expression {cron!r} never matches")
