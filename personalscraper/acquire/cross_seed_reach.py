"""Which trackers a cross-seed search of a release could reach (K6 DESIGN § 2.7).

Public for ``app/``, which may not import a private engine module: the read of the pairs answers
« tracker sans cross-seed » by the engine's own reading of a release.
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

from personalscraper.acquire._cross_seed_support import _media_type_for

if TYPE_CHECKING:
    from personalscraper.conf.models.api_config import TrackerConfig

#: A NAME SAYS THE SAME AT EVERY READING, and parsing one costs milliseconds: a polled list of several hundred
#: torrents spent most of each reading parsing the names it had parsed at the one before.
_medium_of = lru_cache(maxsize=8192)(_media_type_for)


def trackers_for_release(tracker: TrackerConfig, release_name: str) -> frozenset[str]:
    """Return the trackers whose search order takes this release's medium.

    The engine searches a tracker listed in ``tracker.priority`` and, when ``priority_by_media_type``
    names the release's medium, in that list too. A tracker held off by a failure is not left out: it
    takes the medium all the same.

    Args:
        tracker: The ``tracker`` section.
        release_name: The torrent's name, which says whether it is a film or a series.

    Returns:
        The tracker names.
    """
    order = tracker.priority_by_media_type.get(str(_medium_of(release_name)), tracker.priority)
    return frozenset(tracker.priority) & frozenset(order)


__all__ = ["trackers_for_release"]
