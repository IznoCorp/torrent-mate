"""The processes' push wiring: the real channel from the setting, the relay on the process's bus."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
import redis

from personalscraper.acquire.events import SeedObligationReleased, TrackerDisabled
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.events import PlexSessionOpened
from personalscraper.app.accounts.model import Account
from personalscraper.app.accounts.system_notice import BOOT_REFUSED_CODE
from personalscraper.app.composition import build_app_services
from personalscraper.app.notifications import wiring
from personalscraper.app.notifications.push_memory import push_memory_of
from personalscraper.app.store.store import AppStore, build_app_store
from personalscraper.commands import supervise as supervise_command
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.i18n import Language
from personalscraper.indexer.db import ensure_library_schema
from personalscraper.push.dispatch import DispatchReport, UnconfiguredPush

_EVENT = TrackerDisabled(tracker="v3x", reason="unreachable", since=5)


class _Push:
    """Records each fan-out.

    Attributes:
        sent: ``(account_id, message)`` per call.
        built_with: The service-account setting each build was given.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []
        self.built_with: list[str] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            An empty report.
        """
        self.sent.append((account_id, message))
        return DispatchReport()


@pytest.fixture
def push(monkeypatch: pytest.MonkeyPatch) -> _Push:
    """Put a fake channel where the real one is built.

    Args:
        monkeypatch: To replace the builder.

    Returns:
        The fake.
    """
    fake = _Push()

    def _build(subscriptions: object, service_account_file: str) -> _Push:
        fake.built_with.append(service_account_file)
        return fake

    monkeypatch.setattr(wiring, "build_push_channel", _build)
    return fake


def _settings(**values: Any) -> Settings:
    """Settings read from nothing but *values*.

    Args:
        **values: The fields.

    Returns:
        The settings.
    """
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def _add_admin(config: Config) -> None:
    """Give the environment's ``app.db`` one Admin account.

    Args:
        config: The configuration naming the store.
    """
    store: AppStore = build_app_store(config)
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
            language=Language.EN,
        )
    )
    store.close()


def test_a_process_pushes_what_its_bus_carries(test_config: Config, push: _Push) -> None:
    """``attach_push_relay``: the event reaches the Admin's devices through the channel the setting names."""
    _add_admin(test_config)
    bus = EventBus()

    handle = wiring.attach_push_relay(test_config, _settings(fcm_service_account_file="/k/sa.json"), bus)
    bus.emit(_EVENT)
    handle.close()
    bus.emit(_EVENT)

    assert [(account, m.code) for account, m in push.sent] == [("account-admin", "tracker.disabled")]
    assert push.built_with == ["/k/sa.json"]


def test_an_arrival_is_named_as_the_library_names_it(test_config: Config, push: _Push) -> None:
    """The push reads the title the screens say in ``library.db``; one the index does not hold keeps its folder's."""
    _add_admin(test_config)
    index_db = test_config.indexer.db_path
    index_db.parent.mkdir(parents=True, exist_ok=True)
    ensure_library_schema(index_db)
    with closing(sqlite3.connect(index_db)) as conn, conn:
        item = conn.execute(
            "INSERT INTO media_item (kind, title, title_sort, category_id, canonical_provider, external_ids_json,"
            " date_created, date_modified) VALUES ('show', 'Le Phare oublié', 'phare', 'tv_shows', 'tvdb', ?, 0, 0)",
            ('{"tvdb": {"series_id": "800001", "episode_id": null}}',),
        ).lastrowid
        disk = conn.execute(
            "INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('u', 'd', '/vol/d', 1)"
        ).lastrowid
        folder = conn.execute("INSERT INTO path (disk_id, rel_path) VALUES (?, 'series/Phare')", (disk,)).lastrowid
        release = conn.execute("INSERT INTO media_release (item_id) VALUES (?)", (item,)).lastrowid
        conn.execute(
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, scan_generation,"
            " last_verified_at) VALUES (?, ?, 'x.mkv', 1, 1, 1, 1)",
            (release, folder),
        )
    bus = EventBus()

    handle = wiring.attach_push_relay(test_config, _settings(fcm_service_account_file="/k/sa.json"), bus)
    for number in (800001, 800002):
        bus.emit(
            ItemDispatched(
                item="The Forgotten Lighthouse (2021)",
                target_disk=Path("/vol/d"),
                category_id="tv_shows",
                action="merged",
                media_ref=MediaRef(tvdb_id=number),
                episodes=((2, 3),),
            )
        )
    handle.close()

    assert [m.params["title"] for _account, m in push.sent] == ["Le Phare oublié", "The Forgotten Lighthouse"]


def test_a_torrent_acquire_db_cannot_name_is_named_by_the_processs_client(test_config: Config, push: _Push) -> None:
    """The client handed to ``attach_push_relay`` reaches the relay's title lookup (the push of a released one)."""
    _add_admin(test_config)
    bus = EventBus()
    client = MagicMock()
    client.get_by_hashes.return_value = [SimpleNamespace(name="Show.S01.MULTi.1080p")]

    handle = wiring.attach_push_relay(
        test_config, _settings(fcm_service_account_file="/k/sa.json"), bus, torrent_client=client
    )
    bus.emit(SeedObligationReleased(info_hash="A" * 40, source_tracker="v3x", released_by="removedHere"))
    handle.close()

    assert [m.params["title"] for _account, m in push.sent] == ["Show.S01.MULTi.1080p"]
    client.get_by_hashes.assert_called_once_with({"a" * 40})


def test_attaching_and_closing_open_nothing(test_config: Config, push: _Push) -> None:
    """A process that emits none of the five events touches neither ``app.db`` nor FCM."""
    bus = EventBus()

    wiring.attach_push_relay(test_config, _settings(fcm_service_account_file="/k/sa.json"), bus).close()

    assert push.built_with == []
    assert list(test_config.paths.data_dir.glob("app*.db")) == []


def test_a_stop_while_the_relay_drains_closes_its_store(
    test_config: Config, push: _Push, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pushes left are cut short by the stop; the store they are read from is closed all the same."""
    store, relay = MagicMock(), MagicMock()
    relay.close.side_effect = KeyboardInterrupt
    monkeypatch.setattr(wiring, "build_app_store", lambda _config: store)
    monkeypatch.setattr(wiring, "build_push_relay", lambda *_args, **_kwargs: relay)

    with pytest.raises(KeyboardInterrupt):
        wiring.attach_push_relay(test_config, _settings(), EventBus()).close()

    store.close.assert_called_once()


def test_a_relay_that_cannot_be_built_never_fails_its_process(push: _Push) -> None:
    """Fail-soft: a broken configuration costs the pushes, not the run."""
    handle = wiring.attach_push_relay(None, None, EventBus())  # type: ignore[arg-type]

    handle.close()

    assert push.sent == []


def test_an_empty_setting_is_the_unconfigured_channel(test_config: Config) -> None:
    """No FCM service account: the channel that sends nothing and says so."""
    store = build_app_store(test_config)

    channel = wiring.push_channel_of(store, "", push_memory_of(test_config))
    store.close()

    assert isinstance(channel, UnconfiguredPush)


def test_the_services_push_through_the_setting_channel(test_config: Config, push: _Push) -> None:
    """The web's and the supervisor's composition: the real channel, and the relay on the process's bus."""
    _add_admin(test_config)
    bus = EventBus()
    services = build_app_services(test_config, _settings(fcm_service_account_file="/k/sa.json"), event_bus=bus)

    bus.emit(_EVENT)
    services.close()

    assert [(account, m.code) for account, m in push.sent] == [("account-admin", "tracker.disabled")]
    assert push.built_with == ["/k/sa.json"]


def test_the_services_push_a_new_session_through_the_setting_channel(test_config: Config, push: _Push) -> None:
    """The sign-in notifier is given the channel the setting names, not the unconfigured one."""
    _add_admin(test_config)
    bus = EventBus()
    services = build_app_services(test_config, _settings(fcm_service_account_file="/k/sa.json"), event_bus=bus)

    bus.emit(PlexSessionOpened(account_id="account-admin", device="Firefox · macOS"))
    services.close()

    assert [(account, m.code) for account, m in push.sent] == [("account-admin", "account.sign_in.device")]


@pytest.mark.parametrize(
    ("write", "code"),
    [
        (lambda *process: wiring.push_job_failed(*process, "search"), "system.run_failed.job"),
        (
            lambda *process: wiring.push_health_finding(*process, "system.service_down", {"service": "plex"}),
            "system.service_down",
        ),
        (supervise_command._tell_admins_boot_refused, BOOT_REFUSED_CODE),
    ],
    ids=["job", "health", "boot"],
)
def test_a_notice_written_outside_a_process_s_bus_reaches_the_open_screens(
    test_config: Config,
    push: _Push,
    monkeypatch: pytest.MonkeyPatch,
    write: Callable[[Config, Settings], None],
    code: str,
) -> None:
    """The live feed tells the account it was written for, once it can be read; no phone is reached by this test."""
    monkeypatch.setattr(supervise_command, "build_push_channel", lambda *_args: push)
    _add_admin(test_config)

    write(test_config, _settings())

    [(_, entry)] = redis.Redis.from_url("").xrange(test_config.web.stream_key)
    assert entry[b"type"] == b"OwnAccountMoved"
    assert json.loads(entry[b"envelope"])["data"]["account_ids"] == ["account-admin"]
    with closing(build_app_store(test_config)) as store:
        assert [row.code for row in store.notices.notices_of("account-admin", limit=5)] == [code]


def test_the_morning_reads_what_still_stands_from_the_environment_s_own_stores(
    test_config: Config, monkeypatch: pytest.MonkeyPatch, push: _Push
) -> None:
    """A ratio back over its threshold overnight is not told; what no store says ended is."""
    _add_admin(test_config)
    store = build_app_store(test_config)
    store.push.upsert(account_id="account-admin", token="phone", platform="android", user_agent=None, now=1.0)
    memory = push_memory_of(test_config)
    night = datetime(2027, 1, 4, 23, tzinfo=ZoneInfo("Europe/Paris")).timestamp()
    channel = wiring.push_channel_of(store, "/k/sa.json", memory)
    with monkeypatch.context() as at_night:
        at_night.setattr("personalscraper.app.notifications.quiet_nights.wall_clock", lambda: night)
        for tracker in ("alpha", "beta"):
            channel.notify_account(
                "account-admin",
                PushMessage(
                    code="tracker.ratio_low", params={"tracker": tracker}, tag=tracker, proof=f"ratio:{tracker}"
                ),
            )
        channel.notify_account(
            "account-admin", PushMessage(code="acquisition.arrived", tag="a", proof="arrival:no-such-journey|")
        )
    assert push.sent == []
    with closing(build_acquire_store(test_config.acquire)) as acquire:
        acquire.tracker_health.mark_alerted("alpha", 1)
        acquire.tracker_health.mark_alerted("beta", 1)
        acquire.tracker_health.clear_alerted("alpha", 2)

    wiring.build_morning_push(test_config, store, channel).tick(night + 10 * 3600)
    store.close()

    assert [(message.code, message.params["count"]) for _account, message in push.sent] == [("night.grouped_other", 2)]
    assert push.sent[0][1].params["names"] == "beta"
