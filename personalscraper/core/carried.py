"""What a carried write answers.

The reprise carries what v0 knows into v1's stores. A carried write takes a line read from v0 and
writes it with the dates it is given: it announces nothing, asks for no work and never overwrites.
It looks the line's key up first, so a second run changes nothing. One-off: deleted with the reprise.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["CarriedAnswer"]


class CarriedAnswer(StrEnum):
    """What became of one carried line."""

    CARRIED = "carried"
    ALREADY_THERE = "already there"
    DIFFERS = "differs"
