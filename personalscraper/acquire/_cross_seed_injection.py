"""Cross-seed injection that can be interrupted (K6 DESIGN § 2.3 and the last point of § 2.8).

What the engine does to the torrent client once a candidate matches: leave a hash the client already
holds alone, claim the attempt before sending, check it, finish it, and settle the attempts a dead
process left.

Every delete here is without files, and of an entry this pass, or a recorded attempt, added. The
tracker's switch and the exclusions are stop causes, the engine's own switch is not (M6): it is read
before an injection only.

A claim is the pair's ``attempt_hash`` row plus an OS lock on a file beside ``acquire.db``, held while
the claiming process works on it. The kernel drops the lock of a process that dies, so an attempt is
settled only when its file is there and nobody holds it.
"""

from __future__ import annotations

import fcntl
import os
import time as _time_module
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import CrossSeedRejected
from personalscraper.acquire.obligations import written_rule
from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent._base import (
    category_refusal,
    is_own,
    is_under_download_root,
    lookup_scoped,
    scoped,
)
from personalscraper.conf.models.api_config import ProductionScope
from personalscraper.core.tags import SEED_PURE
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.domain import (
        CrossSeedPair,
        CrossSeedPairState,
        CrossSeedReason,
        CrossSeedStopCause,
    )
    from personalscraper.acquire.entry_tracker import EntryTracker
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.acquire.title_ids import TitleIds
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent._contracts import (
        TorrentController,
        TorrentInjector,
        TorrentLister,
        TorrentTagger,
    )
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

logger = get_logger("personalscraper.acquire.cross_seed")

# Recheck verification poll interval (seconds).
_VERIFY_POLL_INTERVAL_S: Final = 2

# The client states of an incomplete torrent whose check is over: stopped again after it, already
# downloading what is missing, or broken. A queued or checking torrent is not in the list, and an unknown
# state is not either, so a doubt waits for the deadline.
_CHECK_OVER: Final[frozenset[str]] = frozenset(
    {"pausedDL", "stoppedDL", "stalledDL", "downloading", "forcedDL", "missingFiles", "error"}
)

# How many readings in a row must show the check over before it is believed: one may fall between the
# add and the start of the check.
_FINISHED_READINGS: Final = 2


@dataclass(frozen=True)
class PairOutcome:
    """What a pass or a settlement leaves on a pair.

    Attributes:
        state: ``active``, ``error``, ``noMatch`` or ``stopped``.
        reason: The code of a failure or a mismatch.
        candidate: The release name of the candidate the state is about.
        entry_hash: The cross-seed's own client entry, on ``active``.
        added: The entry was injected, not found already in the client.
    """

    state: CrossSeedPairState
    reason: CrossSeedReason | None = None
    candidate: str | None = None
    entry_hash: str | None = None
    added: bool = False


@dataclass(frozen=True)
class Placement:
    """What became of one matching candidate.

    All fields empty: the pair is left to what holds it (another process's claim, an exclusion, or the
    tracker's or the engine's switch off).

    Attributes:
        entry_hash: The verified client entry now serving the pair.
        added: The entry was injected, not found already in the client.
        reason: The rejection code of a candidate that did not make it.
        injected_hash: The hash a rejected injection had, when something was sent.
        stopped: The pair was excluded or switched off during the check and is now ``stopped``.
    """

    entry_hash: str | None = None
    added: bool = False
    reason: str | None = None
    injected_hash: str | None = None
    stopped: bool = False


class AttemptLocks:
    """The OS locks a process holds on the attempts it works on, one file per attempted hash.

    Used as a context manager: every lock taken is released at the exit, once the outcome is written.
    """

    def __init__(self, db_path: Path) -> None:
        """Name the lock folder beside the database the claims live in.

        Args:
            db_path: ``acquire.db``.
        """
        self._folder = db_path.with_name(f"{db_path.name}.attempts")
        self._held: dict[str, int] = {}

    def __enter__(self) -> AttemptLocks:
        """Return itself."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Release every lock."""
        for descriptor in self._held.values():
            os.close(descriptor)
        self._held.clear()

    def take(self, attempt_hash: str, *, left_only: bool = False) -> bool:
        """Lock an attempt.

        Args:
            attempt_hash: The attempted info-hash.
            left_only: Only an attempt a process locked before: a settlement never takes what it cannot
                prove abandoned.

        Returns:
            ``False`` when another holder is alive, or *left_only* found no lock file.
        """
        name = attempt_hash.lower()
        if name in self._held:
            return True
        flags = os.O_RDWR if left_only else os.O_RDWR | os.O_CREAT
        if not left_only:
            self._folder.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(self._folder / name, flags, 0o600)
        except FileNotFoundError:
            return False
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(descriptor)
            return False
        self._held[name] = descriptor
        return True


class CrossSeedInjection:
    """The client and store writes of one injection, from the claim to the finished entry."""

    def __init__(
        self,
        *,
        lister: TorrentLister,
        injector: TorrentInjector,
        controller: TorrentController,
        tagger: TorrentTagger,
        store: ConcreteAcquireStore,
        config: Config,
        event_bus: EventBus,
        title_ids: TitleIds,
        entry_tracker: EntryTracker,
        clock: Callable[[], float],
        sleep: Callable[[float], None],
        switches: Callable[[], Config],
    ) -> None:
        """Keep the engine's dependencies.

        Args:
            lister: Torrent listing capability.
            injector: Torrent injection capability.
            controller: Torrent lifecycle control (resume, delete).
            tagger: Torrent tagging capability.
            store: The acquire store.
            config: The loaded application configuration.
            event_bus: In-process event bus.
            title_ids: The title keys the title exclusions are read by.
            entry_tracker: Resolves the tracker a client entry runs on.
            clock: Monotonic clock callable.
            sleep: Sleep callable.
            switches: The configuration with its cross-seed switches as the files say them now.
        """
        self._lister = lister
        self._injector = injector
        self._controller = controller
        self._tagger = tagger
        self._store = store
        self._config = config
        self._event_bus = event_bus
        self._title_ids = title_ids
        self._entry_tracker = entry_tracker
        self._clock = clock
        self._sleep = sleep
        self._switches = switches
        self.locks = AttemptLocks(store.db_path)

    # ------------------------------------------------------------------
    # One matching candidate
    # ------------------------------------------------------------------

    def place(self, item: TorrentItem, tracker: str, torrent_bytes: bytes, candidate_hash: str | None) -> Placement:
        """Give a matching candidate its entry in the client (K6 DESIGN § 2.3).

        A hash the client already holds is adopted or refused, never touched. Else the attempt is
        claimed, the torrent injected and checked, and the verified entry finished. The exclusions and
        the tracker's switch are read before the injection and again before the pair may become
        ``active``; the engine's switch before the injection only: an entry already sent goes on.

        Args:
            item: The origin torrent.
            tracker: The tracker the candidate comes from.
            torrent_bytes: The candidate's ``.torrent`` bytes.
            candidate_hash: Its info-hash, ``None`` when it cannot be derived. Such a candidate cannot be
                looked up nor claimed, and what it injects is never deleted.

        Returns:
            What became of it.
        """
        source = item.hash
        cause = self.stop_cause(source, tracker)
        if cause is not None:
            logger.info("acquire.cross_seed.forbidden_before_injection", info_hash=source, tracker=tracker, cause=cause)
            return Placement()
        if not self._switches().cross_seed.enabled:
            logger.info("acquire.cross_seed.engine_off_before_injection", info_hash=source, tracker=tracker)
            return Placement()
        claimed = False
        try:
            refusal = self.scope_refusal(item.save_path or "", candidate_hash)
            if refusal is not None:
                # Nothing was sent: the client is left exactly as it was.
                return Placement(reason=refusal)
            if candidate_hash is not None:
                candidate_hash = candidate_hash.lower()
                held = self._lister.get_by_hashes({candidate_hash})
                if held:
                    return self._held(item, tracker, held)
                if not self.locks.take(candidate_hash) or not self._store.cross_seed_pairs.begin_attempt(
                    source, tracker, candidate_hash, _time_module.time()
                ):
                    logger.info("acquire.cross_seed.pair_claimed", info_hash=source, tracker=tracker)
                    return Placement()
                claimed = True
                # Another process may have added it between the lookup and the claim.
                held = self._lister.get_by_hashes({candidate_hash})
                if held:
                    self._store.cross_seed_pairs.clear_attempt(source, tracker)
                    return self._held(item, tracker, held)
            assert item.save_path  # a torrent with no save path never reaches the search
            injected_hash = self.add_paused(torrent_bytes, item.save_path)
        except (ValueError, ApiError) as exc:
            logger.warning(
                "acquire.cross_seed.rejected",
                info_hash=source,
                tracker=tracker,
                reason="inject_failed",
                error=str(exc),
                exc_info=True,
            )
            if claimed:
                self._store.cross_seed_pairs.clear_attempt(source, tracker)
            return Placement(reason="inject_failed")

        ours = candidate_hash is not None and injected_hash.lower() == candidate_hash
        failure = self.verify(injected_hash)
        cause = self.stop_cause(source, tracker)
        if cause is not None:
            return self.withdraw(source, tracker, injected_hash, ours, cause)
        if failure is not None:
            logger.warning(
                "acquire.cross_seed.rejected",
                info_hash=source,
                injected_hash=injected_hash,
                tracker=tracker,
                reason=failure,
            )
            self._give_up(source, tracker, injected_hash, ours, "acquire.cross_seed.recheck_failed_delete_error")
            return Placement(reason=failure, injected_hash=injected_hash)

        dispatched_path = str(item.content_path) if item.content_path else item.save_path
        if not self.owe(injected_hash, tracker, source, dispatched_path):
            self._give_up(source, tracker, injected_hash, ours, "acquire.cross_seed.obligation_delete_failed")
            return Placement(reason="obligation_write_failed", injected_hash=injected_hash)
        self.resume_and_tag(injected_hash, item.save_path)
        cause = self.stop_cause(source, tracker)
        if cause is not None:
            return self.withdraw(source, tracker, injected_hash, ours, cause)
        logger.info("acquire.cross_seed.injected", info_hash=source, injected_hash=injected_hash, tracker=tracker)
        return Placement(entry_hash=injected_hash, added=True)

    def _held(self, item: TorrentItem, tracker: str, held: list[TorrentItem]) -> Placement:
        """Adopt or refuse a hash the client already holds: never injected, rechecked nor deleted.

        Adopted when it runs on this very tracker, complete, with the origin's files. Under a scope the
        client is shared: a hash held that is not this instance's is another's.

        Args:
            item: The origin torrent.
            tracker: The tracker the candidate comes from.
            held: The torrents the client answered for that hash.

        Returns:
            The adopted entry, or the rejection.
        """
        entry = held[0]
        scope = self._config.torrent.active_scope()
        if scope is not None and not all(is_own(h, scope) for h in held):
            logger.info("acquire.cross_seed.shared_hash", info_hash=entry.hash, category=held[0].category)
            return Placement(reason="shared_hash")
        if self._entry_tracker.of(entry) != tracker or entry.progress < 1.0 or not self._same_files(item, entry):
            logger.info("acquire.cross_seed.rejected", info_hash=item.hash, tracker=tracker, reason="self_candidate")
            return Placement(reason="self_candidate")
        dispatched_path = str(item.content_path) if item.content_path else item.save_path
        if not self.owe(entry.hash, tracker, None, dispatched_path):
            return Placement(reason="obligation_write_failed", injected_hash=entry.hash)
        logger.info("acquire.cross_seed.adopted", info_hash=item.hash, entry_hash=entry.hash, tracker=tracker)
        return Placement(entry_hash=entry.hash)

    def add_paused(self, torrent_bytes: bytes, save_path: str, *, tagged: bool = False) -> str:
        """Add the candidate paused and rechecked, filed and tagged as the scope says, if any.

        Same convention as a scoped grab: a sandbox's ``category`` (production has none), with the
        scope's ``cross_seed_tags`` (the instance tags, ``seed-only`` so its own triage skips it, and
        ``seed-pure`` per a sandbox's v0 flag).

        Args:
            torrent_bytes: Raw ``.torrent`` bytes of the candidate.
            save_path: The origin torrent's save directory.
            tagged: Unscoped, carry ``seed-pure`` from the start: an entry that stays long before it is
                finished must never read as new work.

        Returns:
            The info-hash of the injected torrent.
        """
        scope = self._config.torrent.active_scope()
        if scope is None:
            if tagged:
                return self._injector.inject(
                    torrent_bytes, save_path=save_path, recheck=True, paused=True, tags=[SEED_PURE]
                )
            return self._injector.inject(torrent_bytes, save_path=save_path, recheck=True, paused=True)
        return self._injector.inject(
            torrent_bytes,
            save_path=save_path,
            recheck=True,
            paused=True,
            category=None if isinstance(scope, ProductionScope) else scope.category,
            tags=scope.cross_seed_tags,
        )

    def _same_files(self, item: TorrentItem, entry: TorrentItem) -> bool:
        """Whether *entry* serves the very files of *item*: same directory, same names and sizes.

        Args:
            item: The origin torrent.
            entry: Another torrent of the client.

        Returns:
            ``True`` when both point at the same files.
        """
        if os.path.normpath(entry.save_path) != os.path.normpath(item.save_path):
            return False
        return sorted(self._injector.list_files(entry.hash)) == sorted(self._injector.list_files(item.hash))

    def scope_refusal(self, save_path: str, candidate_hash: str | None) -> str | None:
        """Say why a scoped instance must not send this injection, if it must not.

        A sandbox's injection needs its category to exist (``category_refusal``; a client without
        categories keeps today's path). The category's own save path is not checked: the injection sends
        an explicit *save_path*, which is what decides where the data lands, so that one must lie under
        the sandbox's ``download_root``; production has neither. The shared client also needs the hash,
        to see who holds it.

        Args:
            save_path: The origin torrent's save directory.
            candidate_hash: The candidate's info-hash, ``None`` when it cannot be derived.

        Returns:
            ``category_missing``, ``save_path_outside_root``, ``hash_underivable``, or ``None``.
        """
        scope = self._config.torrent.active_scope()
        if scope is None:
            return None
        category = None
        if not isinstance(scope, ProductionScope):
            category = scope.category
            category_reason = category_refusal(self._injector, scope, check_save_path=False)
            if category_reason is not None:
                return category_reason
            if not is_under_download_root(save_path, scope):
                logger.warning(
                    "acquire.cross_seed.save_path_outside_root",
                    save_path=save_path,
                    download_root=str(scope.download_root),
                )
                return "save_path_outside_root"
        if candidate_hash is None:
            logger.warning("acquire.cross_seed.hash_underivable", category=category)
            return "hash_underivable"
        return None

    def verify(self, injected_hash: str) -> str | None:
        """Ask the client about that one hash until it is verified, its check is over, or the deadline.

        Args:
            injected_hash: The info-hash of the injected torrent.

        Returns:
            ``None`` when verified (progress >= 1.0); ``"recheck_failed"`` when two readings in a row
            show the check over below 100 %; ``"verify_timeout"`` when ``verify_timeout_s`` passes first.
        """
        timeout_s = self._config.cross_seed.verify_timeout_s
        deadline = self._clock() + timeout_s
        finished = 0
        while self._clock() < deadline:
            try:
                found = scoped(self._lister.get_by_hashes({injected_hash}), self._config.torrent.active_scope())
            except Exception as exc:  # noqa: BLE001 — fail-soft poll error
                logger.warning("acquire.cross_seed.verify_poll_error", injected_hash=injected_hash, error=str(exc))
                finished = 0
                self._sleep(_VERIFY_POLL_INTERVAL_S)
                continue
            if any(t.progress >= 1.0 for t in found):
                return None
            finished = finished + 1 if any(t.state in _CHECK_OVER for t in found) else 0
            if finished >= _FINISHED_READINGS:
                return "recheck_failed"
            self._sleep(_VERIFY_POLL_INTERVAL_S)
        logger.warning("acquire.cross_seed.verify_timeout", injected_hash=injected_hash, timeout_s=timeout_s)
        return "verify_timeout"

    def _delete(self, injected_hash: str, failure_event: str) -> bool:
        """Remove an entry the engine added, without its files.

        Whose the hash is is read first: another instance may have added it between the lookup and the
        send, the client then answering ours as done. Another instance's entry is left as it is.

        Args:
            injected_hash: The entry.
            failure_event: The log event of a delete that fails.

        Returns:
            ``False`` when the client did not answer or did not delete it; ``True`` also when the hash is
            another instance's, left to it.
        """
        try:
            _, foreign = lookup_scoped(self._lister, {injected_hash}, self._config.torrent.active_scope())
            if not foreign:
                self._controller.delete(injected_hash, delete_files=False)
        except Exception as exc:  # best-effort cleanup
            logger.error(failure_event, info_hash=injected_hash, error=str(exc), exc_info=True)
            return False
        return True

    def _give_up(self, source: str, tracker: str, injected_hash: str, ours: bool, failure_event: str) -> None:
        """Remove an injection that is not kept and close its claim.

        An entry whose hash was not checked before the send is left: it may be one the client held. A
        delete that fails keeps the claim, so the next pass settles it.

        Args:
            source: The origin's info-hash.
            tracker: The other tracker.
            injected_hash: The hash the injection answered.
            ours: The client did not hold that hash before this pass sent it.
            failure_event: The log event of a delete that fails.
        """
        if not ours:
            logger.error("acquire.cross_seed.self_delete_averted", injected_hash=injected_hash, tracker=tracker)
            return
        if self._delete(injected_hash, failure_event):
            self._store.cross_seed_pairs.clear_attempt(source, tracker)

    def withdraw(
        self, source: str, tracker: str, injected_hash: str, ours: bool, cause: CrossSeedStopCause = "removed"
    ) -> Placement:
        """Take back an injection excluded or switched off while it was checked: the pair ends ``stopped``.

        An entry another running pair has taken meanwhile stays, with its obligation, resumed and tagged:
        only this pair stops.

        Args:
            source: The origin's info-hash.
            tracker: The other tracker.
            injected_hash: The entry this pass added.
            ours: The client did not hold that hash before this pass sent it.
            cause: ``removed`` for an exclusion, ``switch`` for the tracker's switch.

        Returns:
            A stopped placement; an empty one when the entry could not be removed, the claim kept for the
            next pass.
        """
        logger.info("acquire.cross_seed.forbidden_during_check", info_hash=source, tracker=tracker, cause=cause)
        if not ours:
            return Placement()
        now = _time_module.time()
        taken = any(
            one.state == "active" and (one.source_hash, one.tracker) != (source.lower(), tracker)
            for one in self._store.cross_seed_pairs.by_entry(injected_hash)
        )
        if taken:
            # Withdrawn before its own resume, perhaps: the pair that holds it needs it sharing and tagged.
            own, _ = lookup_scoped(self._lister, {injected_hash}, self._config.torrent.active_scope())
            for entry in own:
                self.resume_and_tag(entry.hash, entry.save_path)
        else:
            if not self._delete(injected_hash, "acquire.cross_seed.forbidden_delete_error"):
                return Placement()
            for obligation in self._open_obligations(injected_hash, tracker):
                assert obligation.id is not None  # a stored row has its id
                self._store.seed.release(obligation.id, int(now), "removedHere")
        self._store.cross_seed_pairs.stop(source, tracker, cause, now)
        return Placement(stopped=True)

    def stop_cause(self, source: str, tracker: str, config: Config | None = None) -> CrossSeedStopCause | None:
        """Read now why the pair must not run, if it must not.

        Args:
            source: The origin's info-hash.
            tracker: The other tracker.
            config: The configuration the switch is read in; ``None`` reads the engine's switches.

        Returns:
            ``removed`` when the pair or its title is excluded, ``switch`` when the tracker's
            ``cross_seed`` is off or it is configured no more, else ``None``.
        """
        if self.excluded(source, tracker):
            return "removed"
        provider = (config or self._switches()).tracker.providers.get(tracker)
        return "switch" if provider is None or not provider.cross_seed else None

    def excluded(self, source: str, tracker: str) -> bool:
        """Read now whether the pair, or its title, is excluded.

        Args:
            source: The origin's info-hash.
            tracker: The other tracker.

        Returns:
            ``True`` when the engine must leave it alone.
        """
        return self._store.cross_seed_pairs.is_excluded(source, tracker, self._title_ids.keys_of(source))

    def _open_obligations(self, info_hash: str, tracker: str) -> list[SeedObligation]:
        """Return the obligations of (*info_hash*, *tracker*) not yet released.

        Args:
            info_hash: The entry.
            tracker: The tracker it seeds for.

        Returns:
            The unreleased rows.
        """
        wanted = info_hash.lower()
        return [
            o
            for o in self._store.seed.list_unreleased()
            if o.info_hash.lower() == wanted and o.source_tracker == tracker
        ]

    def owe(self, injected_hash: str, tracker: str, source: str | None, dispatched_path: str) -> bool:
        """Write the seed obligation of a cross-seed, or complete the bare open row of (hash, tracker).

        Idempotent: an open row of (hash, tracker) that names its path or its origin is left as it is; one
        naming neither (the sweep's back-fill wrote it first, row 873) gets this path and origin.

        ``source_tracker`` is the *target* tracker, ``min_seed_time_s`` / ``min_ratio`` are read from its
        :class:`TrackerEconomyConfig` (0 when absent, the delete authority's convention), ``seed_rule``
        is the rule its economy says — ``unknown`` when it declares none, which nothing meets and the
        delete permit keeps (migration 041) — and ``cross_seed_of`` is the origin's hash.

        Args:
            injected_hash: The cross-seed's entry.
            tracker: The target tracker.
            source: The origin's info-hash; ``None`` for an entry the engine did not inject. It was downloaded, or
                nothing says it was not: a row that names an origin owes nothing (``obligations.judge``).
            dispatched_path: Where the shared files are.

        Returns:
            ``False`` when the row could not be written: the entry must then not seed (hit-and-run risk).
        """
        provider_cfg = self._config.tracker.providers.get(tracker)
        economy = provider_cfg.economy if provider_cfg else None
        try:
            # One write transaction: a back-filled row of the entry is completed, never left bare (row 873).
            self._store.seed.add_or_complete_cross_seed(
                SeedObligation(
                    info_hash=injected_hash,
                    source_tracker=tracker,
                    min_seed_time_s=economy.min_seed_time if economy else 0,
                    min_ratio=economy.min_ratio if economy else 0.0,
                    added_at=int(_time_module.time()),
                    dispatched_path=dispatched_path,
                    cross_seed_of=source,
                    seed_rule=written_rule(economy),
                )
            )
        except Exception as exc:  # caller handles
            logger.error(
                "acquire.cross_seed.obligation_write_failed",
                info_hash=injected_hash,
                tracker=tracker,
                error=str(exc),
                consequence="hit_and_run_risk — deleting injection",
                exc_info=True,
            )
            return False
        return True

    def resume_and_tag(self, injected_hash: str, save_path: str) -> None:
        """Start a verified entry and tag it; both are best-effort once the obligation is written.

        Args:
            injected_hash: The entry.
            save_path: Its data directory, for the log of a stranded entry.
        """
        try:
            self._controller.resume(injected_hash)
        except Exception as exc:  # state is recoverable
            logger.error(
                "acquire.cross_seed.stranded_paused_injection",
                info_hash=injected_hash,
                save_path=save_path,
                error=str(exc),
                hint="manual_resume_required",
                exc_info=True,
            )
        scope = self._config.torrent.active_scope()
        try:
            # Unscoped or under production's scope, an untagged cross-seed is reprocessed as new work
            # until it is tagged. Under a sandbox's scope it has no instance tag, so the triage predicate
            # answers ``not_own`` and skips it. The scoped tags came with the injection; tagging again
            # covers a client that dropped them.
            self._tagger.add_tags(injected_hash, [SEED_PURE] if scope is None else list(scope.cross_seed_tags))
        except Exception as exc:  # noqa: BLE001 — best-effort tagging
            logger.warning(
                "acquire.cross_seed.tag_failed",
                info_hash=injected_hash,
                error=str(exc),
                consequence="will_be_reprocessed_as_new_work_until_tagged",
            )

    # ------------------------------------------------------------------
    # The attempts a dead process left
    # ------------------------------------------------------------------

    def settle_attempts(self, record: Callable[[str, str, str, PairOutcome, str | None], None]) -> None:
        """Finish or undo every attempt no living process holds (K6 DESIGN § 2.3).

        A verified entry is finished, an unverified one removed without its files, an absent one
        forgotten. An attempt that cannot be settled now (client away, delete refused) keeps its claim.

        Args:
            record: Writes a settled pair and says it: ``(source hash, tracker, save path, outcome,
                origin tracker)``.
        """
        for pair in self._store.cross_seed_pairs.open_attempts():
            assert pair.attempt_hash is not None  # an open attempt names its hash
            if not self.locks.take(pair.attempt_hash, left_only=True):
                continue
            try:
                self._settle_attempt(pair, record)
            except Exception as exc:  # noqa: BLE001 — one attempt never stops the pass
                logger.warning(
                    "acquire.cross_seed.settle_failed",
                    info_hash=pair.source_hash,
                    tracker=pair.tracker,
                    error=str(exc),
                    exc_info=True,
                )

    def _settle_attempt(
        self, pair: CrossSeedPair, record: Callable[[str, str, str, PairOutcome, str | None], None]
    ) -> None:
        """Settle one abandoned attempt, its lock held.

        Args:
            pair: The pair as :meth:`settle_attempts` listed it.
            record: See :meth:`settle_attempts`.
        """
        source, tracker, attempted = pair.source_hash, pair.tracker, pair.attempt_hash
        assert attempted is not None
        pairs = self._store.cross_seed_pairs
        # Its owner may have closed it between the listing and the lock.
        current = pairs.get(source, tracker)
        if current is None or current.attempt_hash != attempted:
            return
        # A publication's attempt is its service's to settle: checked but perhaps never sent, it would
        # read as a success here.
        publication = self._store.publications.get(source, tracker)
        if publication is not None and attempted in (publication.info_hash, publication.site_hash):
            return
        own, _ = lookup_scoped(self._lister, {attempted}, self._config.torrent.active_scope())
        # Absent, another instance's, the origin itself or another pair's entry: nothing of ours to touch.
        if not own or attempted == source or pairs.by_entry(attempted):
            pairs.clear_attempt(source, tracker)
            logger.info("acquire.cross_seed.attempt_cleared", info_hash=source, tracker=tracker)
            return
        entry = own[0]
        verified = entry.progress >= 1.0
        origin = next(iter(self._lister.get_by_hashes({source})), None)
        origin_tracker = None if origin is None else self._entry_tracker.of(origin)
        cause = self.stop_cause(source, tracker)
        if cause is not None:
            if self.withdraw(source, tracker, attempted, True, cause).stopped:
                record(source, tracker, entry.save_path, PairOutcome("stopped"), origin_tracker)
            return
        if not verified:
            if not self._delete(attempted, "acquire.cross_seed.recheck_failed_delete_error"):
                return
            self._event_bus.emit(
                CrossSeedRejected(info_hash=attempted, tracker=tracker, reason="verify_timeout", source_hash=source)
            )
            pairs.clear_attempt(source, tracker)
            failed = PairOutcome("error", "verify_timeout", entry.name)
            record(source, tracker, entry.save_path, failed, origin_tracker)
            return
        shared = origin or entry
        dispatched_path = str(shared.content_path) if shared.content_path else shared.save_path
        if entry.downloaded_bytes:
            # Downloaded since the interruption (a grab of the same torrent): adopted as any entry the engine did
            # not inject. It keeps its debt, and no switch turned off removes it.
            if not self.owe(attempted, tracker, None, dispatched_path):
                return
            pairs.clear_attempt(source, tracker)
            record(source, tracker, entry.save_path, PairOutcome("active", None, entry.name, attempted), origin_tracker)
            logger.info("acquire.cross_seed.adopted", info_hash=source, entry_hash=attempted, tracker=tracker)
            return
        if not self.owe(attempted, tracker, source, dispatched_path):
            return
        self.resume_and_tag(attempted, entry.save_path)
        finished = PairOutcome("active", None, entry.name, attempted, added=True)
        record(source, tracker, entry.save_path, finished, origin_tracker)
        logger.info("acquire.cross_seed.attempt_finished", info_hash=source, injected_hash=attempted, tracker=tracker)


__all__ = ["AttemptLocks", "CrossSeedInjection", "PairOutcome", "Placement"]
