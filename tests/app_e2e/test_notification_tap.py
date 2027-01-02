"""A notification tapped while the application is open: the window goes there by its own router, and loses nothing.

The built worker and the built page, in a real browser. What the browser alone may do is stood in for: the tap itself,
and the focus it grants. No push is sent, and nothing leaves the machine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page, Worker

pytestmark = pytest.mark.app_e2e

_TO_HANDLE: Final = "/acquisition?tab=todo"
_LIBRARY: Final = "/media"

#: The tap: the worker's own listener, its focus granted. Resolves once the worker has done with it.
_TAP: Final = """
async ([link, timestamp]) => {
  WindowClient.prototype.focus = async function () { return this; };
  const tap = new Event("notificationclick");
  tap.notification = { close: () => undefined, data: { link }, timestamp };
  let done;
  tap.waitUntil = (work) => { done = work; };
  self.dispatchEvent(tap);
  await done;
}
"""


def _with_its_worker(app_server: AppServer, page: Page, path: str) -> Worker:
    """Open the application at a path, its worker in charge of the page.

    Args:
        app_server: The running server.
        page: The signed-in page.
        path: Where it opens.

    Returns:
        The worker.
    """
    page.goto(app_server.origin + path)
    page.evaluate(
        """async () => {
          await navigator.serviceWorker.register("/sw.js");
          await navigator.serviceWorker.ready;
          if (navigator.serviceWorker.controller === null)
            await new Promise((claimed) => navigator.serviceWorker.addEventListener("controllerchange", claimed));
        }"""
    )
    page.evaluate("() => { window.sameDocument = true; }")
    return page.context.service_workers[0]


def _same_document(page: Page) -> bool:
    """Whether the page was not loaded again since its worker was in charge.

    Args:
        page: The page.

    Returns:
        It.
    """
    return bool(page.evaluate("() => window.sameDocument === true"))


def _a_weight_typed(page: Page) -> str:
    """Type a weight in « Classement des releases », and leave it unsaved.

    Args:
        page: The page, on the ranking.

    Returns:
        What was typed.
    """
    field = page.locator('[data-part="ranking/criterion"] input[type="number"]').first
    field.wait_for()
    typed = str(int(field.input_value()) + 3)
    field.fill(typed)
    return typed


def test_a_tap_asks_before_it_leaves_what_is_not_saved(app_server: AppServer, signed_in_page: Page) -> None:
    """A weight typed: the usual question; stayed, it is still there; tapped again and discarded, the tap arrives."""
    page = signed_in_page
    worker = _with_its_worker(app_server, page, "/settings/ranking")
    typed = _a_weight_typed(page)

    worker.evaluate(_TAP, [_TO_HANDLE, 1])
    choices = page.locator('[role="dialog"] button, [role="alertdialog"] button')
    choices.nth(2).wait_for()
    assert _same_document(page)
    assert choices.count() == 3
    worker.evaluate(_TAP, [_LIBRARY, 3])  # another notification while the question stands: it is asked for that one
    page.wait_for_timeout(500)  # the question's own rise: a tap is refused while a layer moves
    assert (page.url, choices.count()) == (app_server.origin + "/settings/ranking", 3)
    choices.nth(2).click()
    page.locator('[data-part="dialog"][data-open]').wait_for(state="detached")
    field = page.locator('[data-part="ranking/criterion"] input[type="number"]').first
    assert (page.url, field.input_value()) == (app_server.origin + "/settings/ranking", typed)

    worker.evaluate(_TAP, [_TO_HANDLE, 2])
    choices.nth(1).wait_for()
    page.wait_for_timeout(500)
    choices.nth(1).click()
    page.wait_for_url(app_server.origin + _TO_HANDLE)
    assert _same_document(page)


def test_a_tap_received_twice_arrives_once(app_server: AppServer, signed_in_page: Page) -> None:
    """Nothing to save: it goes there at once, nothing loaded again, and one Retour gives the page back."""
    page = signed_in_page
    worker = _with_its_worker(app_server, page, "/system")
    held = page.evaluate("() => history.length")
    worker.evaluate(_TAP, [_TO_HANDLE, 1])
    worker.evaluate(_TAP, [_TO_HANDLE, 1])
    page.wait_for_url(app_server.origin + _TO_HANDLE)
    assert _same_document(page)
    assert page.evaluate("() => history.length") == held + 1
    page.go_back()
    page.wait_for_url(app_server.origin + "/system")


def test_a_tap_opens_a_screen_and_a_panel_over_what_is_drawn(app_server: AppServer, signed_in_page: Page) -> None:
    """A medium's sheet, a page's root, then a role's panel: each is drawn, by the router."""
    page = signed_in_page
    worker = _with_its_worker(app_server, page, "/system")
    worker.evaluate(_TAP, ["/media/tvdb/81189?kind=show", 1])
    page.wait_for_url("**/media/tvdb/81189?kind=show")
    worker.evaluate(_TAP, [_LIBRARY, 2])
    page.wait_for_url(lambda url: url.startswith(app_server.origin + _LIBRARY) and "/tvdb/" not in url)
    made = page.request.post(
        app_server.origin + "/api/v1/roles",
        data={"name": "Guests", "rights": []},
        headers={"Origin": app_server.origin, "Idempotency-Key": "a-role"},
    )
    worker.evaluate(_TAP, [f"/accounts?panel=role:{made.json()['id']}", 3])
    page.locator("#sheetin").get_by_text("Guests").first.wait_for()
    page.go_back()
    page.wait_for_url(lambda url: url.endswith("/accounts"))
    assert _same_document(page)


@pytest.mark.parametrize("silent", ["a page of before", "the sign-in screen"])
def test_a_window_that_does_not_answer_still_arrives(app_server: AppServer, signed_in_page: Page, silent: str) -> None:
    """The navigation of today, after a short wait or at once."""
    page = signed_in_page
    if silent == "a page of before":
        page.add_init_script(
            "navigator.serviceWorker.addEventListener('message', (said) => said.stopImmediatePropagation());"
        )
    worker = _with_its_worker(app_server, page, "/system")
    if silent == "the sign-in screen":
        page.evaluate("() => { document.getElementById('login').hidden = false; }")
    worker.evaluate(_TAP, [_TO_HANDLE, 1])
    page.wait_for_url(app_server.origin + _TO_HANDLE)
    assert not _same_document(page)


@pytest.mark.parametrize(
    ("link", "says"),
    [
        ("/media/tmdb/999999?kind=movie", "This title is unknown"),
        ("/acquisition?tab=todo&panel=journey:gone", "This is no longer under way"),
        ("/run/gone", "This pass does not exist"),
    ],
    ids=["a title deleted since", "a question settled since", "a run forgotten since"],
)
@pytest.mark.parametrize("is_open", [True, False], ids=["the application open", "closed"])
def test_a_tap_on_what_is_gone_since_says_so(
    app_server: AppServer, signed_in_page: Page, link: str, says: str, is_open: bool
) -> None:
    """Never an empty page: what the notification spoke of is gone, and the page says it."""
    page = signed_in_page
    page.set_viewport_size({"width": 390, "height": 844})
    if is_open:
        _with_its_worker(app_server, page, "/system").evaluate(_TAP, [link, 1])
    else:
        page.goto(app_server.origin + link)
    page.get_by_text(says).first.wait_for()
