"""Profil › Notifications: the account's switches and this device, written to and read back from v1."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from tests.app_e2e.conftest import AppServer, assert_the_app_document

if TYPE_CHECKING:
    from playwright.sync_api import Page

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

#: Asks v1 to remove one device, with the page's own session and origin; answers the status and the refusal code.
_REMOVE_DEVICE: Final = """
async (token) => {
  const answer = await fetch(`/api/v1/notifications/devices/${encodeURIComponent(token)}`, { method: "DELETE" });
  const body = await answer.json();
  return [answer.status, body.code ?? null];
}
"""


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
    page.add_init_script(_ASKABLE_PERMISSION)
    page.goto(app_server.origin + "/account")

    with page.expect_response(lambda response: response.url.endswith("/api/v1/notifications/devices")) as registered:
        page.locator('[data-part="profile/push-enable"]').click()
    assert registered.value.status == 200
    token = registered.value.request.post_data_json["token"]
    page.locator('[data-part="profile/push-device"][data-support="granted"]').wait_for()

    # The page draws no removal yet: the browser asks v1 itself.
    assert page.evaluate(_REMOVE_DEVICE, token) == [200, None]
    assert page.evaluate(_REMOVE_DEVICE, token) == [404, "device.unknown"]
    assert_the_app_document(page)
