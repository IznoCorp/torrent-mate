"""What a sweep of every gesture found said wrongly, or not at all, played on the built client."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from tests.app_e2e.conftest import AppServer, OfflineProviders
from tests.unit.app.library.world import FakeClient

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route, WebSocketRoute

pytestmark = pytest.mark.app_e2e

_EXAMPLE_CONFIG: Final = Path(__file__).resolve().parents[2] / "config.example"

#: How long the interface lets what it has just drawn settle before it takes a tap there.
_TAP_HEARD_AFTER_MS: Final = 700

#: A text setting whose rule only the server knows, and one of the same file it takes.
_ADDRESS: Final = "web:web.plex_forward_url"
_MODE: Final = "web:web.cookie_secure"


@pytest.fixture
def config_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give the server a configuration directory of its own, copied from the examples.

    Args:
        tmp_path: The test's directory.
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The directory.
    """
    target = tmp_path / "config"
    shutil.copytree(_EXAMPLE_CONFIG, target)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(target))
    return target


@pytest.fixture
def providers_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have every metadata provider of the lane refuse to answer.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(OfflineProviders, "get", lambda _self, _provider: FakeClient(down=True))


def _edit_text(page: Page, app_server: AppServer, identifier: str, value: str) -> tuple[float, float]:
    """Type a value in a setting's panel, and say where « Validate » stands.

    Args:
        page: A signed-in page.
        app_server: The server.
        identifier: ``<file>:<key>``.
        value: What is typed.

    Returns:
        The middle of the button.
    """
    page.goto(f"{app_server.origin}/settings?panel=setting:{identifier}")
    page.locator(f'[data-part="field/input"][data-field="{identifier}"]').fill(value)
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    box = page.locator("[data-commitsetting]").bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


@pytest.mark.usefixtures("providers_down")
@pytest.mark.parametrize("address", ["/media/tmdb/949", "/media/tvdb/404040"], ids=["a film", "a show"])
def test_a_held_medium_keeps_its_acts_when_its_provider_does_not_answer(
    app_server: AppServer, signed_in_page: Page, address: str
) -> None:
    """The sheet was empty, and said a held film unknown: neither title, nor deletion, nor rescrape."""
    page = signed_in_page
    page.goto(app_server.origin + address)

    title = app_server.library.movie if "tmdb" in address else app_server.library.show
    page.get_by_role("heading", name=title).first.wait_for()
    page.locator('[data-part="surface-error"]').wait_for()
    assert page.locator("[data-rescrape]").count() > 0
    assert page.locator('[data-part="sheet/actions"] button', has_text="Delete").count() > 0


def test_a_role_panel_left_open_follows_a_change_made_elsewhere(app_server: AppServer, signed_in_page: Page) -> None:
    """The panel of a second tab kept the old name and the old rights, even once looked at again."""
    page = signed_in_page
    streams: list[WebSocketRoute] = []

    def stream(socket: WebSocketRoute) -> None:
        """Open the page's stream."""
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    page.context.route_web_socket("**/api/v1/events*", stream)
    headers = {"Origin": app_server.origin}
    made = page.request.post(
        app_server.origin + "/api/v1/roles",
        data={"name": "Guests", "rights": []},
        headers={**headers, "Idempotency-Key": "a-role"},
    )
    assert made.ok, made.text()
    role = made.json()["id"]
    page.goto(f"{app_server.origin}/accounts?panel=role:{role}")
    page.locator("#sheetin").get_by_text("Guests").first.wait_for()
    page.wait_for_load_state("networkidle")

    renamed = page.request.patch(
        f"{app_server.origin}/api/v1/roles/{role}",
        data={"name": "Family"},
        headers={**headers, "Idempotency-Key": "its-name"},
    )
    assert renamed.ok, renamed.text()
    streams[-1].send(json.dumps({"id": "1-0", "type": "RosterChanged", "data": {}}))

    page.locator("#sheetin").get_by_text("Family").first.wait_for()


@pytest.mark.usefixtures("config_files")
@pytest.mark.parametrize("gap", [400, 800])
def test_a_second_tap_on_validate_opens_nothing_under_the_panel(
    app_server: AppServer, signed_in_page: Page, gap: int
) -> None:
    """The panel closed at the first tap, and the second opened the setting that was under the button."""
    page = signed_in_page
    at = _edit_text(page, app_server, _ADDRESS, "https://example.org")

    page.mouse.click(*at)
    page.wait_for_timeout(gap)
    # SOMETHING STANDS THERE TO BE OPENED: the topics' list is back under the finger.
    topics = page.locator("button[data-topic]")
    under = page.evaluate(
        "([x, y]) => document.elementFromPoint(x, y).closest('button[data-topic]') !== null", list(at)
    )
    assert under
    listed = topics.count()
    page.mouse.click(*at)
    page.wait_for_timeout(1_000)

    page.locator("[data-save]").wait_for()
    assert page.url == f"{app_server.origin}/settings"
    assert topics.count() == listed


@pytest.mark.usefixtures("config_files")
def test_a_refused_setting_says_why_at_its_field_and_holds_nothing_back(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """« A value is not accepted » said neither which rule, nor that the file's other settings waited with it."""
    page = signed_in_page
    page.mouse.click(*_edit_text(page, app_server, _ADDRESS, "example.org"))
    page.locator("[data-save]").wait_for()
    page.wait_for_timeout(1_100)
    page.locator('[data-part="settings/search"], input[type="search"]').first.fill("secure")
    page.locator(f'[data-setting="{_MODE}"]').click()
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    page.locator(f'[data-part="field/toggle"][data-field="{_MODE}"]').click()
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    page.locator("[data-commitsetting]").click()
    page.wait_for_timeout(1_100)

    page.locator("[data-save]").click()

    page.locator("#toastmsg", has_text="it takes a full address").wait_for()
    page.locator("#toastmsg", has_text="Saved").wait_for()
    page.wait_for_timeout(1_100)
    page.locator('[data-part="settings/search"], input[type="search"]').first.fill("plex_forward_url")
    row = page.locator(f'[data-setting="{_ADDRESS}"]')
    row.locator('[data-part="setting/not-saved"]').wait_for()
    row.click()
    page.locator('#sheetin [data-part="field/not-saved"]', has_text="it takes a full address").wait_for()


@pytest.mark.usefixtures("config_files")
def test_a_setting_saved_while_its_page_is_loaded_again_is_said(app_server: AppServer, signed_in_page: Page) -> None:
    """The write was taken, its answer lost with the page, and nothing ever said it."""
    page = signed_in_page
    page.mouse.click(*_edit_text(page, app_server, _ADDRESS, "https://example.org"))
    page.locator("[data-save]").wait_for()
    page.wait_for_timeout(1_100)
    taken: list[int] = []

    def lose_the_answer(route: Route) -> None:
        """Let the server take the write, and never tell the page."""
        taken.append(route.fetch().status)

    page.route("**/api/v1/config/files/**", lose_the_answer, times=1)
    page.locator("[data-save]").click()
    page.wait_for_timeout(500)
    assert taken == [200]

    page.reload()

    page.locator("#toastmsg", has_text="Saved").wait_for()
    assert page.evaluate("fetch('/api/v1/config/schema').then((one) => one.text())").count("https://example.org") == 1


def test_two_rescrapes_tapped_a_moment_apart_are_one_run(app_server: AppServer, signed_in_page: Page) -> None:
    """Two requests leave, the first one answered: the second joins the run asked by the first."""
    page = signed_in_page
    page.goto(app_server.origin + "/media/tmdb/949")
    button = page.locator("[data-rescrape]").first
    button.wait_for()
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    runs: list[str] = []
    page.on(
        "response",
        lambda answer: runs.append(answer.json()["runUid"]) if answer.url.split("?")[0].endswith("/rescrape") else None,
    )

    button.click()
    page.wait_for_timeout(800)
    button.click()
    page.wait_for_timeout(1_000)

    assert len(runs) >= 1
    assert len(set(runs)) == 1


def test_a_sign_out_not_confirmed_is_asked_again_from_the_sign_in_page(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The sign-in page said the session was perhaps still open, it was, and nothing there could close it."""
    page = signed_in_page
    page.route("**/api/v1/auth/logout", lambda route: route.fulfill(status=502, body=""), times=1)
    page.goto(app_server.origin + "/account")
    page.locator("[data-signout]").click()
    page.locator('[data-part="login/reason"]', has_text="Sign-out not confirmed").wait_for()
    assert page.request.get(app_server.origin + "/api/v1/auth/me").status == 200

    page.locator('[data-part="login/signout-retry"]').click()

    page.locator('[data-part="login/reason"]', has_text="your session is closed").wait_for()
    assert page.locator('[data-part="login/signout-retry"]').is_hidden()
    assert page.request.get(app_server.origin + "/api/v1/auth/me").status == 401
