"""K6 P12, P13 — the cross-seed's gestures: cut, exclude, undo, hand search (DESIGN § 2.8).

Fake client, real acquire store over a tmp ``acquire.db``, a real event bus, the real run queue over a
tmp ``app.db``. Each call of the service opens its own store on the file, as the composition does; the
``store`` fixture reads what it left.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from personalscraper.acquire.domain import CrossSeedPair, SeedObligation, WantedItem
from personalscraper.acquire.events import CrossSeedExclusionChanged, SeedObligationReleased, TorrentRemoved
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppBadRequest, AppConflict, AppForbidden, AppUnavailable, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import CrossSeedJob, Lane, RunTrigger
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.trackers.cross_seed import CrossSeedService, Cut, Exclusion, KeptSeeding, SearchAsked
from personalscraper.app.trackers.pairs import PairsRead
from personalscraper.app.trackers.removal import DownloadNotFound
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from tests._follows import follow_of
from tests.unit.app.trackers.read_fixtures import NoTunnels

_NOW = 1_800_000_000
_ORIGIN = "a" * 40
_ENTRY = "b" * 40
_OTHER_ENTRY = "c" * 40
_NEXT_SEASON = "d" * 40
_NEXT_SEASON_ENTRY = "e" * 40
_FLOOR_S = 259_200


class FakeClient:
    """A torrent client holding fixed entries and recording every ``delete``."""

    def __init__(self, *hashes: str) -> None:
        """Hold one finished entry per hash.

        Args:
            hashes: The entries' hashes.
        """
        self.items = [
            TorrentItem(hash=h, name=f"release-{h[:4]}", size_bytes=1, progress=1.0, state="uploading") for h in hashes
        ]
        self.deletes: list[tuple[str, bool]] = []
        #: Entries whose ``delete`` the client refuses.
        self.refuses: set[str] = set()
        self.down = False

    def get_all_hashes(self) -> set[str]:
        """Return every hash the client holds, or fail when it is down."""
        if self.down:
            raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")
        return {item.hash for item in self.items}

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the held entries among *hashes*."""
        return [item for item in self.items if item.hash in hashes]

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Record the call and drop the entry, or refuse it."""
        if hash in self.refuses:
            raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")
        self.deletes.append((hash, delete_files))
        self.items = [item for item in self.items if item.hash != hash]


def _actor(*rights: Right) -> Actor:
    """Build an account holding *rights* and nothing else.

    Args:
        rights: The rights of its role.

    Returns:
        The actor.
    """
    return Actor(
        account_id=AccountId("account-1"),
        name="account",
        role_id=RoleId("role-1"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(rights),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )


_CONTROL = _actor(Right.TRACKERS_CONTROL)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real lazy acquire store on a temp acquire.db, closed afterwards."""
    held = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield held
    finally:
        held.close()


@pytest.fixture
def events() -> tuple[EventBus, list[Event]]:
    """Return a bus and the list collecting every removal and release it carries."""
    bus = EventBus()
    seen: list[Event] = []
    bus.subscribe(TorrentRemoved, seen.append)
    bus.subscribe(SeedObligationReleased, seen.append)
    return bus, seen


def _service(
    client: FakeClient | None,
    tmp_path: Path,
    bus: EventBus,
    *,
    config: Config | None = None,
    switches: Config | None = None,
    app_store: AppStore | None = None,
    now: float = _NOW,
) -> CrossSeedService:
    """Build the service over the fakes.

    Args:
        client: The fake client; ``None`` is a configuration with no download client.
        tmp_path: Where ``acquire.db`` and ``app.db`` sit.
        bus: The event bus.
        config: The configuration; by default the trackers ``c411``, ``draupnirr`` and ``v3x``.
        switches: The configuration the files say now; by default the one the service booted with.
        app_store: The ``app.db`` the searches are queued in.
        now: The clock's instant.

    Returns:
        The service, its clock fixed.
    """
    held = config or Config.model_construct(
        tracker=TrackerConfig(
            providers={name: TrackerProviderConfig(enabled=True) for name in ("c411", "draupnirr", "v3x")}
        )
    )
    queue = app_store or AppStore(tmp_path / "app.db")

    def asked() -> list[CrossSeedJob]:
        runs = queue.runs
        return [request.cross_seed_job for request in (*runs.running(Lane.CROSS_SEED), *runs.queued(Lane.CROSS_SEED))]

    return CrossSeedService(
        config=held,
        session=lambda: nullcontext(client),
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
        event_bus=bus,
        title_ids=AcquireTitleIds,
        pairs=PairsRead(NoTunnels(), asked),
        switches=lambda: switches or held,
        runs=RunService(store=queue, data_dir=tmp_path),
        clock=lambda: now,
    )


def _running(store: ConcreteAcquireStore, origin: str, tracker: str, entry: str) -> int:
    """Write an active pair of *origin* whose cross-seed is *entry*, with its running obligation.

    Args:
        store: The acquire store.
        origin: The origin's hash.
        tracker: The other tracker.
        entry: The cross-seed's own entry.

    Returns:
        The obligation's id.
    """
    store.cross_seed_pairs.write_outcome(origin, tracker, state="active", at=_NOW - 50, via="search", entry_hash=entry)
    return store.seed.add(
        SeedObligation(
            info_hash=entry, source_tracker=tracker, min_seed_time_s=_FLOOR_S, min_ratio=1.0, added_at=_NOW - 50
        )
    )


def _pair(store: ConcreteAcquireStore, origin: str, tracker: str) -> CrossSeedPair:
    """Read a pair that must exist."""
    pair = store.cross_seed_pairs.get(origin, tracker)
    assert pair is not None
    return pair


def _excluded(store: ConcreteAcquireStore, origin: str, tracker: str) -> bool:
    """Say whether the engine would leave the pair alone, by the pair or by its title."""
    return store.cross_seed_pairs.is_excluded(origin, tracker, AcquireTitleIds(store).keys_of(origin))


def _released(store: ConcreteAcquireStore, obligation_id: int) -> tuple[int | None, str | None, int | None]:
    """Read ``released_at``, ``released_by`` and ``breached_at`` of one obligation."""
    row = store.seed._conn.execute(  # noqa: SLF001 — the assertion reads the row itself
        "SELECT released_at, released_by, breached_at FROM seed_obligation WHERE id = ?", (obligation_id,)
    ).fetchone()
    return row[0], row[1], row[2]


def _season(store: ConcreteAcquireStore, info_hash: str, season: int) -> None:
    """Record that *info_hash* was grabbed as one season of a series."""
    wanted_id = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=403245),
            kind="season",
            status="pending",
            enqueued_at=_NOW - 1000,
            season=season,
            followed_id=follow_of(store, MediaRef(tvdb_id=403245), "season"),
        )
    )
    store.wanted.mark_grabbed(wanted_id, info_hash)


# -- cut ------------------------------------------------------------------------------------------


def test_a_cut_removes_the_entry_without_its_files_and_excludes_the_pair(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """The entry leaves, its obligation is released, the pair is stopped, dated and excluded; the origin stays."""
    client = FakeClient(_ORIGIN, _ENTRY)
    obligation = _running(store, _ORIGIN, "draupnirr", _ENTRY)
    origin_obligation = store.seed.add(
        SeedObligation(
            info_hash=_ORIGIN, source_tracker="c411", min_seed_time_s=_FLOOR_S, min_ratio=1.0, added_at=_NOW - 100
        )
    )
    bus, seen = events

    result = _service(client, tmp_path, bus).cut(_CONTROL, _ORIGIN.upper(), "draupnirr")

    assert result == Cut(removed=(_ENTRY,), released=(_ENTRY,))
    assert client.deletes == [(_ENTRY, False)]
    assert [item.hash for item in client.items] == [_ORIGIN]
    assert _released(store, obligation) == (_NOW, "removedHere", None)
    assert _released(store, origin_obligation) == (None, None, None)
    pair = _pair(store, _ORIGIN, "draupnirr")
    assert (pair.state, pair.stop_cause, pair.stopped_at, pair.entry_hash) == ("stopped", "removed", _NOW, None)
    assert _excluded(store, _ORIGIN, "draupnirr")
    assert not _excluded(store, _ORIGIN, "v3x")
    assert [type(event) for event in seen] == [SeedObligationReleased, TorrentRemoved]


def test_a_cut_of_an_entry_already_gone_still_ends_stopped(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """Nothing is deleted nor announced removed; the obligation is released and the pair stopped and excluded."""
    client = FakeClient(_ORIGIN)
    obligation = _running(store, _ORIGIN, "draupnirr", _ENTRY)
    bus, seen = events

    result = _service(client, tmp_path, bus).cut(_CONTROL, _ORIGIN, "draupnirr")

    assert result == Cut(removed=(), released=(_ENTRY,))
    assert client.deletes == []
    assert _released(store, obligation) == (_NOW, "removedHere", None)
    assert (_pair(store, _ORIGIN, "draupnirr").state, _pair(store, _ORIGIN, "draupnirr").stop_cause) == (
        "stopped",
        "removed",
    )
    assert _excluded(store, _ORIGIN, "draupnirr")
    assert [type(event) for event in seen] == [SeedObligationReleased]


def _economy_config() -> Config:
    """A configuration whose tracker ``draupnirr`` asks ratio 1.0 and 72 h today (row 960)."""
    economy = TrackerEconomyConfig(target_ratio=1.0, min_ratio=1.0, min_seed_time=_FLOOR_S)
    return Config.model_construct(
        tracker=TrackerConfig(
            providers={
                "c411": TrackerProviderConfig(enabled=True),
                "draupnirr": TrackerProviderConfig(enabled=True, economy=economy),
                "v3x": TrackerProviderConfig(enabled=True),
            }
        )
    )


def _stamped_looser(store: ConcreteAcquireStore, origin: str, tracker: str, entry: str) -> int:
    """Write an active pair whose obligation was written at ratio 0.0 and stamped met by ratio at 0.36.

    Args:
        store: The acquire store.
        origin: The origin's hash.
        tracker: The other tracker.
        entry: The cross-seed's own entry.

    Returns:
        The obligation's id.
    """
    store.cross_seed_pairs.write_outcome(origin, tracker, state="active", at=_NOW - 50, via="search", entry_hash=entry)
    obligation_id = store.seed.add(
        SeedObligation(
            info_hash=entry, source_tracker=tracker, min_seed_time_s=_FLOOR_S, min_ratio=0.0, added_at=_NOW - 50
        )
    )
    store.seed.record_observed(obligation_id, 0.36, 3600, _NOW - 10)
    store.seed.mark_satisfied(obligation_id, _NOW - 10, "ratio")
    return obligation_id


@pytest.mark.parametrize("entry_held", [True, False], ids=["entry-in-the-client", "entry-already-gone"])
def test_a_cut_names_the_obligation_a_stricter_rule_today_still_owes(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path, entry_held: bool
) -> None:
    """Row 960: the cut judges the row under today's economy on both branches, so a looser stamp still ran.

    The entry still in the client goes through ``release_entry``, the one already gone through
    ``release_obligations``. With no economies passed, the written rule reads the stamp met and the cut
    would say nothing was released.
    """
    client = FakeClient(_ORIGIN, _ENTRY) if entry_held else FakeClient(_ORIGIN)
    obligation = _stamped_looser(store, _ORIGIN, "draupnirr", _ENTRY)
    bus, _ = events

    result = _service(client, tmp_path, bus, config=_economy_config()).cut(_CONTROL, _ORIGIN, "draupnirr")

    assert result == Cut(removed=(_ENTRY,) if entry_held else (), released=(_ENTRY,))
    assert _released(store, obligation) == (_NOW, "removedHere", None)


@pytest.mark.parametrize("excluded_before", [False, True])
def test_a_cut_the_client_refuses_leaves_the_exclusion_as_it_was(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path, excluded_before: bool
) -> None:
    """503 ``download.client_unavailable``: the pair still runs, and is excluded only if it was before."""
    client = FakeClient(_ORIGIN, _ENTRY)
    client.refuses = {_ENTRY}
    obligation = _running(store, _ORIGIN, "draupnirr", _ENTRY)
    if excluded_before:
        store.cross_seed_pairs.exclude_pair(_ORIGIN, "draupnirr")
    bus, seen = events

    with pytest.raises(AppUnavailable) as refused:
        _service(client, tmp_path, bus).cut(_CONTROL, _ORIGIN, "draupnirr")

    assert refused.value.code is RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE
    assert _excluded(store, _ORIGIN, "draupnirr") is excluded_before
    assert _pair(store, _ORIGIN, "draupnirr").state == "active"
    assert _released(store, obligation) == (None, None, None)
    assert seen == []


@pytest.mark.parametrize("client", [None, "down"])
def test_a_cut_with_no_client_answering_writes_nothing(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path, client: str | None
) -> None:
    """No client configured, or one that does not list: 503 and no exclusion."""
    held = None
    if client is not None:
        held = FakeClient(_ORIGIN, _ENTRY)
        held.down = True
    _running(store, _ORIGIN, "draupnirr", _ENTRY)

    with pytest.raises(AppUnavailable) as refused:
        _service(held, tmp_path, events[0]).cut(_CONTROL, _ORIGIN, "draupnirr")

    assert refused.value.code is RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE
    assert not _excluded(store, _ORIGIN, "draupnirr")


@pytest.mark.parametrize("tracker", ["draupnirr", "v3x"])
def test_a_pair_that_does_not_run_is_not_cut(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path, tracker: str
) -> None:
    """A stopped pair, and a tracker with no pair at all: 409 ``cross_seed.not_running``, nothing excluded."""
    client = FakeClient(_ORIGIN, _ENTRY)
    _running(store, _ORIGIN, "draupnirr", _ENTRY)
    store.cross_seed_pairs.stop(_ORIGIN, "draupnirr", "removed", _NOW - 5)

    with pytest.raises(AppConflict) as refused:
        _service(client, tmp_path, events[0]).cut(_CONTROL, _ORIGIN, tracker)

    assert refused.value.code is RefusalCode.CROSS_SEED_NOT_RUNNING
    assert not _excluded(store, _ORIGIN, tracker)
    assert client.deletes == []


@pytest.mark.parametrize("gesture", ["cut", "exclude", "undo", "search"])
def test_an_origin_the_client_does_not_hold_is_not_found(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path, gesture: str
) -> None:
    """404 ``download.not_found`` on each gesture."""
    service = _service(FakeClient(_ENTRY), tmp_path, events[0])

    with pytest.raises(DownloadNotFound):
        getattr(service, gesture)(_CONTROL, _ORIGIN, "draupnirr")

    assert not _excluded(store, _ORIGIN, "draupnirr")


@pytest.mark.parametrize("gesture", ["cut", "exclude", "undo", "search"])
def test_an_account_without_trackers_control_is_refused_before_anything_is_read(
    events: tuple[EventBus, list[Event]], tmp_path: Path, gesture: str
) -> None:
    """403 ``right.missing``: neither the client nor the store is opened."""

    def _never() -> None:
        raise AssertionError("read before the authorisation")

    service = CrossSeedService(
        config=Config.model_construct(),
        session=_never,  # type: ignore[arg-type]
        open_store=_never,  # type: ignore[arg-type]
        event_bus=events[0],
        title_ids=AcquireTitleIds,
        pairs=PairsRead(NoTunnels(), _never),  # type: ignore[arg-type]
        switches=_never,  # type: ignore[arg-type]
        runs=None,  # type: ignore[arg-type]
    )

    with pytest.raises(AppForbidden) as refused:
        getattr(service, gesture)(_actor(Right.TRACKERS_VIEW), _ORIGIN, "draupnirr")

    assert refused.value.code is RefusalCode.RIGHT_MISSING


# -- exclude --------------------------------------------------------------------------------------


def test_a_pair_exclusion_leaves_a_running_cross_seed_running(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """With a tracker, only the exclusion is written: the cut is what does both."""
    client = FakeClient(_ORIGIN, _ENTRY)
    _running(store, _ORIGIN, "draupnirr", _ENTRY)

    result = _service(client, tmp_path, events[0]).exclude(_CONTROL, _ORIGIN, "draupnirr")

    assert result == Exclusion(info_hash=_ORIGIN, tracker="draupnirr", excluded=True)
    assert client.deletes == []
    assert _pair(store, _ORIGIN, "draupnirr").state == "active"
    assert _excluded(store, _ORIGIN, "draupnirr")
    assert not _excluded(store, _ORIGIN, "v3x")


def test_a_pair_never_searched_may_be_excluded(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """A configured tracker with no stored pair is a pair « not searched » : it is excluded like another."""
    _service(FakeClient(_ORIGIN), tmp_path, events[0]).exclude(_CONTROL, _ORIGIN, "v3x")

    assert _excluded(store, _ORIGIN, "v3x")


def test_an_exclusion_on_an_unknown_tracker_is_refused(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """A tracker neither configured nor stored: 400 ``request.invalid``, nothing written."""
    with pytest.raises(AppBadRequest) as refused:
        _service(FakeClient(_ORIGIN), tmp_path, events[0]).exclude(_CONTROL, _ORIGIN, "nowhere")

    assert refused.value.code is RefusalCode.REQUEST_INVALID
    assert not _excluded(store, _ORIGIN, "nowhere")


def test_a_title_exclusion_cuts_every_running_pair_and_covers_the_other_seasons(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """Both pairs of the origin are cut; another season is excluded from searches, its running pair goes on."""
    client = FakeClient(_ORIGIN, _ENTRY, _OTHER_ENTRY, _NEXT_SEASON, _NEXT_SEASON_ENTRY)
    _season(store, _ORIGIN, 1)
    _season(store, _NEXT_SEASON, 2)
    _running(store, _ORIGIN, "draupnirr", _ENTRY)
    _running(store, _ORIGIN, "v3x", _OTHER_ENTRY)
    _running(store, _NEXT_SEASON, "draupnirr", _NEXT_SEASON_ENTRY)
    bus, seen = events

    result = _service(client, tmp_path, bus).exclude(_CONTROL, _ORIGIN, None)

    assert result == Exclusion(info_hash=_ORIGIN, tracker=None, excluded=True)
    assert client.deletes == [(_ENTRY, False), (_OTHER_ENTRY, False)]
    assert [_pair(store, _ORIGIN, name).state for name in ("draupnirr", "v3x")] == ["stopped", "stopped"]
    assert all(_excluded(store, _ORIGIN, name) for name in ("c411", "draupnirr", "v3x"))
    assert _excluded(store, _NEXT_SEASON, "v3x")
    assert _pair(store, _NEXT_SEASON, "draupnirr").state == "active"
    assert len([event for event in seen if isinstance(event, TorrentRemoved)]) == 2


@pytest.mark.parametrize("excluded_before", [False, True])
def test_a_title_exclusion_the_client_refuses_before_anything_left_is_as_it_was(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path, excluded_before: bool
) -> None:
    """503: the title is excluded only if it was before, and the refused pair keeps no exclusion of its own."""
    client = FakeClient(_ORIGIN, _ENTRY)
    client.refuses = {_ENTRY}
    _running(store, _ORIGIN, "draupnirr", _ENTRY)
    if excluded_before:
        store.cross_seed_pairs.exclude_title(AcquireTitleIds(store).keys_of(_ORIGIN))

    with pytest.raises(AppUnavailable):
        _service(client, tmp_path, events[0]).exclude(_CONTROL, _ORIGIN, None)

    assert _excluded(store, _ORIGIN, "v3x") is excluded_before
    assert not store.cross_seed_pairs.is_excluded(_ORIGIN, "draupnirr", ())
    assert _pair(store, _ORIGIN, "draupnirr").state == "active"


def test_a_title_exclusion_kept_when_the_client_fails_after_a_cut(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """503, but a pair is already cut: the title stays excluded, so that one is not put back."""
    client = FakeClient(_ORIGIN, _ENTRY, _OTHER_ENTRY)
    client.refuses = {_OTHER_ENTRY}
    _running(store, _ORIGIN, "draupnirr", _ENTRY)
    _running(store, _ORIGIN, "v3x", _OTHER_ENTRY)

    with pytest.raises(AppUnavailable):
        _service(client, tmp_path, events[0]).exclude(_CONTROL, _ORIGIN, None)

    assert _excluded(store, _ORIGIN, "draupnirr")
    assert _pair(store, _ORIGIN, "draupnirr").state == "stopped"
    assert _pair(store, _ORIGIN, "v3x").state == "active"


# -- undo -----------------------------------------------------------------------------------------


def test_an_undo_moves_no_state(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """A cut pair stays stopped once its exclusion is lifted."""
    client = FakeClient(_ORIGIN, _ENTRY)
    _running(store, _ORIGIN, "draupnirr", _ENTRY)
    service = _service(client, tmp_path, events[0])
    service.cut(_CONTROL, _ORIGIN, "draupnirr")
    before = _pair(store, _ORIGIN, "draupnirr")

    result = service.undo(_CONTROL, _ORIGIN, "draupnirr")

    assert result == Exclusion(info_hash=_ORIGIN, tracker="draupnirr", excluded=False)
    assert not _excluded(store, _ORIGIN, "draupnirr")
    assert _pair(store, _ORIGIN, "draupnirr") == before


def test_a_title_undo_lifts_the_title_and_the_pairs_of_the_origin(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """A pair cut before the title was excluded is searchable again too."""
    client = FakeClient(_ORIGIN, _ENTRY)
    _running(store, _ORIGIN, "draupnirr", _ENTRY)
    service = _service(client, tmp_path, events[0])
    service.cut(_CONTROL, _ORIGIN, "draupnirr")
    service.exclude(_CONTROL, _ORIGIN, "v3x")
    service.exclude(_CONTROL, _ORIGIN, None)

    result = service.undo(_CONTROL, _ORIGIN, None)

    assert result == Exclusion(info_hash=_ORIGIN, tracker=None, excluded=False)
    assert not any(_excluded(store, _ORIGIN, name) for name in ("c411", "draupnirr", "v3x"))
    assert _pair(store, _ORIGIN, "draupnirr").state == "stopped"


def test_a_title_undo_asked_from_another_season_lifts_the_title_alone(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """The pair the title's exclusion cut keeps its own exclusion; the title's is gone from both seasons."""
    client = FakeClient(_ORIGIN, _ENTRY, _NEXT_SEASON)
    _season(store, _ORIGIN, 1)
    _season(store, _NEXT_SEASON, 2)
    _running(store, _ORIGIN, "draupnirr", _ENTRY)
    service = _service(client, tmp_path, events[0])
    service.exclude(_CONTROL, _ORIGIN, None)

    service.undo(_CONTROL, _NEXT_SEASON, None)

    assert _excluded(store, _ORIGIN, "draupnirr")
    assert not _excluded(store, _ORIGIN, "v3x")
    assert not _excluded(store, _NEXT_SEASON, "draupnirr")


def test_a_pair_undo_under_an_excluded_title_says_still_excluded(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """The title's exclusion stays, and the answer does not claim otherwise."""
    service = _service(FakeClient(_ORIGIN), tmp_path, events[0])
    service.exclude(_CONTROL, _ORIGIN, None)

    result = service.undo(_CONTROL, _ORIGIN, "draupnirr")

    assert result == Exclusion(info_hash=_ORIGIN, tracker="draupnirr", excluded=True)
    assert _excluded(store, _ORIGIN, "draupnirr")


# -- search ---------------------------------------------------------------------------------------

_FILM = "Film.2020.1080p.BluRay.x264-GROUP"
_TRACKERS = ("c411", "draupnirr", "v3x", "digitalcore")


def _search_config(
    *,
    engine: bool = True,
    max_searches: int = 250,
    switched_off: tuple[str, ...] = (),
    takes_films: tuple[str, ...] = _TRACKERS,
) -> Config:
    """Four trackers on and switched on, the engine on.

    Args:
        engine: The engine's own switch.
        max_searches: The daily quota.
        switched_off: The trackers whose cross-seed switch is off.
        takes_films: The trackers a film is searched on.

    Returns:
        The configuration.
    """
    return Config.model_construct(
        tracker=TrackerConfig(
            providers={
                name: TrackerProviderConfig(enabled=True, cross_seed=name not in switched_off) for name in _TRACKERS
            },
            priority=list(_TRACKERS),
            priority_by_media_type={"movie": list(takes_films)},
        ),
        cross_seed=CrossSeedConfig(enabled=engine, max_searches_per_day=max_searches),
    )


def _film_client(*, progress: float = 1.0) -> FakeClient:
    """Return a client holding the origin, a film.

    Args:
        progress: Its download progress.

    Returns:
        The client.
    """
    client = FakeClient()
    client.items = [TorrentItem(hash=_ORIGIN, name=_FILM, size_bytes=1, progress=progress, state="uploading")]
    return client


def _queued(app_store: AppStore) -> list[tuple[CrossSeedJob, RunTrigger]]:
    """Read what the cross-seed lane holds, oldest ask first."""
    return [(request.cross_seed_job, request.trigger) for request in app_store.runs.queued(Lane.CROSS_SEED)]


def _hand(tracker: str | None) -> tuple[CrossSeedJob, RunTrigger]:
    """Return the request a hand search of the origin queues."""
    return CrossSeedJob(_ORIGIN, tracker, by_hand=True), RunTrigger.WEB


@pytest.fixture
def app_store(tmp_path: Path) -> Iterator[AppStore]:
    """Yield the ``app.db`` the searches are queued in, closed afterwards."""
    held = AppStore(tmp_path / "app.db")
    try:
        yield held
    finally:
        held.close()


def test_a_pair_searched_yesterday_is_accepted(
    store: ConcreteAcquireStore, app_store: AppStore, tmp_path: Path
) -> None:
    """The re-search window is the sweep's alone: a hand search ignores it."""
    store.cross_seed.record_search(_ORIGIN, "v3x")
    service = _service(_film_client(), tmp_path, EventBus(), config=_search_config(), app_store=app_store)

    asked = service.search(_CONTROL, _ORIGIN.upper(), "v3x")

    assert asked == SearchAsked(trackers=("v3x",), starts_at=None)
    assert _queued(app_store) == [_hand("v3x")]


def test_a_pair_asked_twice_is_a_duplicate(app_store: AppStore, tmp_path: Path) -> None:
    """409 ``cross_seed.duplicate``; the one request stays."""
    service = _service(_film_client(), tmp_path, EventBus(), config=_search_config(), app_store=app_store)
    service.search(_CONTROL, _ORIGIN, "v3x")

    with pytest.raises(AppConflict) as refused:
        service.search(_CONTROL, _ORIGIN, "v3x")

    assert refused.value.code is RefusalCode.CROSS_SEED_DUPLICATE
    assert _queued(app_store) == [_hand("v3x")]


def test_a_swipe_asks_the_due_pairs_in_one_search_and_names_them(
    store: ConcreteAcquireStore, app_store: AppStore, tmp_path: Path
) -> None:
    """One request for the active, excluded and due pairs; the due ones named."""
    _running(store, _ORIGIN, "draupnirr", _ENTRY)
    store.cross_seed_pairs.exclude_pair(_ORIGIN, "c411")
    service = _service(_film_client(), tmp_path, EventBus(), config=_search_config(), app_store=app_store)

    asked = service.search(_CONTROL, _ORIGIN, None)

    assert asked == SearchAsked(trackers=("v3x", "digitalcore"), starts_at=None)
    assert _queued(app_store) == [_hand(None)]


def test_a_swipe_asks_only_the_pairs_not_already_asked(app_store: AppStore, tmp_path: Path) -> None:
    """The asked pair is not asked again; with none left, ``cross_seed.duplicate``."""
    service = _service(_film_client(), tmp_path, EventBus(), config=_search_config(), app_store=app_store)
    service.search(_CONTROL, _ORIGIN, "v3x")

    asked = service.search(_CONTROL, _ORIGIN, None)

    assert asked.trackers == ("c411", "draupnirr", "digitalcore")
    assert _queued(app_store) == [_hand("v3x"), _hand("c411"), _hand("draupnirr"), _hand("digitalcore")]
    with pytest.raises(AppConflict) as refused:
        service.search(_CONTROL, _ORIGIN, None)
    assert refused.value.code is RefusalCode.CROSS_SEED_DUPLICATE
    assert len(_queued(app_store)) == 4


def test_a_swipe_takes_the_search_the_sweep_queued(app_store: AppStore, tmp_path: Path) -> None:
    """The sweep's queued request becomes the hand's: no second search."""
    RunService(store=app_store, data_dir=tmp_path).ask_cross_seed(
        _CONTROL, CrossSeedJob(_ORIGIN, None, by_hand=False), trigger=RunTrigger.SCHEDULE
    )
    service = _service(_film_client(), tmp_path, EventBus(), config=_search_config(), app_store=app_store)

    service.search(_CONTROL, _ORIGIN, None)

    assert _queued(app_store) == [_hand(None)]


def test_a_spent_quota_dates_the_start_at_the_next_local_midnight(
    store: ConcreteAcquireStore, app_store: AppStore, tmp_path: Path
) -> None:
    """Queued all the same, starting when the day's quota opens again."""
    now = time.time()
    store.cross_seed.claim_search(1, 5, now)
    service = _service(
        _film_client(), tmp_path, EventBus(), config=_search_config(max_searches=1), app_store=app_store, now=now
    )

    asked = service.search(_CONTROL, _ORIGIN, "v3x")

    midnight = datetime.combine(date.fromtimestamp(now) + timedelta(days=1), datetime.min.time())
    assert asked == SearchAsked(trackers=("v3x",), starts_at=midnight.timestamp())
    assert _queued(app_store) == [_hand("v3x")]


def _exclude_pair(store: ConcreteAcquireStore) -> None:
    """Exclude the origin on ``v3x``."""
    store.cross_seed_pairs.exclude_pair(_ORIGIN, "v3x")


def _exclude_title(store: ConcreteAcquireStore) -> None:
    """Exclude the origin's title."""
    _season(store, _ORIGIN, 1)
    store.cross_seed_pairs.exclude_title(AcquireTitleIds(store).keys_of(_ORIGIN))


def _run(store: ConcreteAcquireStore) -> None:
    """Make the origin's cross-seed on ``v3x`` run."""
    _running(store, _ORIGIN, "v3x", _ENTRY)


def _hold_off(store: ConcreteAcquireStore) -> None:
    """Switch ``v3x`` off for a failure."""
    store.tracker_health.disable("v3x", "unreachable", "down", _NOW)


@pytest.mark.parametrize("tracker", ["v3x", None])
@pytest.mark.parametrize(
    ("client", "config", "code"),
    [
        (_film_client(), _search_config(engine=False), RefusalCode.CROSS_SEED_ENGINE_OFF),
        (_film_client(progress=0.5), _search_config(), RefusalCode.CROSS_SEED_NOT_SEARCHABLE),
    ],
    ids=["engine-off", "origin-incomplete"],
)
def test_a_search_the_origin_or_engine_forbids_queues_nothing(
    client: FakeClient, config: Config, code: RefusalCode, tracker: str | None, app_store: AppStore, tmp_path: Path
) -> None:
    """The engine off or the origin incomplete: refused with its code."""
    service = _service(client, tmp_path, EventBus(), config=config, app_store=app_store)

    with pytest.raises(AppConflict) as refused:
        service.search(_CONTROL, _ORIGIN, tracker)

    assert refused.value.code is code
    assert _queued(app_store) == []


@pytest.mark.parametrize(
    ("seed", "config"),
    [
        (_exclude_pair, _search_config()),
        (_exclude_title, _search_config()),
        (_run, _search_config()),
        (_hold_off, _search_config()),
        (None, _search_config(switched_off=("v3x",))),
        (None, _search_config(takes_films=("c411",))),
    ],
    ids=["pair-excluded", "title-excluded", "active", "held-off", "switched-off", "takes-no-film"],
)
def test_a_pair_that_is_not_searchable_queues_nothing(
    seed: Callable[[ConcreteAcquireStore], None] | None,
    config: Config,
    store: ConcreteAcquireStore,
    app_store: AppStore,
    tmp_path: Path,
) -> None:
    """409 ``cross_seed.not_searchable`` on each reason."""
    if seed is not None:
        seed(store)
    service = _service(_film_client(), tmp_path, EventBus(), config=config, app_store=app_store)

    with pytest.raises(AppConflict) as refused:
        service.search(_CONTROL, _ORIGIN, "v3x")

    assert refused.value.code is RefusalCode.CROSS_SEED_NOT_SEARCHABLE
    assert _queued(app_store) == []


def _draft(store: ConcreteAcquireStore, *, missing: bool) -> None:
    """Keep the origin as a draft on ``v3x``, still listed there or not."""
    rows = store.publications
    assert rows.prepare(_ORIGIN, "v3x", title=_FILM, sheet_digest="digest", asked_by="account", at=_NOW, act="draft")
    assert rows.built(_ORIGIN, "v3x", _ENTRY)
    assert rows.claim_sending(_ORIGIN, "v3x", _NOW)
    assert rows.drafted(_ORIGIN, "v3x", draft_id="d1")
    if missing:
        assert rows.draft_missing(_ORIGIN, "v3x", _NOW)


@pytest.mark.parametrize("missing", [False, True], ids=["draft", "draft-missing"])
def test_a_drafted_pair_is_not_searchable(
    missing: bool, store: ConcreteAcquireStore, app_store: AppStore, tmp_path: Path
) -> None:
    """K7 DESIGN § 2.13: named, it is refused; a swipe asks the others and not it."""
    _draft(store, missing=missing)
    service = _service(_film_client(), tmp_path, EventBus(), config=_search_config(), app_store=app_store)

    with pytest.raises(AppConflict) as refused:
        service.search(_CONTROL, _ORIGIN, "v3x")
    assert refused.value.code is RefusalCode.CROSS_SEED_NOT_SEARCHABLE
    assert _queued(app_store) == []

    asked = service.search(_CONTROL, _ORIGIN, None)

    assert asked.trackers == ("c411", "draupnirr", "digitalcore")
    assert _queued(app_store) == [_hand(None)]


def test_a_swipe_with_no_due_pair_is_not_searchable(
    store: ConcreteAcquireStore, app_store: AppStore, tmp_path: Path
) -> None:
    """Every pair excluded: ``cross_seed.not_searchable``, not a duplicate."""
    for name in _TRACKERS:
        store.cross_seed_pairs.exclude_pair(_ORIGIN, name)
    service = _service(_film_client(), tmp_path, EventBus(), config=_search_config(), app_store=app_store)

    with pytest.raises(AppConflict) as refused:
        service.search(_CONTROL, _ORIGIN, None)

    assert refused.value.code is RefusalCode.CROSS_SEED_NOT_SEARCHABLE
    assert _queued(app_store) == []


def test_a_search_on_a_cross_seeds_own_entry_is_not_found(
    store: ConcreteAcquireStore, app_store: AppStore, tmp_path: Path
) -> None:
    """A cross-seed's own entry is no origin, nor is a hash the client lacks."""
    _running(store, _ORIGIN, "v3x", _ENTRY)
    service = _service(FakeClient(_ORIGIN, _ENTRY), tmp_path, EventBus(), config=_search_config(), app_store=app_store)

    for info_hash in (_ENTRY, _OTHER_ENTRY):
        with pytest.raises(DownloadNotFound):
            service.search(_CONTROL, info_hash, None)
    assert _queued(app_store) == []


@pytest.mark.parametrize("gesture", ["exclude", "undo"])
@pytest.mark.parametrize("tracker", ["draupnirr", None])
def test_an_exclusion_or_its_undo_on_a_cross_seeds_own_entry_is_not_found(
    store: ConcreteAcquireStore, tmp_path: Path, gesture: str, tracker: str | None
) -> None:
    """A cross-seed's own entry is no origin: 404, as for a search, and nothing is written."""
    _running(store, _ORIGIN, "v3x", _ENTRY)
    store.cross_seed_pairs.exclude_pair(_ENTRY, "c411")
    service = _service(FakeClient(_ORIGIN, _ENTRY), tmp_path, EventBus())

    with pytest.raises(DownloadNotFound):
        getattr(service, gesture)(_CONTROL, _ENTRY, tracker)

    assert not store.cross_seed_pairs.is_excluded(_ENTRY, "draupnirr", AcquireTitleIds(store).keys_of(_ENTRY))
    assert store.cross_seed_pairs.is_excluded(_ENTRY, "c411", ())


def test_a_search_on_an_unknown_tracker_is_refused(app_store: AppStore, tmp_path: Path) -> None:
    """400 ``request.invalid``, as an exclusion on an unknown tracker."""
    service = _service(_film_client(), tmp_path, EventBus(), config=_search_config(), app_store=app_store)

    with pytest.raises(AppBadRequest) as refused:
        service.search(_CONTROL, _ORIGIN, "nowhere")

    assert refused.value.code is RefusalCode.REQUEST_INVALID
    assert _queued(app_store) == []


def test_a_search_with_no_client_answering_queues_nothing(app_store: AppStore, tmp_path: Path) -> None:
    """503 ``download.client_unavailable``."""
    client = _film_client()
    client.down = True
    service = _service(client, tmp_path, EventBus(), config=_search_config(), app_store=app_store)

    with pytest.raises(AppUnavailable) as refused:
        service.search(_CONTROL, _ORIGIN, None)

    assert refused.value.code is RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE
    assert _queued(app_store) == []


@pytest.mark.parametrize(
    ("live", "code"),
    [
        (_search_config(engine=False), RefusalCode.CROSS_SEED_ENGINE_OFF),
        (_search_config(switched_off=("v3x",)), RefusalCode.CROSS_SEED_NOT_SEARCHABLE),
    ],
    ids=["engine-switched-off-since-boot", "tracker-switched-off-since-boot"],
)
def test_a_search_is_judged_on_the_switches_as_they_are_now(
    live: Config, code: RefusalCode, app_store: AppStore, tmp_path: Path
) -> None:
    """A switch turned off since the web booted refuses the search, and nothing is queued."""
    service = _service(
        _film_client(), tmp_path, EventBus(), config=_search_config(), switches=live, app_store=app_store
    )

    with pytest.raises(AppConflict) as refused:
        service.search(_CONTROL, _ORIGIN, "v3x")

    assert refused.value.code is code
    assert _queued(app_store) == []


# -- what the gestures publish ---------------------------------------------------------------------


def _published() -> tuple[EventBus, list[tuple[str, str | None]]]:
    """Return a bus and the (origin, tracker) of every exclusion change it carries."""
    bus = EventBus()
    seen: list[tuple[str, str | None]] = []
    bus.subscribe(CrossSeedExclusionChanged, lambda event: seen.append((event.info_hash, event.tracker)))
    return bus, seen


def test_every_accepted_write_of_an_exclusion_is_published(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """An exclusion, a title's, both undos: another open screen reads them again."""
    bus, seen = _published()
    service = _service(FakeClient(_ORIGIN), tmp_path, bus)

    service.exclude(_CONTROL, _ORIGIN.upper(), "v3x")
    service.undo(_CONTROL, _ORIGIN, "v3x")
    service.exclude(_CONTROL, _ORIGIN, None)
    service.undo(_CONTROL, _ORIGIN, None)

    assert seen == [(_ORIGIN, "v3x"), (_ORIGIN, "v3x"), (_ORIGIN, None), (_ORIGIN, None)]


def test_a_cut_of_an_entry_already_gone_is_published(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """No ``TorrentRemoved`` says it, yet the pair is stopped and excluded."""
    _running(store, _ORIGIN, "v3x", _ENTRY)
    bus, seen = _published()

    _service(FakeClient(_ORIGIN), tmp_path, bus).cut(_CONTROL, _ORIGIN, "v3x")

    assert seen == [(_ORIGIN, "v3x")]


def test_a_refused_gesture_publishes_nothing(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A cut the client refuses, and a title put back as it was, changed nothing."""
    _running(store, _ORIGIN, "v3x", _ENTRY)
    client = FakeClient(_ORIGIN, _ENTRY)
    client.refuses.add(_ENTRY)
    bus, seen = _published()
    service = _service(client, tmp_path, bus)

    for refused in (
        lambda: service.cut(_CONTROL, _ORIGIN, "v3x"),
        lambda: service.exclude(_CONTROL, _ORIGIN, None),
    ):
        with pytest.raises(AppUnavailable):
            refused()
    with pytest.raises(AppBadRequest):
        service.exclude(_CONTROL, _ORIGIN, "nowhere")

    assert seen == []


def test_a_title_kept_after_a_failed_cut_is_published(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """One cross-seed left before the client failed: the title stays excluded, and it is said."""
    _running(store, _ORIGIN, "draupnirr", _ENTRY)
    _running(store, _ORIGIN, "v3x", _OTHER_ENTRY)
    client = FakeClient(_ORIGIN, _ENTRY, _OTHER_ENTRY)
    client.refuses.add(_OTHER_ENTRY)
    bus, seen = _published()

    with pytest.raises(AppUnavailable):
        _service(client, tmp_path, bus).exclude(_CONTROL, _ORIGIN, None)

    assert seen == [(_ORIGIN, None)]


# -- a switch turned off with its running pairs: what still owes its seeding stays -----------------------------

_SAVER = _actor(Right.CONFIGURATION_WRITE)


def _ruled_config() -> Config:
    """Return a configuration where ``c411`` declares its seeding rules and ``draupnirr`` declares none."""
    economy = TrackerEconomyConfig(target_ratio=1.0, min_seed_time=_FLOOR_S)
    return Config.model_construct(
        tracker=TrackerConfig(
            providers={
                "c411": TrackerProviderConfig(enabled=True, economy=economy),
                "draupnirr": TrackerProviderConfig(enabled=True),
            }
        )
    )


@pytest.mark.parametrize("tracker", ["c411", "draupnirr"], ids=["owed", "rules-unwritten"])
def test_a_switch_turned_off_keeps_seeding_an_entry_that_owes_or_whose_rules_are_unknown(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path, tracker: str
) -> None:
    """The cross-seed still owes its seeding, or nothing says what it owes: it is kept, and said."""
    client = FakeClient(_ORIGIN, _ENTRY)
    obligation = _running(store, _ORIGIN, tracker, _ENTRY)
    bus, seen = events

    kept = _service(client, tmp_path, bus, config=_ruled_config()).stop_switched_off(_SAVER, [tracker])

    assert client.deletes == []
    assert _released(store, obligation) == (None, None, None)
    assert _pair(store, _ORIGIN, tracker).state == "active"
    assert seen == []
    assert kept == (KeptSeeding(owed=(_ENTRY,)) if tracker == "c411" else KeptSeeding(unknown=(_ENTRY,)))


def test_a_switch_turned_off_removes_an_entry_whose_obligation_is_met(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path
) -> None:
    """Nothing is owed any more: the entry leaves without its files, and its pair stops ``switch``."""
    client = FakeClient(_ORIGIN, _ENTRY)
    obligation = _running(store, _ORIGIN, "c411", _ENTRY)
    store.seed.mark_satisfied(obligation, _NOW - 10, "seedTime")
    bus, _seen = events

    kept = _service(client, tmp_path, bus, config=_ruled_config()).stop_switched_off(_SAVER, ["c411"])

    assert kept == KeptSeeding()
    assert client.deletes == [(_ENTRY, False)]
    assert _released(store, obligation) == (_NOW, "removedHere", None)
    assert _pair(store, _ORIGIN, "c411").stop_cause == "switch"


@pytest.mark.parametrize("breached", [False, True], ids=["open", "stamped-broken"])
def test_a_switch_turned_off_removes_a_cross_seed_entry_which_owes_nothing(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path, breached: bool
) -> None:
    """A row naming its origin keeps nothing seeding (ruling 2027-01-01), rules written or not."""
    client = FakeClient(_ORIGIN, _ENTRY)
    obligation = _running(store, _ORIGIN, "draupnirr", _ENTRY)
    store.seed._conn.execute("UPDATE seed_obligation SET cross_seed_of = ? WHERE id = ?", (_ORIGIN, obligation))
    if breached:
        store.seed.mark_breached(obligation, 5)
    bus, _seen = events

    kept = _service(client, tmp_path, bus, config=_ruled_config()).stop_switched_off(_SAVER, ["draupnirr"])

    assert kept == KeptSeeding()
    assert client.deletes == [(_ENTRY, False)]
