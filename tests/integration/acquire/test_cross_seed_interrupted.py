"""An injection that can be interrupted (K6 P9, DESIGN § 2.3 and the last point of § 2.8).

A hash the client already holds is left alone, an attempt a dead process left is settled by the next
pass, a finished check says so, and an exclusion written while a pass runs is obeyed. The scene and
the fakes of :mod:`tests.integration.acquire.test_cross_seed_pass`.
"""

from __future__ import annotations

import dataclasses
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import qbittorrentapi

from personalscraper.acquire._cross_seed_injection import AttemptLocks
from personalscraper.acquire._title_keys import title_keys
from personalscraper.acquire.cross_seed import CrossSeedResult, CrossSeedService
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import CrossSeedInjected, CrossSeedRejected, CrossSeedSearched
from personalscraper.acquire.obligations import judge
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.torrent.qbittorrent import QBitClient
from personalscraper.app.accounts.rights import Right
from personalscraper.app.composition import build_app_context
from personalscraper.app.trackers.cross_seed import CrossSeedService as GestureService
from personalscraper.app.trackers.cross_seed import Cut, KeptSeeding
from personalscraper.app.trackers.pairs import PairsRead
from personalscraper.conf.loader import load_config_dir
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.tags import SEED_PURE
from tests.fixtures.torrent_scope import (
    OTHER_CATEGORY,
    PRODUCTION,
    PRODUCTION_TORRENT_CONFIG,
    SCOPE,
    SCOPED_TORRENT_CONFIG,
)
from tests.integration.acquire.test_cross_seed_pass import _FILES, _Scene, _scene, _torrent
from tests.integration.acquire.test_cross_seed_service import (
    _SOURCE_HASH,
    FakeTorrentClient,
    _derive_injected_hash,
    _source_item,
    _tracker_provider,
)
from tests.integration.api.torrent.test_rp10b_injector import TestTorrentItemMapper
from tests.unit.app.trackers.read_fixtures import NoTunnels
from tests.unit.app.trackers.test_cross_seed_service import _actor

_TARGET = "draupnirr"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real store on ``tmp_path/acquire.db``, closed afterwards."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


class _Killed(BaseException):
    """The process dies here: nothing of the pass runs any further."""


class _Clock:
    """A clock only a sleep moves."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0
        self.sleeps = 0
        self.started = time.time()

    def read(self) -> float:
        """Return the time."""
        return self.now

    def wall(self) -> float:
        """Return the epoch instant the shared search delay is read on: it moves with the sleeps."""
        return self.started + self.now

    def sleep(self, seconds: float) -> None:
        """Advance by *seconds*."""
        self.sleeps += 1
        self.now += seconds


def _interrupted_scene(
    tmp_path: Path, store: ConcreteAcquireStore, data: bytes | None = None
) -> tuple[_Scene, str, _Clock]:
    """Build a one-target scene whose client drops what it deletes, under a fake clock.

    Returns:
        The scene, the candidate's info-hash and the clock.
    """
    data = data or _torrent(_TARGET)
    scene = _scene(tmp_path, store, {_TARGET: [data]})
    clock = _Clock()
    scene.service._clock = clock.read
    scene.service._wall_clock = clock.wall
    scene.service._sleep = clock.sleep
    client = scene.client
    record = client.delete

    def _delete(info_hash: str, *, delete_files: bool = False) -> None:
        """Record the delete and drop the entry."""
        record(info_hash, delete_files=delete_files)
        client._completed = [t for t in client._completed if t.hash != info_hash]

    client.delete = _delete  # type: ignore[method-assign]
    return scene, _derive_injected_hash(data), clock


def _held_entry(info_hash: str, **changes: Any) -> TorrentItem:
    """Return an entry of *info_hash* on the target, complete, in the origin's save path."""
    fields: dict[str, Any] = {"info_hash": info_hash, "tags": [_TARGET]}
    fields.update(changes)
    return _source_item(**fields)


def _hold(scene: _Scene, entry: TorrentItem, files: list[tuple[str, int]] = _FILES) -> None:
    """Make the client hold *entry* with *files*."""
    scene.client.seed_item(entry)
    scene.client.seed_files(entry.hash, files)


def _after_inject(scene: _Scene, then: Any = None, **changes: Any) -> None:
    """Make the injected entry read *changes*, then run *then* before the injection answers."""
    real = scene.client.inject

    def _inject(torrent_bytes: bytes, **kwargs: Any) -> str:
        """Add as the client would, alter the entry, run the hook."""
        info_hash = real(torrent_bytes, **kwargs)
        scene.client._completed[-1] = dataclasses.replace(scene.client._completed[-1], **changes)
        if then is not None:
            then()
        return info_hash

    scene.client.inject = _inject  # type: ignore[method-assign]


def _die() -> None:
    """Kill the process."""
    raise _Killed


def _gestures(scene: _Scene, tmp_path: Path) -> GestureService:
    """Return the operator's gestures over the scene's client and store."""
    client = scene.client
    client.get_all_hashes = lambda: {item.hash for item in client._completed}  # type: ignore[attr-defined]
    config = scene.service._config
    return GestureService(
        config=config,
        session=lambda: nullcontext(client),  # type: ignore[arg-type, return-value]
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
        event_bus=EventBus(),
        title_ids=AcquireTitleIds,
        pairs=PairsRead(NoTunnels(), lambda: []),
        switches=lambda: config,
        runs=MagicMock(),
    )


class TestAHashAlreadyHeld:
    """The client holds the candidate: it is adopted or refused, never touched."""

    def _assert_untouched(self, scene: _Scene, candidate: str) -> None:
        """Assert nothing was sent, resumed, tagged or deleted."""
        assert scene.client.injected == []
        assert scene.client.deleted == []
        assert scene.client.resumed == []
        assert candidate not in scene.client.tags_added

    def test_held_incomplete_is_refused(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Incomplete: ``self_candidate``, nothing sent, nothing deleted."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _hold(scene, _held_entry(candidate, progress=0.4))

        scene.service.check(_SOURCE_HASH)

        self._assert_untouched(scene, candidate)
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.reason) == ("error", "self_candidate")
        assert scene.obligations() == []

    def test_held_complete_on_the_target_with_the_origin_files_is_adopted(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """The pair is ``active`` with that entry, which gets its obligation and no injection event."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _hold(scene, _held_entry(candidate))

        result = scene.service.check(_SOURCE_HASH)

        self._assert_untouched(scene, candidate)
        assert result.injected == []
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.entry_hash) == ("active", candidate)
        assert scene.obligations() == [(candidate, _TARGET)]
        assert scene.searched() == [(_TARGET, "active")]
        assert not [e for e in scene.events if isinstance(e, CrossSeedInjected)]

    def test_an_adopted_entry_keeps_its_open_obligation(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A cross-seed older than the pair table is adopted without a second obligation."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _hold(scene, _held_entry(candidate))
        store.seed.add(_obligation(candidate))

        scene.service.check(_SOURCE_HASH)

        assert scene.obligations() == [(candidate, _TARGET)]

    def test_an_adopted_entry_downloaded_for_real_keeps_its_debt(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Its grab's row gets the files' path, never an origin: a row that names one owes nothing."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _hold(scene, _held_entry(candidate))
        store.seed.add(dataclasses.replace(_obligation(candidate), dispatched_path=None, cross_seed_of=None))

        scene.service.check(_SOURCE_HASH)

        (row,) = store.seed.list_active_by_hash(candidate)
        assert row.cross_seed_of is None and row.dispatched_path is not None
        assert not judge(row, None).nothing_owed

    @pytest.mark.parametrize("gesture", ["removed", "switch"])
    def test_an_adopted_entry_survives_the_cut_and_the_switch(
        self, tmp_path: Path, store: ConcreteAcquireStore, gesture: str
    ) -> None:
        """The operator grabbed it themselves: only the pair stops, the entry seeds on and still owes."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _hold(scene, _held_entry(candidate))
        store.seed.add(_obligation(candidate))
        scene.service.check(_SOURCE_HASH)
        client = scene.client
        gestures = _gestures(scene, tmp_path)

        if gesture == "removed":
            assert gestures.cut(_actor(Right.TRACKERS_CONTROL), _SOURCE_HASH, _TARGET) == Cut(removed=(), released=())
        else:
            gestures.stop_switched_off(_actor(Right.CONFIGURATION_WRITE), [_TARGET])

        assert client.deleted == []
        assert scene.obligations() == [(candidate, _TARGET)]
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.stop_cause, pair.entry_hash) == ("stopped", gesture, None)

    @pytest.mark.parametrize("gesture", ["removed", "switch"])
    def test_an_injected_entry_leaves_by_the_cut_and_by_the_switch(
        self, tmp_path: Path, store: ConcreteAcquireStore, gesture: str
    ) -> None:
        """The engine added it: the cut or a switch turned off removes it without its files.

        A cross-seed owes nothing (ruling 2027-01-01), so neither keeps it seeding, however recent.
        """
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        scene.service.check(_SOURCE_HASH)
        gestures = _gestures(scene, tmp_path)

        if gesture == "removed":
            gestures.cut(_actor(Right.TRACKERS_CONTROL), _SOURCE_HASH, _TARGET)
            assert scene.client.deleted == [(candidate, False)]
            assert scene.obligations() == []
            return

        kept = gestures.stop_switched_off(_actor(Right.CONFIGURATION_WRITE), [_TARGET])

        assert kept == KeptSeeding()
        assert scene.client.deleted == [(candidate, False)]
        assert scene.obligations() == []
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and pair.state == "stopped"

    @pytest.mark.parametrize(
        ("changes", "files"),
        [
            ({"tags": ["c411"]}, _FILES),
            ({"save_path": "/data/torrents/elsewhere"}, _FILES),
            ({}, [("other.mkv", 2_000_000_000)]),
        ],
    )
    def test_held_on_another_tracker_or_other_files_is_refused(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        changes: dict[str, Any],
        files: list[tuple[str, int]],
    ) -> None:
        """Complete is not enough: the tracker and the files must be those."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _hold(scene, _held_entry(candidate, **changes), files)

        scene.service.check(_SOURCE_HASH)

        self._assert_untouched(scene, candidate)
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.reason) == ("error", "self_candidate")


def _obligation(info_hash: str) -> SeedObligation:
    """Return an open obligation of *info_hash* on the target."""
    return SeedObligation(
        info_hash=info_hash,
        source_tracker=_TARGET,
        min_seed_time_s=0,
        min_ratio=0.0,
        added_at=1,
        dispatched_path=_source_item().save_path,
        cross_seed_of=_SOURCE_HASH,
    )


class TestAKilledProcess:
    """The attempt is written before the injection, and the next pass settles it."""

    def test_the_attempt_is_claimed_before_the_injection(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """When the client receives the torrent, the pair already names it."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        seen: list[str | None] = []

        def _read() -> None:
            """Read the claim as the injection answers."""
            pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
            seen.append(None if pair is None else pair.attempt_hash)

        _after_inject(scene, _read)

        scene.service.check(_SOURCE_HASH)

        assert seen == [candidate]
        assert store.cross_seed_pairs.open_attempts() == []

    def _kill(self, scene: _Scene, **changes: Any) -> None:
        """Run a pass that dies once the client has the entry, then make the tracker silent."""
        _after_inject(scene, _die, **changes)
        with pytest.raises(_Killed):
            scene.service.check(_SOURCE_HASH)
        scene.registry.seed_errored({_TARGET})

    def test_the_verified_entry_is_finished(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Obligation, resume, tags and ``active``, said as an injection."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        self._kill(scene)

        scene.service.check(_SOURCE_HASH)

        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.entry_hash, pair.attempt_hash) == ("active", candidate, None)
        assert scene.obligations() == [(candidate, _TARGET)]
        assert scene.client.resumed == [candidate]
        assert candidate in scene.client.tags_added
        assert scene.client.deleted == []
        assert [e.info_hash for e in scene.events if isinstance(e, CrossSeedInjected)] == [candidate]
        assert scene.searched() == [(_TARGET, "active")]
        assert scene.recent(_TARGET) is True

    def test_the_entry_downloaded_meanwhile_is_adopted(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The same torrent grabbed for real after the interruption: it owes, and the switch leaves it seeding."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        self._kill(scene, downloaded_bytes=5_000_000_000)

        scene.service.check(_SOURCE_HASH)

        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None
        assert (pair.state, pair.entry_hash, pair.attempt_hash, pair.adopted) == ("active", candidate, None, True)
        (row,) = store.seed.list_active_by_hash(candidate)
        assert row.cross_seed_of is None
        _gestures(scene, tmp_path).stop_switched_off(_actor(Right.CONFIGURATION_WRITE), [_TARGET])
        assert scene.client.deleted == []

    def test_the_unverified_entry_is_removed_without_its_files(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """``error`` / ``verify_timeout``, and no obligation."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        self._kill(scene, progress=0.5, state="checkingDL")

        scene.service.check(_SOURCE_HASH)

        assert scene.client.deleted == [(candidate, False)]
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.reason, pair.attempt_hash) == ("error", "verify_timeout", None)
        assert scene.obligations() == []
        assert scene.searched() == [(_TARGET, "error")]
        said = [e for e in scene.events if isinstance(e, CrossSeedSearched)]
        assert [(e.entered_failure, e.origin_tracker) for e in said] == [("verify_timeout", "c411")]

    def test_the_absent_entry_is_cleared(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The client never got it: the claim goes and nothing is touched."""
        scene, _, _ = _interrupted_scene(tmp_path, store)

        def _never_received(torrent_bytes: bytes, **kwargs: Any) -> str:
            """Die before the client has anything."""
            raise _Killed

        scene.client.inject = _never_received  # type: ignore[method-assign]
        with pytest.raises(_Killed):
            scene.service.check(_SOURCE_HASH)
        assert len(store.cross_seed_pairs.open_attempts()) == 1
        scene.registry.seed_errored({_TARGET})

        scene.service.check(_SOURCE_HASH)

        assert store.cross_seed_pairs.of_source(_SOURCE_HASH) == []
        assert scene.client.deleted == []
        assert scene.searched() == []

    def test_an_excluded_title_ends_the_left_attempt_stopped(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Verified but excluded meanwhile: removed, never ``active``."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        self._kill(scene)
        store.cross_seed_pairs.exclude_title(title_keys(_SOURCE_HASH, "movie", MediaRef(tmdb_id=1)))

        scene.service.check(_SOURCE_HASH)

        assert scene.client.deleted == [(candidate, False)]
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.stop_cause) == ("stopped", "removed")
        assert scene.obligations() == []

    def test_a_tracker_switched_off_ends_the_left_attempt_stopped(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Verified but switched off meanwhile: removed, never ``active``."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        self._kill(scene)
        booted = scene.service._config
        providers = {**booted.tracker.providers, _TARGET: _tracker_provider(cross_seed=False)}
        off = booted.model_copy(update={"tracker": booted.tracker.model_copy(update={"providers": providers})})
        scene.service.use_switches(lambda: off)

        scene.service.check(_SOURCE_HASH)

        assert scene.client.deleted == [(candidate, False)]
        assert scene.client.resumed == []
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.stop_cause) == ("stopped", "switch")
        assert scene.obligations() == []

    def test_a_running_process_keeps_its_attempt(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A second pass during the check neither removes the entry nor writes over the claim."""
        scene, candidate, clock = _interrupted_scene(tmp_path, store)
        _after_inject(scene, progress=0.5, state="checkingDL")
        second = _second_service(scene)
        during: list[tuple[str | None, str | None]] = []

        def _sleep(seconds: float) -> None:
            """Run the second pass once, then finish the check."""
            clock.sleep(seconds)
            if not during:
                second.check(_SOURCE_HASH)
                pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
                assert pair is not None
                during.append((pair.state, pair.attempt_hash))
                scene.client._completed[-1] = dataclasses.replace(scene.client._completed[-1], progress=1.0)

        scene.service._sleep = _sleep

        result = scene.service.check(_SOURCE_HASH)

        assert during == [(None, candidate)]
        assert scene.client.deleted == []
        assert result.injected == [candidate]

    def test_a_killed_process_leaves_its_lock_file_and_no_lock(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """``SIGKILL`` on a real claiming process: untouched while it lives, settled once it is gone.

        A machine restart leaves the same thing: the file beside ``acquire.db``, held by nobody.
        """
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _hold(scene, _held_entry(candidate, progress=0.5))
        scene.registry.seed_errored({_TARGET})
        assert store.cross_seed_pairs.of_source(_SOURCE_HASH) == []  # opens and migrates the database first
        lock_file = tmp_path / "acquire.db.attempts" / candidate
        child = subprocess.Popen(  # noqa: S603 — this interpreter, on the literal script below
            [sys.executable, "-c", _CLAIM_AND_WAIT, str(tmp_path / "acquire.db"), _SOURCE_HASH, _TARGET, candidate],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert child.stdout is not None
            assert any(line.strip() == "claimed" for line in child.stdout), "the child never claimed"

            scene.service.check(_SOURCE_HASH)

            assert scene.client.deleted == []
            assert [p.attempt_hash for p in store.cross_seed_pairs.open_attempts()] == [candidate]
        finally:
            child.send_signal(signal.SIGKILL)
            child.wait(timeout=30)
        assert child.returncode == -signal.SIGKILL
        assert lock_file.exists()

        scene.service.check(_SOURCE_HASH)

        assert scene.client.deleted == [(candidate, False)]
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.reason, pair.attempt_hash) == ("error", "verify_timeout", None)
        assert lock_file.exists()


# A process that claims an attempt as the engine does, says so, then waits to be killed.
_CLAIM_AND_WAIT = """
import sys, time
from pathlib import Path
from personalscraper.acquire._cross_seed_injection import AttemptLocks
from personalscraper.acquire.store import build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig

db_path, source, tracker, attempt = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
store = build_acquire_store(AcquireConfig(db_path=db_path))
with AttemptLocks(db_path) as locks:
    assert locks.take(attempt)
    assert store.cross_seed_pairs.begin_attempt(source, tracker, attempt, time.time())
    print("claimed", flush=True)
    time.sleep(60)
"""


def _second_service(scene: _Scene) -> CrossSeedService:
    """Return another engine over the same client and store, as a second process would be."""
    clock = _Clock()
    return CrossSeedService(
        registry=scene.registry,  # type: ignore[arg-type]
        lister=scene.client,
        injector=scene.client,
        controller=scene.client,
        tagger=scene.client,
        store=scene.store,
        config=scene.service._config,
        event_bus=scene.service._event_bus,
        clock=clock.read,
        sleep=clock.sleep,
        wall_clock=clock.wall,
    )


class TestTheCheckAfterInjection:
    """The client is asked about that one hash, and a finished check is read as one."""

    def test_a_finished_check_below_100_is_recheck_failed_at_once(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Two readings, not the deadline."""
        scene, candidate, clock = _interrupted_scene(tmp_path, store)
        _after_inject(scene, progress=0.98, state="stoppedDL")

        result = scene.service.check(_SOURCE_HASH)

        assert [reason for _, _, reason in result.rejected] == ["recheck_failed"]
        assert clock.sleeps == 1
        assert scene.client.deleted == [(candidate, False)]
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.reason, pair.attempt_hash) == ("error", "recheck_failed", None)

    def test_a_check_still_running_waits_for_the_deadline(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """``verify_timeout`` remains for it."""
        scene, _, clock = _interrupted_scene(tmp_path, store)
        _after_inject(scene, progress=0.98, state="checkingDL")

        result = scene.service.check(_SOURCE_HASH)

        assert [reason for _, _, reason in result.rejected] == ["verify_timeout"]
        assert clock.now >= 120

    def test_two_finished_readings_must_follow_each_other(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A check that starts again between them resets the count."""
        scene, candidate, clock = _interrupted_scene(tmp_path, store)
        _after_inject(scene, progress=0.0, state="stoppedDL")
        later = iter([(0.5, "checkingDL"), (0.9, "pausedDL"), (1.0, "pausedUP")])

        def _sleep(seconds: float) -> None:
            """Move the entry to its next reading."""
            clock.sleep(seconds)
            progress, state = next(later)
            scene.client._completed[-1] = dataclasses.replace(
                scene.client._completed[-1], progress=progress, state=state
            )

        scene.service._sleep = _sleep

        result = scene.service.check(_SOURCE_HASH)

        assert result.injected == [candidate]

    def test_the_client_is_asked_about_that_hash_alone(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """No listing of the whole client once the torrent is sent."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        listings: list[str] = []
        real = scene.client.get_completed

        def _listing() -> list[TorrentItem]:
            """Count a listing made after the injection."""
            if scene.client.injected:
                listings.append("get_completed")
            return real()

        scene.client.get_completed = _listing  # type: ignore[method-assign]

        scene.service.check(_SOURCE_HASH)

        assert listings == []
        assert {candidate} in scene.client.by_hashes_calls


class TestOneObligationAndOneClaim:
    """Nothing is written twice."""

    def test_no_second_obligation_for_an_open_hash_and_tracker(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """An entry gone from the client but still owed is injected under the same obligation."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        store.seed.add(_obligation(candidate))

        scene.service.check(_SOURCE_HASH)

        assert scene.client.injected_hashes == [candidate]
        assert scene.obligations() == [(candidate, _TARGET)]

    def test_a_pair_claimed_elsewhere_is_not_injected(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """``begin_attempt`` refused: nothing is sent."""
        scene, _, _ = _interrupted_scene(tmp_path, store)
        assert store.cross_seed_pairs.begin_attempt(_SOURCE_HASH, _TARGET, "f" * 40, 1.0)

        scene.service.check(_SOURCE_HASH)

        assert scene.client.injected == []

    def test_an_adopted_entry_leaves_the_claim_open(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The pass added nothing, so the claim another one holds on the pair is not its to close."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _hold(scene, _held_entry(candidate))
        assert store.cross_seed_pairs.begin_attempt(_SOURCE_HASH, _TARGET, "f" * 40, 1.0)

        scene.service.check(_SOURCE_HASH)

        assert [p.attempt_hash for p in store.cross_seed_pairs.open_attempts()] == ["f" * 40]
        assert scene.client.injected == []

    def test_a_failure_never_writes_over_an_active_pair(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Another pass made the pair ``active`` while this one searched."""
        scene, _, _ = _interrupted_scene(tmp_path, store, _torrent(_TARGET, piece_length=524288))
        real = scene.transports[_TARGET].get_bytes

        def _meanwhile(url: str) -> bytes:
            """Let another pass finish first."""
            store.cross_seed_pairs.write_outcome(_SOURCE_HASH, _TARGET, state="active", at=1.0, entry_hash="e" * 40)
            return real(url)

        scene.transports[_TARGET].get_bytes = _meanwhile  # type: ignore[method-assign]

        scene.service.check(_SOURCE_HASH)

        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.entry_hash) == ("active", "e" * 40)
        assert scene.searched() == []
        assert [e.reason for e in scene.events if isinstance(e, CrossSeedRejected)] == ["piece_length_mismatch"]


class TestAnExclusionWrittenDuringThePass:
    """The exclusions are read again before the injection and before ``active``."""

    def _exclude_title(self, store: ConcreteAcquireStore) -> None:
        """Exclude the origin's title."""
        store.cross_seed_pairs.exclude_title(title_keys(_SOURCE_HASH, "movie", MediaRef(tmdb_id=1)))

    def test_found_before_the_injection_nothing_is_sent(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Excluded while the candidate was downloaded."""
        scene, _, _ = _interrupted_scene(tmp_path, store)
        real = scene.transports[_TARGET].get_bytes

        def _excluding(url: str) -> bytes:
            """Exclude as the candidate arrives."""
            self._exclude_title(store)
            return real(url)

        scene.transports[_TARGET].get_bytes = _excluding  # type: ignore[method-assign]

        scene.service.check(_SOURCE_HASH)

        assert scene.client.injected == []
        assert store.cross_seed_pairs.of_source(_SOURCE_HASH) == []

    @pytest.mark.parametrize(("progress", "state"), [(1.0, "pausedUP"), (0.5, "stoppedDL")])
    def test_excluded_while_the_check_runs_ends_stopped(
        self, tmp_path: Path, store: ConcreteAcquireStore, progress: float, state: str
    ) -> None:
        """The entry leaves without its files, verified or not, and nothing is owed."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _after_inject(scene, lambda: self._exclude_title(store), progress=progress, state=state)

        result = scene.service.check(_SOURCE_HASH)

        assert result.injected == []
        assert scene.client.deleted == [(candidate, False)]
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None
        assert (pair.state, pair.stop_cause, pair.entry_hash, pair.attempt_hash) == ("stopped", "removed", None, None)
        assert scene.obligations() == []
        assert scene.searched() == [(_TARGET, "stopped")]
        assert not [e for e in scene.events if isinstance(e, CrossSeedInjected)]


class _AddingClient(FakeTorrentClient):
    """The fake client, composing the adder the composition root asks of the active client."""

    def add(self, source: Any, **kwargs: Any) -> str:
        """Refuse: a cross-seed only injects."""
        raise AssertionError("the engine adds nothing")


_SWITCH_ON = "draupnirr: {\n        enabled: true,\n        cross_seed: true,"


@contextmanager
def _composed_pass(
    tmp_path: Path,
    store: ConcreteAcquireStore,
    monkeypatch: pytest.MonkeyPatch,
    moment: str,
    change: Callable[[Path], None],
) -> Iterator[tuple[CrossSeedResult, ConcreteAcquireStore, _AddingClient, str]]:
    """Run one pass of the engine production composes, *change* editing its files at *moment*.

    Args:
        tmp_path: Pytest temporary directory.
        store: The scene's store; the composed engine opens the same file.
        monkeypatch: Sets the tracker's key.
        moment: ``download``, ``check`` or ``resume``.
        change: Edits the configuration directory it is given.

    Yields:
        The pass's result, the composed engine's store, the client and the candidate's hash.
    """
    # The composed registry refuses an enabled tracker with no key, and no `.env` may be needed.
    monkeypatch.setenv("DRAUPNIRR_API_KEY", "dummy-for-tests")
    config_dir = tmp_path / "config"
    shutil.copytree(Path(__file__).resolve().parents[3] / "config.example", config_dir)
    tracker_file = config_dir / "tracker.json5"
    text = tracker_file.read_text(encoding="utf-8")
    off = "draupnirr: {\n        enabled: false,\n        cross_seed: false,"
    assert off in text
    tracker_file.write_text(text.replace(off, _SWITCH_ON), encoding="utf-8")
    engine_file = config_dir / "watch_seed.json5"
    text = engine_file.read_text(encoding="utf-8")
    engine_file.write_text(text.replace("enabled: false", "enabled: true", 1), encoding="utf-8")
    loaded = load_config_dir(config_dir)
    config = loaded.model_copy(
        update={"acquire": loaded.acquire.model_copy(update={"db_path": tmp_path / "acquire.db"})}
    )

    item = _source_item()
    client = _AddingClient(completed=[item])
    client.seed_files(item.hash, _FILES)
    client.seed_properties(item.hash, {"piece_size": 262144})
    data = _torrent(_TARGET)
    # The scene only lends its fake trackers; the engine under test is the composed one.
    built = _scene(tmp_path, store, {_TARGET: [data]})
    if moment == "download":
        real_bytes = built.transports[_TARGET].get_bytes

        def _downloading(url: str) -> bytes:
            """Change the files as the candidate arrives."""
            change(config_dir)
            return real_bytes(url)

        built.transports[_TARGET].get_bytes = _downloading  # type: ignore[method-assign]
    elif moment == "resume":
        real_resume = client.resume

        def _resuming(info_hash: str) -> None:
            """Change the files once the entry seeds, its obligation written."""
            real_resume(info_hash)
            change(config_dir)

        client.resume = _resuming  # type: ignore[method-assign]
    else:
        real_inject = client.inject

        def _injecting(torrent_bytes: bytes, **kwargs: Any) -> str:
            """Change the files once the client has the entry."""
            info_hash = real_inject(torrent_bytes, **kwargs)
            change(config_dir)
            return info_hash

        client.inject = _injecting  # type: ignore[method-assign]

    with (
        patch("personalscraper.conf.loader.resolve_config_path", return_value=config_dir),
        patch("personalscraper.api.metadata.registry.ProviderRegistry"),
        patch("personalscraper.api.torrent.build_active_torrent_client", return_value=client),
    ):
        context = build_app_context(config, MagicMock(), build_torrent_client=True)
    assert context.acquire is not None and context.acquire.cross_seed is not None
    engine = context.acquire.cross_seed
    engine._registry = built.registry  # type: ignore[assignment]
    engine._sleep = lambda seconds: None
    try:
        result = engine.check(_SOURCE_HASH)
        written = context.acquire.store
        assert written is not None
        yield result, written, client, _derive_injected_hash(data)
    finally:
        context.acquire.close()


class TestATrackerSwitchedOffDuringThePass:
    """The switch is read again from the files beside the exclusions, in the engine production composes."""

    @pytest.mark.parametrize("moment", ["download", "check", "resume"])
    def test_nothing_runs_towards_a_tracker_switched_off(
        self, tmp_path: Path, store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch, moment: str
    ) -> None:
        """Off while the candidate downloads: nothing is sent. Off during the check or the resume: ``stopped``."""

        def _switch_off(config_dir: Path) -> None:
            """Save the tracker's switch off."""
            tracker_file = config_dir / "tracker.json5"
            written = tracker_file.read_text(encoding="utf-8")
            tracker_file.write_text(
                written.replace(_SWITCH_ON, _SWITCH_ON.replace("cross_seed: true", "cross_seed: false")),
                encoding="utf-8",
            )

        with _composed_pass(tmp_path, store, monkeypatch, moment, _switch_off) as (result, written, client, candidate):
            assert result.injected == []
            if moment == "download":
                assert client.injected == []
                assert written.cross_seed_pairs.of_source(_SOURCE_HASH) == []
            else:
                assert client.deleted == [(candidate, False)]
                pair = written.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
                assert pair is not None
                assert (pair.state, pair.stop_cause, pair.entry_hash) == ("stopped", "switch", None)
                assert written.seed.find_active_by_hash(candidate) is None

    @pytest.mark.parametrize("moment", ["download", "check", "resume"])
    def test_the_engine_switched_off_sends_nothing_more_and_keeps_what_it_sent(
        self, tmp_path: Path, store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch, moment: str
    ) -> None:
        """``cross_seed.enabled`` is no stop cause (M6): before the injection nothing is sent, after it it goes on."""

        def _engine_off(config_dir: Path) -> None:
            """Save the engine off."""
            engine_file = config_dir / "watch_seed.json5"
            written = engine_file.read_text(encoding="utf-8")
            engine_file.write_text(written.replace("enabled: true", "enabled: false", 1), encoding="utf-8")

        with _composed_pass(tmp_path, store, monkeypatch, moment, _engine_off) as (result, written, client, candidate):
            assert client.deleted == []
            if moment == "download":
                assert client.injected == []
                assert written.cross_seed_pairs.of_source(_SOURCE_HASH) == []
            else:
                assert result.injected == [candidate]
                pair = written.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
                assert pair is not None and (pair.state, pair.entry_hash) == ("active", candidate)


def _leave_attempt(store: ConcreteAcquireStore, attempt_hash: str) -> None:
    """Leave what a dead process leaves: the claim, and its lock file held by nobody."""
    with AttemptLocks(store.db_path) as locks:
        assert locks.take(attempt_hash)
        assert store.cross_seed_pairs.begin_attempt(_SOURCE_HASH, _TARGET, attempt_hash, 1.0)


def _refuse_deletes(scene: _Scene, times: int) -> None:
    """Make the client refuse its next *times* deletes."""
    real = scene.client.delete
    left = [times]

    def _delete(info_hash: str, *, delete_files: bool = False) -> None:
        """Refuse while refusals are left, then delete."""
        if left[0]:
            left[0] -= 1
            raise RuntimeError("the client refused")
        real(info_hash, delete_files=delete_files)

    scene.client.delete = _delete  # type: ignore[method-assign]


class TestWhatKeepsAnEntryFromBeingDeleted:
    """Each guard in front of a delete, on the case it is there for."""

    def test_a_hash_added_between_the_lookup_and_the_claim_is_not_injected_over(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """The client is read again once the attempt is claimed."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        real = store.cross_seed_pairs.begin_attempt

        def _added_meanwhile(source_hash: str, tracker: str, attempt_hash: str, at: float) -> bool:
            """Claim, with the hash reaching the client just before."""
            _hold(scene, _held_entry(candidate, progress=0.4))
            return real(source_hash, tracker, attempt_hash, at)

        store.cross_seed_pairs.begin_attempt = _added_meanwhile  # type: ignore[method-assign]

        scene.service.check(_SOURCE_HASH)

        assert scene.client.injected == []
        assert scene.client.deleted == []
        assert store.cross_seed_pairs.open_attempts() == []
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.reason) == ("error", "self_candidate")

    def test_a_left_attempt_held_by_another_instance_is_only_forgotten(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Under a scope, a hash now filed in another category is not this instance's to delete."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        scene.service._config = scene.service._config.model_copy(update={"torrent": SCOPED_TORRENT_CONFIG})
        _leave_attempt(store, candidate)
        _hold(scene, _held_entry(candidate, progress=0.4))
        scene.client._completed[-1] = dataclasses.replace(scene.client._completed[-1], category=OTHER_CATEGORY)

        scene.service.check(_SOURCE_HASH)

        assert scene.client.deleted == []
        assert store.cross_seed_pairs.open_attempts() == []

    def test_a_left_attempt_another_pair_runs_on_is_only_forgotten(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Two origins, one candidate: the entry another pair is ``active`` on stays."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        other_origin = "f" * 40
        store.cross_seed_pairs.write_outcome(other_origin, _TARGET, state="active", at=1.0, entry_hash=candidate)
        _leave_attempt(store, candidate)
        _hold(scene, _held_entry(candidate, progress=0.4))
        scene.registry.seed_errored({_TARGET})

        scene.service.check(_SOURCE_HASH)

        assert scene.client.deleted == []
        assert store.cross_seed_pairs.open_attempts() == []
        other = store.cross_seed_pairs.get(other_origin, _TARGET)
        assert other is not None and (other.state, other.entry_hash) == ("active", candidate)

    @pytest.mark.parametrize(
        ("excluded", "progress", "state", "ends"),
        [
            (False, 0.98, "stoppedDL", ("error", "verify_timeout", None)),
            (True, 1.0, "pausedUP", ("stopped", None, "removed")),
        ],
    )
    def test_a_refused_delete_keeps_the_claim_until_one_goes_through(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        excluded: bool,
        progress: float,
        state: str,
        ends: tuple[str, str | None, str | None],
    ) -> None:
        """Refused in the pass, then in its first settlement: the second one removes the entry.

        A failed check, and an exclusion written during the check.
        """
        scene, candidate, _ = _interrupted_scene(tmp_path, store)

        def _exclude() -> None:
            """Exclude the origin's title, in the excluded case."""
            if excluded:
                store.cross_seed_pairs.exclude_title(title_keys(_SOURCE_HASH, "movie", MediaRef(tmdb_id=1)))

        _after_inject(scene, _exclude, progress=progress, state=state)
        _refuse_deletes(scene, times=2)

        scene.service.check(_SOURCE_HASH)
        assert [p.attempt_hash for p in store.cross_seed_pairs.open_attempts()] == [candidate]
        scene.registry.seed_errored({_TARGET})
        scene.service.check(_SOURCE_HASH)
        assert [p.attempt_hash for p in store.cross_seed_pairs.open_attempts()] == [candidate]
        assert scene.client.deleted == []

        scene.service.check(_SOURCE_HASH)

        assert scene.client.deleted == [(candidate, False)]
        assert store.cross_seed_pairs.open_attempts() == []
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.reason, pair.stop_cause) == ends

    def test_excluded_just_before_active_ends_stopped(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Written once the check passed and the obligation is in: found by the last read."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        real = scene.client.resume
        owed: list[list[tuple[str, str]]] = []

        def _excluding(info_hash: str) -> None:
            """Resume, then exclude."""
            real(info_hash)
            owed.append(scene.obligations())
            store.cross_seed_pairs.exclude_title(title_keys(_SOURCE_HASH, "movie", MediaRef(tmdb_id=1)))

        scene.client.resume = _excluding  # type: ignore[method-assign]

        result = scene.service.check(_SOURCE_HASH)

        assert owed == [[(candidate, _TARGET)]]
        assert result.injected == []
        assert scene.client.deleted == [(candidate, False)]
        assert scene.obligations() == []
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.stop_cause, pair.entry_hash) == ("stopped", "removed", None)
        assert not [e for e in scene.events if isinstance(e, CrossSeedInjected)]


_SECOND_ORIGIN = "b" * 40


def _second_origin(scene: _Scene) -> None:
    """Make the client hold a second origin sharing the first's files."""
    _hold(scene, _source_item(info_hash=_SECOND_ORIGIN))
    scene.client.seed_properties(_SECOND_ORIGIN, {"piece_size": 262144})


class TestTwoOriginsOneEntry:
    """Two origins with the same files, one candidate: one entry, two pairs on it."""

    @pytest.mark.parametrize("gesture", ["removed", "switch"])
    def test_the_entry_stays_while_another_running_pair_holds_it(
        self, tmp_path: Path, store: ConcreteAcquireStore, gesture: str
    ) -> None:
        """The second adopts what the first injected: it leaves with the last pair, not the first."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _after_inject(scene, tags=[_TARGET])
        _second_origin(scene)
        scene.service.check(_SOURCE_HASH)
        scene.service.check(_SECOND_ORIGIN)
        entries = scene.client._completed
        read = PairsRead(NoTunnels(), lambda: []).read(scene.service._config, store, entries)
        views = [next(p for p in read[h].pairs if p.tracker == _TARGET) for h in (_SOURCE_HASH, _SECOND_ORIGIN)]
        assert [(v.adopted, v.entry_shared) for v in views] == [(False, True), (False, True)]
        gestures = _gestures(scene, tmp_path)

        if gesture == "removed":
            first = gestures.cut(_actor(Right.TRACKERS_CONTROL), _SOURCE_HASH, _TARGET)
            assert first == Cut(removed=(), released=())
            assert scene.client.deleted == []
            assert scene.obligations() == [(candidate, _TARGET)]
            gestures.cut(_actor(Right.TRACKERS_CONTROL), _SECOND_ORIGIN, _TARGET)
            assert scene.client.deleted == [(candidate, False)]
            assert scene.obligations() == []
            return

        # A cross-seed owes nothing: the switch stops both pairs, and the entry leaves once, with the last.
        kept = gestures.stop_switched_off(_actor(Right.CONFIGURATION_WRITE), [_TARGET])

        assert kept == KeptSeeding()
        assert scene.client.deleted == [(candidate, False)]
        assert scene.obligations() == []
        states = [store.cross_seed_pairs.get(h, _TARGET) for h in (_SOURCE_HASH, _SECOND_ORIGIN)]
        assert [pair.state for pair in states if pair is not None] == ["stopped", "stopped"]

    def test_an_adopted_entry_reads_adopted(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The operator's own torrent says so, which the cut's confirmation reads."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        _hold(scene, _held_entry(candidate))
        scene.service.check(_SOURCE_HASH)

        read = PairsRead(NoTunnels(), lambda: []).read(scene.service._config, store, scene.client._completed)

        view = next(p for p in read[_SOURCE_HASH].pairs if p.tracker == _TARGET)
        assert (view.adopted, view.entry_shared) == (True, False)

    def test_a_withdrawal_leaves_the_entry_another_pair_took_meanwhile(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Excluded during the check, once another pair runs on the entry: only this pair stops."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)

        def _taken_then_excluded() -> None:
            """Run the other origin's pair on the entry, then exclude this one."""
            store.cross_seed_pairs.write_outcome(
                _SECOND_ORIGIN, _TARGET, state="active", at=1.0, entry_hash=candidate, adopted=True
            )
            store.cross_seed_pairs.exclude_pair(_SOURCE_HASH, _TARGET)

        _after_inject(scene, _taken_then_excluded)

        scene.service.check(_SOURCE_HASH)

        assert scene.client.deleted == []
        # The pair that holds it reads ``active``: it must share, and never read as new work.
        assert scene.client.resumed == [candidate]
        assert scene.client.tags_added[candidate] == {SEED_PURE}
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TARGET)
        assert pair is not None and (pair.state, pair.stop_cause) == ("stopped", "removed")


class TestNoTorrentIsItsOwnCopy:
    """Torrents the operator grabbed with the same files adopt one way only."""

    @pytest.mark.parametrize("chain", [2, 3])
    def test_a_copy_never_adopts_what_it_is_a_copy_of(
        self, tmp_path: Path, store: ConcreteAcquireStore, chain: int
    ) -> None:
        """Adopted back, every one would read as a copy: no pair listed, no exclusion possible."""
        first, second = _torrent("c411"), _torrent(_TARGET)
        origin = _source_item(info_hash=_derive_injected_hash(first), tags=["c411"])
        copies = [_source_item(info_hash=_derive_injected_hash(second), tags=[_TARGET])]
        if chain == 3:
            copies.append(_source_item(info_hash="c" * 40, tags=[_TARGET]))
        scene = _scene(tmp_path, store, {_TARGET: [second], "c411": [first]}, item=origin)
        for copy in copies:
            _hold(scene, copy)
            scene.client.seed_properties(copy.hash, {"piece_size": 262144})
        line = [origin, *copies]
        for source, entry in zip(line, line[1:], strict=False):
            store.cross_seed_pairs.write_outcome(
                source.hash, _TARGET, state="active", at=1.0, entry_hash=entry.hash, adopted=True
            )

        scene.service.check(line[-1].hash)

        assert store.cross_seed_pairs.by_entry(origin.hash) == []
        read = PairsRead(NoTunnels(), lambda: []).read(scene.service._config, store, scene.client._completed)
        assert list(read) == [origin.hash]


class TestAHashAddedDuringTheSend:
    """The client answers 409: somebody else added the hash meanwhile, whose entry it is."""

    @pytest.mark.parametrize("scope", ["sandbox", "production"])
    @pytest.mark.parametrize("ours", [False, True])
    def test_only_our_own_is_rechecked(
        self, tmp_path: Path, store: ConcreteAcquireStore, scope: str, ours: bool
    ) -> None:
        """Another instance's torrent, filed and tagged otherwise, is left alone."""
        scene, candidate, _ = _interrupted_scene(tmp_path, store)
        torrent_config = SCOPED_TORRENT_CONFIG if scope == "sandbox" else PRODUCTION_TORRENT_CONFIG
        scene.service._config = scene.service._config.model_copy(update={"torrent": torrent_config})
        sandbox = (SCOPE.category, ",".join(SCOPE.cross_seed_tags))
        production = ("", ",".join(PRODUCTION.cross_seed_tags))
        category, tags = sandbox if (scope == "sandbox") is ours else production
        held = TestTorrentItemMapper._make_torrent_dict(hash=candidate, category=category, tags=tags)
        qbit = QBitClient("localhost", 8081, "admin", "pass")
        qbit._client = MagicMock()
        qbit._client.torrents_add.side_effect = qbittorrentapi.Conflict409Error("duplicate")
        qbit._client.torrents_info.return_value = [held]
        scene.service._injector = qbit

        added = scene.service.injection().add_paused(_torrent(_TARGET), "/data/torrents")

        assert added == candidate
        assert qbit._client.torrents_recheck.called is ours
