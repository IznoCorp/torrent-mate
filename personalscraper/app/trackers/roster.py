"""``readTrackers``: one :class:`~personalscraper.app.trackers.model.Tracker` per configured tracker (K5 DESIGN § 2).

``markBrokenObligationSeen`` is here too (DESIGN § 2.3): « broken » is the read's own derivation, so the
mark is given to exactly the rows the roster lists.

A configured tracker with no client (no base URL in the engine) cannot be switched on and is not
listed (O-17 A). Every figure is the tracker's own latest reading, or UNKNOWN (NE-DOIT-PAS-1): the
read makes no tracker call, one client listing, and reads ``acquire.db``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING

from personalscraper.app.trackers.entries import ClientEntries, ClientSession, is_cross_seed, read_client
from personalscraper.app.trackers.entry_tracker import TRACKER_BASE_URLS, EntryTracker
from personalscraper.app.trackers.media import composed_title, wanted_by_hash
from personalscraper.app.trackers.model import (
    TREND_SPAN_SECONDS,
    AccountFigures,
    BrokenObligation,
    CrossSeedSummary,
    Disablement,
    Tracker,
    Trend,
)
from personalscraper.conf.models.api_config import alert_threshold_of

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import ObligationRecord
    from personalscraper.conf.models.api_config import TrackerProviderConfig
    from personalscraper.conf.models.config import Config

__all__ = ["TrackerRoster"]


class TrackerRoster:
    """The configured trackers with a client, each with what the engine knows of it."""

    def __init__(self, config: Config, open_store: Callable[[], AcquireStore], session: ClientSession) -> None:
        """Wire the read.

        Args:
            config: The loaded configuration: trackers, torrent scope and the cross-seed switch.
            open_store: Opens ``acquire.db`` for one read; the store is closed after it.
            session: Borrows the download client for one listing.
        """
        self._config = config
        self._open_store = open_store
        self._session = session
        self._entry_tracker = EntryTracker(config)

    def read(self) -> tuple[Tracker, ...]:
        """Read every configured tracker with a client, in the configuration's order.

        With the client down, no entry is counted as a cross-seed, and a broken obligation is
        listed only when the sweep had already seen its torrent gone: nothing is guessed.

        Returns:
            The trackers.
        """
        client = read_client(self._config.torrent, self._session)
        providers = self._config.tracker.providers
        with closing(self._open_store()) as store:
            broken = _broken_records(store, client)
            return tuple(
                self._tracker(store, name, provider, client, broken.get(name, []))
                for name, provider in providers.items()
                if name in TRACKER_BASE_URLS
            )

    def mark_seen(self, tracker: str, info_hash: str, seen_at: int) -> tuple[BrokenObligation, bool] | None:
        """Mark a tracker's broken obligation on a torrent seen: seen is not gone, it stays listed.

        Args:
            tracker: The tracker the obligation is owed to.
            info_hash: The torrent it was owed on, in any letter case.
            seen_at: Unix epoch seconds; a row already seen keeps its first date.

        Returns:
            The broken obligation as it now reads, and whether this call is the one that marked it; ``None``
            when the roster lists no broken obligation of that tracker on that torrent.
        """
        if tracker not in self._config.tracker.providers or tracker not in TRACKER_BASE_URLS:
            return None
        client = read_client(self._config.torrent, self._session)
        asked = info_hash.lower()
        with closing(self._open_store()) as store:
            rows = [
                record
                for record in _broken_records(store, client).get(tracker, [])
                if record.obligation.info_hash.lower() == asked
            ]
            if not rows:
                return None
            # The store matches the hash as it was written, which the asked one may not spell.
            marked = sum(
                store.seed.mark_breach_seen(written, tracker, seen_at)
                for written in {record.obligation.info_hash for record in rows}
            )
            (broken,) = _broken_obligations(store, rows)
        return replace(broken, seen=True), marked > 0

    def _tracker(
        self,
        store: AcquireStore,
        name: str,
        provider: TrackerProviderConfig,
        client: ClientEntries | None,
        broken: Sequence[ObligationRecord],
    ) -> Tracker:
        """Build one tracker.

        Args:
            store: The open store.
            name: Its configured name.
            provider: Its configuration block.
            client: The client's listing, ``None`` when it did not answer.
            broken: Its broken obligations.

        Returns:
            The tracker.
        """
        latest = store.tracker_observations.latest(name)
        figures = None
        trend = None
        if latest is not None:
            figures = AccountFigures(
                ratio=latest.ratio,
                ratio_infinite=latest.ratio_infinite,
                downloaded_bytes=latest.downloaded_bytes,
                uploaded_bytes=latest.uploaded_bytes,
                observed_at=latest.observed_at,
            )
            older = store.tracker_observations.newest_before(name, latest.observed_at - TREND_SPAN_SECONDS)
            trend = Trend.of(latest, older)

        health = store.tracker_health.get(name)
        disabled = None
        if health is not None and health.disabled_reason is not None:
            disabled = Disablement(
                by="failure",
                reason=health.disabled_reason,
                message=health.disabled_message,
                since=health.disabled_since,
            )
        elif not provider.enabled:
            disabled = Disablement(by="operator", reason=None, message=None, since=None)

        return Tracker(
            name=name,
            figures=figures,
            trend=trend,
            alert_threshold=alert_threshold_of(provider),
            broken_obligations=_broken_obligations(store, broken),
            enabled=provider.enabled,
            disabled=disabled,
            cross_seed=CrossSeedSummary(
                enabled=provider.cross_seed,
                accepts_uploads=provider.accepts_uploads,
                engine_enabled=self._config.cross_seed.enabled,
                active=self._active_cross_seeds(name, client),
            ),
            reachable=health is None or health.reachable,
            unreachable_since=None if health is None else health.unreachable_since,
        )

    def _active_cross_seeds(self, name: str, client: ClientEntries | None) -> int:
        """Count the cross-seed entries running on a tracker.

        Args:
            name: The tracker.
            client: The client's listing.

        Returns:
            Their number; ``0`` with no listing.
        """
        if client is None:
            return 0
        scope = self._config.torrent.active_scope()
        return sum(1 for item in client.entries if is_cross_seed(item, scope) and self._entry_tracker.of(item) == name)


def _broken_records(store: AcquireStore, client: ClientEntries | None) -> dict[str, list[ObligationRecord]]:
    """Read the breached obligations whose torrent left the client, by tracker.

    Args:
        store: The open store.
        client: The client's listing; ``None`` falls back to the sweep's own record of the absence.

    Returns:
        Tracker name → its broken rows, newest first.
    """
    broken: dict[str, list[ObligationRecord]] = {}
    for record in store.seed.list_records():
        obligation = record.obligation
        if obligation.breached_at is None:
            continue
        if client is not None:
            gone = obligation.info_hash.lower() not in client.held
        else:
            gone = obligation.absent_since is not None or obligation.released_at is not None
        if gone:
            broken.setdefault(obligation.source_tracker, []).append(record)
    return broken


def _broken_obligations(store: AcquireStore, records: Sequence[ObligationRecord]) -> tuple[BrokenObligation, ...]:
    """Compose a tracker's broken obligations, one per torrent.

    Several rows of one torrent are one broken obligation: dated by the latest breach, seen only
    when every row of it was seen (``mark_breach_seen`` marks them together).

    Args:
        store: The open store.
        records: The tracker's broken rows.

    Returns:
        The broken obligations, in the rows' order.
    """
    by_hash: dict[str, list[ObligationRecord]] = {}
    for record in records:
        by_hash.setdefault(record.obligation.info_hash.lower(), []).append(record)
    wanted = wanted_by_hash(store, by_hash)
    result = []
    for info_hash, rows in by_hash.items():
        path = next((row.obligation.dispatched_path for row in rows if row.obligation.dispatched_path), None)
        result.append(
            BrokenObligation(
                info_hash=info_hash,
                title=composed_title(store, wanted.get(info_hash), path) or info_hash,
                broken_at=max(row.obligation.breached_at or 0 for row in rows),
                seen=all(row.breach_seen_at is not None for row in rows),
            )
        )
    return tuple(result)
