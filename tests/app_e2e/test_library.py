"""The library surface: the listing (``readLibraryItems``) and its categories, read from v1's ``library.db``."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from tests.app_e2e.conftest import AppServer
from tests.unit.app.library.world import catalogued

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from personalscraper.conf.models.config import Config

pytestmark = pytest.mark.app_e2e

#: The least height one landmark of the list's index is given, in pixels: under it the marks cover one another.
_LEAST_PLACE_PX = 10

#: What the index may take to measure itself again.
_SETTLED_MS = 300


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


def test_the_end_of_the_listing_speaks_of_no_sample(app_server: AppServer, signed_in_page: Page) -> None:
    """Behind v1 the whole library is listed: no sentence says it is a mockup's sample."""
    page = signed_in_page
    page.goto(app_server.origin + "/media")
    page.locator('[data-part="surface/body"]').get_by_text(app_server.library.movie, exact=True).wait_for()

    assert "mockup" not in page.locator("body").inner_text()
    assert page.locator('[data-selmode="1"]').is_visible()


def test_a_column_of_the_desktop_table_orders_the_library_by_the_server(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """On a desktop the list is a table: a header asks v1 for its order, the address says it, a reload keeps it."""
    from playwright.sync_api import expect  # noqa: PLC0415

    page = signed_in_page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(app_server.origin + "/media?mode=list")
    rows = page.locator('[data-part="table/title"]')
    rows.first.wait_for()
    for asked, order in (("sort=kind", 0), ("sort=kind&reversed=1", 1)):
        with page.expect_response(lambda one, asked=asked: f"/library/items?{asked}&" in one.url) as answered:
            page.locator('[data-sort-column="kind"]').click()
        assert answered.value.status == 200
        names = [app_server.library.movie, app_server.library.show]
        expect(rows.first).to_have_text(names[order])
    page.reload()
    rows.first.wait_for()
    assert "sort=kind&reversed=true" in page.url
    assert rows.first.text_content() == app_server.library.show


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
    # Nothing is shown: there is nothing to select, once the listing has answered.
    page.locator('[data-selmode="1"]').wait_for(state="detached")


def test_the_incomplete_lens_counts_what_the_server_answers(
    app_server: AppServer, signed_in_page: Page, test_config: Config
) -> None:
    """The lens' badge and its count line say how many shows v1 answers, never the mockup's figure."""
    assert test_config.acquire.db_path is not None
    # The seeded show holds two episodes of the three that aired: v1 answers it as incomplete.
    store = CatalogueStore(test_config.acquire.db_path)
    catalogued(store, "tvdb", "404040", {1: [date(2020, 1, 1)] * 3})
    store.close()
    page = signed_in_page
    with page.expect_response(lambda response: response.url.endswith("/api/v1/library/incomplete")) as incomplete:
        page.goto(app_server.origin + "/media")
    assert len(incomplete.value.json()) == 1
    badge = page.locator('[data-lens="inc"] [data-part="segment/count"]')
    badge.wait_for()
    assert badge.inner_text() == "1"

    page.locator('[data-lens="inc"]').click()

    count = page.locator('[data-part="count-line/count"]')
    count.wait_for()
    assert count.inner_text() == "1"


def test_a_sheet_never_refreshed_states_no_date(app_server: AppServer, signed_in_page: Page) -> None:
    """A medium v1 holds no refresh date for shows no « Metadata refreshed » row."""
    page = signed_in_page
    with page.expect_response(lambda response: response.url.endswith("/api/v1/media/tmdb/949")) as sheet:
        page.goto(app_server.origin + "/media/tmdb/949")
    assert sheet.value.status == 200
    page.get_by_text("tt0113277", exact=True).wait_for()

    assert page.locator('[data-part="media/refreshed"]').count() == 0


def _shelve_a_long_library(index: Path) -> None:
    """Add sixty films, ten letters of titles over five months: enough for the list to draw its index.

    Args:
        index: The lane's ``library.db``.
    """
    with closing(sqlite3.connect(index)) as library, library:
        for rank in range(60):
            film = library.execute(
                "INSERT INTO media_item(kind, title, title_sort, year, category_id, date_created, date_modified,"
                " external_ids_json, artwork_json) VALUES ('movie', ?, ?, 2020, 'movies', ?, 0, ?, '{}')",
                (
                    title := f"{'ABCDFGKMRS'[rank % 10]}lpha {rank}",
                    title,
                    1_700_000_000 + rank % 5 * 31 * 86_400,
                    json.dumps({"tmdb": {"series_id": str(1000 + rank), "episode_id": None}}),
                ),
            ).lastrowid
            release = library.execute(
                "INSERT INTO media_release(item_id, quality) VALUES (?, '1080p')", (film,)
            ).lastrowid
            library.execute(
                "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, oshash, scan_generation,"
                " last_verified_at) SELECT ?, MIN(id), ?, 1, 1, '0', 1, 1 FROM path",
                (release, f"{film}.mkv"),
            )


def test_the_index_of_a_long_list_keeps_its_height_from_one_list_to_another(
    app_server: AppServer, signed_in_page: Page, test_config: Config
) -> None:
    """Opened again with its landmarks known, the list drew its index 0 px high: its marks on top of one another."""
    assert test_config.indexer.db_path is not None
    _shelve_a_long_library(Path(test_config.indexer.db_path))
    page = signed_in_page
    page.goto(app_server.origin + "/media")
    rail = page.locator('[data-part="scroll-index"]')

    def place() -> float:
        """Read the room each landmark has once the index of the list on screen is drawn."""
        rail.wait_for(state="attached")
        page.wait_for_timeout(_SETTLED_MS)
        box = rail.bounding_box()
        assert box is not None
        return box["height"] / rail.locator("> span[aria-hidden]").count()

    first = place()
    assert first > _LEAST_PLACE_PX
    for lens in ("rec", "cat", "rec", "cat"):
        page.locator(f'[data-lens="{lens}"]').click()
        assert place() > _LEAST_PLACE_PX, f"after « {lens} »"
    assert place() == pytest.approx(first, abs=1)
