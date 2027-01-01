"""A byte count as a terminal writes it: in the units the interface's sizes use."""

from __future__ import annotations

from typing import Final

from personalscraper.i18n import format_decimal, t

#: The units a volume is written in, each 1024 of the one before, with the decimals it carries.
_VOLUME_UNITS: Final = (("b", 0), ("kib", 1), ("mib", 1), ("gib", 1), ("tib", 3))


def volume(size: int | None) -> str:
    """Write a byte count in the largest unit that keeps it at one or more: only 0 reads 0.

    Args:
        size: Bytes, ``None`` when unknown.

    Returns:
        « 40.0 MiB », « 12.3 GiB », « 1.234 TiB », or the word for unknown.
    """
    words = {
        "b": t("cli_acquisition.seed.ledger.units.b"),
        "kib": t("cli_acquisition.seed.ledger.units.kib"),
        "mib": t("cli_acquisition.seed.ledger.units.mib"),
        "gib": t("cli_acquisition.seed.ledger.units.gib"),
        "tib": t("cli_acquisition.seed.ledger.units.tib"),
    }
    if size is None:
        return str(t("cli_acquisition.seed.ledger.unknown"))
    value, rank = float(size), 0
    # Rounded before the unit is chosen: a volume just under the next unit is never « 1024.0 » of its own.
    while round(value, 1) >= 1024 and rank < len(_VOLUME_UNITS) - 1:
        value, rank = value / 1024, rank + 1
    unit, decimals = _VOLUME_UNITS[rank]
    return f"{format_decimal(value, decimals)} {words[unit]}"
