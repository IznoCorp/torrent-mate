"""The one rule that tells a download volume gone from torrents broken one by one.

When every torrent a pass reads has lost its content, the likely cause is the volume they are saved
on — unmounted, absent or full — and not each torrent. Ingest escalates on it (its all-content-missing
error); the reswitch withholds every switch on it, so one absent volume never throws away every
download in progress. Both count with this function, so they cannot drift apart.
"""

from __future__ import annotations


def every_content_missing(missing: int, read: int, *, at_least: int = 1) -> bool:
    """Say whether a pass found every torrent it read without its content.

    Args:
        missing: How many of the torrents read had their content missing.
        read: How many torrents the pass read.
        at_least: How many torrents must have been read for « every one » to speak of a shared
            cause. Ingest escalates from one; the reswitch, which would otherwise withhold a lone
            broken download for ever, from two.

    Returns:
        ``True`` when at least *at_least* torrents (and at least one) were read and every one had
        its content missing.
    """
    return missing >= max(1, at_least) and missing == read
