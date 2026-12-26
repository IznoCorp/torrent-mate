"""The acquisition surfaces behind v1: the follows, the releases and the suggestions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.app_e2e.conftest import AppServer, assert_the_app_document

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

#: The height under which the empty note's sentence holds on one line: its line is under 20 px.
_ONE_LINE_PX = 30


def test_the_empty_follows_say_how_to_add_one_on_one_line(app_server: AppServer, signed_in_page: Page) -> None:
    """On a desktop the sentence naming the « + » is one line, not one per piece of it."""
    page = signed_in_page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(app_server.origin + "/acquisition")
    note = page.locator('[data-part="empty-state"]')
    note.get_by_text("adds a movie or a series").wait_for()

    height = note.evaluate(
        """node => {
            const sentence = document.createRange();
            sentence.setStartAfter(node.firstElementChild);
            sentence.setEndAfter(node.lastChild);
            return sentence.getBoundingClientRect().height;
        }"""
    )
    assert height < _ONE_LINE_PX
    assert_the_app_document(page)


def test_the_releases_of_a_title_nothing_seeks_blame_no_profile(app_server: AppServer, signed_in_page: Page) -> None:
    """A library film no follow carries: nothing is being acquired, and the screen says that, with no search age.

    It said « 0 candidates kept by the quality profile » and offered to widen the profile, blaming it for an
    emptiness that is « nothing is sought » (journeys of 2026-12-25).
    """
    page = signed_in_page
    page.goto(app_server.origin + "/releases/" + app_server.library.movie)
    count = page.locator('[data-part="result/count"]')
    count.get_by_text("Nothing is being acquired for this title").wait_for()

    assert "min ago" not in count.inner_text()
    assert "kept by the quality profile" not in count.inner_text()
    # The note offering the profile is not drawn: the profile turned nothing down.
    assert page.locator('[data-part="empty-state"]').filter(has=page.locator("[data-profile]")).count() == 0


@pytest.mark.usefixtures("a_recommender")
def test_the_end_of_the_suggestions_speaks_of_no_mockup(app_server: AppServer, signed_in_page: Page) -> None:
    """Behind v1 the reserve is the server's: no sentence says a mockup loaded it."""
    page = signed_in_page
    with page.expect_response(lambda response: "/api/v1/acquisition/suggestions" in response.url) as suggestions:
        page.goto(app_server.origin + "/discover")
    assert suggestions.value.status == 200
    note = page.locator('[data-part="empty-state"]')
    note.wait_for()

    assert "mockup" not in page.locator("body").inner_text()
    # An empty reserve: nothing was seen, and nothing waits to be loaded.
    assert note.inner_text().strip() == "No suggestion for the moment."
    assert page.locator("[data-sugmore]").count() == 0


def test_an_empty_deck_with_no_source_says_so_and_names_what_each_lacks(
    app_server: AppServer, signed_in_page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D25: nothing recommends, so no refresh will fill the deck: the note says it, not « for the moment ».

    Only Trakt is named: OMDb answers no recommendation, so its key is no remedy (dev audit r874).
    """
    monkeypatch.delenv("TRAKT_CLIENT_ID", raising=False)
    monkeypatch.delenv("OMDB_API_KEY", raising=False)
    page = signed_in_page
    with page.expect_response(lambda response: "/api/v1/acquisition/suggestions" in response.url) as suggestions:
        page.goto(app_server.origin + "/discover")
    assert suggestions.value.status == 200
    note = page.locator('[data-part="empty-state"]')
    note.wait_for()

    text = note.inner_text()
    assert "No suggestion can come." in text
    assert 'Trakt: "Trakt client ID" is missing' in text
    assert "OMDb" not in text
    assert "for the moment" not in text


def test_suggestions_still_being_read_are_not_called_empty(app_server: AppServer, signed_in_page: Page) -> None:
    """A read that has not answered says nothing of the reserve: not that it holds no suggestion."""
    page = signed_in_page
    # Held for ever: the request is never continued.
    page.route("**/api/v1/acquisition/suggestions*", lambda route: None)
    page.goto(app_server.origin + "/discover")
    page.get_by_text("Reading suggestions…").wait_for()

    assert page.locator('#sugitems [data-part="empty-state"]').count() == 0
