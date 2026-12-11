"""The carried write of an ingested torrent, for the reprise of v0's data.

Without it v1 takes every completed torrent of the client for an arrival. Written with the date v0
recorded, once per hash, never over an entry. One-off: deleted with the reprise.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from personalscraper.app.carried import invalid, require_text
from personalscraper.core.carried import CarriedAnswer
from personalscraper.ingest.tracker import IngestTracker

__all__ = ["carry_ingested"]


def carry_ingested(
    tracker_path: Path,
    info_hash: str,
    *,
    name: str,
    action: str,
    date: str,
    dest_path: str | None = None,
) -> CarriedAnswer:
    """Record a torrent v0 ingested, with its date.

    Args:
        tracker_path: v1's ``ingested_torrents.json``.
        info_hash: The torrent's hash, as the client spells it.
        name: Its name.
        action: What the ingest did with it.
        date: When, as v0 wrote it (ISO 8601).
        dest_path: Where the content was written, when v0 recorded it.

    Returns:
        ``carried``, ``already there`` or ``differs``.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``infoHash`` or ``date``.
        TrackerUnwritable: The tracker's file cannot be read or written.
    """
    require_text(info_hash, "infoHash")
    try:
        datetime.fromisoformat(date)
    except ValueError:
        raise invalid("date", "Not a date.") from None
    entry = {"name": name, "action": action, "date": date}
    if dest_path is not None:
        entry["dest_path"] = dest_path
    return IngestTracker(tracker_path).carry(info_hash, entry)
