"""What differs from one family of televisions to another: ONE table, completed without touching the code around it.

A television, a box or a stick is what it announces (its abilities, its application's version). A family adds only
what it cannot announce: the first version of its application that takes commands, and the abilities it announces
that are not to be offered. A device of no family here falls back on what it announces: never « outdated », nothing
withheld. The figures come from Plex's release notes of December 2026 and were not tried on any device.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from personalscraper.app.playback.model import DeviceKind, DeviceRow

__all__ = ["FAMILIES", "NOT_COMMANDED", "Family", "family_of", "required_version"]

#: From this major number on, Plex numbers its applications by year. The older numbering (Apple TV 8.x, LG 5.x) is
#: the application before the rewrite, which announced itself when it took commands: it is never « outdated ».
_BY_YEAR: Final = 2000


@dataclass(frozen=True, slots=True)
class Family:
    """One family of televisions.

    Attributes:
        name: Its name here.
        platforms: Words of the system it announces, lowered.
        minimum: The first application version that takes commands; ``None`` when not known.
        withheld: Abilities it announces (``controllable``) that are not offered.
    """

    name: str
    platforms: tuple[str, ...]
    minimum: tuple[int, int] | None = None
    withheld: frozenset[str] = frozenset()


FAMILIES: Final[tuple[Family, ...]] = (
    Family("apple-tv", ("tvos",), (2027, 0)),
    Family("webos", ("webos",), (2027, 0)),
    Family("tizen", ("tizen",), (2027, 0)),
    # Android TV, Google TV, their boxes and sticks; Fire TV runs the same application.
    Family("android-tv", ("android", "firetv", "fire os"), (2027, 0)),
    Family("vidaa", ("vidaa",)),
    Family("roku", ("roku",)),
    Family("console", ("playstation", "xbox")),
)

#: A device of no family: what it announces, and nothing else.
_UNKNOWN: Final = Family("unknown", ())

#: The kinds that are watched on and never commanded.
NOT_COMMANDED: Final = frozenset({DeviceKind.PHONE, DeviceKind.TABLET, DeviceKind.BROWSER})


def family_of(platform: str) -> Family:
    """Find a device's family by the system it announces.

    Args:
        platform: Its system.

    Returns:
        The family; the unknown one when no row matches.
    """
    system = platform.lower()
    return next((one for one in FAMILIES if any(word in system for word in one.platforms)), _UNKNOWN)


def required_version(device: DeviceRow) -> str | None:
    """Say the version a device's application needs before it takes commands, when it runs an older one.

    Args:
        device: The device, with the version last heard of it.

    Returns:
        The first version that does; ``None`` when its version is enough, or nothing says.
    """
    minimum = family_of(device.platform).minimum
    parts = device.version.split(".")
    if minimum is None or len(parts) < 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        return None
    major, minor = int(parts[0]), int(parts[1])
    if major < _BY_YEAR or (major, minor) >= minimum:
        return None
    return f"{minimum[0]}.{minimum[1]}"
