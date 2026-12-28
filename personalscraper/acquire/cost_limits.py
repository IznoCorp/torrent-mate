"""The hard cost limits of the acquisition: what a release may cost at most.

The ranking prefers a cheap release; it forbids none. Two settings of ``acquire.json5`` do, as hard
filters of the one chain every pick goes through (``acquire/_filters.py``: the search, the grab's own
choice, a release a person names):

- ``acquire.max_release_size_gb``: no release above the ceiling is taken. A release whose size the
  tracker does not state (zero) is refused too: a size nobody read is not a small one.
- ``acquire.freeleech_only_trackers``: on a tracker listed there, only a release the tracker itself
  states freeleech is taken. A release it states counted is refused, and so is one it says nothing
  of: unknown is never free (the operator's ruling O-3 B, 2026-10-03).

Neither is set by default, and :data:`NO_COST_LIMITS` refuses nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.refusals import RefusalCause, SearchRefusals

if TYPE_CHECKING:
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.conf.models.acquire import AcquireConfig

#: The bytes of one decimal gigabyte, the unit the ceiling is typed and stored in. It stays decimal: the overlays
#: hold ceilings typed under that unit, and reading them in binary gigabytes would raise every one of them by
#: 7.4 % with no word to the person who set it. The interface tells sizes in binary gigabytes (« Gio »), so the
#: ceiling is converted where it is told (:func:`binary_gigabytes`), never where it is compared.
BYTES_PER_GIGABYTE: Final = 1_000_000_000

#: The bytes of one binary gigabyte (2**30, the interface's « Gio »): the unit every size is told in.
BYTES_PER_BINARY_GIGABYTE: Final = 2**30


def binary_gigabytes(decimal_gigabytes: float) -> float:
    """Tell a ceiling in the unit of the sizes the interface shows.

    Args:
        decimal_gigabytes: The ceiling as the overlay holds it, in decimal gigabytes.

    Returns:
        The same size in binary gigabytes, rounded to the hundredth as a release's size is.
    """
    return round(decimal_gigabytes * BYTES_PER_GIGABYTE / BYTES_PER_BINARY_GIGABYTE, 2)


@dataclass(frozen=True)
class CostLimits:
    """The cost limits one search or grab runs under.

    Attributes:
        max_size_gb: The size ceiling, in decimal gigabytes; ``None`` for no ceiling.
        freeleech_only: The trackers, by their lowercase name, of which only a freeleech
            release is taken; empty for none.
    """

    max_size_gb: float | None = None
    freeleech_only: frozenset[str] = frozenset()

    def refusal_of(self, result: TrackerResult) -> RefusalCause | None:
        """Name the limit that refuses one release.

        The size first: a release above the ceiling is counted under its size whatever its
        tracker says of freeleech.

        Args:
            result: The release.

        Returns:
            :attr:`RefusalCause.OVER_SIZE` above the ceiling or for an unstated size under a
            ceiling, :attr:`RefusalCause.NOT_FREELEECH` for a release of a freeleech-only
            tracker that is not stated freeleech, ``None`` when no limit refuses it.
        """
        if self.max_size_gb is not None:
            size = result.size.bytes
            if size <= 0 or size > self.max_size_gb * BYTES_PER_GIGABYTE:
                return RefusalCause.OVER_SIZE
        if result.provider in self.freeleech_only and result.freeleech is not True:
            return RefusalCause.NOT_FREELEECH
        return None

    def raised_since(self, refusals: SearchRefusals) -> bool:
        """Say whether a limit that refused a release of a search has been raised or lifted since.

        Args:
            refusals: What that search stored, with the limits it ran under.

        Returns:
            Whether the size ceiling is higher now, or gone, where it refused a release; or whether a
            tracker whose counted release it refused is freeleech-only no longer.
        """
        ceiling = refusals.max_release_size_gb
        if ceiling is not None and (self.max_size_gb is None or self.max_size_gb > ceiling):
            return True
        return any(tracker not in self.freeleech_only for tracker in refusals.freeleech_only_trackers)


#: No limit: what an install that sets neither setting runs under.
NO_COST_LIMITS: Final = CostLimits()


def cost_limits_of(acquire: AcquireConfig) -> CostLimits:
    """Read the cost limits the overlay holds.

    Args:
        acquire: The ``acquire`` configuration.

    Returns:
        The limits; :data:`NO_COST_LIMITS` for a configuration that sets neither.
    """
    return CostLimits(
        max_size_gb=acquire.max_release_size_gb,
        freeleech_only=frozenset(acquire.freeleech_only_trackers),
    )


__all__ = [
    "BYTES_PER_BINARY_GIGABYTE",
    "BYTES_PER_GIGABYTE",
    "NO_COST_LIMITS",
    "CostLimits",
    "binary_gigabytes",
    "cost_limits_of",
]
