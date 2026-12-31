"""The cost settings of the acquisition: what a release may cost at most, and whether cost orders the pick.

``acquire.prefer_low_ratio_cost`` forbids nothing: it orders the releases of one quality by what they cost in ratio
(``acquire/cost_order.py``). The ranking forbids none either. These settings of ``acquire.json5`` do, as hard
filters of the one chain every pick goes through (``acquire/_filters.py``: the search, the grab's own
choice, a release a person names):

- ``acquire.max_episode_size_gb``, ``max_film_size_gb``, ``max_season_size_gb``: one ceiling for each thing a request
  asks (the operator, 2026-12-30: 3, 15 and 50). No release above its own is taken. A release whose size the tracker
  does not state (zero) is refused too: a size nobody read is not a small one.
- ``acquire.freeleech_only_trackers``: on a tracker listed there, only a release the tracker itself
  states freeleech is taken. A release it states counted is refused, and so is one it says nothing
  of: unknown is never free (the operator's ruling O-3 B, 2026-10-03).

THE WHOLE WEIGHT OF THE TORRENT COUNTS, since the engine downloads every file of it: a film offered in a collection
weighs the collection. A pack of several seasons is refused before any ceiling (``filter_to_season``), and so is a
season's pack for one episode (``filter_to_episode``). A double or a triple episode is one piece
of work, and may weigh the ceiling of an episode for each it NAMES (:func:`episodes_named`); more is a pack, held to
that of one episode in all.

A ceiling only refuses: what the quality profile refuses stays refused, whatever it weighs.
:data:`NO_COST_LIMITS` refuses nothing: it is what a caller that states no limit runs under, never a configuration.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.episode_names import episodes_listed
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals, WantedKind

if TYPE_CHECKING:
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.conf.models.acquire import AcquireConfig

#: The bytes of one decimal gigabyte, the unit a ceiling is typed, stored, compared and TOLD in: the person who set
#: 15 GB reads 15 GB in a refusal. The interface tells a release's own size in binary gigabytes (« Gio »).
BYTES_PER_GIGABYTE: Final = 1_000_000_000

#: The most episodes one piece of work holds: a triple one. A name that lists more is a pack.
_MOST_IN_ONE_PIECE: Final = 3


def episodes_named(release_name: str) -> int:
    """Count the episodes of the double or triple episode a release's name says it is.

    REFUSE RATHER THAN GUESS: only a list or a range whose every end is written ``E..`` counts. ``S01E05-06``, a name
    that says nothing and a pack (:data:`_MOST_IN_ONE_PIECE`) count as one.

    Args:
        release_name: The release's name.

    Returns:
        Their number, from 1 to 3.
    """
    numbers = episodes_listed(release_name, bare_numbers=False)
    followed = numbers == tuple(range(numbers[0], numbers[0] + len(numbers))) if numbers else False
    return len(numbers) if followed and len(numbers) <= _MOST_IN_ONE_PIECE else 1


@dataclass(frozen=True)
class AskLimits:
    """The cost limits the releases found for ONE request are held to.

    Attributes:
        max_size_gb: The ceiling of what is asked, in decimal gigabytes; ``None`` for no ceiling.
        kind: What is asked, as the request names it; ``None`` when no ceiling stands.
        freeleech_only: The trackers, by their lowercase name, of which only a freeleech
            release is taken; empty for none.
        prefer_low_ratio_cost: Whether, among releases of one quality, the cheapest in ratio goes first.
    """

    max_size_gb: float | None = None
    kind: WantedKind | None = None
    freeleech_only: frozenset[str] = frozenset()
    prefer_low_ratio_cost: bool = False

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
            if size <= 0 or size > self._ceiling_for(result.title) * BYTES_PER_GIGABYTE:
                return RefusalCause.OVER_SIZE
        if result.provider in self.freeleech_only and result.freeleech is not True:
            return RefusalCause.NOT_FREELEECH
        return None

    def _ceiling_for(self, release_name: str) -> float:
        """What a release of this name may weigh, in decimal gigabytes: an episode's ceiling for each it names."""
        assert self.max_size_gb is not None  # the caller checked
        return self.max_size_gb * (episodes_named(release_name) if self.kind == "episode" else 1)


@dataclass(frozen=True)
class CostLimits:
    """The cost limits a pass runs under, whatever each of its requests asks.

    Attributes:
        max_episode_gb: The ceiling of an episode, in decimal gigabytes; ``None`` for no ceiling.
        max_film_gb: That of a film.
        max_season_gb: That of a season.
        freeleech_only: The trackers, by their lowercase name, of which only a freeleech
            release is taken; empty for none.
        prefer_low_ratio_cost: Whether, among releases of one quality, the cheapest in ratio goes first.
    """

    max_episode_gb: float | None = None
    max_film_gb: float | None = None
    max_season_gb: float | None = None
    freeleech_only: frozenset[str] = frozenset()
    prefer_low_ratio_cost: bool = False

    def asked(self, kind: WantedKind) -> AskLimits:
        """The limits of one request.

        Args:
            kind: What it asks: ``episode``, ``movie`` or ``season``.

        Returns:
            Them, under the ceiling of that kind alone.
        """
        ceiling = {"episode": self.max_episode_gb, "movie": self.max_film_gb, "season": self.max_season_gb}[kind]
        return AskLimits(
            max_size_gb=ceiling,
            kind=None if ceiling is None else kind,
            freeleech_only=self.freeleech_only,
            prefer_low_ratio_cost=self.prefer_low_ratio_cost,
        )

    def raised_since(self, refusals: SearchRefusals, kind: WantedKind) -> bool:
        """Say whether a limit that refused a release of a search has been raised or lifted since.

        Args:
            refusals: What that search stored, with the limits it ran under.
            kind: What the request of that search asks.

        Returns:
            Whether the ceiling of what is asked is higher now, or gone, where it refused a release; or whether a
            tracker whose counted release it refused is freeleech-only no longer.
        """
        then, now = refusals.max_release_size_gb, self.asked(kind).max_size_gb
        if then is not None and (now is None or now > then):
            return True
        return any(tracker not in self.freeleech_only for tracker in refusals.freeleech_only_trackers)


#: No limit: what a caller that states none runs under.
NO_COST_LIMITS: Final = CostLimits()

#: The same, for one request.
NO_ASK_LIMITS: Final = AskLimits()


def cost_limits_of(acquire: AcquireConfig) -> CostLimits:
    """Read the cost limits the overlay holds.

    Args:
        acquire: The ``acquire`` configuration.

    Returns:
        The limits.
    """
    return CostLimits(
        max_episode_gb=acquire.max_episode_size_gb,
        max_film_gb=acquire.max_film_size_gb,
        max_season_gb=acquire.max_season_size_gb,
        freeleech_only=frozenset(acquire.freeleech_only_trackers),
        prefer_low_ratio_cost=acquire.prefer_low_ratio_cost,
    )


__all__ = [
    "BYTES_PER_GIGABYTE",
    "NO_ASK_LIMITS",
    "NO_COST_LIMITS",
    "AskLimits",
    "CostLimits",
    "cost_limits_of",
    "episodes_named",
]
