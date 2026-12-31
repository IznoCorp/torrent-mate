"""The account's push devices and notification switches, and the public web push configuration (K5 O-8 A).

``registerPushDevice`` and ``unregisterPushDevice`` keep the account's FCM tokens,
``readNotificationPreferences`` and ``updateNotificationPreference`` its switches, and
``readPushConfiguration`` serves the deployment's public Web push values. All are session acts: no
right opens them, and the writes are refused on a read-only instance.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from _repo_paths import CONTRACT
from fastapi.testclient import TestClient

from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.events import OwnAccountMoved
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.notifications.types import NOTIFICATION_RIGHTS, OFFERED_TYPES, NotificationType
from personalscraper.app.services import AppServices
from personalscraper.conf.models.api_config import FcmConfig, FcmWebConfig, PushConfig
from personalscraper.conf.models.config import Config
from personalscraper.http_v1.session_cookie import SESSION_COOKIE

_TOKEN = "fcm-token-1:APA91bExample_of-a_registration"
_READ_ONLY = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)

#: The contract's ``NotificationType`` order, as the Admin role (every right) reads it.
_ALL_TYPES = [
    "obligation.met",
    "obligation.released",
    "obligation.breached",
    "tracker.ratio_low",
    "tracker.disabled",
    "crossseed.failed",
    "acquisition.arrived",
    "acquisition.to_handle",
    "system.run_failed",
    "system.disk_full",
    "system.service_down",
    "system.supervisor_down",
    "account.sign_in",
]


@pytest.fixture
def unsent_type(monkeypatch: pytest.MonkeyPatch) -> None:
    """No code sends ``acquisition.to_handle``: a type declared before its sender is written.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    offered = tuple(one for one in OFFERED_TYPES if one is not NotificationType.ACQUISITION_TO_HANDLE)
    monkeypatch.setattr("personalscraper.app.notifications.devices.OFFERED_TYPES", offered)


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts on a production instance: no ceiling from the environment.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")


def _services(client: TestClient) -> AppServices:
    """The services the client's application was built with.

    Args:
        client: The test client.

    Returns:
        Its services.
    """
    services: AppServices = client.app.state.services  # type: ignore[attr-defined]
    return services


def _caller_id(client: TestClient) -> str:
    """The account the client is signed in as.

    Args:
        client: A signed-in test client.

    Returns:
        Its account's key.
    """
    actor = _services(client).sessions.resolve(client.cookies.get(SESSION_COOKIE) or "")
    assert actor is not None
    return actor.account_id


def _live_tokens(client: TestClient, account_id: str) -> list[str]:
    """The tokens the store would send an account's pushes to.

    Args:
        client: The test client, whose services hold ``app.db``.
        account_id: The account.

    Returns:
        Its live tokens.
    """
    return [one.token for one in _services(client).app_store.push.live_for(account_id)]


def _register(client: TestClient, token: str = _TOKEN, platform: str = "android") -> Any:
    """Post one device registration.

    Args:
        client: A signed-in test client.
        token: The FCM registration token.
        platform: The device's family.

    Returns:
        The response.
    """
    return client.post(
        "/notifications/devices", json={"token": token, "platform": platform}, headers={"user-agent": "Probe/1"}
    )


def test_the_types_and_their_rights_are_the_contracts() -> None:
    """The server's table is the contract's ``NotificationType`` and ``x-rights``, in the same order."""
    schema = json.loads(CONTRACT.read_text(encoding="utf-8"))["components"]["schemas"]["NotificationType"]

    assert [(one.value, right and right.value) for one, right in NOTIFICATION_RIGHTS.items()] == list(
        schema["x-rights"].items()
    )
    assert [one.value for one in NOTIFICATION_RIGHTS] == schema["enum"] == _ALL_TYPES


class TestRegisterPushDevice:
    """``POST /notifications/devices`` — ``registerPushDevice``."""

    def test_the_token_is_held_for_the_caller(self, v1_client: Callable[..., TestClient]) -> None:
        """200 ``{ok: true}``, and the store holds the token with its platform and user agent."""
        client = v1_client(role="household")

        response = _register(client)

        assert response.status_code == 200
        assert response.json() == {"ok": True}
        (held,) = _services(client).app_store.push.live_for(_caller_id(client))
        assert (held.token, held.platform, held.user_agent) == (_TOKEN, "android", "Probe/1")

    def test_the_same_token_posted_twice_is_one_device(self, v1_client: Callable[..., TestClient]) -> None:
        """The start-up refresh posts the token again: still one device."""
        client = v1_client(role="household")

        _register(client)
        assert _register(client).status_code == 200

        assert _live_tokens(client, _caller_id(client)) == [_TOKEN]

    def test_a_token_registered_moves_from_another_account(self, v1_client: Callable[..., TestClient]) -> None:
        """The browser signed into another account: the token is that account's alone."""
        first = v1_client(role="household")
        second = v1_client(role="household")
        _register(first)

        assert _register(second).status_code == 200

        assert _live_tokens(first, _caller_id(first)) == []
        assert _live_tokens(first, _caller_id(second)) == [_TOKEN]

    def test_a_token_fcm_declared_dead_is_not_revived(self, v1_client: Callable[..., TestClient]) -> None:
        """The SDK hands back its stored dead token: 409 ``device.token_dead``, and nothing is sent to it."""
        client = v1_client(role="household")
        _register(client)
        _services(client).app_store.push.revoke(_TOKEN, reason="token_dead", now=1.0)

        response = _register(client)

        assert response.status_code == 409
        assert response.json()["code"] == "device.token_dead"
        assert _live_tokens(client, _caller_id(client)) == []

    @pytest.mark.parametrize("body", [{"token": "", "platform": "android"}, {"token": _TOKEN, "platform": "unknown"}])
    def test_a_device_carries_a_token_and_a_contract_platform(
        self, v1_client: Callable[..., TestClient], body: dict[str, str]
    ) -> None:
        """An empty token, or a platform the contract does not name, is 400 ``request.invalid``."""
        client = v1_client(role="household")

        response = client.post("/notifications/devices", json=body)

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"

    def test_refused_without_a_session(self, v1_client: Callable[..., TestClient]) -> None:
        """401 ``auth.required``."""
        response = _register(v1_client(role=None))

        assert response.status_code == 401
        assert response.json()["code"] == "auth.required"

    def test_refused_on_a_read_only_instance(self, v1_client: Callable[..., TestClient]) -> None:
        """The account's own writes are refused 403 ``instance.read_only``; nothing is stored."""
        client = v1_client(role="household", ceiling=_READ_ONLY)

        response = _register(client)

        assert response.status_code == 403
        assert response.json()["code"] == "instance.read_only"
        assert _live_tokens(client, _caller_id(client)) == []


class TestUnregisterPushDevice:
    """``DELETE /notifications/devices/{token}`` — ``unregisterPushDevice``."""

    def test_the_token_is_no_longer_held(self, v1_client: Callable[..., TestClient]) -> None:
        """200 ``{ok: true}``, and no push is sent to it again."""
        client = v1_client(role="household")
        _register(client)

        response = client.delete(f"/notifications/devices/{_TOKEN}")

        assert response.status_code == 200
        assert response.json() == {"ok": True}
        assert _live_tokens(client, _caller_id(client)) == []

    def test_a_token_the_account_does_not_hold_is_unknown(self, v1_client: Callable[..., TestClient]) -> None:
        """404 ``device.unknown``, the second removal included."""
        client = v1_client(role="household")
        _register(client)
        client.delete(f"/notifications/devices/{_TOKEN}")

        response = client.delete(f"/notifications/devices/{_TOKEN}")

        assert response.status_code == 404
        assert response.json()["code"] == "device.unknown"

    def test_another_accounts_token_is_not_removed(self, v1_client: Callable[..., TestClient]) -> None:
        """404, and the holder still receives its pushes."""
        holder = v1_client(role="household")
        other = v1_client(role="household")
        _register(holder)

        response = other.delete(f"/notifications/devices/{_TOKEN}")

        assert response.status_code == 404
        assert response.json()["code"] == "device.unknown"
        assert _live_tokens(holder, _caller_id(holder)) == [_TOKEN]

    def test_refused_on_a_read_only_instance(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``instance.read_only``."""
        response = v1_client(role="household", ceiling=_READ_ONLY).delete(f"/notifications/devices/{_TOKEN}")

        assert response.status_code == 403
        assert response.json()["code"] == "instance.read_only"


class TestReadNotificationPreferences:
    """``GET /notifications/preferences`` — ``readNotificationPreferences``."""

    def test_an_admin_reads_every_type_in_the_contracts_order_each_on(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """No stored choice answers on."""
        response = v1_client(role="admin").get("/notifications/preferences")

        assert response.status_code == 200
        assert response.json() == {"preferences": [{"type": one, "enabled": True} for one in _ALL_TYPES]}

    def test_a_type_the_accounts_rights_do_not_receive_is_not_listed(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """``trackers.view`` alone offers the trackers' types and the sign-in, which asks no right."""
        client = v1_client(rights=frozenset({Right.TRACKERS_VIEW}))

        listed = [one["type"] for one in client.get("/notifications/preferences").json()["preferences"]]

        assert listed == _ALL_TYPES[:6] + ["account.sign_in"]

    def test_a_read_only_instance_shows_the_choices(self, v1_client: Callable[..., TestClient]) -> None:
        """The ceiling forbids writes, and receiving a type is not one: the whole list is read."""
        response = v1_client(role="admin", ceiling=_READ_ONLY).get("/notifications/preferences")

        assert response.status_code == 200
        assert [one["type"] for one in response.json()["preferences"]] == _ALL_TYPES

    def test_refused_without_a_session(self, v1_client: Callable[..., TestClient]) -> None:
        """401 ``auth.required``."""
        response = v1_client(role=None).get("/notifications/preferences")

        assert response.status_code == 401

    @pytest.mark.usefixtures("unsent_type")
    def test_a_type_no_code_sends_is_not_served_and_its_stored_choice_is_kept(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """``acquisition.to_handle`` has no sender: absent from the list, the choice stored for it untouched."""
        client = v1_client(role="admin")
        store = _services(client).app_store.preferences
        store.set_enabled(_caller_id(client), "acquisition.to_handle", enabled=False, now=1.0)

        listed = [one["type"] for one in client.get("/notifications/preferences").json()["preferences"]]

        assert "acquisition.to_handle" not in listed
        assert "acquisition.arrived" in listed
        assert store.enabled(_caller_id(client), "acquisition.to_handle") is False


class TestUpdateNotificationPreference:
    """``PUT /notifications/preferences/{type}`` — ``updateNotificationPreference``."""

    def test_a_switch_written_is_read_back(self, v1_client: Callable[..., TestClient]) -> None:
        """The switch answered, then listed, off; turned on again, on."""
        client = v1_client(rights=frozenset({Right.TRACKERS_VIEW}))

        response = client.put("/notifications/preferences/tracker.ratio_low", json={"enabled": False})

        assert response.status_code == 200
        assert response.json() == {"type": "tracker.ratio_low", "enabled": False}
        listed = {one["type"]: one["enabled"] for one in client.get("/notifications/preferences").json()["preferences"]}
        assert listed["tracker.ratio_low"] is False
        assert listed["tracker.disabled"] is True
        assert _services(client).app_store.preferences.enabled(_caller_id(client), "tracker.ratio_low") is False

        client.put("/notifications/preferences/tracker.ratio_low", json={"enabled": True})
        listed = {one["type"]: one["enabled"] for one in client.get("/notifications/preferences").json()["preferences"]}
        assert listed["tracker.ratio_low"] is True

    def test_a_switch_moved_is_said_to_the_account_alone(self, v1_client: Callable[..., TestClient]) -> None:
        """The same Profil open on another device shows the switch where it now is."""
        client = v1_client(role="admin")
        said: list[OwnAccountMoved] = []
        _services(client).event_bus.subscribe(OwnAccountMoved, said.append)

        client.put("/notifications/preferences/tracker.ratio_low", json={"enabled": False})

        assert [event.account_ids for event in said] == [(_caller_id(client),)]

    def test_a_type_the_account_may_not_receive_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``right.missing`` naming the right; nothing is stored."""
        client = v1_client(rights=frozenset({Right.LIBRARY_READ}))

        response = client.put("/notifications/preferences/system.disk_full", json={"enabled": False})

        assert response.status_code == 403
        assert response.json()["code"] == "right.missing"
        assert response.json()["params"] == {"rights": ["system.view"]}
        assert _services(client).app_store.preferences.enabled(_caller_id(client), "system.disk_full") is True

    def test_an_unknown_type_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """400 ``request.invalid``."""
        response = v1_client(role="admin").put("/notifications/preferences/nothing.here", json={"enabled": False})

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"

    @pytest.mark.usefixtures("unsent_type")
    def test_a_type_no_code_sends_is_refused_and_its_stored_choice_kept(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """400 ``request.invalid`` naming ``type``: the type is not offered; the choice stored for it stays."""
        client = v1_client(role="admin")
        store = _services(client).app_store.preferences
        store.set_enabled(_caller_id(client), "acquisition.to_handle", enabled=False, now=1.0)

        response = client.put("/notifications/preferences/acquisition.to_handle", json={"enabled": True})

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert response.json()["params"] == {"fields": ["type"]}
        assert store.enabled(_caller_id(client), "acquisition.to_handle") is False

    def test_refused_on_a_read_only_instance(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``instance.read_only``."""
        client = v1_client(role="admin", ceiling=_READ_ONLY)

        response = client.put("/notifications/preferences/account.sign_in", json={"enabled": False})

        assert response.status_code == 403
        assert response.json()["code"] == "instance.read_only"


class TestReadPushConfiguration:
    """``GET /notifications/web-config`` — ``readPushConfiguration``."""

    _WEB = FcmWebConfig(
        api_key="public-api-key",
        auth_domain="example.firebaseapp.com",
        project_id="example-project",
        messaging_sender_id="000000000000",
        app_id="1:000000000000:web:example",
        vapid_key="public-vapid-key",
    )

    def test_the_web_config_is_served_without_any_secret_key_name(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Exactly the contract's public keys; nothing of the server's service account."""
        monkeypatch.setenv("FCM_SERVICE_ACCOUNT_FILE", "/nowhere/service-account.json")
        test_config.push = PushConfig(fcm=FcmConfig(web=self._WEB))

        response = v1_client(role="household").get("/notifications/web-config")

        assert response.status_code == 200
        assert response.json() == {
            "web": {
                "firebase": {
                    "apiKey": "public-api-key",
                    "authDomain": "example.firebaseapp.com",
                    "projectId": "example-project",
                    "messagingSenderId": "000000000000",
                    "appId": "1:000000000000:web:example",
                },
                "vapidKey": "public-vapid-key",
            }
        }
        assert "service" not in response.text
        assert "private" not in response.text

    def test_an_absent_auth_domain_is_null(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """``authDomain`` is the one value the contract allows to be missing."""
        test_config.push = PushConfig(fcm=FcmConfig(web=self._WEB.model_copy(update={"auth_domain": ""})))

        response = v1_client(role="household").get("/notifications/web-config")

        assert response.json()["web"]["firebase"]["authDomain"] is None

    @pytest.mark.parametrize(
        "web",
        [
            None,
            FcmWebConfig(),
            FcmWebConfig(api_key="", auth_domain="", project_id="", messaging_sender_id="", app_id="", vapid_key=""),
        ],
        ids=["absent", "unset", "the example's blanks"],
    )
    def test_a_configuration_that_cannot_obtain_a_token_is_null(
        self, v1_client: Callable[..., TestClient], test_config: Config, web: FcmWebConfig | None
    ) -> None:
        """``web: null``, so the device says unavailable rather than a half configuration."""
        test_config.push = PushConfig(fcm=FcmConfig(web=web))

        response = v1_client(role="household").get("/notifications/web-config")

        assert response.status_code == 200
        assert response.json() == {"web": None}

    @pytest.mark.parametrize("missing", [None, ""], ids=["unset", "blank"])
    @pytest.mark.parametrize("field", ["api_key", "project_id", "messaging_sender_id", "app_id", "vapid_key"])
    def test_any_one_required_value_missing_is_null(
        self, v1_client: Callable[..., TestClient], test_config: Config, field: str, missing: str | None
    ) -> None:
        """A token cannot be obtained without any one of the five: the others being set changes nothing."""
        test_config.push = PushConfig(fcm=FcmConfig(web=self._WEB.model_copy(update={field: missing})))

        response = v1_client(role="household").get("/notifications/web-config")

        assert response.status_code == 200
        assert response.json() == {"web": None}

    def test_a_read_only_instance_serves_it(self, v1_client: Callable[..., TestClient]) -> None:
        """A plain signed-in read."""
        response = v1_client(role="household", ceiling=_READ_ONLY).get("/notifications/web-config")

        assert response.status_code == 200

    def test_refused_without_a_session(self, v1_client: Callable[..., TestClient]) -> None:
        """401 ``auth.required``."""
        response = v1_client(role=None).get("/notifications/web-config")

        assert response.status_code == 401
