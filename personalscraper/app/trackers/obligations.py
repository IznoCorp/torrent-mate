"""``readObligations``: every seed obligation the engine holds, newest first (K5 DESIGN § 2.3, O-12 A).

The observed ratio and seed time are the TORRENT's own client figures as the sweep last judged them,
the figures that decide « met »; the hit-and-run count is the tracker ACCOUNT's, from its latest
reading, unknown when none was published.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING

from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, rule_of
from personalscraper.api.torrent import TORRENT_LISTING_ERRORS
from personalscraper.app.trackers.media import composed_title, follow_title, wanted_by_hash
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import (
        ObligationRecord,
        ReleasedBy,
        SatisfiedBy,
        SeedObligation,
        SeedRuleName,
        WantedItem,
    )
    from personalscraper.app.trackers.entries import ClientSession
    from personalscraper.conf.models.api_config import TorrentConfig, TrackerEconomyConfig
    from personalscraper.core.identity import MediaRef

log = get_logger("app.trackers.obligations")

__all__ = ["CrossSeedOrigin", "Obligation", "ObligationsRead"]


@dataclass(frozen=True)
class CrossSeedOrigin:
    """The torrent a cross-seed's obligation is the copy of (the contract's ``CrossSeedOrigin``).

    Attributes:
        info_hash: The origin's hash, lower-case.
        title: The origin's medium title; its hash when the engine knows none.
        media: The origin's provider ids, ``None`` when unidentified.
    """

    info_hash: str
    title: str
    media: MediaRef | None


@dataclass(frozen=True)
class Obligation:
    """One seeding obligation (the contract's ``Obligation``).

    Attributes:
        info_hash: The torrent it is owed on.
        source_tracker: Who it is owed to.
        title: The composed title, ``None`` when the engine resolves none.
        dispatched_path: Where the dispatch put the files.
        minimum_ratio: The ratio floor owed.
        required_ratio: The ratio that meets it: the floor plus the sweep's margin; ``None`` for a
            row whose ``seed_rule`` is not ``time_or_ratio``, which no ratio meets (row 907).
        seed_rule: The rule that meets it (``acquire.obligations.rule_of``, the sweep's own
            resolver): ``time_or_ratio``, ``time_only``, or ``unknown`` (its tracker's rules are not
            written: neither its floors nor seed time meet it until they are).
        minimum_seed_time_seconds: The seed time owed.
        observed_ratio: The torrent's own ratio at the last sweep.
        accumulated_seed_time_s: The torrent's own seed time at the last sweep.
        hit_and_run_count: The tracker account's count, ``None`` when unknown.
        added_at: When it began.
        satisfied_at: When it was met.
        satisfied_by: Which arm met it; ``None`` for a row met before migration 029 as well.
        breached_at: When it was broken.
        released_at: When it ended early.
        released_by: How it ended; ``None`` for a release that recorded no cause as well.
        cross_seed_of: The origin, when a cross-seed created it.
    """

    info_hash: str
    source_tracker: str
    title: str | None
    dispatched_path: str | None
    minimum_ratio: float
    required_ratio: float | None
    seed_rule: SeedRuleName
    minimum_seed_time_seconds: int
    observed_ratio: float | None
    accumulated_seed_time_s: int | None
    hit_and_run_count: int | None
    added_at: int
    satisfied_at: int | None
    satisfied_by: SatisfiedBy | None
    breached_at: int | None
    released_at: int | None
    released_by: ReleasedBy | None
    cross_seed_of: CrossSeedOrigin | None


class ObligationsRead:
    """Every obligation, with why it was met and ended and whose copy it is."""

    def __init__(
        self,
        open_store: Callable[[], AcquireStore],
        *,
        economies: Mapping[str, TrackerEconomyConfig],
        torrent: TorrentConfig | None = None,
        session: ClientSession | None = None,
    ) -> None:
        """Hold how ``acquire.db`` is opened, and how the download client is borrowed to name an origin.

        Args:
            open_store: Opens ``acquire.db`` for one read; the store is closed after it.
            economies: Each tracker's economy now (``acquire.standing.tracker_economies``), to read a
                row's rule as the sweep reads it.
            torrent: The ``torrent`` section; with *session*, the client is read for an origin's name.
            session: Borrows the download client; ``None`` when no client is read.
        """
        self._open_store = open_store
        self._economies = economies
        self._torrent = torrent
        self._session = session

    def read(self) -> tuple[Obligation, ...]:
        """Read every obligation, released ones included.

        Returns:
            The obligations, newest first.
        """
        with closing(self._open_store()) as store:
            records = store.seed.list_records()
            hashes = {record.obligation.info_hash for record in records}
            hashes |= {record.obligation.cross_seed_of for record in records if record.obligation.cross_seed_of}
            wanted = wanted_by_hash(store, hashes)
            by_hash = {record.obligation.info_hash.lower(): record.obligation for record in records}
            origins = {record.obligation.cross_seed_of.lower() for record in records if record.obligation.cross_seed_of}
            names = self._client_names(origins)
            counts: dict[str, int | None] = {}
            rows = []
            for record in records:
                tracker = record.obligation.source_tracker
                if tracker not in counts:
                    latest = store.tracker_observations.latest(tracker)
                    counts[tracker] = None if latest is None else latest.hnr_count
                seed_rule = rule_of(record.obligation, self._economies)
                rows.append(_obligation(store, record, wanted, by_hash, names, counts[tracker], seed_rule))
        return tuple(rows)

    def _client_names(self, hashes: set[str]) -> dict[str, str]:
        """Read the client's torrent name of each hash it holds, fail-soft.

        The client is asked by hash, whatever its scope: an origin may be a torrent of no tracker of ours.
        A client that does not answer, or none configured, names nothing and the hash stands.

        Args:
            hashes: The hashes to name; origins only.

        Returns:
            Lower-case hash to the client's torrent name, empty when no client answers.
        """
        if self._session is None or self._torrent is None or not hashes:
            return {}
        try:
            with self._session() as client:
                if client is None:
                    return {}
                items = client.get_by_hashes(hashes)
        except TORRENT_LISTING_ERRORS as exc:
            # The type only: a connection error's text carries the client's URL.
            log.warning("app.trackers.obligations.client_unavailable", error=type(exc).__name__)
            return {}
        return {item.hash.lower(): item.name for item in items}


def _obligation(
    store: AcquireStore,
    record: ObligationRecord,
    wanted: dict[str, WantedItem],
    obligations: dict[str, SeedObligation],
    client_names: dict[str, str],
    hit_and_run_count: int | None,
    seed_rule: SeedRuleName,
) -> Obligation:
    """Build one obligation's row.

    Args:
        store: The open store.
        record: The stored row with its facts.
        wanted: The acquisitions by grabbed hash.
        obligations: The stored obligations by lower-case hash, for an origin's own name.
        client_names: The client's torrent name by lower-case hash, for an origin nothing else names.
        hit_and_run_count: The tracker account's count.
        seed_rule: The rule that meets it (``acquire.obligations.rule_of``).

    Returns:
        The row.
    """
    stored = record.obligation
    origin = None
    if stored.cross_seed_of:
        origin_hash = stored.cross_seed_of.lower()
        acquisition = wanted.get(origin_hash)
        title = follow_title(store, acquisition.followed_id) if acquisition is not None else None
        if title is None and origin_hash in obligations:
            # The origin is held by an obligation of its own: name it as that obligation is named.
            origin_stored = obligations[origin_hash]
            title = composed_title(store, acquisition, origin_stored.dispatched_path)
        if title is None:
            # Held by no grab, follow or obligation of ours: the client's torrent name is all there is.
            title = client_names.get(origin_hash)
        origin = CrossSeedOrigin(
            info_hash=origin_hash,
            title=title or origin_hash,
            media=None if acquisition is None else acquisition.media_ref,
        )
    return Obligation(
        info_hash=stored.info_hash.lower(),
        source_tracker=stored.source_tracker,
        title=composed_title(store, wanted.get(stored.info_hash.lower()), stored.dispatched_path),
        dispatched_path=stored.dispatched_path,
        minimum_ratio=stored.min_ratio,
        # Rounded so that 0.7 + 0.1 reads 0.8, not a float's 0.7999999999999999. A time-only or unknown
        # rule is met by no ratio: none is served, never a figure that frees nothing (row 907).
        required_ratio=(
            round(stored.min_ratio + DEFAULT_SEED_RULE.ratio_margin, 9) if seed_rule == "time_or_ratio" else None
        ),
        seed_rule=seed_rule,
        minimum_seed_time_seconds=stored.min_seed_time_s,
        observed_ratio=record.observed_ratio,
        accumulated_seed_time_s=record.observed_seed_time_s,
        hit_and_run_count=hit_and_run_count,
        added_at=stored.added_at,
        satisfied_at=stored.satisfied_at,
        satisfied_by=record.satisfied_by,
        breached_at=stored.breached_at,
        released_at=stored.released_at,
        released_by=record.released_by,
        cross_seed_of=origin,
    )
