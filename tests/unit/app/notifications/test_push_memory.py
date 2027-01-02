"""One outage is one push, whatever the process, and a disk's outage is said under the disk's name.

Each « process » here is what a one-shot command does: attach a relay to a bus of its own, let the bus carry the
breaker's event, close the relay.
"""

from __future__ import annotations

from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.notifications import push_events, wiring
from personalscraper.app.store.store import build_app_store
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.models.config import Config
from personalscraper.core.circuit import CircuitBreakerClosed, CircuitBreakerOpened
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.i18n import Language
from personalscraper.indexer import migrations
from personalscraper.indexer.db import apply_migrations, open_db
from personalscraper.indexer.repos import disk_repo
from personalscraper.indexer.schema import DiskRow
from personalscraper.push.dispatch import DispatchReport


class _Channel:
    """Records the service of each push asked.

    Attributes:
        asked: One service per call.
        report: What the channel answers.
    """

    def __init__(self) -> None:
        """Start with nothing asked, every push delivered."""
        self.asked: list[object] = []
        self.report = DispatchReport(delivered=1)

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the push.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            :attr:`report`.
        """
        self.asked.append(message.params["service"])
        return self.report


@pytest.fixture
def channel(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> _Channel:
    """Give the environment one Admin account, and a fake channel where every relay takes its own.

    Args:
        test_config: The synthetic configuration.
        monkeypatch: To replace the channel.

    Returns:
        The fake.
    """
    store = build_app_store(test_config)
    store.accounts.insert_account(
        Account(
            id="account-admin",
            name="admin",
            email="admin@example.org",
            avatar="",
            role_id=SYSTEM_ROLE_ID,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.FR,
        )
    )
    store.close()
    fake = _Channel()
    monkeypatch.setattr(wiring, "push_channel_of", lambda store, service_account_file, memory: fake)
    return fake


def _opened(breaker: str = "tmdb") -> CircuitBreakerOpened:
    """A service's breaker tripping.

    Args:
        breaker: The service.

    Returns:
        The event.
    """
    return CircuitBreakerOpened(
        breaker=breaker, failure_count=5, last_error_class="ApiError", last_error_message="HTTP 503"
    )


def _process(config: Config, *events: Event) -> None:
    """Live one short process: a bus, its relay, the events, the close.

    Each event finds the push of the one before settled, as a breaker's second trip does a cooldown later: a trip
    that lands while the first push is still leaving is the same outage, and asks nothing.

    Args:
        config: The environment's configuration.
        *events: What the process's bus carries.
    """
    bus = EventBus()
    relay = wiring.attach_push_relay(config, SimpleNamespace(fcm_service_account_file=""), bus)  # type: ignore[arg-type]
    for event in events:
        bus.emit(event)
        listening = push_events._LISTENING[bus]()
        assert listening is not None
        listening._executor.submit(lambda: None).result(timeout=10)
    relay.close()


def test_one_outage_is_pushed_once_across_processes_until_the_breaker_closes(
    test_config: Config, channel: _Channel
) -> None:
    """The next processes that trip say nothing more of the same service; a closing breaker re-arms it."""
    _process(test_config, _opened())
    _process(test_config, _opened())
    _process(test_config, _opened("tvdb"))
    assert channel.asked == ["tmdb", "tvdb"]

    _process(test_config, CircuitBreakerClosed(breaker="tmdb"))
    _process(test_config, _opened())

    assert channel.asked == ["tmdb", "tvdb", "tmdb"]


def test_a_service_still_down_is_pushed_again_after_six_hours(
    test_config: Config, channel: _Channel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At most one push every six hours of the same service."""
    ahead = timedelta()

    class _Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            return datetime.now(tz) + ahead

    monkeypatch.setattr("personalscraper.core.json_ttl_cache.datetime", _Clock)
    _process(test_config, _opened())
    ahead = timedelta(hours=5, minutes=59)
    _process(test_config, _opened())
    assert channel.asked == ["tmdb"]

    ahead = timedelta(hours=6, minutes=1)
    _process(test_config, _opened())

    assert channel.asked == ["tmdb", "tmdb"]


def test_a_push_that_failed_is_not_remembered(test_config: Config, channel: _Channel) -> None:
    """Nothing was delivered: the next trip asks again, in the same process or another."""
    channel.report = DispatchReport(failed=1)

    _process(test_config, _opened(), _opened())
    _process(test_config, _opened())

    assert channel.asked == ["tmdb", "tmdb", "tmdb"]


def test_a_memory_that_cannot_be_read_or_written_never_blocks_a_push(test_config: Config, channel: _Channel) -> None:
    """A folder where the memory's file should be: each process pushes."""
    store_path(test_config.paths.data_dir, StoreName.APP).with_suffix(".pushed.json").mkdir(parents=True)

    _process(test_config, _opened())
    _process(test_config, _opened())

    assert channel.asked == ["tmdb", "tmdb"]


def _index_disk(config: Config, uuid: str, label: str) -> None:
    """Register a disk in the environment's index, as the scan's bootstrap does.

    Args:
        config: The environment's configuration.
        uuid: The volume UUID.
        label: The configured disk's id.
    """
    db_path = config.indexer.db_path
    assert db_path is not None
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = open_db(db_path, event_bus=EventBus())
    apply_migrations(conn, Path(migrations.__file__).parent)
    row = DiskRow(
        id=0,
        uuid=uuid,
        label=label,
        mount_path="/Volumes/Gone/medias",
        last_seen_at=1,
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )
    disk_repo.insert(conn, row)
    conn.commit()
    conn.close()


def test_a_disks_outage_names_the_disk_never_its_uuid(
    test_config: Config, channel: _Channel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The configured disk's id while its volume is gone, the volume's name while mounted, else a neutral word."""
    volume = tmp_path / "Medias1"
    (volume / "medias").mkdir(parents=True)
    gone, here = test_config.disks[0], test_config.disks[1].model_copy(update={"path": volume / "medias"})
    config = test_config.model_copy(update={"disks": [gone, here]})
    monkeypatch.setattr("personalscraper.core.sqlite._fs_probe._is_mount_root", lambda path: path == str(volume))
    _index_disk(config, "DD3EFCF2-0001", gone.id)
    _index_disk(config, "047C6596-0002", here.id)

    _process(config, _opened("disk:DD3EFCF2-0001"))
    _process(config, _opened("disk:047C6596-0002"))
    _process(config, _opened("disk:FFFFFFFF-0003"))

    assert channel.asked == [gone.id, "Medias1", "Un disque"]
