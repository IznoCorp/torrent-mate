"""The watcher's poll and boot reads, for the supervisor and ``personalscraper watch``.

What one cycle reads (:func:`_poll`: tracker file, torrent listing, deferrals, rates) and what is
resolved once at boot (:func:`_resolve_deferral_dirs`, :func:`_restore_last_successful_run`). Nothing
here decides or triggers: the decision is :class:`~personalscraper.acquire.watcher.WatcherService`'s. The one
thing it says outward is :func:`_alert_followed_space_deferrals`: a followed download that waits for staging
space is put on the bus as a disk-full warning, which the push relay delivers to the operator.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from personalscraper.acquire.events import DownloadRate
from personalscraper.acquire.watcher import WatcherInput
from personalscraper.api.torrent import (
    TORRENT_LISTING_ERRORS,
    client_name,
    in_sandbox,
    is_ratio,
    scoped,
    scoped_hashes,
    triage_skip_reason,
)
from personalscraper.core import disk_space
from personalscraper.core.outages import OUTAGES
from personalscraper.indexer.events import DiskFullWarning
from personalscraper.ingest.deferral import (
    REASON_INSUFFICIENT_SPACE,
    classify_deferrals,
    deferral_probe_dirs,
    required_bytes,
)
from personalscraper.ingest.tracker import IngestTracker
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire._provenance_store import ProvenanceRow
    from personalscraper.acquire.watcher import WatcherState
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.conf.models.api_config import ClientScope
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

log = get_logger(__name__)


def _restore_last_successful_run(store: AcquireStore | None, state: WatcherState) -> None:
    """Restore ``last_successful_run_at`` from acquire.db into ``state`` in place.

    Fail-soft: a store read error must never block daemon boot — the field
    simply stays ``None`` and the safety-net pacing owns the first run.

    Args:
        store: The acquisition store, or ``None`` when acquire is absent.
        state: The freshly constructed watcher state, mutated in place.
    """
    if store is not None:
        try:
            state.last_successful_run_at = store.watch.get_last_successful_run_at()
        except Exception:
            log.warning("watcher_state_restore_failed", exc_info=True)


def _resolve_deferral_dirs(config: Config) -> tuple[list[Path], Path | None]:
    """Resolve the transient-skip deferral probe dirs once for the daemon lifetime.

    Fail-soft: deferral is an optimisation (fewer empty runs), never a boot
    blocker — an unresolvable staging layout simply disables it.

    Args:
        config: The typed configuration.

    Returns:
        A ``(probe_dirs, ingest_dir)`` tuple.  ``ingest_dir`` is ``None`` (and
        ``probe_dirs`` empty) when the staging layout cannot be resolved.
    """
    try:
        deferral_dirs = deferral_probe_dirs(config)
        return deferral_dirs, deferral_dirs[-1]
    except Exception:
        log.warning("watcher_deferral_dirs_unavailable", exc_info=True)
        return [], None


def _read_ingested_hashes(tracker_path: Path) -> frozenset[str] | None:
    """Validate the ingest tracker file and return the ingested hash set.

    ``IngestTracker.load()`` degrades to ``{}`` on any read/parse error.  A
    degraded load would make the watcher treat the library as fresh — mass
    cross-seed dispatch + run trigger.  This guard validates the raw JSON on
    disk BEFORE calling ``load()`` and signals a cycle skip on any anomaly.

    Args:
        tracker_path: Path to ``ingested_torrents.json``.

    Returns:
        The frozenset of ingested info-hashes, or ``None`` when the file
        exists but is unreadable / whitespace-only / invalid JSON / non-dict
        — meaning the caller must skip this cycle.
    """
    if tracker_path.exists():
        # (a) Read raw text.  OSError / UnicodeDecodeError → unreadable, skip.
        try:
            raw = tracker_path.read_text(encoding="utf-8")
        except OSError:
            log.warning("watcher_tracker_unreadable", path=str(tracker_path), cause="io_error")
            return None
        except UnicodeDecodeError:
            log.warning("watcher_tracker_unreadable", path=str(tracker_path), cause="undecodable")
            return None

        # (b) Whitespace-only file (truncated write) — st_size > 0 but no
        #     content.  load() would degrade to {} which means mass dispatch.
        if raw.strip() == "":
            try:
                st_size = tracker_path.stat().st_size
            except OSError:
                st_size = 0
            if st_size > 0:
                log.warning("watcher_tracker_unreadable", path=str(tracker_path), cause="empty")
                return None

        # (c) Invalid JSON (corrupt content).  load() would degrade to {}.
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            log.warning("watcher_tracker_unreadable", path=str(tracker_path), cause="invalid_json")
            return None

        # (d) Non-dict JSON (e.g. a list).  load() would return the parsed
        #     value and .keys() below would raise AttributeError → crash loop.
        if not isinstance(parsed, dict):
            log.warning("watcher_tracker_unreadable", path=str(tracker_path), cause="not_a_dict")
            return None

    # Safe to call load() — the file is either absent (fresh library) or a
    # validated JSON dict.
    tracker = IngestTracker(tracker_path=tracker_path)
    ingested_data = tracker.load()
    return frozenset(ingested_data.keys())


def _poll_completed(torrent_client: TorrentLister, scope: ClientScope | None = None) -> list[TorrentItem] | None:
    """List completed torrents, guarding against transient client errors.

    W1: log, skip the cycle, never crash the daemon.

    Args:
        torrent_client: The active torrent client.
        scope: The instance's scope in a shared client; ``None`` = the whole client.

    Returns:
        The completed torrents, or ``None`` when the client raised a
        recoverable listing error — meaning the caller must skip this cycle.
    """
    try:
        completed = torrent_client.get_completed()
    except TORRENT_LISTING_ERRORS as exc:
        if not OUTAGES.silent(client_name(torrent_client), exc):
            log.warning("watcher_poll_error", exc_info=True, error=str(exc))
        return None
    OUTAGES.answered(client_name(torrent_client))
    return scoped(completed, scope)


#: Torrent states that mean « this will NOT progress on its own »: paused, stopped,
#: errored, or mid-move. They are deliberately excluded from the active-download count
#: (product-intent §14.3 quiescence gate): a torrent paused by the operator, or broken
#: because its data vanished, would otherwise hold the pipeline until the 24 h safety
#: net — a wait with no cause the operator could see. Matched on a lowercase substring
#: so every variant is covered (qBittorrent ``pausedDL`` / ``stoppedDL`` / ``missingFiles``).
_INERT_STATE_MARKERS: tuple[str, ...] = ("paused", "stopped", "error", "missingfiles", "moving")


def _is_actively_downloading(item: TorrentItem) -> bool:
    """Return True when *item* is a download still genuinely in progress.

    The quiescence gate reads a COUNT of these: while it is non-zero the grace counter
    cannot run, and any new one resets it (see ``WatcherService.evaluate`` branch 3).
    So the predicate decides how long the pipeline waits — hence the three exclusions:

    * a finished torrent (``progress >= 1``) is a seed, not a download;
    * an inert one (paused / stopped / errored / moving) will never finish by itself;
    * one whose download speed is a known ``0`` does not advance: a dead torrent (e.g.
      ``stalledDL`` at 0 % with no source) would otherwise return IDLE on every cycle,
      before the safety net is reached, and hold the pipeline back indefinitely.

    A queued or checking torrent (``queuedDL``, ``checkingDL``, often ``metaDL``) reports a
    speed of 0 and so does not count either: it is not advancing. A speed of ``None``
    means the client did not report one. That case keeps the
    old count: anything unfinished and not inert counts, since it may still complete,
    and the operator asked to wait for the batch to be over.

    Args:
        item: A torrent as reported by the client.

    Returns:
        True when the torrent is an in-progress download.
    """
    if item.progress >= 1.0:
        return False
    if item.download_speed == 0:
        return False
    state = (item.state or "").lower()
    return not any(marker in state for marker in _INERT_STATE_MARKERS)


def _poll_pending(
    torrent_client: TorrentLister,
    completed_hashes: frozenset[str],
    scope: ClientScope | None = None,
) -> list[TorrentItem] | None:
    """List the torrents of the scope that are not complete, or None on a client error.

    Reads the client's full hash set, subtracts what is already complete, and fetches only the
    remainder. Mirrors :func:`_poll_completed`'s W1 guard: a listing error yields ``None`` and
    the caller SKIPS the cycle rather than deciding blind — firing a pipeline run while the client
    is unreachable would ignore the very gate the count over this list exists to enforce.

    Args:
        torrent_client: The active torrent client.
        completed_hashes: Hashes already known complete this cycle.
        scope: The instance's scope in a shared client; ``None`` = the whole client.

    Returns:
        The not-yet-complete torrents (empty when none), or None when the cycle must be skipped.
    """
    try:
        pending = {h for h in scoped_hashes(torrent_client, scope) if h not in completed_hashes}
        if not pending:
            return []
        return scoped(torrent_client.get_by_hashes(pending), scope)
    except TORRENT_LISTING_ERRORS as exc:
        if not OUTAGES.silent(client_name(torrent_client), exc):
            log.warning("watcher_active_downloads_poll_error", exc_info=True, error=str(exc))
        return None


def _count_active_downloads(pending: list[TorrentItem], sandbox_categories: tuple[str, ...] = ()) -> int:
    """Count the torrents of *pending* that are actively downloading.

    Args:
        pending: The not-yet-complete torrents of the scope.
        sandbox_categories: Production and v0 only: categories of the sandboxes sharing the
            client, subcategories included. Their downloads are not this instance's, so they
            never hold its gate.

    Returns:
        The count of in-progress downloads, a ratio torrent's left out: no run waits for one.
    """
    return sum(
        1
        for t in pending
        if not in_sandbox(t.category, sandbox_categories) and not is_ratio(t) and _is_actively_downloading(t)
    )


def _moving_entries(torrents: list[TorrentItem], sandbox_categories: tuple[str, ...] = ()) -> tuple[DownloadRate, ...]:
    """The torrents moving bytes, as the entries of one ``DownloadRates`` event (K5 E10).

    A rate the client does not serve (``None``) reads as ``0``: the event never guesses a figure.

    Args:
        torrents: The torrents the poll listed (completed and not), already scoped.
        sandbox_categories: Production and v0 only: categories of the sandboxes sharing the
            client; their torrents are not this instance's and are left out, as from the count.

    Returns:
        One entry per torrent with a non-zero download or upload rate, in the listing's order.
    """
    entries = []
    for torrent in torrents:
        download_rate = torrent.download_speed or 0
        upload_rate = torrent.upload_speed or 0
        if (download_rate or upload_rate) and not in_sandbox(torrent.category, sandbox_categories):
            entries.append(DownloadRate(info_hash=torrent.hash, download_rate=download_rate, upload_rate=upload_rate))
    return tuple(entries)


def _poll_deferrals(
    completed: list[TorrentItem],
    exclude_hashes: frozenset[str],
    config: Config,
    deferral_dirs: list[Path],
    deferral_ingest_dir: Path | None,
    last_deferred: dict[str, str],
) -> tuple[dict[str, str], dict[str, str]]:
    """Classify torrents ingest would re-skip this cycle (ratio / content / space).

    Re-evaluated live every cycle — self-healing, nothing persisted, nothing
    marked done.  Fail-soft: a probe error must never kill the daemon cycle.
    Change-only logging: emit ``watcher_deferred_changed`` only when the set
    differs from the previous cycle.

    Args:
        completed: Completed torrents from the poll.
        exclude_hashes: Hashes to exclude from deferral (ingested ∪ triage-skipped).
        config: The typed configuration (ratio / free-space thresholds).
        deferral_dirs: Staging probe dirs.
        deferral_ingest_dir: The ingest dir, or ``None`` when deferral is off.
        last_deferred: The previous cycle's deferred snapshot.

    Returns:
        A ``(deferred, last_deferred)`` tuple: the current deferred mapping
        (hash → reason) and the snapshot to carry into the next cycle.
    """
    deferred: dict[str, str] = {}
    if deferral_ingest_dir is not None:
        try:
            deferred = classify_deferrals(
                completed,
                min_ratio=config.ingest.min_ratio,
                ingest_dir=deferral_ingest_dir,
                min_free_gb=config.thresholds.min_free_space_staging_gb,
                staging_probe_dirs=deferral_dirs,
                exclude_hashes=exclude_hashes,
            )
        except Exception:
            log.warning("watcher_deferral_probe_failed", exc_info=True)
            deferred = {}
    if deferred != last_deferred:
        log.info(
            "watcher_deferred_changed",
            count=len(deferred),
            reasons={h[:12]: r for h, r in sorted(deferred.items())},
        )
        last_deferred = deferred
    return deferred, last_deferred


_GIB = 1024**3


def _followed_item_label(row: ProvenanceRow) -> str:
    """Name what a followed journey holds for the operator: ``S03E04``, ``S03``, or ``movie``.

    Args:
        row: The journey's ``staging_provenance`` row.

    Returns:
        A short label, empty when the row carries no usable identity.
    """
    if row.kind == "episode" and row.season is not None and row.episode is not None:
        return f"S{row.season:02d}E{row.episode:02d}"
    if row.kind == "season" and row.season is not None:
        return f"S{row.season:02d}"
    return row.kind or ""


def _torrent_of(torrent_client: TorrentLister | None, info_hash: str) -> TorrentItem | None:
    """Read a torrent from the client, or ``None`` when it cannot be read.

    Args:
        torrent_client: The torrent client, or ``None``.
        info_hash: The torrent's info-hash.

    Returns:
        The torrent, or ``None`` (no client, listing error, torrent gone).
    """
    if torrent_client is None:
        return None
    try:
        items = torrent_client.get_by_hashes({info_hash})
    except Exception:
        log.warning("watcher_followed_space_size_unavailable", info_hash=info_hash[:12], exc_info=True)
        return None
    return items[0] if items else None


def _promises_alone(torrent: TorrentItem | None, free_bytes: int, ingest_dir: Path, floor_bytes: int) -> bool:
    """Whether only the copies under way defer a torrent: the disk itself has the room.

    Args:
        torrent: The torrent, ``None`` when it cannot be read.
        free_bytes: What the disk says is free now.
        ingest_dir: Where ingest puts it.
        floor_bytes: The free space ingest keeps.

    Returns:
        ``True`` when ingest would take it with nothing promised. Without the torrent, only while something is
        promised and the floor itself is kept.
    """
    if torrent is None:
        return free_bytes >= floor_bytes and bool(disk_space.promised_by_filings(ingest_dir))
    return free_bytes - required_bytes(torrent.content_path, torrent.size_bytes, ingest_dir) >= floor_bytes


def _followed_title(store: AcquireStore, row: ProvenanceRow, fallback: str, config: Config) -> str:
    """Name a followed download as the operator follows it: ``Show S03E04``, fail-soft.

    Args:
        store: The acquisition store (its ``follow`` sub-store names the follow).
        row: The journey's ``staging_provenance`` row.
        fallback: The name used when the follow cannot be read (the release's name).
        config: Names the library, whose title is said of a medium it holds.

    Returns:
        The follow's title with what the grab holds of it, or *fallback*.
    """
    if row.followed_id is None:
        return fallback
    try:
        followed = store.follow.get(row.followed_id)
    except Exception:  # advisory: a lookup error only costs the push its title
        log.warning("watcher_followed_space_title_failed", info_hash=row.info_hash[:12], exc_info=True)
        return fallback
    if followed is None:
        return fallback
    from personalscraper.app.library.one_title import titles_of  # noqa: PLC0415 — read for this alert alone

    title, label = titles_of(config).of_follow(followed), _followed_item_label(row)
    # ``S03E04`` / ``S03`` name a part of the show; a bare kind (``movie``) adds nothing to the title.
    return f"{title} {label}" if label.startswith("S") else title


class _Waiting(NamedTuple):
    """A followed download found waiting for room.

    Attributes:
        title: Its name, as the operator follows it.
        free_bytes: What was free on the disk; ``None`` when it could not be read.
        threshold_bytes: What it needs free.
    """

    title: str
    free_bytes: int | None
    threshold_bytes: int


def _alert_followed_space_deferrals(
    deferred: dict[str, str],
    *,
    store: AcquireStore | None,
    event_bus: EventBus,
    torrent_client: TorrentLister | None,
    ingest_dir: Path | None,
    config: Config,
    alerted: set[str],
    told_unreadable: set[str],
) -> None:
    """Tell the operator, once per torrent, that a FOLLOWED download waits for staging space.

    A completed torrent that ingest would skip on ``insufficient_space`` waits in the
    deferral list with no one told: on prod (2026-12-18) the staging SSD sat at 31 GiB
    free against a 20 GiB minimum and followed episodes waited 5.5 to 10.7 hours, the
    only trace a ``watcher_deferred_changed`` log line. Only torrents with a
    ``staging_provenance`` row (a follow-driven grab) are announced: a game or an app
    parked in the same list is not the operator's follow. NOTHING is deleted or moved
    here — the alert only reports the figures.

    The operator is told by the push relay on *event_bus*: a
    :class:`~personalscraper.indexer.events.DiskFullWarning` of the staging disk, ONE for the
    followed downloads this look found waiting, is pushed as ``system.disk_full.followed`` to the accounts that hold
    ``system.view``. Its threshold is what ingest needs free (the torrent's size plus the
    minimum). The torrent's size and the free space are in the ``watcher_followed_deferred_space``
    log line.

    A torrent that only the copies under way defer (the disk itself has the room) is not told nor remembered: a
    shortage that follows is.

    A free space that cannot be read is no answer: the warning goes out with ``free_bytes=None``
    (pushed as ``system.disk_full.unreadable``), the torrent stays out of *alerted* so the next poll
    reads the disk again, and *told_unreadable* keeps that push to one per torrent while the
    failure lasts. The first reading of the disk that succeeds clears *told_unreadable*, so a
    later failure is told again.

    Fail-soft and at most ONE attempt per torrent and reading (*alerted* is the caller's memo): a
    refusing channel must neither spam nor hold the poll loop cycle after cycle.

    Args:
        deferred: This cycle's deferral snapshot (info-hash → reason).
        store: The acquisition store (its ``provenance`` sub-store names the follows), or ``None``.
        event_bus: The bus the push relay listens on.
        torrent_client: The torrent client, asked for the torrent's size (the deferral is
            ``free - size < minimum``, so the size is half of the cause), or ``None``.
        ingest_dir: The staging ingest dir whose free space is reported, or ``None``.
        config: The typed configuration (``thresholds.min_free_space_staging_gb`` is reported).
        alerted: Hashes announced after a reading of the disk; mutated in place.
        told_unreadable: Hashes announced while the disk could not be read; mutated in place.
    """
    if store is None or ingest_dir is None:
        return
    found: list[_Waiting] = []
    for info_hash, reason in deferred.items():
        if reason != REASON_INSUFFICIENT_SPACE or info_hash in alerted:
            continue
        try:
            row = store.provenance.by_hash(info_hash)
        except Exception:  # advisory: a lookup error never breaks the watch
            log.warning("watcher_followed_space_lookup_failed", info_hash=info_hash[:12], exc_info=True)
            continue
        if row is None:
            continue
        free_bytes = disk_space.free_bytes(ingest_dir)
        min_free_gb = config.thresholds.min_free_space_staging_gb
        torrent = _torrent_of(torrent_client, info_hash)
        # A copy under way is no shortage: nothing is told nor marked, and the next poll reads again.
        if free_bytes is not None and _promises_alone(torrent, free_bytes, ingest_dir, min_free_gb * _GIB):
            continue
        if free_bytes is None:
            if info_hash in told_unreadable:
                continue  # read again at the next poll; already told while this failure lasts
            told_unreadable.add(info_hash)
        else:
            told_unreadable.clear()
            alerted.add(info_hash)
        size_gib = None if torrent is None else torrent.size_bytes / _GIB
        # Ingest defers on ``free - size < minimum``: the floor the free space must reach is the size plus the minimum.
        needed_gib = min_free_gb + (size_gib or 0.0)
        name = row.release_name or info_hash[:12]
        free_gib = None if free_bytes is None else free_bytes / _GIB
        log.warning(
            "watcher_followed_deferred_space",
            info_hash=info_hash[:12],
            release=name,
            item=_followed_item_label(row),
            free_gib=None if free_gib is None else round(free_gib, 1),
            size_gib=None if size_gib is None else round(size_gib, 1),
            min_free_gib=min_free_gb,
            needed_gib=round(needed_gib, 1),
        )
        found.append(_Waiting(_followed_title(store, row, name, config), free_bytes, int(needed_gib * _GIB)))
    _say_waiting(found, event_bus, config.paths.staging_dir)


def _say_waiting(found: list[_Waiting], event_bus: EventBus, disk: Path) -> None:
    """Put on the bus the downloads found waiting: one warning for those read, one for those that could not be.

    Args:
        found: The downloads.
        event_bus: The bus the push relay listens on.
        disk: The staging disk as the health check names it: under another path the two would be remembered as two.
    """
    for read in (False, True):
        together = [one for one in found if (one.free_bytes is not None) is read]
        if not together:
            continue
        # The one whose floor is the highest gives the figures, so that they agree with each other.
        figures = max(together, key=lambda one: one.threshold_bytes)
        try:
            event_bus.emit(
                DiskFullWarning(
                    disk_path=disk,
                    free_bytes=figures.free_bytes,
                    threshold_bytes=figures.threshold_bytes,
                    items=tuple(one.title for one in together),
                )
            )
        except Exception:  # advisory: a subscriber's fault never breaks the watch
            log.warning("watcher_followed_space_alert_failed", waiting=len(together), exc_info=True)


def _poll(
    torrent_client: TorrentLister,
    config: Config,
    data_dir: Path,
    deferral_dirs: list[Path],
    deferral_ingest_dir: Path | None,
    last_deferred: dict[str, str],
) -> tuple[WatcherInput | None, dict[str, str]]:
    """Gather one cycle's decision input: the data dir's files and the torrent client.

    Chains the poll-phase units: tracker read (:func:`_read_ingested_hashes`),
    torrent listing (:func:`_poll_completed`), hash-set derivation, deferral
    classification (:func:`_poll_deferrals`), and finally the immutable
    :class:`~personalscraper.acquire.watcher.WatcherInput` snapshot.

    Args:
        torrent_client: The active torrent client.
        config: The typed configuration.
        data_dir: The daemon data dir (holds the tracker, sentinel, lock).
        deferral_dirs: Staging probe dirs.
        deferral_ingest_dir: The ingest dir, or ``None`` when deferral is off.
        last_deferred: The previous cycle's deferred snapshot.

    Returns:
        A ``(inp, last_deferred)`` tuple.  ``inp`` is ``None`` when the tracker
        is unreadable or the torrent listing failed — the caller must skip the
        cycle.  ``last_deferred`` is the snapshot to carry into the next cycle.
    """
    # 1. Fresh ingested set — re-read every cycle (spawned runs mutate
    #    ingested_torrents.json).  A None result means skip the cycle.
    ingested_hashes = _read_ingested_hashes(data_dir / "ingested_torrents.json")
    if ingested_hashes is None:
        return None, last_deferred

    # 2. Completed torrents with error guard (W1).
    scope = config.torrent.active_scope()
    completed = _poll_completed(torrent_client, scope)
    if completed is None:
        return None, last_deferred

    # 3. Hash sets for the decision engine.
    completed_hashes = frozenset(t.hash for t in completed)

    # 3a. Quiescence gate input (§14.3): how many downloads are still running. Same W1
    #     guard as the completed listing — deciding on a blind count would defeat the
    #     gate on the exact cycle the client hiccups.
    sandbox_categories = config.torrent.active_sandbox_categories()
    pending = _poll_pending(torrent_client, completed_hashes, scope)
    if pending is None:
        return None, last_deferred
    downloading_count = _count_active_downloads(pending, sandbox_categories)
    # 3a'. The same two listings give the rates (K5 E10): no client call is added for them.
    download_rates = _moving_entries([*completed, *pending], sandbox_categories)

    # The torrents the triage leaves alone: seed-pure unscoped; under a scope, what is
    # not this instance's and its own seed-only ones (``triage_skip_reason``).
    triage_skipped_hashes = frozenset(t.hash for t in completed if triage_skip_reason(t, scope) is not None)

    # 3b. Transient-skip deferrals (live, self-healing, nothing persisted).
    deferred, last_deferred = _poll_deferrals(
        completed,
        ingested_hashes | triage_skipped_hashes,
        config,
        deferral_dirs,
        deferral_ingest_dir,
        last_deferred,
    )

    # 4. Build input snapshot.
    now = time.time()
    inp = WatcherInput(
        completed_hashes=completed_hashes,
        ingested_hashes=ingested_hashes,
        triage_skipped_hashes=triage_skipped_hashes,
        sentinel_present=(data_dir / "watch.trigger").exists(),
        # The supervisor fills it from its queue (a request queued or running); the poll no longer reads a file.
        pipeline_lock_held=False,
        now=now,
        deferred_hashes=frozenset(deferred),
        downloading_count=downloading_count,
        download_rates=download_rates,
    )
    return inp, last_deferred
