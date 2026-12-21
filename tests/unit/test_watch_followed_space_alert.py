"""A followed episode deferred on ``insufficient_space`` tells the operator, once.

On develop the operator's channel is the push relay (Telegram is gone): the watcher puts a
``DiskFullWarning`` of the staging disk on the bus, pushed as ``system.disk_full``.

Prod incident 2026-12-18 → 12-20: the staging SSD held 31 GiB free against a 20 GiB
minimum, so every completed followed episode (Loups garous, Nocturne, Dexter) waited
5.5 to 10.7 hours in the watcher's deferral list. The only trace was one
``watcher_deferred_changed`` log line: no alert reached the operator.
"""

from __future__ import annotations

from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import pytest

import personalscraper.app.supervisor.watching as watch_module
from personalscraper.acquire._provenance_store import ProvenanceRow
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.watching import _alert_followed_space_deferrals
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import volume_name
from personalscraper.i18n import Language
from personalscraper.indexer.events import DiskFullWarning
from personalscraper.push.dispatch import DispatchReport
from tests.conftest import LoggedEvents

_GIB = 1024**3
_DiskUsage = namedtuple("_DiskUsage", "total used free")

FOLLOWED_HASH = "9a7768ead1e5" + "0" * 28
GAME_HASH = "b2cb42338157" + "0" * 28
RATIO_HASH = "d39db4e9654e" + "0" * 28
SECOND_FOLLOWED_HASH = "c4d5e6f7a8b9" + "0" * 28
_STAGING = Path("/staging/001-INGEST")


def _row(info_hash: str) -> ProvenanceRow:
    """The provenance row of a follow-driven episode grab (S03E04 of a followed show)."""
    return ProvenanceRow(
        info_hash=info_hash,
        followed_id=74,
        media_ref=MediaRef(tvdb_id=454234),
        kind="episode",
        ingest_path=None,
        current_path=None,
        scraped_ref=None,
        dispatch_path=None,
        grabbed_at=1_766_000_000,
        ingested_at=None,
        scraped_at=None,
        dispatched_at=None,
        status="grabbed",
        season=3,
        episode=4,
        release_name="Loups.garous.S03E04.MULTi.1080p.WEB.H265-GRP",
    )


class _Provenance:
    """``staging_provenance`` stub: only the followed hash has a row (a game has none)."""

    def by_hash(self, info_hash: str) -> ProvenanceRow | None:
        """Return the followed episode's row, or ``None`` for any other torrent."""
        return _row(info_hash) if info_hash in (FOLLOWED_HASH, SECOND_FOLLOWED_HASH) else None


class _Bus:
    """Records every event the watcher puts on the bus; raises when told to."""

    def __init__(self, *, broken: bool = False) -> None:
        self.emitted: list[Event] = []
        self._broken = broken

    def emit(self, event: Event) -> None:
        """Record the event, or fail as a faulty subscriber would."""
        self.emitted.append(event)
        if self._broken:
            raise RuntimeError("a subscriber broke")


class _Client:
    """Torrent client stub: the followed episode weighs 15 GiB."""

    def get_by_hashes(self, hashes: set[str]) -> list[SimpleNamespace]:
        """Return the torrent with its size, as the client reports it."""
        return [SimpleNamespace(hash=h, size_bytes=15 * _GIB) for h in hashes]


@pytest.fixture
def staging_31_gib_free(monkeypatch: pytest.MonkeyPatch) -> None:
    """The staging disk holds 31 GiB free (prod, 2026-12-18)."""
    monkeypatch.setattr(watch_module.shutil, "disk_usage", lambda _path: _DiskUsage(931 * _GIB, 900 * _GIB, 31 * _GIB))


def _alert(deferred: dict[str, str], bus: _Bus | EventBus, alerted: set[str]) -> None:
    """Run one cycle's alert pass with the prod figures (31 GiB free, 20 GiB minimum)."""
    _alert_followed_space_deferrals(
        deferred,
        store=SimpleNamespace(provenance=_Provenance()),  # type: ignore[arg-type]
        event_bus=bus,  # type: ignore[arg-type]
        torrent_client=_Client(),  # type: ignore[arg-type]
        ingest_dir=_STAGING,
        config=SimpleNamespace(thresholds=SimpleNamespace(min_free_space_staging_gb=20)),  # type: ignore[arg-type]
        alerted=alerted,
    )


@pytest.mark.usefixtures("staging_31_gib_free")
class TestFollowedSpaceAlert:
    """The operator is told once per followed torrent deferred for space."""

    def test_followed_episode_deferred_on_space_puts_the_staging_disk_on_the_bus(self) -> None:
        """The warning carries the real predicate: the floor is the size PLUS the minimum, above the free space.

        Prod's 31 GiB free is ABOVE the 20 GiB minimum; the 15 GiB torrent is what makes the
        deferral right (15 + 20 = 35 needed, 4 short).
        """
        bus = _Bus()
        _alert({FOLLOWED_HASH: "insufficient_space"}, bus, set())

        [warning] = bus.emitted
        assert isinstance(warning, DiskFullWarning)
        assert (warning.disk_path, warning.free_bytes, warning.threshold_bytes) == (_STAGING, 31 * _GIB, 35 * _GIB)

    def test_the_followed_item_and_the_figures_are_in_the_log_line(self, logged_events: LoggedEvents) -> None:
        """The push names the disk only: the release, the item, the size and the space are logged."""
        with logged_events() as logs:
            _alert({FOLLOWED_HASH: "insufficient_space"}, _Bus(), set())

        entry = next(e for e in logs if e["event"] == "watcher_followed_deferred_space")
        assert entry["release"] == "Loups.garous.S03E04.MULTi.1080p.WEB.H265-GRP"
        assert entry["item"] == "S03E04"
        assert (entry["size_gib"], entry["free_gib"], entry["min_free_gib"], entry["needed_gib"]) == (
            15.0,
            31.0,
            20,
            35.0,
        )

    def test_one_alert_per_torrent_across_cycles(self) -> None:
        """The watcher polls every cycle: the same torrent is announced once."""
        bus = _Bus()
        alerted: set[str] = set()
        for _cycle in range(3):
            _alert({FOLLOWED_HASH: "insufficient_space"}, bus, alerted)

        assert len(bus.emitted) == 1

    def test_a_torrent_outside_the_follows_stays_silent(self) -> None:
        """A game with no provenance row (the 17 GB torrents on prod) is not the operator's follow."""
        bus = _Bus()
        _alert({GAME_HASH: "insufficient_space"}, bus, set())

        assert bus.emitted == []

    def test_another_deferral_reason_stays_silent(self) -> None:
        """A followed torrent waiting on its ratio is not a space problem."""
        bus = _Bus()
        _alert({FOLLOWED_HASH: "ratio_below_threshold"}, bus, set())

        assert bus.emitted == []

    def test_a_faulty_subscriber_is_not_retried_every_cycle(self) -> None:
        """One attempt per torrent: a fault on the bus never blocks the poll loop cycle after cycle."""
        bus = _Bus(broken=True)
        alerted: set[str] = set()
        _alert({FOLLOWED_HASH: "insufficient_space"}, bus, alerted)
        _alert({FOLLOWED_HASH: "insufficient_space"}, bus, alerted)

        assert len(bus.emitted) == 1


def test_an_unreadable_staging_space_is_logged_and_the_next_row_is_still_read(
    monkeypatch: pytest.MonkeyPatch, logged_events: LoggedEvents
) -> None:
    """The first read of the disk fails: its line says so, nothing is emitted for it, the next row goes on."""
    reads: list[Path] = []

    def disk_usage(path: Path) -> _DiskUsage:
        reads.append(path)
        if len(reads) == 1:
            raise OSError("staging unreachable")
        return _DiskUsage(931 * _GIB, 900 * _GIB, 31 * _GIB)

    monkeypatch.setattr(watch_module.shutil, "disk_usage", disk_usage)
    bus = _Bus()
    alerted: set[str] = set()

    with logged_events() as logs:
        _alert({FOLLOWED_HASH: "insufficient_space", SECOND_FOLLOWED_HASH: "insufficient_space"}, bus, alerted)

    lines = [e for e in logs if e["event"] == "watcher_followed_deferred_space"]
    assert [e["free_gib"] for e in lines] == [None, 31.0]
    assert [e["info_hash"] for e in lines] == [FOLLOWED_HASH[:12], SECOND_FOLLOWED_HASH[:12]]
    # Only the readable row reaches the bus; the unreadable one is not retried on the next pass.
    assert [(w.free_bytes, w.threshold_bytes) for w in bus.emitted if isinstance(w, DiskFullWarning)] == [
        (31 * _GIB, 35 * _GIB)
    ]
    assert alerted == {FOLLOWED_HASH, SECOND_FOLLOWED_HASH}


class _Push:
    """The push channel's fake: records each fan-out."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, PushMessage]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out; one device took it."""
        self.sent.append((account_id, message))
        return DispatchReport(delivered=1)


@pytest.mark.usefixtures("staging_31_gib_free")
def test_the_alert_reaches_the_operators_push_with_the_default_preferences(tmp_path: Path) -> None:
    """The watcher's warning is pushed as ``system.disk_full`` to a ``system.view`` holder who set nothing.

    This is the channel the operator receives on develop, where Telegram no longer exists: the real relay
    listens on the bus, the real accounts and preferences answer, and no switch was ever touched.
    """
    store = AppStore(tmp_path / "app.db")
    try:
        store.roles.insert_role(
            Role(
                id=RoleId("role-operator"),
                name="operator",
                kind=RoleKind.ORDINARY,
                rights=frozenset({Right.SYSTEM_VIEW}),
            ),
            now=1.0,
        )
        store.accounts.insert_account(
            Account(
                id="account-operator",
                name="operator",
                email="operator@example.org",
                avatar="",
                role_id="role-operator",
                password_hash=None,
                created_at=1.0,
                updated_at=1.0,
                language=Language.EN,
            )
        )
        push = _Push()
        bus = EventBus()
        PushRelay(AppStoreAccounts(store), AppStoreSwitches(store), push, defer=lambda send: send()).subscribe(bus)

        _alert({FOLLOWED_HASH: "insufficient_space"}, bus, set())

        assert [(account, m.code, m.link) for account, m in push.sent] == [
            ("account-operator", "system.disk_full", "/system")
        ]
        assert dict(push.sent[0][1].params) == {"disk": volume_name(_STAGING)}
    finally:
        store.close()
