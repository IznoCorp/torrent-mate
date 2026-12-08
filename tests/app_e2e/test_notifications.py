"""Profil › Notifications: the account's switches and this device, written to and read back from v1.

The server holds a made-up Web push configuration, and the client obtains the token with Firebase's own SDK. No
test reaches Firebase: its two endpoints are answered here, and the browser's push subscription is a stand-in.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.app.store.store import build_app_store
from personalscraper.conf.models.api_config import FcmConfig, FcmWebConfig, PushConfig
from personalscraper.conf.models.config import Config
from tests.app_e2e.conftest import OWNER_EMAIL, OWNER_PASSWORD, AppServer, assert_the_app_document

if TYPE_CHECKING:
    from pathlib import Path

    from playwright.sync_api import Page, Route

pytestmark = pytest.mark.app_e2e

#: The switch the test turns off.
_SWITCHED: Final = "tracker.ratio_low"

#: Headless Chromium answers ``denied`` and never asks. This device is one not asked yet, which
#: grants when the press asks it; everything after the permission is the client's own and v1's.
_ASKABLE_PERMISSION: Final = """
(() => {
  let answer = "default";
  Object.defineProperty(Notification, "permission", { get: () => answer });
  Notification.requestPermission = async () => (answer = "granted");
})();
"""

#: Headless Chromium has no push service to subscribe to: the subscription Firebase's SDK reads is this one.
#: As a browser's, it is held once subscribed, across reloads, until the test drops it.
_PUSH_SUBSCRIPTION: Final = """
(() => {
  const held = {
    endpoint: "https://push.invalid/lane",
    expirationTime: null,
    options: {},
    getKey: (name) => new Uint8Array(name === "auth" ? 16 : 65).buffer,
    unsubscribe: async () => true,
  };
  PushManager.prototype.getSubscription = async () => (sessionStorage.getItem("lane-subscribed") ? held : null);
  PushManager.prototype.subscribe = async () => {
    sessionStorage.setItem("lane-subscribed", "1");
    return held;
  };
})();
"""

#: The browser's own report of a permission that moved, raised by the test.
_PERMISSION_CHANGES: Final = """
(() => {
  const status = new EventTarget();
  navigator.permissions.query = async () => status;
  window.lanePermissionChanged = () => status.dispatchEvent(new Event("change"));
})();
"""

#: A device not asked yet whose answer outlives a reload, as a browser's does.
_REMEMBERED_PERMISSION: Final = """
(() => {
  Object.defineProperty(Notification, "permission", { get: () => sessionStorage.getItem("lane-answer") ?? "default" });
  Notification.requestPermission = async () => {
    sessionStorage.setItem("lane-answer", "granted");
    return "granted";
  };
})();
"""

#: The token the faked FCM registration answers.
_FCM_TOKEN: Final = "lane-fcm-registration-token"

#: A made-up Web app: nothing here names a Firebase project.
_WEB_PUSH: Final = FcmWebConfig(
    api_key="lane-api-key",
    project_id="lane-project",
    messaging_sender_id="000000000000",
    app_id="1:000000000000:web:lane",
    vapid_key="B" * 87,
)

#: Asks v1 to remove one device, with the page's own session and origin; answers the status and the refusal code.
_REMOVE_DEVICE: Final = """
async (token) => {
  const answer = await fetch(`/api/v1/notifications/devices/${encodeURIComponent(token)}`, { method: "DELETE" });
  const body = await answer.json();
  return [answer.status, body.code ?? null];
}
"""


@pytest.fixture
def test_config(request: pytest.FixtureRequest, test_config: Config) -> Config:
    """The lane's configuration, holding a Web push configuration unless the test asks for none.

    Args:
        request: The test's request; an indirect parameter ``False`` leaves the configuration without one.
        test_config: The synthetic configuration.

    Returns:
        The configuration the server is built on.
    """
    if not getattr(request, "param", True):
        return test_config
    return test_config.model_copy(update={"push": PushConfig(fcm=FcmConfig(web=_WEB_PUSH))})


def _answer_as_firebase(route: Route) -> None:
    """Answer Firebase's installation and registration calls, so neither leaves the machine.

    Args:
        route: The intercepted request.
    """
    headers = {"access-control-allow-origin": "*", "access-control-allow-headers": "*"}
    if "firebaseinstallations" in route.request.url:
        body: dict[str, object] = {
            "refreshToken": "lane-refresh",
            "authToken": {"token": "lane-installation", "expiresIn": "604800s"},
        }
    else:
        body = {"token": _FCM_TOKEN}
    route.fulfill(json=body, headers=headers)


def test_a_switch_written_is_read_back_after_a_reload(app_server: AppServer, signed_in_page: Page) -> None:
    """A type turned off in Profil stays off once the page is loaded again, as v1 answers it."""
    page = signed_in_page
    page.goto(app_server.origin + "/account")
    switch = page.locator(f'[data-notification-type="{_SWITCHED}"]').get_by_role("switch")
    switch.wait_for()
    assert switch.get_attribute("aria-checked") == "true"

    with page.expect_response(
        lambda response: response.url.endswith(f"/api/v1/notifications/preferences/{_SWITCHED}")
    ) as written:
        switch.click()
    assert written.value.status == 200

    with page.expect_response(lambda response: response.url.endswith("/api/v1/notifications/preferences")) as read:
        page.reload()
    held = {one["type"]: one["enabled"] for one in read.value.json()["preferences"]}
    assert held[_SWITCHED] is False
    assert [kind for kind, enabled in held.items() if not enabled] == [_SWITCHED]
    page.locator(f'[data-notification-type="{_SWITCHED}"] [role="switch"][aria-checked="false"]').wait_for()
    assert_the_app_document(page)


def test_a_device_registered_is_removed_and_then_unknown(app_server: AppServer, signed_in_page: Page) -> None:
    """« Activer » registers this device's token; v1 forgets it once, then answers ``device.unknown``."""
    page = signed_in_page
    page.context.route(re.compile(r"https://[a-z]+\.googleapis\.com/"), _answer_as_firebase)
    page.add_init_script(_ASKABLE_PERMISSION)
    page.add_init_script(_PUSH_SUBSCRIPTION)
    page.goto(app_server.origin + "/account")
    # The lane's server answers the document for `boot/`, so the page's own registration of its worker never
    # runs here; the SDK is given that worker, as on a deployment.
    page.evaluate("() => navigator.serviceWorker.register('/sw.js')")

    with page.expect_response(lambda response: response.url.endswith("/api/v1/notifications/devices")) as registered:
        page.locator('[data-part="profile/push-enable"]').click()
    assert registered.value.status == 200
    token = registered.value.request.post_data_json["token"]
    assert token == _FCM_TOKEN
    page.locator('[data-part="profile/push-device"][data-support="granted"]').wait_for()

    # The page draws no removal yet: the browser asks v1 itself.
    assert page.evaluate(_REMOVE_DEVICE, token) == [200, None]
    assert page.evaluate(_REMOVE_DEVICE, token) == [404, "device.unknown"]
    assert_the_app_document(page)


def test_a_failed_registration_keeps_the_press_offered(app_server: AppServer, signed_in_page: Page) -> None:
    """Firebase refusing the device is said, the line claims no notifications and the press can be made again."""
    page = signed_in_page
    page.context.route(re.compile(r"https://[a-z]+\.googleapis\.com/"), lambda route: route.fulfill(status=500))
    page.add_init_script(_ASKABLE_PERMISSION)
    page.add_init_script(_PUSH_SUBSCRIPTION)
    page.goto(app_server.origin + "/account")
    page.evaluate("() => navigator.serviceWorker.register('/sw.js')")

    page.locator('[data-part="profile/push-enable"]').click()
    page.get_by_text("Turning on did not go through").wait_for()
    assert page.locator('[data-part="profile/push-device"]').get_attribute("data-support") == "unasked"
    assert page.locator('[data-part="profile/push-enable"]').is_enabled()


def test_a_failed_registration_never_reads_as_enabled_after_a_reload(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The permission granted and no token registered: the press is still offered, and succeeding it holds."""
    page = signed_in_page
    google = re.compile(r"https://[a-z]+\.googleapis\.com/")
    page.context.route(google, lambda route: route.fulfill(status=500))
    page.add_init_script(_REMEMBERED_PERMISSION)
    page.add_init_script(_PUSH_SUBSCRIPTION)
    page.goto(app_server.origin + "/account")
    page.evaluate("() => navigator.serviceWorker.register('/sw.js')")
    page.locator('[data-part="profile/push-enable"]').click()
    page.get_by_text("Turning on did not go through").wait_for()

    page.reload()
    page.locator('[data-part="profile/push-device"][data-support="unregistered"]').wait_for()
    assert page.evaluate("() => Notification.permission") == "granted"

    page.context.unroute(google)
    page.context.route(google, _answer_as_firebase)
    page.evaluate("() => navigator.serviceWorker.register('/sw.js')")
    with page.expect_response(lambda response: response.url.endswith("/api/v1/notifications/devices")) as registered:
        page.locator('[data-part="profile/push-enable"]').click()
    assert registered.value.status == 200
    page.locator('[data-part="profile/push-device"][data-support="granted"]').wait_for()

    page.reload()
    page.locator('[data-part="profile/push-device"][data-support="granted"]').wait_for()
    assert page.locator('[data-part="profile/push-enable"]').count() == 0


def _registered_page(app_server: AppServer, page: Page, *scripts: str) -> None:
    """Open Profil and turn notifications on, on a device that grants and subscribes.

    Args:
        app_server: The running server.
        page: The signed-in page.
        scripts: Further stand-ins the browser starts with.
    """
    page.context.route(re.compile(r"https://[a-z]+\.googleapis\.com/"), _answer_as_firebase)
    for script in (_REMEMBERED_PERMISSION, _PUSH_SUBSCRIPTION, *scripts):
        page.add_init_script(script)
    page.goto(app_server.origin + "/account")
    page.evaluate("() => navigator.serviceWorker.register('/sw.js')")
    page.locator('[data-part="profile/push-enable"]').click()
    page.locator('[data-part="profile/push-device"][data-support="granted"]').wait_for()


def test_a_load_sends_the_token_again_and_never_reads_a_lost_registration_as_enabled(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """Profil re-sends a subscribed device's token; refused, or unsubscribed, it offers the press again."""
    page = signed_in_page
    _registered_page(app_server, page)
    devices = "**/api/v1/notifications/devices"
    enabled = page.locator('[data-part="profile/push-device"][data-support="granted"]')
    unregistered = page.locator('[data-part="profile/push-device"][data-support="unregistered"]')

    with page.expect_response(lambda response: response.url.endswith("/api/v1/notifications/devices")) as again:
        page.reload()
    assert again.value.status == 200
    assert again.value.request.post_data_json["token"] == _FCM_TOKEN
    enabled.wait_for()

    held: list[Route] = []
    page.route(devices, lambda route: held.append(route))
    page.reload()
    line = page.locator('[data-part="profile/push-device"]')
    line.wait_for()
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(100)
    # Unanswered, the line claims nothing from the memory of the last registration.
    assert line.get_attribute("data-support") is None
    held[0].fulfill(status=403, json={"code": "instance.read_only"})
    unregistered.wait_for()

    page.unroute(devices)
    page.reload()
    enabled.wait_for()

    # Revoking the permission removes the subscription; allowed again, nothing is registered.
    page.evaluate("() => sessionStorage.removeItem('lane-subscribed')")
    page.reload()
    unregistered.wait_for()
    assert page.locator('[data-part="profile/push-enable"]').is_enabled()


def test_a_start_sends_the_token_again_wherever_the_application_opens(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """A subscribed device's token is re-sent when the application starts, Profil never opened."""
    page = signed_in_page
    _registered_page(app_server, page)

    with page.expect_response(lambda response: response.url.endswith("/api/v1/notifications/devices")) as again:
        page.goto(app_server.origin + "/library")
    assert again.value.status == 200
    assert again.value.request.post_data_json["token"] == _FCM_TOKEN

    # Opened on Profil, the start's re-send and the page's own are one request.
    sent: list[str] = []
    page.on("request", lambda request: sent.append(request.method) if request.url.endswith("/devices") else None)
    page.goto(app_server.origin + "/account")
    page.locator('[data-part="profile/push-device"][data-support="granted"]').wait_for()
    page.wait_for_timeout(1000)
    assert sent == ["POST"]


def test_a_sign_out_silences_the_device_and_the_next_sign_in_registers_it_again(
    app_server: AppServer, signed_in_page: Page, test_config: Config
) -> None:
    """Signed out, v1 holds no live device; signed in again, the device is registered with nothing pressed."""
    page = signed_in_page
    _registered_page(app_server, page)
    store = build_app_store(test_config)
    try:
        owner = store.accounts.accounts()[0].id
        assert [one.token for one in store.push.live_for(owner)] == [_FCM_TOKEN]

        page.click('[data-signout="1"]')
        page.locator('[data-part="login/password-disclosure"]').wait_for()
        assert store.push.live_for(owner) == []

        # A browser's own: unregistering the worker, as the sign-out does, takes the subscription with it.
        page.evaluate("() => sessionStorage.removeItem('lane-subscribed')")
        page.reload()
        page.evaluate("() => navigator.serviceWorker.register('/sw.js')")
        page.click('[data-part="login/password-disclosure"]')
        page.fill('#loginform input[name="username"]', OWNER_EMAIL)
        page.fill('#loginform input[name="password"]', OWNER_PASSWORD)
        with page.expect_response(lambda response: response.url.endswith("/api/v1/notifications/devices")) as again:
            page.click('[data-part="login/submit"]')
        assert again.value.status == 200
        assert [one.token for one in store.push.live_for(owner)] == [_FCM_TOKEN]
    finally:
        store.close()


def test_a_permission_change_is_read_without_a_reload(app_server: AppServer, signed_in_page: Page) -> None:
    """The permission refused while Profil is open, then allowed again: the line follows, and claims nothing lost."""
    page = signed_in_page
    _registered_page(app_server, page, _PERMISSION_CHANGES)
    line = '[data-part="profile/push-device"]'

    page.evaluate(
        "() => { sessionStorage.setItem('lane-answer', 'denied'); sessionStorage.removeItem('lane-subscribed');"
        " window.lanePermissionChanged(); }"
    )
    page.locator(f'{line}[data-support="denied"]').wait_for()

    page.evaluate("() => { sessionStorage.setItem('lane-answer', 'granted'); window.lanePermissionChanged(); }")
    page.locator(f'{line}[data-support="unregistered"]').wait_for()


@pytest.mark.parametrize("test_config", [False], indirect=True)
def test_without_a_web_configuration_the_device_line_says_unavailable(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """While the deployment holds none, the line says so and offers no press that would register a device."""
    page = signed_in_page
    page.add_init_script(_ASKABLE_PERMISSION)
    page.goto(app_server.origin + "/account")
    page.locator('[data-part="profile/push-device"][data-support="unavailable"]').wait_for()
    assert page.locator('[data-part="profile/push-enable"]').count() == 0
    assert_the_app_document(page)


def test_the_worker_precaches_no_firebase_chunk(built_client: Path) -> None:
    """Firebase is loaded by the device that turns notifications on, never by every install."""
    worker = (built_client / "sw.js").read_text(encoding="utf-8")
    listed = re.search(r"^const SHELL = (.*);$", worker, re.MULTILINE)
    assert listed is not None
    marker = "firebaseinstallations.googleapis.com"
    firebase = {f"/vite/{one.name}" for one in (built_client / "vite").glob("*.js") if marker in one.read_text("utf-8")}
    assert firebase, "the build holds no Firebase chunk to keep out"
    precached = set(re.findall(r'"([^"]+)"', listed.group(1)))
    assert len(precached) > 1
    assert not precached & firebase
