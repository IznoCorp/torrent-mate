"""The carried write of each v0 line, built from its row and called when the reprise writes.

A row becomes the domain's values here, at the write: a value only the domain refuses raises then,
and ends that line alone. Nothing is read from v1 here: each carried form looks its own key up.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from personalscraper.acquire.domain import FollowedSeries, SeedObligation, WantedItem
from personalscraper.acquire.store import ProvenanceRow, decode_tried_hashes
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.carried import carry_follow, carry_in_flight, carry_requester, carry_wanted
from personalscraper.app.acquisition.follow_repository import legacy_settings
from personalscraper.app.library.carried import carry_destruction, carry_entry_date
from personalscraper.app.reprise.source import Row
from personalscraper.app.reprise.target import provider_ids, read_ref
from personalscraper.app.staging.carried import carry_ingested
from personalscraper.app.store.store import AppStore
from personalscraper.app.trackers.carried import carry_obligation, carry_search
from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.identity import MediaRef

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore


@dataclass
class Destinations:
    """Where the lines are written: v1's stores, or the dry run's copies of them.

    Attributes:
        open_acquire: Opens ``acquire.db`` for one write.
        app: ``app.db``, read for the roster.
        library_db: ``library.db``.
        app_db: ``app.db``, where the destructive journal is.
        tracker: The ingest tracker.
        seasons: v0 season row to the v1 row standing at its key, which its episodes point at.
    """

    open_acquire: Callable[[], AcquireStore]
    app: AppStore
    library_db: Path
    app_db: Path
    tracker: Path
    seasons: dict[int, int] = field(default_factory=dict)


#: One line's write.
Write = Callable[[Destinations], CarriedAnswer]


def _ref(media_ref_json: str | None) -> MediaRef | None:
    """The ids of a stored reference, whole or refused.

    Args:
        media_ref_json: The column.

    Returns:
        The reference, ``None`` when it holds no id.

    Raises:
        ValueError: An id it holds is one the API refuses.
    """
    ref, refused = read_ref(media_ref_json)
    if refused:
        raise ValueError("A malformed provider id.")
    return ref


def series(row: Row, ref: MediaRef) -> FollowedSeries:
    """A v0 follow as the domain holds one.

    Args:
        row: The ``followed_series`` row.
        ref: Its ids.

    Returns:
        The follow.
    """
    return FollowedSeries(
        media_ref=ref,
        title=str(row["title"]),
        added_at=row["added_at"],
        active=bool(row["active"]),
        quality_profile_json=row["quality_profile_json"],
        cadence_json=row["cadence_json"],
        kind=row["kind"],
        year=row["year"],
        original_title=row["original_title"],
        replace_owned=bool(row["replace_owned"]),
    )


def follow(row: Row, ref: MediaRef | None) -> Write:
    """The write of a follow.

    Args:
        row: The ``followed_series`` row.
        ref: Its ids; a line without any is never written.

    Returns:
        The write.
    """

    def write(destinations: Destinations) -> CarriedAnswer:
        assert ref is not None
        return carry_follow(
            destinations.open_acquire,
            series(row, ref),
            poster_url=row["poster_url"],
            overview=row["overview"],
            series_status=row["series_status"],
        )

    return write


def requester(row: Row, ref: MediaRef | None, owner: AccountId) -> Write:
    """The write of the owner's ask for a follow, with the follow's own floor and pause.

    Args:
        row: The ``followed_series`` row.
        ref: Its ids; a line without any is never written.
        owner: The Plex server's owner.

    Returns:
        The write.
    """

    def write(destinations: Destinations) -> CarriedAnswer:
        assert ref is not None
        settings = legacy_settings(series(row, ref))
        return carry_requester(
            destinations.open_acquire,
            destinations.app,
            ref,
            row["kind"],
            owner,
            since=row["added_at"],
            floor=None if settings.floor is None else int(settings.floor),
            paused=settings.paused,
        )

    return write


def carried_search_date(row: Row) -> int | None:
    """When v1 holds that a v0 request was last searched.

    A WAITING ONE IS DUE AT ONCE: v0 asked fewer trackers, and its date would hold the first search of the others
    back by up to a week. Its attempts and what its last search found are kept, so its own pace goes on after it.

    Args:
        row: v0's request.

    Returns:
        ``None`` for a waiting one; v0's own date for every other.
    """
    return None if row["status"] == "pending" else row["last_search_at"]


def wanted(row: Row, follow_ref: MediaRef | None, follow_kind: str) -> Write:
    """The write of a wanted row; a season row tells its episodes where it stands.

    Args:
        row: The ``wanted`` row.
        follow_ref: Its follow's ids; a line without any is never written.
        follow_kind: Its follow's kind.

    Returns:
        The write.
    """

    def write(destinations: Destinations) -> CarriedAnswer:
        ref = _ref(row["media_ref_json"])
        assert follow_ref is not None and ref is not None
        absorbed_by = row["absorbed_by"]
        item = WantedItem(
            media_ref=ref,
            kind=row["kind"],
            status=row["status"],
            enqueued_at=row["enqueued_at"],
            # v0's own key: ``carry_wanted`` replaces it with the follow it carries the row on.
            followed_id=row["followed_id"],
            season=row["season"],
            episode=row["episode"],
            criteria_json=row["criteria_json"],
            last_search_at=carried_search_date(row),
            attempts=row["attempts"],
            grabbed_hash=row["grabbed_hash"],
            last_search_outcome=row["last_search_outcome"],
            last_search_found=row["last_search_found"],
            tried_hashes=decode_tried_hashes(row["tried_hashes_json"]),
            # A season row left behind (the library holds it) leaves its episodes pointing at none.
            absorbed_by=None if absorbed_by is None else destinations.seasons.get(absorbed_by),
            # v0's row, with v0's status: a closed one stands for what it closed (``WantedItem.carried``).
            carried=True,
        )
        carried = carry_wanted(destinations.open_acquire, follow_ref, follow_kind, item)
        if item.kind == "season":
            destinations.seasons[row["id"]] = carried.wanted_id
        return carried.answer

    return write


def obligation(row: Row, trackers: Collection[str]) -> Write:
    """The write of a seed obligation.

    Args:
        row: The ``seed_obligation`` row.
        trackers: The trackers v1's configuration names.

    Returns:
        The write.
    """

    def write(destinations: Destinations) -> CarriedAnswer:
        return carry_obligation(
            destinations.open_acquire,
            trackers,
            SeedObligation(
                info_hash=str(row["info_hash"]),
                source_tracker=str(row["source_tracker"]),
                min_seed_time_s=row["min_seed_time_s"],
                min_ratio=row["min_ratio"],
                added_at=row["added_at"],
                dispatched_path=row["dispatched_path"],
                satisfied_at=row["satisfied_at"],
                breached_at=row["breached_at"],
                released_at=row["released_at"],
                absent_since=row["absent_since"],
            ),
        )

    return write


def cross_seed(row: Row) -> Write:
    """The write of a cross-seed search's date.

    Args:
        row: The ``cross_seed_history`` row.

    Returns:
        The write.
    """

    def write(destinations: Destinations) -> CarriedAnswer:
        return carry_search(
            destinations.open_acquire, str(row["source_hash"]), str(row["tracker"]), float(row["searched_at"])
        )

    return write


def journal(row: Row) -> Write:
    """The write of a destructive journal line.

    Args:
        row: The ``destructive_op`` row.

    Returns:
        The write.
    """

    def write(destinations: Destinations) -> CarriedAnswer:
        return carry_destruction(
            destinations.app_db,
            ts=float(row["ts"]),
            op=str(row["op"]),
            path=str(row["path"]),
            actor=str(row["actor"]),
            detail=row["detail"],
            run_uid=row["run_uid"],
        )

    return write


def ingested(info_hash: str, entry: Any) -> Write:
    """The write of an ingested torrent.

    Args:
        info_hash: Its hash.
        entry: Its tracker entry; a line whose entry has no date is never written.

    Returns:
        The write.
    """

    def write(destinations: Destinations) -> CarriedAnswer:
        return carry_ingested(
            destinations.tracker,
            info_hash,
            name=str(entry.get("name") or ""),
            action=str(entry.get("action") or ""),
            date=entry["date"],
            dest_path=entry.get("dest_path"),
        )

    return write


def journey(row: Row, follow_ref: MediaRef | None, follow_kind: str | None) -> Write:
    """The write of a medium in flight.

    Args:
        row: The ``staging_provenance`` row.
        follow_ref: The ids of the follow that grabbed it, ``None`` without one.
        follow_kind: That follow's kind.

    Returns:
        The write.
    """

    def write(destinations: Destinations) -> CarriedAnswer:
        return carry_in_flight(
            destinations.open_acquire,
            ProvenanceRow(
                info_hash=str(row["info_hash"]),
                followed_id=None,
                media_ref=_ref(row["media_ref_json"]),
                kind=row["kind"],
                ingest_path=row["ingest_path"],
                current_path=row["current_path"],
                scraped_ref=None if row["scraped_ref_json"] is None else _ref(row["scraped_ref_json"]),
                dispatch_path=row["dispatch_path"] or None,
                grabbed_at=row["grabbed_at"],
                ingested_at=row["ingested_at"],
                scraped_at=row["scraped_at"],
                dispatched_at=row["dispatched_at"],
                status=row["status"],
                release_name=row["release_name"],
                reconstructed_at=row["reconstructed_at"],
                season=row["season"],
                episode=row["episode"],
                estimated_stages=row["estimated_stages"],
            ),
            follow_ref=follow_ref,
            follow_kind=follow_kind,
        )

    return write


def entry_date(row: Row) -> Write:
    """The write of the date a title entered the library.

    Args:
        row: The v0 ``media_item`` row with its folder.

    Returns:
        The write.
    """

    def write(destinations: Destinations) -> CarriedAnswer:
        ids = provider_ids(row["external_ids_json"])
        # An id the API refuses is dropped: the title may still be named by another, or its folder.
        ref, _refused = read_ref(json.dumps({f"{provider}_id": value for provider, value in ids.items()}))
        return carry_entry_date(
            destinations.library_db,
            kind=str(row["kind"]),
            ref=ref,
            folder=row["folder"],
            entered_at=int(row["date_created"]),
        )

    return write
