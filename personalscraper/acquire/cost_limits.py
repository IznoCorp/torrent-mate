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

from personalscraper.acquire.refusals import RefusalCause

if TYPE_CHECKING:
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.conf.models.acquire import AcquireConfig

#: The bytes of one binary gigabyte (2**30, the interface's « Gio »), the unit the ceiling is set in and a
#: release's size is served in: the unit of every other size the interface tells.
BYTES_PER_GIGABYTE: Final = 2**30


@dataclass(frozen=True)
class CostLimits:
    """The cost limits one search or grab runs under.

    Attributes:
        max_size_gb: The size ceiling, in binary gigabytes (2**30 bytes); ``None`` for no ceiling.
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


__all__ = ["BYTES_PER_GIGABYTE", "NO_COST_LIMITS", "CostLimits", "cost_limits_of"]
