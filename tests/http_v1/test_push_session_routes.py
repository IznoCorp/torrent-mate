"""Notifications stop with the session: a device is registered for the session that sends its token.

Every way a session ends — signing out, being signed out from Profil, a password change or reset, an
account cut — stops the pushes to the devices registered for it, and to those only. Each end is
driven through its own route, and what a phone « receives » is what the dispatcher sends it.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from personalscraper.api.notify.fcm import PushMessage, PushOutcome, PushResult
from personalscraper.app.accounts.passwords import hash_password
from personalscraper.app.errors import AppUnauthenticated, RefusalCode
from personalscraper.app.services import AppServices
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.push.dispatch import PushDispatcher

_PASSWORD = "The password held 1!"
_NEW_PASSWORD = "The password chosen 2!"
_LAPTOP = "token-of-the-laptop"
_PHONE = "token-of-the-phone"
_TABLET = "token-of-the-tablet"


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts on a production instance: no ceiling from the environment.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")


class _Recorder:
    """A push sender that delivers everything and keeps the tokens it was handed."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.tokens: list[str] = []

    def send(self, token: str, message: PushMessage) -> PushResult:
        """Keep the token.

        Args:
            token: The device sent to.
            message: Unused.

        Returns:
            A delivery.
        """
        self.tokens.append(token)
        return PushResult(PushOutcome.DELIVERED)


def _services(client: TestClient) -> AppServices:
    """The services the client's application was built with.

    Args:
        client: The test client.

    Returns:
        Its services.
    """
    services: AppServices = client.app.state.services  # type: ignore[attr-defined]
    return services


def _account_id(client: TestClient) -> str:
    """The account the client is signed in as.

    Args:
        client: A signed-in test client.

    Returns:
        Its account's key.
    """
    actor = _services(client).sessions.resolve(client.cookies.get(SESSION_COOKIE) or "")
    assert actor is not None
    return actor.account_id


def _receives(client: TestClient, account_id: str) -> list[str]:
    """Push one message to an account, as the relay does.

    Args:
        client: A test client, whose services hold ``app.db``.
        account_id: The account.

    Returns:
        The tokens the message reached.
    """
    sender = _Recorder()
    PushDispatcher(sender, _services(client).app_store.push).notify_account(account_id, PushMessage(code="probe"))
    return sender.tokens


def _register(device: TestClient, token: str) -> None:
    """Register a device's token under its session.

    Args:
        device: The signed-in device.
        token: Its FCM token.
    """
    response = device.post("/notifications/devices", json={"token": token, "platform": "android"})
    assert response.status_code == 200, response.text


def _signed_in(client: TestClient, account_id: str, token: str) -> TestClient:
    """One more device of an application, signed into an account and registered.

    Args:
        client: A client of the application.
        account_id: The account it signs into.
        token: Its FCM token.

    Returns:
        The device.
    """
    device = TestClient(client.app, raise_server_exceptions=False)
    device.cookies.set(SESSION_COOKIE, _services(client).sessions.open(account_id, user_agent="a device"))
    _register(device, token)
    return device


def _two_devices(client: TestClient) -> tuple[str, TestClient, TestClient]:
    """Register the client as a laptop, and sign the same account into a phone.

    Args:
        client: A signed-in test client.

    Returns:
        The account's key, the laptop and the phone.
    """
    account_id = _account_id(client)
    _register(client, _LAPTOP)
    return account_id, client, _signed_in(client, account_id, _PHONE)


def _local_account(client: TestClient, account_id: str) -> None:
    """Give an account the password the password routes check.

    Args:
        client: A test client.
        account_id: The account.
    """
    _services(client).app_store.accounts.set_password_hash(account_id, hash_password(_PASSWORD), now=2.0)


class TestASessionEnds:
    """Each way a session ends stops the pushes to its devices, and to no other."""

    def test_signing_out_silences_that_device_only(self, v1_client: Callable[..., TestClient]) -> None:
        """``signOut`` on the phone: the laptop still receives, the phone no longer does."""
        account_id, laptop, phone = _two_devices(v1_client())

        assert phone.post("/auth/logout").status_code == 200

        assert _receives(laptop, account_id) == [_LAPTOP]

    def test_revoking_a_session_silences_its_device(self, v1_client: Callable[..., TestClient]) -> None:
        """``revokeOwnSession`` from the laptop: the phone it ends receives nothing more."""
        account_id, laptop, phone = _two_devices(v1_client())
        ended = _services(laptop).sessions.live_session_id(phone.cookies.get(SESSION_COOKIE) or "")

        assert laptop.delete(f"/auth/sessions/{ended}").status_code == 200

        assert _receives(laptop, account_id) == [_LAPTOP]

    def test_a_password_change_keeps_the_device_that_made_it(self, v1_client: Callable[..., TestClient]) -> None:
        """``changeOwnPassword`` from the laptop: it still receives, the phone no longer does."""
        account_id, laptop, _ = _two_devices(v1_client())
        _local_account(laptop, account_id)

        changed = laptop.put("/auth/password", json={"currentPassword": _PASSWORD, "newPassword": _NEW_PASSWORD})

        assert changed.status_code == 200, changed.text
        assert _receives(laptop, account_id) == [_LAPTOP]

    def test_a_password_reset_silences_every_device_of_the_account(self, v1_client: Callable[..., TestClient]) -> None:
        """``resetAccountPassword`` by an Admin: the account's devices receive nothing, the Admin's still do."""
        admin = v1_client(role="admin")
        account_id, _, _ = _two_devices(v1_client())
        _local_account(admin, account_id)
        admin_id = _account_id(admin)
        _register(admin, _TABLET)

        reset = admin.post(f"/accounts/{account_id}/password", json={"password": _NEW_PASSWORD})

        assert reset.status_code == 200, reset.text
        assert _receives(admin, account_id) == []
        assert _receives(admin, admin_id) == [_TABLET]

    def test_cutting_an_account_silences_its_devices_for_good(self, v1_client: Callable[..., TestClient]) -> None:
        """``setAccountAccess`` false then true: the devices stay silent until they sign in again."""
        admin = v1_client(role="admin")
        account_id, _, _ = _two_devices(v1_client())

        for allowed in (False, True):
            answer = admin.put(f"/accounts/{account_id}/access", json={"signInAllowed": allowed})
            assert answer.status_code == 200, answer.text

        assert _receives(admin, account_id) == []


class TestTheDeviceSignsInAgain:
    """A phone that signed out, and what it receives once somebody signs in on it."""

    def test_the_same_account_registers_it_again(self, v1_client: Callable[..., TestClient]) -> None:
        """Signed in again and registered, the phone receives again — and its next sign-out stops it again."""
        account_id, laptop, phone = _two_devices(v1_client())
        phone.post("/auth/logout")

        again = _signed_in(laptop, account_id, _PHONE)

        assert _receives(laptop, account_id) == [_LAPTOP, _PHONE]
        again.post("/auth/logout")
        assert _receives(laptop, account_id) == [_LAPTOP]

    def test_another_account_receives_its_own_only(self, v1_client: Callable[..., TestClient]) -> None:
        """The phone passes to another account: that account's pushes reach it, the first one's do not."""
        account_id, laptop, phone = _two_devices(v1_client())
        other = v1_client()
        other_id = _account_id(other)
        phone.post("/auth/logout")

        _signed_in(other, other_id, _PHONE)

        assert _receives(laptop, account_id) == [_LAPTOP]
        assert _receives(laptop, other_id) == [_PHONE]

    def test_a_registration_moves_the_device_to_its_new_session(self, v1_client: Callable[..., TestClient]) -> None:
        """Registered again under a newer session, the device is not ended by the older one's end."""
        account_id, laptop, phone = _two_devices(v1_client())
        _signed_in(laptop, account_id, _PHONE)

        phone.post("/auth/logout")

        assert _receives(laptop, account_id) == [_LAPTOP, _PHONE]

    def test_a_session_ended_while_registering_leaves_no_live_device(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """A registration written after its session ended (a sign-out in flight) is stored silent."""
        client = v1_client()
        account_id = _account_id(client)
        services = _services(client)
        session_id = services.sessions.live_session_id(client.cookies.get(SESSION_COOKIE) or "")
        client.post("/auth/logout")

        services.app_store.push.upsert(
            account_id=account_id,
            token=_PHONE,
            platform="android",
            user_agent=None,
            now=3.0,
            session_id=session_id,
        )

        assert _receives(client, account_id) == []

    def test_a_token_sent_again_after_the_sign_out_does_not_bring_the_device_back(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """A registered token re-sent under its ended session (an opening racing a sign-out) stays silent."""
        client = v1_client()
        account_id = _account_id(client)
        services = _services(client)
        session_id = services.sessions.live_session_id(client.cookies.get(SESSION_COOKIE) or "")
        _register(client, _PHONE)
        client.post("/auth/logout")

        services.app_store.push.upsert(
            account_id=account_id,
            token=_PHONE,
            platform="android",
            user_agent=None,
            now=3.0,
            session_id=session_id,
        )

        assert _receives(client, account_id) == []

    def test_a_registration_under_an_ended_session_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """Let in before its session ended, a registration writes nothing: no device is left tied to none."""
        client = v1_client()
        services = _services(client)
        session_token = client.cookies.get(SESSION_COOKIE) or ""
        actor = services.sessions.resolve(session_token)
        assert actor is not None
        client.post("/auth/logout")

        with pytest.raises(AppUnauthenticated) as refused:
            services.notifications.devices.register(actor, session_token, _PHONE, "android", None)

        assert refused.value.code is RefusalCode.AUTH_REQUIRED
        assert _receives(client, actor.account_id) == []


def test_a_device_registered_before_sessions_were_kept_still_receives(
    v1_client: Callable[..., TestClient],
) -> None:
    """A device tied to no session is ended by no sign-out, until its next registration ties it."""
    client = v1_client()
    account_id = _account_id(client)
    _services(client).app_store.push.upsert(
        account_id=account_id, token=_PHONE, platform="android", user_agent=None, now=1.0
    )

    client.post("/auth/logout")

    assert _receives(client, account_id) == [_PHONE]
