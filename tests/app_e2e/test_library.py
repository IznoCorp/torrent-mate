"""The library surface: the listing (``readLibraryItems``) and its categories, read from v1's ``library.db``."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import pytest

from tests.app_e2e.conftest import AppServer, assert_the_app_document

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from personalscraper.conf.models.config import Config

pytestmark = pytest.mark.app_e2e


def test_the_library_lists_the_seeded_titles(app_server: AppServer, signed_in_page: Page) -> None:
    """``/media`` draws the titles v1 reads from the seeded ``library.db``, and only them."""
    page = signed_in_page
    with page.expect_response(lambda response: "/api/v1/library/items" in response.url) as items:
        page.goto(app_server.origin + "/media")

    assert items.value.status == 200
    assert items.value.json()["total"] == 2
    body = page.locator('[data-part="surface/body"]')
    body.get_by_text(app_server.library.movie, exact=True).wait_for()
    assert body.get_by_text(app_server.library.show, exact=True).is_visible()
    assert_the_app_document(page)


def test_the_end_of_the_listing_speaks_of_no_sample(app_server: AppServer, signed_in_page: Page) -> None:
    """Behind v1 the whole library is listed: no sentence says it is a mockup's sample."""
    page = signed_in_page
    page.goto(app_server.origin + "/media")
    page.locator('[data-part="surface/body"]').get_by_text(app_server.library.movie, exact=True).wait_for()

    assert "mockup" not in page.locator("body").inner_text()


def test_an_empty_library_says_so_across_the_listing(
    app_server: AppServer, signed_in_page: Page, test_config: Config
) -> None:
    """A library with no title says so on the listing's width, and speaks of no mockup."""
    assert test_config.indexer.db_path is not None
    index = sqlite3.connect(test_config.indexer.db_path)
    index.execute("DELETE FROM media_file")
    index.execute("DELETE FROM media_item")
    index.commit()
    index.close()
    page = signed_in_page
    page.goto(app_server.origin + "/media")
    note = page.locator('[data-part="empty-state"]')
    note.wait_for()

    assert "mockup" not in page.locator("body").inner_text()
    listing = page.locator("#libitems").bounding_box()
    box = note.bounding_box()
    assert listing is not None and box is not None
    assert box["width"] == pytest.approx(listing["width"], abs=1)


def test_the_incomplete_lens_counts_what_the_server_answers(app_server: AppServer, signed_in_page: Page) -> None:
    """The lens' figure is the number of shows v1 answers, never the mockup's."""
    page = signed_in_page
    with page.expect_response(lambda response: response.url.endswith("/api/v1/library/incomplete")) as incomplete:
        page.goto(app_server.origin + "/media")
    shows = len(incomplete.value.json())
    page.locator('[data-part="surface/body"]').get_by_text(app_server.library.movie, exact=True).wait_for()

    badge = page.locator('[data-lens="inc"] [data-part="segment/count"]')
    assert badge.all_inner_texts() == ([str(shows)] if shows else [])


def test_a_sheet_never_refreshed_states_no_date(app_server: AppServer, signed_in_page: Page) -> None:
    """A medium v1 holds no refresh date for shows no « Metadata refreshed » row."""
    page = signed_in_page
    with page.expect_response(lambda response: response.url.endswith("/api/v1/media/tmdb/949")) as sheet:
        page.goto(app_server.origin + "/media/tmdb/949")
    assert sheet.value.status == 200
    page.get_by_text("tt0113277", exact=True).wait_for()

    assert page.locator('[data-part="media/refreshed"]').count() == 0
