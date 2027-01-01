"""``readTrackers``: one :class:`~personalscraper.app.trackers.model.Tracker` per configured tracker (K5 DESIGN § 2).

``markBrokenObligationSeen`` is here too (DESIGN § 2.3): « broken » is the read's own derivation, so the
mark is given to exactly the rows the roster lists.

Every configured tracker is listed, as the settings catalogue lists it; one with no client (no base URL in
the engine, a decommissioned tracker's leftover block) reads disabled by ``noClient``: it cannot be switched
on, and its block does nothing. Every figure is the tracker's own latest reading, or UNKNOWN (NE-DOIT-PAS-1): the
read makes no tracker call, one client listing, and reads ``acquire.db``. The cross-seed's counts are
over the pairs the downloads read answers (:class:`~personalscraper.app.trackers.pairs.PairsRead`).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.domain import TRACKER_FAILURE_AUTH, TRACKER_STATS_REFUSAL_SCOPE
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, written_rule
from personalscraper.api.tracker import publishes_account_stats
from personalscraper.app.trackers.entries import ClientEntries, ClientSession, read_client
from personalscraper.app.trackers.entry_tracker import TRACKER_BASE_URLS
from personalscraper.app.trackers.media import composed_title, wanted_by_hash
from personalscraper.app.trackers.model import (
    POINTS_SPAN_SECONDS,
    TREND_SPAN_SECONDS,
    AccountFigures,
    AccountPoints,
    BrokenObligation,
    CrossSeedSummary,
    Disablement,
    RatioUnknownReason,
    Tracker,
    Trend,
)
from personalscraper.app.trackers.pairs import CROSS_SEED_FAILURES
from personalscraper.conf.models.api_config import alert_threshold_of

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import ObligationRecord
    from personalscraper.app.trackers.corrected import CorrectedMediaRead
    from personalscraper.app.trackers.pairs import CrossSeedPairView, PairsRead
    from personalscraper.conf.models.api_config import TrackerProviderConfig
    from personalscraper.conf.models.config import Config

__all__ = ["TrackerRoster"]


class TrackerRoster:
    """The configured trackers, each with what the engine knows of it."""

    def __init__(
        self,
        config: Config,
        open_store: Callable[[], AcquireStore],
        session: ClientSession,
        *,
        pairs: PairsRead,
        switches: Callable[[], Config],
        corrected: CorrectedMediaRead | None = None,
    ) -> None:
        """Wire the read.

        Args:
            config: The loaded configuration: trackers and torrent scope.
            open_store: Opens ``acquire.db`` for one read; the store is closed after it.
            session: Borrows the download client for one listing.
            pairs: Reads the origins' cross-seed.
            switches: The configuration with its cross-seed and upload switches as they are now.
            corrected: Reads the medium a torrent holds when its request does not say it; ``None`` knows of none.
        """
        self._corrected = corrected
        self._config = config
        self._open_store = open_store
        self._session = session
        self._pairs = pairs
        self._switches = switches

    def read(self) -> tuple[Tracker, ...]:
        """Read every configured tracker, in the configuration's order.

        With the client down, no pair is counted, and a broken obligation is listed only when the
        sweep had already seen its torrent gone: nothing is guessed.

        Returns:
            The trackers.
        """
        client = read_client(self._config.torrent, self._session)
        switches = self._switches()
        providers = self._config.tracker.providers
        with closing(self._open_store()) as store:
            broken = _broken_records(store, client)
            origins = {} if client is None else self._pairs.read(switches, store, client.entries)
            pairs = [pair for origin in origins.values() for pair in origin.pairs]
            return tuple(
                self._tracker(
                    store,
                    name,
                    provider,
                    broken.get(name, []),
                    switches,
                    [pair for pair in pairs if pair.tracker == name],
                )
                for name, provider in providers.items()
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
            (broken,) = _broken_obligations(store, rows, self._corrected)
        return replace(broken, seen=True), marked > 0

    def _tracker(
        self,
        store: AcquireStore,
        name: str,
        provider: TrackerProviderConfig,
        broken: Sequence[ObligationRecord],
        switches: Config,
        pairs: Sequence[CrossSeedPairView],
    ) -> Tracker:
        """Build one tracker.

        Args:
            store: The open store.
            name: Its configured name.
            provider: Its configuration block.
            broken: Its broken obligations.
            switches: The configuration with its cross-seed switches as they are now.
            pairs: The pairs of the client's origins towards it.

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
                points=AccountPoints.of(
                    store.tracker_observations.readings_from(name, latest.observed_at - POINTS_SPAN_SECONDS)
                ),
            )
            older = store.tracker_observations.newest_before(name, latest.observed_at - TREND_SPAN_SECONDS)
            trend = Trend.of(latest, older)

        health = store.tracker_health.get(name)
        disabled = None
        if name not in TRACKER_BASE_URLS:
            # The engine has no client for it: whatever its block says, nothing here can ask it.
            disabled = Disablement(by="noClient", reason=None, since=None)
        elif health is not None and health.disabled_reason is not None:
            disabled = Disablement(
                by="failure",
                reason=health.disabled_reason,
                since=health.disabled_since,
            )
        elif not provider.enabled:
            disabled = Disablement(by="operator", reason=None, since=None)

        return Tracker(
            name=name,
            figures=figures,
            trend=trend,
            alert_threshold=alert_threshold_of(provider),
            release_ratio=_release_ratio(provider),
            broken_obligations=_broken_obligations(store, broken, self._corrected),
            enabled=provider.enabled,
            disabled=disabled,
            cross_seed=CrossSeedSummary(
                enabled=switches.tracker.providers[name].cross_seed,
                accepts_uploads=switches.tracker.providers[name].accepts_uploads,
                engine_enabled=switches.cross_seed.enabled,
                active=sum(1 for pair in pairs if pair.state == "active"),
                failed=sum(1 for pair in pairs if pair.state == "error" and pair.reason in CROSS_SEED_FAILURES),
                last_injected_at=_last_injection(store, name),
            ),
            reachable=health is None or health.reachable,
            unreachable_since=None if health is None else health.unreachable_since,
            ratio_unknown_reason=_ratio_unknown_reason(
                name,
                figures,
                disabled is not None,
                None if health is None else health.stats_refusal,
                no_client=disabled is not None and disabled.by == "noClient",
            ),
        )


#: What the account read's recorded failure kind says (``tracker_health.stats_refusal``); a kind not listed is a
#: tracker that did not answer.
_REFUSAL_REASONS: Final = {
    TRACKER_STATS_REFUSAL_SCOPE: RatioUnknownReason.KEY_LACKS_SCOPE,
    TRACKER_FAILURE_AUTH: RatioUnknownReason.KEY_REFUSED,
    "api": RatioUnknownReason.ERROR,
}


def _ratio_unknown_reason(
    name: str,
    figures: AccountFigures | None,
    switched_off: bool,
    stats_refusal: str | None,
    *,
    no_client: bool = False,
) -> RatioUnknownReason | None:
    """Say why a tracker's ratio is unknown, from what the engine recorded; no tracker call is made.

    Args:
        name: The tracker's configured name.
        figures: Its latest reading, ``None`` when it has none.
        switched_off: Whether the tracker is off (the operator's setting or the engine's switch-off).
        stats_refusal: The kind its last account read failed with, ``None`` when none failed.
        no_client: Whether the engine has no client for it. Nothing is known of what such a tracker publishes:
            its account is not read because nothing here can ask it, which is « switched off », never « it
            publishes no ratio ».

    Returns:
        ``None`` when the ratio is known (a finite one, or one the tracker says is infinite); else the reason.
    """
    if figures is not None:
        return None if figures.ratio is not None or figures.ratio_infinite else RatioUnknownReason.NOT_PUBLISHED
    if no_client:
        return RatioUnknownReason.SWITCHED_OFF
    if not publishes_account_stats(name):
        return RatioUnknownReason.NOT_PUBLISHED
    if switched_off:
        return RatioUnknownReason.SWITCHED_OFF
    if stats_refusal is None:
        return RatioUnknownReason.NOT_READ_YET
    return _REFUSAL_REASONS.get(stats_refusal, RatioUnknownReason.UNREACHABLE)


def _last_injection(store: AcquireStore, tracker: str) -> float | None:
    """Read when something was last injected onto a tracker.

    Every stored pair counts, whether its origin is still in the client or not: it is history.

    Args:
        store: The open store.
        tracker: The tracker.

    Returns:
        Unix epoch seconds of the latest injection among its running and stopped pairs, ``None`` when
        none ever happened.
    """
    dates = [
        pair.at
        for pair in store.cross_seed_pairs.of_tracker(tracker)
        # A pair stopped while it was only being attempted holds no candidate, or the reason it failed for.
        if pair.at is not None
        and (pair.state == "active" or (pair.state == "stopped" and pair.candidate is not None and pair.reason is None))
    ]
    return max(dates, default=None)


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
        if obligation.breached_at is None or obligation.cross_seed_of is not None:
            continue
        if client is not None:
            gone = obligation.info_hash.lower() not in client.held
        else:
            gone = obligation.absent_since is not None or obligation.released_at is not None
        if gone:
            broken.setdefault(obligation.source_tracker, []).append(record)
    return broken


def _release_ratio(provider: TrackerProviderConfig) -> float | None:
    """Say the ratio that frees a torrent written on a tracker today: its floor plus the judge's margin.

    The figure an obligation serves as its ``required_ratio`` (``app.trackers.obligations``), said on the
    tracker itself so its panel names it instead of « a margin » (preprod reading, 2026-12-25).

    Args:
        provider: The tracker's block.

    Returns:
        The ratio, rounded as an obligation's is; ``None`` when no ratio frees a torrent there (seed time
        alone does, or the tracker declares no economy: its rules are not written).
    """
    if written_rule(provider.economy) != "time_or_ratio" or provider.economy is None:
        return None
    return round(provider.economy.min_ratio + DEFAULT_SEED_RULE.ratio_margin, 9)


def _broken_obligations(
    store: AcquireStore, records: Sequence[ObligationRecord], corrected: CorrectedMediaRead | None
) -> tuple[BrokenObligation, ...]:
    """Compose a tracker's broken obligations, one per torrent.

    Several rows of one torrent are one broken obligation: dated by the latest breach, seen only
    when every row of it was seen (``mark_breach_seen`` marks them together).

    Args:
        store: The open store.
        records: The tracker's broken rows.
        corrected: Reads the medium a torrent holds when its request does not say it; ``None`` knows of none.

    Returns:
        The broken obligations, in the rows' order.
    """
    by_hash: dict[str, list[ObligationRecord]] = {}
    for record in records:
        by_hash.setdefault(record.obligation.info_hash.lower(), []).append(record)
    wanted = wanted_by_hash(store, by_hash)
    held = {} if corrected is None else corrected.held(store, wanted, by_hash)
    result = []
    for info_hash, rows in by_hash.items():
        path = next((row.obligation.dispatched_path for row in rows if row.obligation.dispatched_path), None)
        result.append(
            BrokenObligation(
                info_hash=info_hash,
                title=composed_title(store, wanted.get(info_hash), path, held.get(info_hash)) or info_hash,
                broken_at=max(row.obligation.breached_at or 0 for row in rows),
                seen=all(row.breach_seen_at is not None for row in rows),
            )
        )
    return tuple(result)
