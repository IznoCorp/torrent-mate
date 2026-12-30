"""The hard cost limits of the acquisition: what a release may cost at most.

The ranking prefers a cheap release; it forbids none. These settings of ``acquire.json5`` do, as hard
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
season's pack for one episode (``filter_to_episode``). A release that NAMES several episodes may weigh the ceiling of
an episode for each, and never more than a season (:func:`episodes_named`).

A ceiling only refuses: what the quality profile refuses stays refused, whatever it weighs.
:data:`NO_COST_LIMITS` refuses nothing: it is what a caller that states no limit runs under, never a configuration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.refusals import RefusalCause, SearchRefusals, WantedKind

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


#: The episodes a name spells one by one or as a range, each with its own ``E``: ``S01E05E06``, ``S01E05-E06``.
_EPISODES_SPELLED: Final = re.compile(r"(?<![0-9])s\d{1,3}(e\d{1,4}(?:[-._ ]{0,3}e\d{1,4})+)(?![0-9])", re.IGNORECASE)


def episodes_named(release_name: str) -> int:
    """Count the episodes a release's name says it holds.

    REFUSE RATHER THAN GUESS: only a list or a range whose every end is written ``E..`` counts. ``S01E05-06`` or a name
    that says nothing is one episode.

    Args:
        release_name: The release's name.

    Returns:
        Their number, 1 at least.
    """
    spelled = _EPISODES_SPELLED.search(release_name)
    if spelled is None:
        return 1
    numbers = [int(one) for one in re.findall(r"\d+", spelled.group(1))]
    if len(numbers) == 2 and "-" in spelled.group(1) and numbers[1] > numbers[0]:
        return numbers[1] - numbers[0] + 1
    return len(numbers) if numbers == list(range(numbers[0], numbers[0] + len(numbers))) else 1


@dataclass(frozen=True)
class AskLimits:
    """The cost limits the releases found for ONE request are held to.

    Attributes:
        max_size_gb: The ceiling of what is asked, in decimal gigabytes; ``None`` for no ceiling.
        kind: What is asked, as the request names it; ``None`` when no ceiling stands.
        most_gb: What a release naming several episodes may weigh in all, in decimal gigabytes: a season's ceiling.
            ``None`` where a release is held to :attr:`max_size_gb` whatever it names.
        freeleech_only: The trackers, by their lowercase name, of which only a freeleech
            release is taken; empty for none.
    """

    max_size_gb: float | None = None
    kind: WantedKind | None = None
    most_gb: float | None = None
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
            if size <= 0 or size > self._ceiling_for(result.title) * BYTES_PER_GIGABYTE:
                return RefusalCause.OVER_SIZE
        if result.provider in self.freeleech_only and result.freeleech is not True:
            return RefusalCause.NOT_FREELEECH
        return None

    def _ceiling_for(self, release_name: str) -> float:
        """What a release of this name may weigh, in decimal gigabytes: an episode's ceiling for each it names."""
        assert self.max_size_gb is not None  # the caller checked
        if self.most_gb is None:
            return self.max_size_gb
        several = min(self.max_size_gb * episodes_named(release_name), self.most_gb)
        return max(self.max_size_gb, several)


@dataclass(frozen=True)
class CostLimits:
    """The cost limits a pass runs under, whatever each of its requests asks.

    Attributes:
        max_episode_gb: The ceiling of an episode, in decimal gigabytes; ``None`` for no ceiling.
        max_film_gb: That of a film.
        max_season_gb: That of a season.
        freeleech_only: The trackers, by their lowercase name, of which only a freeleech
            release is taken; empty for none.
    """

    max_episode_gb: float | None = None
    max_film_gb: float | None = None
    max_season_gb: float | None = None
    freeleech_only: frozenset[str] = frozenset()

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
            most_gb=self.max_season_gb if kind == "episode" else None,
            freeleech_only=self.freeleech_only,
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
    )


__all__ = [
    "BYTES_PER_BINARY_GIGABYTE",
    "BYTES_PER_GIGABYTE",
    "NO_ASK_LIMITS",
    "NO_COST_LIMITS",
    "AskLimits",
    "CostLimits",
    "binary_gigabytes",
    "cost_limits_of",
    "episodes_named",
]
