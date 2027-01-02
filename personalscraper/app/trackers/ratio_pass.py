"""RWK's pass and its takes (the Ratio Warm Keeper, ``docs/features/rwk/DESIGN.md``).

A pass lists each switched-on tracker once, judges the releases (:mod:`.ratio_rules`), and, with
``rwk.mode`` at ``on``, takes them one by one. A take, by a pass or by hand, applies every check again: the
switches as the files say them now, the release still stated free, the room under the one ceiling of every
environment, counted and filled under one lock, and the seeding obligation written before the client is
given the torrent. Whatever cannot be read means nothing is taken, and the reason is kept.

Nothing here removes, pauses or files a torrent.
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol

from personalscraper.acquire import grab_obligation
from personalscraper.acquire.obligation_backfill import obligation_row
from personalscraper.acquire.ratio_cost import GrabCost, RatioCost
from personalscraper.api.torrent import TorrentLimits, TorrentSource, add_refused, is_ratio, parse_torrent_layout
from personalscraper.api.tracker import TrackerError, resolve_source
from personalscraper.app.trackers.ratio_rules import (
    TARGETS,
    Titles,
    expected_yield,
    in_order,
    interleave,
    refusal,
    text_key,
)
from personalscraper.conf.models.rwk import RwkTracker
from personalscraper.conf.sandbox_guard import assert_within_sandbox
from personalscraper.core import ApiError, CircuitOpenError, disk_space
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.api.tracker._contracts import RecentListable
    from personalscraper.api.transport._http import HttpTransport
    from personalscraper.conf.models.api_config import TrackerEconomyConfig
    from personalscraper.conf.models.config import Config

log = get_logger("app.trackers.ratio_pass")

_GIB: Final = 1024**3
_DAY_S: Final = 86400
#: The candidates a pass keeps in its list.
MAX_CANDIDATES: Final = 60
#: The readings of the client after an add before it is said not to hold the torrent.
_CONFIRM_READINGS: Final = 5


class RatioClient(Protocol):
    """What a take asks of the download client."""

    def every_torrent(self) -> list[TorrentItem]:
        """List every torrent of the client, whichever environment added it.

        Returns:
            The torrents.
        """
        ...

    def add(
        self,
        source: TorrentSource,
        *,
        category: str | None = None,
        tags: Sequence[str] = (),
        paused: bool = False,
        limits: TorrentLimits | None = None,
        save_path: Path | None = None,
    ) -> str:
        """Add a torrent.

        Args:
            source: The torrent.
            category: Its category.
            tags: Its tags.
            paused: Whether it starts paused.
            limits: Its limits.
            save_path: Its folder.

        Returns:
            Its info-hash.
        """
        ...


@dataclass
class Candidate:
    """A release a pass may take (the contract's ``RwkCandidate``)."""

    id: str
    tracker: str
    title: str
    size_bytes: int
    seeders: int
    points_per_gib_day: float | None
    points_source: str
    ranked_by: str
    taken: bool = False
    not_taken: str | None = None


@dataclass
class PassTracker:
    """What a pass did with one tracker (the contract's ``RwkPassTracker``)."""

    name: str
    outcome: str
    reason: str | None = None
    seen: int = 0
    free: int = 0
    refused: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RatioPass:
    """One pass (the contract's ``RatioPass``)."""

    run_uid: str
    mode: str
    by_hand: bool
    started_at: int
    ended_at: int | None = None
    stopped_reason: str | None = None
    trackers: list[PassTracker] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    #: The releases it may take that the list does not hold, its bound being reached.
    candidates_left_out: int = 0

    @classmethod
    def load(cls, body: str) -> RatioPass:
        """Read a kept pass.

        Args:
            body: Its JSON.

        Returns:
            The pass.
        """
        raw = json.loads(body)
        raw["trackers"] = [PassTracker(**row) for row in raw["trackers"]]
        raw["candidates"] = [Candidate(**row) for row in raw["candidates"]]
        return cls(**raw)

    def dump(self) -> str:
        """Write the pass as it is kept.

        Returns:
            Its JSON.
        """
        return json.dumps(asdict(self))


def last_pass(store: AcquireStore) -> RatioPass | None:
    """Read the latest pass kept.

    Args:
        store: The acquire store.

    Returns:
        The pass, ``None`` when none ran.
    """
    body = store.ratio.last_pass()
    return None if body is None else RatioPass.load(body)


def history_of(said: RatioPass) -> tuple[dict[str, int], list[StepReason]]:
    """Word a pass for its run's row: what it read, and each release it took.

    Args:
        said: The pass.

    Returns:
        Its numbers, and one reason per release taken.
    """
    counts = {
        "ratio_seen": sum(tracker.seen for tracker in said.trackers),
        "ratio_free": sum(tracker.free for tracker in said.trackers),
        "ratio_taken": sum(candidate.taken for candidate in said.candidates),
    }
    return counts, [took(candidate) for candidate in said.candidates if candidate.taken]


def took(candidate: Candidate) -> StepReason:
    """Name a release taken, for a run's row.

    Args:
        candidate: It.

    Returns:
        The reason.
    """
    return StepReason(StepReasonCode.RATIO_TOOK, {"name": candidate.title, "tracker": candidate.tracker})


def lock_file() -> Path:
    """Locate the lock every environment of the machine takes around a count and its add.

    One file for all of them, in the user's cache: the ceiling counts every environment's torrents, whatever
    disk each one's folder is on.

    Returns:
        Its path.
    """
    return Path.home() / ".cache" / "personalscraper" / "rwk-room.lock"


def _free_bytes(folder: Path) -> int | None:
    """Read the free space of the disk a folder is on.

    Args:
        folder: The folder.

    Returns:
        The bytes, ``None`` when it cannot be read.
    """
    return disk_space.free_bytes(folder)


@contextmanager
def _locked(path: Path) -> Iterator[bool]:
    """Hold the room's lock, without waiting for it.

    Args:
        path: The lock's file.

    Yields:
        Whether it is held; ``False`` when another holds it or its file cannot be opened.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield False
        return
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True
    finally:
        os.close(handle)


@dataclass(frozen=True)
class RatioDeps:
    """What a pass and a take work with.

    Attributes:
        config: The settings as the files say them now.
        store: The acquire store.
        client: The download client, ``None`` when none is configured.
        trackers: The trackers' clients the engine does not hold off, by name: those its searches use, so the
            same rate limits and breakers.
        transports: Their transports, for the ``.torrent`` files.
        library: The titles the library holds; raises when it cannot be read.
        publish: Told the run whose results moved.
        lock_path: The room's lock file.
        clock: Now, Unix epoch seconds.
        free_bytes: The free space of the disk a folder is on.
        sleep: Waits between two readings of the client.
    """

    config: Callable[[], Config]
    store: AcquireStore
    client: RatioClient | None
    trackers: Mapping[str, RecentListable]
    transports: Mapping[str, HttpTransport]
    library: Callable[[], Titles]
    publish: Callable[[str], None]
    lock_path: Path = field(default_factory=lock_file)
    clock: Callable[[], float] = time.time
    free_bytes: Callable[[Path], int | None] = _free_bytes
    sleep: Callable[[float], None] = time.sleep


#: Why a listing failed, as a tracker's clients raise it.
_LISTING_ERRORS: Final = (ApiError, CircuitOpenError, TrackerError, OSError)


@dataclass(frozen=True)
class Held:
    """What a release is refused for when it is part of it.

    Attributes:
        library: What the library holds.
        followed: What a follow wants or holds.
        hashes: The client's info-hashes.
        names: Their names' keys.
    """

    library: Titles
    followed: Titles
    hashes: frozenset[str]
    names: frozenset[str]


def _refusal_of(tracker: RwkTracker, result: TrackerResult, held: Held) -> str | None:
    """Say why RWK never takes a release, given what is held.

    Args:
        tracker: The tracker.
        result: The release.
        held: What is held.

    Returns:
        The contract's ``RwkRefusal`` code, ``None`` when it may be taken.
    """
    return refusal(
        result,
        tracker,
        library=held.library,
        followed=held.followed,
        client_hashes=held.hashes,
        client_names=held.names,
    )


def _judge(
    tracker: RwkTracker, results: list[TrackerResult], held: Held
) -> tuple[list[TrackerResult], int, list[dict[str, Any]]]:
    """Judge one tracker's listing.

    Args:
        tracker: The tracker.
        results: What it listed.
        held: What is held.

    Returns:
        The releases it may take, first to take first; how many it states free;
        how many each reason refused.
    """
    refused: dict[str, int] = {}
    kept: list[TrackerResult] = []
    for result in results:
        why = _refusal_of(tracker, result, held)
        if why is None:
            kept.append(result)
        else:
            refused[why] = refused.get(why, 0) + 1
    free = sum(1 for result in results if result.freeleech_stated and result.download_factor == 0)
    counts = [{"reason": reason, "count": count} for reason, count in sorted(refused.items())]
    return in_order(tracker, kept), free, counts


def _candidate(tracker: RwkTracker, result: TrackerResult) -> Candidate:
    """List a release a pass may take.

    Args:
        tracker: Its tracker.
        result: The release.

    Returns:
        The candidate.
    """
    points = expected_yield(tracker, int(result.size), result.seeders)
    return Candidate(
        id=f"{tracker.value}:{result.tracker_id}",
        tracker=tracker.value,
        title=result.title,
        size_bytes=int(result.size),
        seeders=result.seeders,
        points_per_gib_day=points.points_per_gib_day,
        points_source=points.source,
        ranked_by=points.ranked_by,
    )


class RatioRunner:
    """Runs RWK's passes and takes."""

    def __init__(self, deps: RatioDeps) -> None:
        """Bind the runner.

        Args:
            deps: What it works with.
        """
        self._deps = deps

    # -- the pass ---------------------------------------------------------

    def run(self, run_uid: str, *, by_hand: bool) -> RatioPass | None:
        """Search the switched-on trackers, say what would be taken, and take it when ``rwk.mode`` is ``on``.

        Args:
            run_uid: The queued request it runs under.
            by_hand: Whether a person asked for it.

        Returns:
            The pass, ``None`` when RWK is off or no tracker is on: nothing was searched or kept.
        """
        rwk = self._deps.config().rwk
        names = rwk.active_trackers()
        if not names:
            return None
        said = RatioPass(run_uid=run_uid, mode=rwk.mode, by_hand=by_hand, started_at=int(self._deps.clock()))
        self._keep(said)
        listed: dict[str, TrackerResult] = {}
        try:
            self._search(said, names, listed)
            self._take_in_turn(said, listed)
        finally:
            said.ended_at = int(self._deps.clock())
            self._keep(said)
        return said

    def _search(self, said: RatioPass, names: tuple[RwkTracker, ...], listed: dict[str, TrackerResult]) -> None:
        """List each tracker once and judge what it lists.

        Args:
            said: The pass, filled in.
            names: The trackers to list.
            listed: Filled with each candidate's release, by candidate id.
        """
        said.stopped_reason, held = self._held()
        if held is None:
            return
        ordered: list[list[Candidate]] = []
        takeable = 0
        for name in names:
            if not self._deps.config().rwk.tracker(name).enabled or self._deps.config().rwk.mode == "off":
                said.stopped_reason = "off"
                break
            client = self._deps.trackers.get(name.value)
            if client is None:
                said.trackers.append(PassTracker(name=name.value, outcome="skipped", reason="held_off"))
                continue
            try:
                results = client.recent()
            except _LISTING_ERRORS as exc:
                log.warning("ratio_listing_failed", tracker=name.value, error=type(exc).__name__)
                said.trackers.append(PassTracker(name=name.value, outcome="failed"))
                continue
            said.trackers.append(judged := PassTracker(name=name.value, outcome="searched", seen=len(results)))
            kept, judged.free, judged.refused = _judge(name, results, held)
            takeable += len(kept)
            kept = kept[:MAX_CANDIDATES]
            rows = [_candidate(name, result) for result in kept]
            listed.update({row.id: result for row, result in zip(rows, kept, strict=True)})
            ordered.append(rows)
        said.candidates = interleave(ordered)[:MAX_CANDIDATES]
        said.candidates_left_out = takeable - len(said.candidates)
        if not said.candidates and said.stopped_reason is None:
            said.stopped_reason = "no_free_release"
        self._keep(said)

    def _held(self) -> tuple[str | None, Held | None]:
        """Read what a release is refused for: what the client, the library and the follows hold.

        Returns:
            ``(None, what is held)``, or ``(why it cannot be read, None)``.
        """
        whole = self._torrents()
        if whole is None:
            return "client_unavailable", None
        try:
            library = self._deps.library()
        except Exception as exc:  # noqa: BLE001 — whatever the index raises, nothing is taken on a guess
            log.warning("ratio_library_unreadable", error=type(exc).__name__)
            return "library_unreadable", None
        followed = Titles.of(
            (follow.media_ref.tmdb_id, title, follow.year)
            for follow in self._deps.store.follow.list_all()
            for title in (follow.title, follow.original_title)
        )
        return None, Held(
            library=library,
            followed=followed,
            hashes=frozenset(item.hash.lower() for item in whole),
            names=frozenset(text_key(item.name) for item in whole),
        )

    def _refused_now(self, tracker: RwkTracker, result: TrackerResult) -> str | None:
        """Judge a release again as a pass does: the last pass may be hours old.

        Args:
            tracker: Its tracker.
            result: The release, just listed again.

        Returns:
            Why it is not taken, ``None`` when it may be.
        """
        why, held = self._held()
        return why if held is None else _refusal_of(tracker, result, held)

    def _take_in_turn(self, said: RatioPass, listed: Mapping[str, TrackerResult]) -> None:
        """Take the candidates in order, or say why each is not taken.

        Args:
            said: The pass.
            listed: Each candidate's release.
        """
        for candidate in said.candidates:
            mode = self._deps.config().rwk.mode
            if mode != "on":
                candidate.not_taken = "trial" if mode == "trial" else "off"
                if mode == "off":
                    said.stopped_reason = "off"
                continue
            candidate.not_taken = self._take(listed[candidate.id], RwkTracker(candidate.tracker), by_hand=False)
            candidate.taken = candidate.not_taken is None
            self._keep(said)

    # -- by hand ----------------------------------------------------------

    def take(self, run_uid: str, candidate_id: str) -> str | None:
        """Take one candidate of the last pass, by hand.

        Args:
            run_uid: The queued request it runs under.
            candidate_id: The candidate, as the pass listed it.

        Returns:
            ``None`` when it was taken, else the contract's ``RwkNotTaken`` code.
        """
        said = last_pass(self._deps.store)
        candidate = None if said is None else next((c for c in said.candidates if c.id == candidate_id), None)
        if said is None or candidate is None:
            return "freeleech_unconfirmed"
        tracker = RwkTracker(candidate.tracker)
        why, result = self._listed_now(tracker, candidate_id)
        if result is not None:
            why = self._refused_now(tracker, result) or self._take(result, tracker, by_hand=True, fresh=True)
        candidate.taken = why is None
        candidate.not_taken = why
        self._keep(said)
        return why

    # -- one take ---------------------------------------------------------

    def _listed_now(self, tracker: RwkTracker, candidate_id: str) -> tuple[str | None, TrackerResult | None]:
        """List a tracker again and find a release in it.

        Args:
            tracker: The tracker.
            candidate_id: The candidate.

        Returns:
            ``(None, the release)``, or ``(why it cannot be taken, None)``.
        """
        rwk = self._deps.config().rwk
        if rwk.mode == "off":
            return "off", None
        if not rwk.tracker(tracker).enabled:
            return "tracker_off", None
        client = self._deps.trackers.get(tracker.value)
        if client is None:
            return "held_off", None
        try:
            results = client.recent()
        except _LISTING_ERRORS:
            return "freeleech_unconfirmed", None
        found = next((r for r in results if f"{tracker.value}:{r.tracker_id}" == candidate_id), None)
        if found is None:
            return "freeleech_unconfirmed", None
        if not found.freeleech_stated or found.download_factor != 0:
            return "freeleech_gone", None
        return None, found

    def _closed(self, tracker: RwkTracker, *, by_hand: bool) -> tuple[str | None, Path | None]:
        """Check what can be said without the network: switches, obligations, batch, folder and tag.

        Args:
            tracker: The tracker.
            by_hand: Whether a person takes it: a trial then takes too.

        Returns:
            ``(why nothing is taken, None)``, or ``(None, the folder)``.
        """
        config = self._deps.config()
        why = self._switched_off(config, tracker, by_hand=by_hand) or self._owing(config, tracker)
        if why is not None:
            return why, None
        return self._place(config)

    def _switched_off(self, config: Config, tracker: RwkTracker, *, by_hand: bool) -> str | None:
        """Check the switches and the tracker's own hold.

        Args:
            config: The settings now.
            tracker: The tracker.
            by_hand: Whether a person takes it.

        Returns:
            Why nothing is taken, ``None`` when they all allow it.
        """
        if config.rwk.mode == "off":
            return "off"
        if config.rwk.mode == "trial" and not by_hand:
            return "trial"
        if not config.rwk.tracker(tracker).enabled:
            return "tracker_off"
        return None if tracker.value in self._deps.trackers else "held_off"

    def _owing(self, config: Config, tracker: RwkTracker) -> str | None:
        """Check what the tracker's rules and the register allow: a breach, no rule written, a full batch.

        Args:
            config: The settings now.
            tracker: The tracker.

        Returns:
            Why nothing is taken, ``None`` when they allow it.
        """
        if any(
            record.obligation.source_tracker == tracker.value
            and record.obligation.breached_at is not None
            and record.obligation.cross_seed_of is None
            and record.breach_seen_at is None
            for record in self._deps.store.seed.list_records()
        ):
            return "tracker_breached"
        if self._economy(config, tracker) is None:
            return "rules_unknown"
        taken = self._deps.store.ratio.taken_since(tracker.value, int(self._deps.clock()) - _DAY_S)
        return "batch_reached" if taken >= config.rwk.tracker(tracker).batch else None

    def _place(self, config: Config) -> tuple[str | None, Path | None]:
        """Check the tag and the folder a torrent would take.

        Args:
            config: The settings now.

        Returns:
            ``(why nothing is taken, None)``, or ``(None, the folder)``.
        """
        scope = config.torrent.active_scope()
        if scope is None or not scope.ratio_tags:
            return "no_tag", None
        folder = config.rwk.download_dir
        if folder is None:
            return "no_folder", None
        if not folder.is_dir():
            return "folder_unavailable", None
        try:
            assert_within_sandbox(config, folder)
        except Exception as exc:  # noqa: BLE001 — a folder that cannot be judged is not written to
            log.warning("ratio_folder_refused", error=type(exc).__name__)
            return "folder_outside_sandbox", None
        return None, folder

    @staticmethod
    def _economy(config: Config, tracker: RwkTracker) -> TrackerEconomyConfig | None:
        """Read a tracker's rules.

        Args:
            config: The settings.
            tracker: The tracker.

        Returns:
            Its economy block, ``None`` when none is written.
        """
        provider = config.tracker.providers.get(tracker.value)
        return None if provider is None else provider.economy

    def _torrents(self) -> list[TorrentItem] | None:
        """List the client.

        Returns:
            Every torrent, ``None`` when it cannot be read.
        """
        if self._deps.client is None:
            return None
        try:
            return self._deps.client.every_torrent()
        except ApiError as exc:
            log.warning("ratio_client_unavailable", error=type(exc).__name__)
            return None

    def _room(self, tracker: RwkTracker, info_hash: str | None, size: int, folder: Path) -> str | None:
        """Count the room left for a release.

        Args:
            tracker: Its tracker.
            info_hash: Its info-hash, ``None`` before it is known.
            size: Its size.
            folder: Where it would be written.

        Returns:
            Why it has no room, ``None`` when it has.
        """
        whole = self._torrents()
        if whole is None:
            return "client_unavailable"
        if info_hash is not None and any(item.hash.lower() == info_hash for item in whole):
            return "in_client"
        held = [item for item in whole if is_ratio(item)]
        limit = TARGETS[tracker].max_held
        if limit is not None and sum(1 for item in held if tracker.value in (item.tags or [])) >= limit:
            return "held_limit"
        if any(item.size_bytes <= 0 for item in held):
            return "size_unknown"
        rwk = self._deps.config().rwk
        if sum(item.size_bytes for item in held) + size > round(rwk.disk_ceiling_gb * _GIB):
            return "ceiling_reached"
        free = self._deps.free_bytes(folder)
        if free is None:
            return "folder_unavailable"
        # The filings and every download under way come first: what they have not written yet is not RWK's.
        try:
            promised = disk_space.held_from_modules(folder, whole)
        except OSError:
            return "folder_unavailable"
        if free - promised - size < round(rwk.free_space_floor_gb * _GIB):
            return "floor_reached"
        return None

    def _fetch(self, result: TrackerResult, tracker: RwkTracker) -> tuple[TorrentSource, str, int] | None:
        """Fetch a release's torrent and read its hash and payload size.

        Args:
            result: The release.
            tracker: Its tracker.

        Returns:
            The source, its info-hash and size; ``None`` when it cannot be fetched or read.
        """
        try:
            source = resolve_source(result, self._deps.transports)
            size = int(result.size)
            if source.file_bytes is not None:
                size = parse_torrent_layout(source.file_bytes).total_size
            return source, source.info_hash.lower(), size
        except (*_LISTING_ERRORS, ValueError) as exc:
            log.warning("ratio_torrent_unfetched", tracker=tracker.value, error=type(exc).__name__)
            return None

    def _take(self, result: TrackerResult, tracker: RwkTracker, *, by_hand: bool, fresh: bool = False) -> str | None:
        """Take one release, through every check.

        Args:
            result: The release.
            tracker: Its tracker.
            by_hand: Whether a person takes it.
            fresh: Whether *result* was just listed again: it is not listed a second time.

        Returns:
            ``None`` when the client holds it, else the contract's ``RwkNotTaken`` code.
        """
        why, folder = self._closed(tracker, by_hand=by_hand)
        if why is not None or folder is None:
            return why
        # The room first, with the listed size: a release that cannot fit costs the tracker no request.
        why = self._room(tracker, (result.info_hash or "").lower() or None, int(result.size), folder)
        if why is not None:
            return why
        if not fresh:
            why, again = self._listed_now(tracker, f"{tracker.value}:{result.tracker_id}")
            if again is None:
                return why
            result = again
        fetched = self._fetch(result, tracker)
        if fetched is None:
            return "fetch_failed"
        source, info_hash, size = fetched
        if size <= 0 or size > TARGETS[tracker].max_bytes:
            return "size_unknown"
        with _locked(self._deps.lock_path) as held:
            if not held:
                return "lock_busy"
            why, folder = self._closed(tracker, by_hand=by_hand)
            if why is not None or folder is None:
                return why
            why = self._room(tracker, info_hash, size, folder)
            if why is not None:
                return why
            return self._add(source, info_hash, size, tracker, folder)

    def _add(self, source: TorrentSource, info_hash: str, size: int, tracker: RwkTracker, folder: Path) -> str | None:
        """Write the obligation, give the client the torrent and wait for it to hold it. Runs under the lock.

        Args:
            source: The torrent.
            info_hash: Its info-hash.
            size: Its size.
            tracker: Its tracker.
            folder: Where it is written.

        Returns:
            ``None`` when the client holds it, else the contract's ``RwkNotTaken`` code.
        """
        config = self._deps.config()
        scope = config.torrent.active_scope()
        client = self._deps.client
        if scope is None or client is None:
            return "no_tag"
        store = self._deps.store
        now = int(self._deps.clock())
        row = obligation_row(
            info_hash, tracker.value, self._economy(config, tracker), added_at=now, dispatched_path=None
        )
        try:
            with store.transaction():
                grab_obligation.reserve(store, row)
                # COUNTED BEFORE THE ADD: stopped right after it, the day would allow one more than its batch.
                store.ratio.record_take(info_hash, tracker.value, now)
        except sqlite3.Error as exc:
            log.warning("ratio_obligation_unwritten", info_hash=info_hash, error=str(exc))
            return "obligation_unwritten"
        refused = False
        try:
            client.add(
                source,
                # A sandbox files its torrents under its own category, or it would not see them as its own.
                category=getattr(scope, "category", None),
                tags=[tracker.value, *scope.ratio_tags],
                # No ratio or time limit: the client's global one would pause or remove it while it owes.
                limits=TorrentLimits(ratio=-1, seed_time_minutes=-1),
                save_path=folder,
            )
        except (ApiError, CircuitOpenError) as exc:
            log.warning("ratio_add_failed", info_hash=info_hash, error=type(exc).__name__)
            refused = add_refused(exc)
        held = self._holds(info_hash)
        if held is not True:
            # Withdrawn only on a true refusal AND a client read that does not list it: otherwise the mark stays,
            # and the obligation sweep reads the client and keeps or withdraws the row.
            if refused and held is False:
                with store.transaction():
                    grab_obligation.withdraw(store, info_hash)
                    store.ratio.forget_take(info_hash)
            return "add_failed"
        grab_obligation.confirm(store, info_hash)
        store.grab_costs.record(GrabCost(info_hash, now, tracker.value, RatioCost(size, 0.0)))
        return None

    def _holds(self, info_hash: str) -> bool | None:
        """Read the client until it lists a torrent just added, a few times.

        Args:
            info_hash: Its info-hash.

        Returns:
            ``True`` it holds it; ``False`` the last reading does not list it; ``None`` the client could not be
            read, which says nothing of whether it holds it.
        """
        held: bool | None = None
        for reading in range(_CONFIRM_READINGS):
            whole = self._torrents()
            held = None if whole is None else any(item.hash.lower() == info_hash for item in whole)
            if held:
                return True
            if reading < _CONFIRM_READINGS - 1:
                self._deps.sleep(1.0)
        return held

    def _keep(self, said: RatioPass) -> None:
        """Write the pass and say it moved.

        Args:
            said: The pass.
        """
        self._deps.store.ratio.save_pass(said.run_uid, said.started_at, said.dump())
        self._deps.publish(said.run_uid)
