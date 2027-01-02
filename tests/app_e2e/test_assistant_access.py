"""« Accès pour un assistant » on the built application: created on the page, used, revoked, refused."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import httpx
import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

#: Where captures are written, when asked for.
_CAPTURES: Final = os.environ.get("TM_E2E_CAPTURES")
_SECTION: Final = '[data-part="profile/assistant"]'
#: Longer than a layer's slide, before which the interface refuses a tap on what has just arrived.
_SETTLE_MS: Final = 600


def _capture(page: Page, name: str) -> None:
    """Keep a picture of the section, when captures are asked for.

    Args:
        page: The page.
        name: The picture's name.
    """
    if _CAPTURES:
        page.locator(_SECTION).screenshot(path=str(Path(_CAPTURES) / f"{name}.png"))


def _ask(origin: str, key: str, method: str, params: dict[str, Any] | None = None) -> httpx.Response:
    """Send one MCP request with a key.

    Args:
        origin: The server's origin.
        key: The access key.
        method: The method.
        params: Its parameters.

    Returns:
        The answer.
    """
    return httpx.post(
        f"{origin}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"},
    )


@pytest.mark.parametrize("width", [390, 1440])
def test_an_access_is_created_used_and_revoked(app_server: AppServer, signed_in_page: Page, width: int) -> None:
    """The key shown once calls the server; revoked on the page, it is refused."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(app_server.origin + "/account")
    section = page.locator(_SECTION)
    section.locator('[data-part="profile/assistant-none"]').wait_for()
    assert section.locator('[data-part="profile/assistant-address"]').inner_text() == f"{app_server.origin}/mcp"

    section.locator('input[name="name"]').fill("Home assistant client")
    section.locator('[data-part="profile/access-create"]').click()
    shown = section.locator('[data-part="profile/access-key"]')
    shown.wait_for()
    key = shown.inner_text()
    section.locator('[data-part="profile/access"]').wait_for()
    _capture(page, f"created-{width}")
    assert page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")

    called = _ask(app_server.origin, key, "tools/call", {"name": "readVersion", "arguments": {}})
    assert called.status_code == 200 and called.json()["result"]["isError"] is False

    # A control that has just arrived under the last tap takes none for a moment (``lib/tap-guard.ts``).
    page.wait_for_timeout(_SETTLE_MS)
    section.locator('[data-part="profile/access-done"]').click()
    page.wait_for_timeout(1500)
    print(
        "N",
        page.locator('[data-part="profile/access-key"]').count(),
        page.locator('[data-part="profile/access-done"]').count(),
    )
    shown.wait_for(state="detached")
    assert key not in page.content()
    page.reload()
    section.locator('[data-part="profile/access"]').wait_for()
    assert key not in page.content()
    kept = page.evaluate("() => JSON.stringify([{...localStorage}, {...sessionStorage}])")
    assert key not in kept

    page.wait_for_timeout(_SETTLE_MS)
    section.locator('[data-part="profile/access-revoke"]').click()
    page.wait_for_timeout(_SETTLE_MS)
    page.locator('[data-part="dialog/button"]').get_by_text("Revoke", exact=True).click()
    section.locator('[data-part="profile/assistant-none"]').wait_for()
    _capture(page, f"revoked-{width}")
    assert _ask(app_server.origin, key, "ping").status_code == 401
