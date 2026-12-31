"""The preprod's nightly purge: delete the torrents it owns whose seed obligation is met.

The preprod (``PERSONALSCRAPER_ENV=staging``) shares prod's torrent client in its own
category. Its downloads must not pile up, so each night it removes the completed
torrents it owns whose obligation the one judge reads as met, and keeps every other
one, saying why. A torrent is purged only when all of these hold:

* it is in scope: the scope's category (other categories are never read, as for every
  scoped reader), every instance tag, and a save path under the scope's download root;
* it is neither the origin nor the entry of a running cross-seed, which share their files, nor of a
  publication that is out, or may be, with no running pair;
* its hash has an unreleased obligation in the preprod's acquire store that the judge
  (``obligations.judge``, row 960) reads as met under its binding rule, whatever
  ``satisfied_at`` says — no obligation row keeps it, and so does a tracker with no
  economy block whatever its row says (its downloads are kept until its block is written,
  operator ruling O-3 B), both read by the one shared predicate ``obligation_state``;
* its content path passes the sandbox guard (under the scope's download root, which
  is a marked, mounted preprod root, and not that root itself);
* no other entry of the WHOLE client holds any of its files: the client is shared, and an
  entry of another instance on the same files is in no pair of this store (the operator's
  removal's rule, ``acquire.file_footprint``). A listing that fails, or that does not hold the
  torrent itself, proves nothing and keeps it;
* fewer than ``max_purged`` torrents were purged before it in this run.

The removal is the client's own ``delete(hash, delete_files=True)``, never a
filesystem call from here. Then the obligation is released and the content path is
journaled. Fail-closed: any doubt (an unreadable store, a guard refusal, a client
error on the delete) keeps the torrent, with a verdict and a log line naming why.

Import direction: acquire/ only; the destruction journal (indexer/) arrives as the
``journal`` callable the composition root wires.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from personalscraper.acquire.delete_authority import obligation_state
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.events import PreprodPurgeCompleted
from personalscraper.acquire.file_footprint import FileFootprints
from personalscraper.acquire.standing import tracker_economies
from personalscraper.api.torrent._base import is_ratio, list_whole, scoped
from personalscraper.conf.environment import current_environment, is_sandboxed
from personalscraper.conf.models.api_config import ProductionScope
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox, sandbox_roots
from personalscraper.core.delete_permit import ObligationState
from personalscraper.core.path_forms import path_key
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.conf.models.api_config import TorrentScope
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

log = get_logger("acquire.preprod_purge")


class PurgeVerdict(StrEnum):
    """What the purge did with one torrent of its scope."""

    PURGED = "purged"
    KEPT_UNMET = "kept_unmet"
    KEPT_UNKNOWN = "kept_unknown"
    KEPT_OUT_OF_SCOPE = "kept_out_of_scope"
    KEPT_OUTSIDE_ROOT = "kept_outside_root"
    KEPT_CAP = "kept_cap"
    KEPT_CLIENT_ERROR = "kept_client_error"
    KEPT_JOURNAL_UNAVAILABLE = "kept_journal_unavailable"
    KEPT_CROSS_SEED = "kept_cross_seed"
    KEPT_HELD_ELSEWHERE = "kept_held_elsewhere"


@dataclass(frozen=True)
class PurgeDecision:
    """The purge's decision on one torrent.

    Attributes:
        info_hash: The torrent's info hash, as the client lists it.
        name: The torrent's display name.
        verdict: What was done with it (:attr:`PurgeVerdict.PURGED` in a dry run means « would be »).
        obligation_id: The ``seed_obligation`` row read for it, or ``None`` when none was.
    """

    info_hash: str
    name: str
    verdict: PurgeVerdict
    obligation_id: int | None


#: A row of the destruction journal: the intent written BEFORE the client's delete, then the act's own
#: row, or the ``unknown`` row when the delete raised (what it destroyed is then not known).
PurgeStage = Literal["intent", "done", "unknown"]

#: Records one stage of a destruction, given the content path. The ``intent`` stage MUST raise when its
#: row could not be written: a torrent whose intent is not traced is kept.
PurgeJournal = Callable[[Path, PurgeStage], None]


class _WholeClient:
    """The whole client's listing, shared by the decisions of one run.

    « Another entry holds these files » is read on every entry of the client. One listing serves every
    torrent the run merely decides on; a delete with files is judged on a listing read for it, never on
    one a torrent decided earlier left behind: an entry another instance added on the same files since
    would not be in it.
    """

    def __init__(self, client: _PurgeClient) -> None:
        """Hold the client; nothing is listed before a decision needs it.

        Args:
            client: The shared torrent client.
        """
        self._client = client
        self._read = False
        self._fresh = False
        self._entries: list[TorrentItem] | None = None

    def next_decision(self) -> None:
        """Say a new torrent is being decided on: the listing held is from an earlier decision."""
        self._fresh = False

    def entries(self, *, fresh: bool = False) -> list[TorrentItem] | None:
        """Return every entry of the client, listed on the first call.

        Args:
            fresh: Ask for a listing read during the current decision (before a delete with files);
                the one held is listed again unless it was read since :meth:`next_decision`.

        Returns:
            The entries, or ``None`` when a listing failed: unsure keeps, for the whole run.
        """
        if not self._read or (fresh and not self._fresh and self._entries is not None):
            self._read = True
            try:
                self._entries = list(list_whole(self._client))
                self._fresh = True
            except Exception as exc:  # noqa: BLE001 — fail-closed: a client that cannot list keeps the files
                log.warning("acquire.preprod_purge.listing_failed", error=type(exc).__name__)
                self._entries = None
        return self._entries


class _PurgeClient(Protocol):
    """The two client calls the purge makes: list the completed torrents, delete one."""

    def get_completed(self) -> list[TorrentItem]:
        """List the client's completed torrents."""
        ...

    def delete(self, hash: str, *, delete_files: bool = False) -> None:  # the client's own signature
        """Remove a torrent, and its files when *delete_files*."""
        ...


def _require_sandbox() -> None:
    """Refuse to run in prod: the purge runs in every sandbox (the preprod, dev).

    Raises:
        SandboxGuardError: ``PERSONALSCRAPER_ENV`` is ``prod``.
    """
    env = current_environment()
    if not is_sandboxed(env):
        raise SandboxGuardError(f"the sandbox purge never runs under {env.value!r}")


def _require_scope(config: Config) -> TorrentScope:
    """Return the active client's scope, refusing an absent or empty one.

    A blank category or tag would widen the listing to torrents the preprod does not
    own (a qBittorrent ``tag=""`` filter lists the untagged torrents, i.e. prod's).

    Args:
        config: The loaded configuration.

    Returns:
        The active client's scope.

    Raises:
        SandboxGuardError: No scope, production's, a blank category, no instance tag, or a blank one.
    """
    scope = config.torrent.active_scope()
    if scope is None:
        raise SandboxGuardError("the preprod purge needs a client scope; the active client has none")
    if isinstance(scope, ProductionScope):
        raise SandboxGuardError("the preprod purge never runs over production's scope")
    if not scope.category.strip():
        raise SandboxGuardError("the client scope's category is empty")
    if not scope.instance_tags or any(not tag.strip() for tag in scope.instance_tags):
        raise SandboxGuardError("the client scope has an empty instance tag set or an empty tag")
    return scope


def _in_scope(item: TorrentItem, scope: TorrentScope) -> bool:
    """Say whether a torrent of the scope's category carries every instance tag and is saved under the root.

    Args:
        item: A torrent of the scope's category.
        scope: The preprod's scope.

    Returns:
        ``True`` when every instance tag is on the torrent and its real save path is
        the download root or under it.
    """
    if not all(tag in item.tags for tag in scope.instance_tags):
        return False
    if not item.save_path:
        return False
    save = Path(os.path.realpath(item.save_path))
    root = Path(os.path.realpath(scope.download_root))
    return save == root or save.is_relative_to(root)


def _guard_content_path(config: Config, item: TorrentItem, scope: TorrentScope) -> Path | None:
    """Return the torrent's content path when the purge may destroy it, else ``None`` (logged).

    Args:
        config: The loaded configuration, naming the preprod's roots.
        item: The torrent.
        scope: The preprod's scope; the content must lie under its download root, the
            same root ``_in_scope`` judged the save path against.

    Returns:
        The content path, when it is under a marked, mounted preprod root, under the
        scope's download root, and is not a root itself; ``None`` otherwise.
    """
    content_path = item.content_path
    if content_path is None:
        log.warning("acquire.preprod_purge.guard_refused", info_hash=item.hash, reason="no content path")
        return None
    try:
        assert_within_sandbox(config, content_path, current_environment())
        real = Path(os.path.realpath(content_path))
        if not real.is_relative_to(Path(os.path.realpath(scope.download_root))):
            raise SandboxGuardError(f"{content_path} is not under the download root {scope.download_root}")
        # A root spelt in another Unicode form or case is still a root (row 879): one spelling compares.
        if any(path_key(real) == path_key(os.path.realpath(root)) for root in sandbox_roots(config)):
            raise SandboxGuardError(f"{content_path} is a sandbox root itself")
    except (SandboxGuardError, OSError) as exc:
        log.warning("acquire.preprod_purge.guard_refused", info_hash=item.hash, path=str(content_path), reason=str(exc))
        return None
    return content_path


def purge_preprod_downloads(
    store: AcquireStore,
    client: _PurgeClient,
    config: Config,
    *,
    now: int,
    dry_run: bool,
    max_purged: int,
    event_bus: EventBus,
    journal: PurgeJournal,
) -> list[PurgeDecision]:
    """Remove the preprod's completed torrents whose seed obligation is written as met.

    Args:
        store: The preprod's acquire store (``store.seed`` is read, and written unless *dry_run*).
        client: The shared torrent client.
        config: The loaded preprod configuration (its client scope and roots).
        now: Unix epoch seconds stamped as ``released_at``.
        dry_run: When ``True``, decide and report only: no delete, no release, no journal.
        max_purged: The most torrents this run purges; the next met ones are kept at the cap.
        event_bus: Bus the one :class:`PreprodPurgeCompleted` of the run is emitted on.
        journal: Traces one destruction, given the content path: its ``intent`` before the client's
            delete (a torrent whose intent cannot be written is kept), then ``done``, or ``unknown``
            when the delete raised. Never called in a dry run.

    Returns:
        One :class:`PurgeDecision` per completed torrent of the scope's category, in
        the client's order.

    Raises:
        SandboxGuardError: In prod, or the active client has no usable
            scope — both before any client call.
        Exception: Whatever ``client.get_completed`` raises; nothing was deleted.
    """
    _require_sandbox()
    scope = _require_scope(config)
    # A ratio torrent (RWK) is kept past what it owes: only the operator removes one.
    items = [item for item in scoped(client.get_completed(), scope) if not is_ratio(item)]
    entry_tracker = EntryTracker(config)
    whole = _WholeClient(client)

    decisions: list[PurgeDecision] = []
    purged = 0
    for item in items:
        whole.next_decision()
        decision = _decide(
            store,
            client,
            config,
            item,
            scope,
            whole=whole,
            journal=journal,
            rule_unknown=entry_tracker.rule_unknown(item),
            now=now,
            dry_run=dry_run,
            cap_reached=purged >= max_purged,
        )
        decisions.append(decision)
        log.info(
            "acquire.preprod_purge.decision",
            info_hash=item.hash,
            verdict=decision.verdict.value,
            obligation_id=decision.obligation_id,
            dry_run=dry_run,
        )
        if decision.verdict is PurgeVerdict.PURGED:
            purged += 1
            if not dry_run:
                _record(store, journal, item, decision.obligation_id, now)

    kept = len(decisions) - purged
    log.info("acquire.preprod_purge.completed", purged=purged, kept=kept, dry_run=dry_run)
    event_bus.emit(PreprodPurgeCompleted(purged=purged, kept=kept, dry_run=dry_run))
    return decisions


def _decide(
    store: AcquireStore,
    client: _PurgeClient,
    config: Config,
    item: TorrentItem,
    scope: TorrentScope,
    *,
    whole: _WholeClient,
    journal: PurgeJournal,
    rule_unknown: bool,
    now: int,
    dry_run: bool,
    cap_reached: bool,
) -> PurgeDecision:
    """Decide on one torrent of the scope's category, deleting it through the client when purged.

    Args:
        store: The preprod's acquire store.
        client: The shared torrent client.
        config: The loaded preprod configuration.
        item: The torrent.
        scope: The preprod's scope.
        whole: The whole client's listing, shared by the run's decisions.
        journal: The destruction journal: the intent is written before the delete.
        rule_unknown: Whether the torrent's tracker declares no economy (the shared predicate's tracker arm).
        now: Unix epoch seconds of the run (logged on a failed delete).
        dry_run: When ``True``, the client is never asked to delete.
        cap_reached: ``True`` once the run purged ``max_purged`` torrents.

    Returns:
        The decision.
    """

    def _kept(verdict: PurgeVerdict, obligation_id: int | None = None) -> PurgeDecision:
        return PurgeDecision(item.hash, item.name, verdict, obligation_id)

    if not _in_scope(item, scope):
        return _kept(PurgeVerdict.KEPT_OUT_OF_SCOPE)

    # The one predicate ingest's copy-or-move decides on too (audit A1): only FREE purges.
    reading = obligation_state(
        store,
        item.hash.lower(),
        added_on=item.added_on,
        rule_unknown=rule_unknown,
        economies=tracker_economies(config.tracker.providers),
    )
    obligation_id = reading.obligation.id if reading.obligation is not None else None
    if reading.shared:
        return _kept(PurgeVerdict.KEPT_CROSS_SEED)
    if reading.state is ObligationState.OWED:
        return _kept(PurgeVerdict.KEPT_UNMET, obligation_id)
    if reading.unreadable:
        # Fail-closed: a store that cannot answer keeps the torrent.
        log.warning("acquire.preprod_purge.store_unreadable", info_hash=item.hash)
        return _kept(PurgeVerdict.KEPT_UNKNOWN, obligation_id)
    if reading.state is ObligationState.UNKNOWN:
        # No row, or a tracker whose rules are not written (operator ruling O-3 B): never purged.
        return _kept(PurgeVerdict.KEPT_UNKNOWN, obligation_id)

    if _guard_content_path(config, item, scope) is None:
        return _kept(PurgeVerdict.KEPT_OUTSIDE_ROOT, obligation_id)
    if cap_reached:
        return _kept(PurgeVerdict.KEPT_CAP, obligation_id)
    # « Another entry holds these files » is read on the WHOLE client: the store's pairs know this
    # instance's cross-seeds, not the entry another instance has on the same files.
    # The listing the run holds decides a torrent that is kept; a delete with files is judged again on a
    # listing read for it: an entry another instance added since the held one is then seen.
    for fresh in (False, True) if not dry_run else (False,):
        held = _held_elsewhere(client, whole, item, fresh=fresh)
        if held is None:
            return _kept(PurgeVerdict.KEPT_CLIENT_ERROR, obligation_id)
        if held:
            return _kept(PurgeVerdict.KEPT_HELD_ELSEWHERE, obligation_id)

    if not dry_run:
        if item.content_path is not None:
            # The intent BEFORE the act: files that go with no row to say so are gone untraced.
            try:
                journal(item.content_path, "intent")
            except Exception as exc:  # noqa: BLE001 — a journal that cannot write keeps the torrent
                log.error("acquire.preprod_purge.journal_failed", info_hash=item.hash, error=str(exc))
                return _kept(PurgeVerdict.KEPT_JOURNAL_UNAVAILABLE, obligation_id)
        try:
            client.delete(item.hash, delete_files=True)
        except Exception as exc:  # noqa: BLE001 — fail-closed: a refused delete keeps the torrent unmarked
            log.error("acquire.preprod_purge.delete_failed", info_hash=item.hash, now=now, error=str(exc))
            _close(journal, item, "unknown")
            return _kept(PurgeVerdict.KEPT_CLIENT_ERROR, obligation_id)
    return _kept(PurgeVerdict.PURGED, obligation_id)


def _close(journal: PurgeJournal, item: TorrentItem, stage: PurgeStage) -> None:
    """Close the intent written for *item*, best-effort: an intent no row closes reads as an act stopped part-way.

    Args:
        journal: The destruction journal.
        item: The torrent whose intent was written.
        stage: ``done`` (the act's own row) or ``unknown`` (the delete raised).
    """
    if item.content_path is None:
        return
    try:
        journal(item.content_path, stage)
    except Exception as exc:  # noqa: BLE001 — the closing row never undoes the act it records
        log.error("acquire.preprod_purge.journal_failed", info_hash=item.hash, stage=stage, error=str(exc))


def _held_elsewhere(
    client: _PurgeClient, whole: _WholeClient, item: TorrentItem, *, fresh: bool = False
) -> bool | None:
    """Say whether another entry of the whole client holds any of the torrent's files.

    Args:
        client: The shared torrent client (the files of an entry are read through it).
        whole: The whole client's listing (every instance's entries).
        item: The torrent about to be purged with its files.
        fresh: The files are about to be deleted: read on a listing taken during this decision.

    Returns:
        ``True`` when the files must stay; ``None`` when the listing failed or does not hold the torrent
        itself (an empty or partial answer): unsure keeps.
    """
    info_hash = item.hash.lower()
    listed = whole.entries(fresh=fresh)
    if listed is None:
        return None
    if info_hash not in {entry.hash.lower() for entry in listed}:
        log.warning("acquire.preprod_purge.listing_failed", info_hash=item.hash, error="torrent_not_listed")
        return None
    return FileFootprints(client).held_elsewhere(item, (info_hash,), listed)


def _record(store: AcquireStore, journal: PurgeJournal, item: TorrentItem, obligation_id: int | None, now: int) -> None:
    """Close the purged torrent's intent and release its obligation (each failure logged).

    The release stays AFTER the delete: it says the torrent is gone from the client, which is only
    true then.

    The torrent is already gone from the client: a failure here is logged, never
    raised, so the run goes on (the sweep releases a row whose torrent stays absent).

    Args:
        store: The preprod's acquire store.
        journal: The destruction journal.
        item: The purged torrent (its content path passed the guard).
        obligation_id: Its obligation row, or ``None`` when it had none.
        now: Unix epoch seconds stamped as ``released_at``.
    """
    _close(journal, item, "done")
    if obligation_id is not None:
        try:
            # The purge removes the torrent itself: the contract's « by any other way ».
            store.seed.release(obligation_id, now, "goneFromClient")
        except Exception as exc:  # noqa: BLE001 — the delete happened; the sweep will release the row
            log.error("acquire.preprod_purge.release_failed", info_hash=item.hash, error=str(exc))


__all__ = ["PurgeDecision", "PurgeJournal", "PurgeStage", "PurgeVerdict", "purge_preprod_downloads"]
