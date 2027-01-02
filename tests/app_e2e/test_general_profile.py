"""The general quality profile: set once in the settings, followed by every show, changed for one show alone."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

_GENERAL = "/api/v1/acquisition/general-profile"
_FOLLOWED = "/api/v1/acquisition/followed"
_KEY = "tvdb:404040"


def _general(page: Page, server: AppServer) -> dict[str, Any]:
    """Read the general profile as the server serves it.

    Args:
        page: A signed-in page.
        server: The server.

    Returns:
        It.
    """
    answer = page.request.get(server.origin + _GENERAL)
    assert answer.status == 200, answer.text()
    held: dict[str, Any] = answer.json()
    return held


def _follow(page: Page, server: AppServer) -> dict[str, Any]:
    """Read the seeded show's follow.

    Args:
        page: A signed-in page.
        server: The server.

    Returns:
        It.
    """
    (held,) = page.request.get(server.origin + _FOLLOWED).json()
    return dict(held)


@pytest.mark.parametrize("width", [390, 1440])
def test_it_is_set_once_and_a_show_changes_it_for_itself(
    app_server: AppServer, signed_in_page: Page, width: int
) -> None:
    """Set from the settings for everything, then from a show's page for that show: the general one does not move."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": 844})
    answer = page.request.post(
        app_server.origin + _FOLLOWED,
        data={"title": app_server.library.show, "kind": "show", "provider": "tvdb", "providerId": 404040},
        headers={"Origin": app_server.origin, "Idempotency-Key": "follow-the-show"},
    )
    assert answer.status == 200, answer.text()
    # WHAT THE OPERATOR SET FOR EVERY ENVIRONMENT, with no file saying it.
    assert _general(page, app_server) == {
        "minResolution": "1080p",
        "audio": ["VF"],
        "sources": ["BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"],
        "codecs": ["x265", "x264"],
        "preferredSource": "ranking",
        "preferredCodec": "x265",
    }

    page.goto(app_server.origin + "/settings")
    page.locator('[data-profile="global"]').first.click()
    page.locator('[data-qres="1080p"][aria-checked="true"]').wait_for()
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    page.locator('[data-qkeep="codecs:AV1"]').click()
    page.locator('[data-qres="2160p"]').click()
    page.locator("[data-save-profile]").click()
    page.locator('[data-part="profile/outcome"]').wait_for()
    held = _general(page, app_server)
    assert (held["minResolution"], held["codecs"]) == ("2160p", ["x265", "x264", "AV1"])
    assert _follow(page, app_server)["quality"] is None

    # THE SHOW'S OWN PAGE: it starts from the general profile, and a choice there is the show's.
    page.goto(f"{app_server.origin}/quality/{_KEY}")
    page.locator('[data-qres=""][aria-checked="true"]').wait_for()
    assert "2160p" in page.locator('[data-part="profile/general"]').inner_text()
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    page.locator('[data-qres="720p"]').click()
    page.locator("[data-save-profile]").click()
    page.locator('[data-part="profile/outcome"]').wait_for()

    assert _follow(page, app_server)["quality"] == "720p"
    assert _general(page, app_server)["minResolution"] == "2160p"

    # AND BACK: the show follows the general profile again.
    page.locator("[data-profile-reset]").click()
    page.wait_for_timeout(1_000)  # a press of its own: two within one gesture are one act
    page.locator("[data-save-profile]").click()
    page.locator('[data-part="profile/outcome"]').wait_for()
    assert _follow(page, app_server)["quality"] is None

    # LEFT AS FOUND: the configuration is the session's, shared by every journey.
    page.goto(app_server.origin + "/quality/global")
    page.locator('[data-qkeep="codecs:AV1"]').click()
    page.locator('[data-qres="1080p"]').click()
    page.locator("[data-save-profile]").click()
    page.locator('[data-part="profile/outcome"]').wait_for()
    assert _general(page, app_server)["minResolution"] == "1080p"
