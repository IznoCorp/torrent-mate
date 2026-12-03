"""The processes' push wiring: the real channel from the setting, the relay on the process's bus."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.events import SeedObligationReleased, TrackerDisabled
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.events import PlexSessionOpened
from personalscraper.app.accounts.model import Account
from personalscraper.app.composition import build_app_services
from personalscraper.app.notifications import wiring
from personalscraper.app.store.store import AppStore, build_app_store
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import Language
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


def test_a_torrent_acquire_db_names_nothing_of_is_named_by_the_processs_client(test_config: Config, push: _Push) -> None:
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


def test_a_relay_that_cannot_be_built_never_fails_its_process(push: _Push) -> None:
    """Fail-soft: a broken configuration costs the pushes, not the run."""
    handle = wiring.attach_push_relay(None, None, EventBus())  # type: ignore[arg-type]

    handle.close()

    assert push.sent == []


def test_an_empty_setting_is_the_unconfigured_channel(test_config: Config) -> None:
    """No FCM service account: the channel that sends nothing and says so."""
    store = build_app_store(test_config)

    channel = wiring.push_channel_of(store, "")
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
