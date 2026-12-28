"""Whether two staged folders are proven one medium before the clean step merges them (N-1).

The clean step merges a folder into another only on a PROVEN identity: both folders' provider ids read
and equal. It asks the dispatch guard's readers (``dispatch/_identity.py``), the one rule for « same
medium », never a copy of it: a movie by its ``<title>.nfo``, a show by its ``tvshow.nfo``.
"""

from __future__ import annotations

from pathlib import Path

from personalscraper.dispatch._identity import merge_identity_conflict, replace_identity_conflict


def merge_refusal(media_type: str, source: Path, target: Path) -> str | None:
    """Say why *source* may not be merged into *target*, if it may not.

    Args:
        media_type: ``"movie"`` or ``"tvshow"``.
        source: The folder that would be merged away.
        target: The folder it would be merged into.

    Returns:
        The guard's reason when the identity is unproven (an NFO missing or unreadable, no id, no
        provider in common) or the ids differ; ``None`` when both folders are proven one medium.
    """
    guard = merge_identity_conflict if media_type == "tvshow" else replace_identity_conflict
    return guard(source, target)
