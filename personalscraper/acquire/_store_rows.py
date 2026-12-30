"""Row → frozen domain converters for the acquire store (extracted for module size).

Pure ``sqlite3.Row`` → value-object mappers + MediaRef JSON (de)serialization,
split out of ``store.py`` so that module stays under the 1000-LOC ceiling.
No store/connection coupling — safe to import from any acquire store module.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from typing import cast

from personalscraper.acquire.domain import (
    FollowedSeries,
    FollowRequester,
    FollowScope,
    ObligationRecord,
    RatioState,
    RequesterVia,
    SeasonReason,
    SeedObligation,
    WantedCandidate,
    WantedItem,
    WantedKind,
    WantedStatus,
    WantedTrigger,
)
from personalscraper.acquire.refusals import SearchRefusals
from personalscraper.core.identity import MediaRef


def _media_ref_to_json(ref: MediaRef) -> str:
    """Serialize a :class:`MediaRef` to a compact JSON string.

    Args:
        ref: The provider-ID value object.

    Returns:
        A JSON object string with ``tvdb_id`` / ``tmdb_id`` / ``imdb_id`` keys.
    """
    return json.dumps({"tvdb_id": ref.tvdb_id, "tmdb_id": ref.tmdb_id, "imdb_id": ref.imdb_id})


def _media_ref_from_json(blob: str) -> MediaRef:
    """Deserialize a :class:`MediaRef` from its JSON string.

    Args:
        blob: A JSON object string produced by :func:`_media_ref_to_json`.

    Returns:
        The reconstructed :class:`MediaRef`.
    """
    data = json.loads(blob)
    return MediaRef(
        tvdb_id=data.get("tvdb_id"),
        tmdb_id=data.get("tmdb_id"),
        imdb_id=data.get("imdb_id"),
    )


def _row_to_followed(row: sqlite3.Row) -> FollowedSeries:
    """Map a ``followed_series`` row to a :class:`FollowedSeries`.

    Args:
        row: A :class:`sqlite3.Row` from a ``followed_series`` SELECT.
            Must include the ``id`` column.

    Returns:
        The frozen :class:`FollowedSeries` value object with ``id`` set.
    """
    # year is optional in the SELECT (only the grab-title/year path fetches it);
    # decode defensively so every other read keeps working without column churn.
    year = row["year"] if "year" in row.keys() else None
    keys = row.keys()
    replace_owned = bool(row["replace_owned"]) if "replace_owned" in keys else False
    original_title = row["original_title"] if "original_title" in keys else None
    original_language = row["original_language"] if "original_language" in keys else None
    # The back-fill's attempt stamp (migration 043) is fetched by the two lists detect reads only.
    backfill_attempted_at = row["original_backfill_attempted_at"] if "original_backfill_attempted_at" in keys else None
    # scope / removed_at (migration 027) are decoded defensively like the optional columns above.
    scope = cast(FollowScope, row["scope"]) if "scope" in keys else "follow"
    removed_at = row["removed_at"] if "removed_at" in keys else None
    return FollowedSeries(
        id=row["id"],
        media_ref=_media_ref_from_json(row["media_ref_json"]),
        title=row["title"],
        added_at=row["added_at"],
        active=bool(row["active"]),
        quality_profile_json=row["quality_profile_json"],
        cadence_json=row["cadence_json"],
        kind=row["kind"],
        year=year,
        replace_owned=replace_owned,
        original_title=original_title,
        original_language=original_language,
        original_backfill_attempted_at=backfill_attempted_at,
        scope=scope,
        removed_at=removed_at,
    )


#: What begins the mark a row keeps, beside a tried hash, of a torrent that left the client by itself.
_REMOVED = "removed:"


def removed_mark(info_hash: str) -> str:
    """Name a torrent that was removed, among what a row tried: a release that failed by itself has no such mark.

    Args:
        info_hash: Its lowercase info-hash.

    Returns:
        The entry kept beside the hash.
    """
    return f"{_REMOVED}{info_hash}"


def holds_removed_mark(blob: str | None) -> bool:
    """Tell whether a row tried a release whose torrent was removed.

    Args:
        blob: The raw ``tried_hashes_json`` value.

    Returns:
        Whether one of its entries is a :func:`removed_mark`.
    """
    return bool(decode_removed_hashes(blob))


def decode_tried_entries(blob: str | None) -> tuple[str, ...]:
    """Decode every entry of the ``tried_hashes_json`` column, the marks of :func:`removed_mark` included.

    Fail-soft: a NULL, empty, or malformed blob yields an empty tuple (never
    raises) so a corrupt value can never block a grab. Order is preserved and
    duplicates are dropped (order-stable) — the list is a set-with-history.

    Args:
        blob: The raw ``tried_hashes_json`` value (a JSON array of strings) or
            ``None``.

    Returns:
        The entries as a tuple of lowercase strings.
    """
    if not blob:
        return ()
    try:
        raw = json.loads(blob)
    except (ValueError, TypeError):
        return ()
    if not isinstance(raw, list):
        return ()
    seen: dict[str, None] = {}
    for h in raw:
        if isinstance(h, str) and h:
            seen.setdefault(h.lower(), None)
    return tuple(seen)


def decode_tried_hashes(blob: str | None) -> tuple[str, ...]:
    """Decode the releases of the ``tried_hashes_json`` column.

    Args:
        blob: The raw ``tried_hashes_json`` value, or ``None``.

    Returns:
        The tried info-hashes, and the tokens of the releases with none, lower-case; empty for a malformed value.
    """
    return tuple(one for one in decode_tried_entries(blob) if not one.startswith(_REMOVED))


def decode_removed_hashes(blob: str | None) -> tuple[str, ...]:
    """Decode the releases of the ``tried_hashes_json`` column that were removed, and did not fail.

    Args:
        blob: The raw ``tried_hashes_json`` value, or ``None``.

    Returns:
        Their info-hashes, lower-case; empty for a malformed value.
    """
    return tuple(one.removeprefix(_REMOVED) for one in decode_tried_entries(blob) if one.startswith(_REMOVED))


def _row_to_wanted(row: sqlite3.Row) -> WantedItem:
    """Map a ``wanted`` row to a :class:`WantedItem`.

    Args:
        row: A :class:`sqlite3.Row` from a ``wanted`` SELECT.

    Returns:
        The frozen :class:`WantedItem` value object.
    """
    # tried_hashes_json is optional: only SELECTs that fetch it populate the
    # field. Decode defensively so every other read (which omits the column)
    # keeps working with an empty tuple — no SELECT churn across the store.
    tried_blob = row["tried_hashes_json"] if "tried_hashes_json" in row.keys() else None
    # absorbed_by is optional: only SELECTs that fetch it populate the field.
    # Decode defensively — pre-013 databases lack the column.
    absorbed_by = int(row["absorbed_by"]) if ("absorbed_by" in row.keys() and row["absorbed_by"] is not None) else None
    # trigger is optional the same way (migration 027); NULL is "unknown".
    trigger = cast(WantedTrigger | None, row["trigger"]) if "trigger" in row.keys() else None
    # The refusals of the last search (migration 042), optional the same way.
    refusals_blob = row["last_search_refusals_json"] if "last_search_refusals_json" in row.keys() else None
    # The outages in a row (migration 047), optional the same way.
    outage_streak = int(row["outage_streak"]) if "outage_streak" in row.keys() else 0
    carried = bool(row["carried"]) if "carried" in row.keys() else False
    # Why the engine asked a season whole (migration 060), optional the same way.
    reason_blob = row["season_reason_json"] if "season_reason_json" in row.keys() else None
    return WantedItem(
        media_ref=_media_ref_from_json(row["media_ref_json"]),
        # kind/status are CHECK-constrained columns; cast the raw string to the
        # Literal alias (WantedItem.__post_init__ re-validates at construction).
        kind=cast(WantedKind, row["kind"]),
        status=cast(WantedStatus, row["status"]),
        enqueued_at=row["enqueued_at"],
        followed_id=row["followed_id"],
        season=row["season"],
        episode=row["episode"],
        criteria_json=row["criteria_json"],
        last_search_at=row["last_search_at"],
        attempts=row["attempts"],
        id=row["id"],
        grabbed_hash=row["grabbed_hash"],
        last_search_outcome=row["last_search_outcome"],
        last_search_found=row["last_search_found"],
        tried_hashes=decode_tried_hashes(tried_blob),
        removed_hashes=decode_removed_hashes(tried_blob),
        absorbed_by=absorbed_by,
        trigger=trigger,
        last_search_refusals=SearchRefusals.from_json(refusals_blob),
        outage_streak=outage_streak,
        carried=carried,
        season_reason=SeasonReason.from_json(reason_blob),
    )


def _row_to_requester(row: sqlite3.Row) -> FollowRequester:
    """Map an ``acquisition_requester`` row to a :class:`FollowRequester`.

    Args:
        row: A :class:`sqlite3.Row` holding every ``acquisition_requester`` column.

    Returns:
        The frozen :class:`FollowRequester`.
    """
    return FollowRequester(
        followed_id=row["followed_id"],
        account_id=row["account_id"],
        via=cast(RequesterVia, row["via"]),
        floor=row["floor"],
        paused=bool(row["paused"]),
        since=row["since"],
    )


def _row_to_candidate(row: sqlite3.Row) -> WantedCandidate:
    """Map a ``wanted_candidate`` row to a :class:`WantedCandidate`.

    Args:
        row: A :class:`sqlite3.Row` holding every ``wanted_candidate`` column.

    Returns:
        The frozen :class:`WantedCandidate` (the row's ``wanted_id`` is the caller's). Its
        ``freeleech`` is ``None`` for a NULL cell: the tracker did not say.
    """
    freeleech = row["freeleech"]
    return WantedCandidate(
        rank=row["rank"],
        provider=row["provider"],
        title=row["title"],
        info_hash=row["info_hash"],
        size_bytes=row["size_bytes"],
        seeders=row["seeders"],
        resolution=row["resolution"],
        source=row["source"],
        language=row["language"],
        score=row["score"],
        season=row["season"],
        episode=row["episode"],
        searched_at=row["searched_at"],
        freeleech=None if freeleech is None else bool(freeleech),
        download_factor=row["download_factor"],
    )


def _row_to_seed(row: sqlite3.Row) -> SeedObligation:
    """Map a ``seed_obligation`` row to a :class:`SeedObligation`.

    Args:
        row: A :class:`sqlite3.Row` from a ``seed_obligation`` SELECT.

    Returns:
        The frozen :class:`SeedObligation` value object.
    """
    return SeedObligation(
        info_hash=row["info_hash"],
        source_tracker=row["source_tracker"],
        min_seed_time_s=row["min_seed_time_s"],
        min_ratio=row["min_ratio"],
        added_at=row["added_at"],
        dispatched_path=row["dispatched_path"],
        satisfied_at=row["satisfied_at"],
        breached_at=row["breached_at"],
        released_at=row["released_at"],
        id=row["id"] if "id" in row.keys() else None,
        absent_since=row["absent_since"] if "absent_since" in row.keys() else None,
        seed_rule=row["seed_rule"] if "seed_rule" in row.keys() else None,
        satisfied_by=row["satisfied_by"] if "satisfied_by" in row.keys() else None,
        observed_ratio=row["observed_ratio"] if "observed_ratio" in row.keys() else None,
        observed_seed_time_s=row["observed_seed_time_s"] if "observed_seed_time_s" in row.keys() else None,
        observed_at=row["observed_at"] if "observed_at" in row.keys() else None,
        seeding_since=row["seeding_since"] if "seeding_since" in row.keys() else None,
    )


def _row_to_obligation_record(row: sqlite3.Row) -> ObligationRecord:
    """Map a ``seed_obligation`` row carrying all its columns to an :class:`ObligationRecord`.

    Args:
        row: A :class:`sqlite3.Row` from the full ``seed_obligation`` SELECT.

    Returns:
        The record, its obligation's ``cross_seed_of`` set.
    """
    return ObligationRecord(
        obligation=replace(_row_to_seed(row), cross_seed_of=row["cross_seed_of"]),
        satisfied_by=row["satisfied_by"],
        released_by=row["released_by"],
        breach_seen_at=row["breach_seen_at"],
        observed_ratio=row["observed_ratio"],
        observed_seed_time_s=row["observed_seed_time_s"],
    )


def _row_to_ratio(row: sqlite3.Row) -> RatioState:
    """Map a ``ratio_state`` row to a :class:`RatioState`.

    Args:
        row: A :class:`sqlite3.Row` from a ``ratio_state`` SELECT.

    Returns:
        The frozen :class:`RatioState` value object.
    """
    return RatioState(
        tracker_name=row["tracker_name"],
        observed_ratio=row["observed_ratio"],
        accumulated_seed_time_s=row["accumulated_seed_time_s"],
        hnr_count=row["hnr_count"],
        updated_at=row["updated_at"],
    )
