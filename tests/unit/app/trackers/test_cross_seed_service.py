"""K6 P12 — the cross-seed's gestures: cut, exclude, undo (DESIGN § 2.8).

Fake client, real acquire store over a tmp ``acquire.db``, a real event bus. Each call of the service
opens its own store on the file, as the composition does; the ``store`` fixture reads what it left.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path

import pytest

from personalscraper.acquire.domain import CrossSeedPair, SeedObligation, WantedItem
from personalscraper.acquire.events import SeedObligationReleased, TorrentRemoved
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppBadRequest, AppConflict, AppForbidden, AppUnavailable, RefusalCode
from personalscraper.app.trackers.cross_seed import CrossSeedService, Cut, Exclusion
from personalscraper.app.trackers.removal import DownloadNotFound
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef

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


def _service(client: FakeClient | None, tmp_path: Path, bus: EventBus) -> CrossSeedService:
    """Build the service over the fakes, with the trackers ``c411``, ``draupnirr`` and ``v3x``.

    Args:
        client: The fake client; ``None`` is a configuration with no download client.
        tmp_path: Where ``acquire.db`` sits.
        bus: The event bus.

    Returns:
        The service, its clock fixed.
    """
    config = Config.model_construct(
        tracker=TrackerConfig(
            providers={name: TrackerProviderConfig(enabled=True) for name in ("c411", "draupnirr", "v3x")}
        )
    )
    return CrossSeedService(
        config=config,
        session=lambda: nullcontext(client),
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
        event_bus=bus,
        title_ids=AcquireTitleIds,
        clock=lambda: _NOW,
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


@pytest.mark.parametrize("gesture", ["cut", "exclude", "undo"])
def test_an_origin_the_client_does_not_hold_is_not_found(
    store: ConcreteAcquireStore, events: tuple[EventBus, list[Event]], tmp_path: Path, gesture: str
) -> None:
    """404 ``download.not_found`` on each gesture."""
    service = _service(FakeClient(_ENTRY), tmp_path, events[0])

    with pytest.raises(DownloadNotFound):
        getattr(service, gesture)(_CONTROL, _ORIGIN, "draupnirr")

    assert not _excluded(store, _ORIGIN, "draupnirr")


@pytest.mark.parametrize("gesture", ["cut", "exclude", "undo"])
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
