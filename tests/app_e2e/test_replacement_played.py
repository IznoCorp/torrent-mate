"""A held film is replaced, from the tap on its sheet to what Plex answers, and no screen contradicts another."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.acquire.events import AcquisitionChanged
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.film_ending import FilmJourneys, FollowEnding
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.several_world import Downloads, Several, Wanted, streaming
from tests.app_e2e.test_several_at_once import downloads

if TYPE_CHECKING:
    from playwright.sync_api import Page

__all__ = ["downloads"]

pytestmark = pytest.mark.app_e2e

_SHEET: Final = "/media/tmdb/949?kind=movie"

#: How long the interface lets what it has just drawn settle before it takes a tap there.
_SETTLED_MS: Final = 800

#: What the journey says of the copy in place, before and after the new one takes its place.
_STAYS: Final = "it stays in the library until the new one is filed"
_TOOK_ITS_PLACE: Final = "took the place of the version the library held"


class _NoEndedShow:
    """No show is over: the medium of this play is a film."""

    def end(self, *_args: object, **_kwargs: object) -> bool:
        """Say that nothing ended."""
        return False


def _asked(page: Page, origin: str) -> None:
    """Ask the replacement from the film's sheet, its dialog read.

    Args:
        page: The page.
        origin: The server's.
    """
    page.goto(origin + _SHEET)
    act = page.locator("[data-replacefilm]").first
    act.wait_for()
    page.wait_for_timeout(_SETTLED_MS)
    act.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_text("The version in place stays in the library until the new one is filed").wait_for()
    page.wait_for_timeout(_SETTLED_MS)
    with page.expect_response(lambda one: one.url.endswith("/acquisition/replacements")) as asked:
        dialog.get_by_role("button", name="Replace", exact=True).click()
    assert asked.value.ok, asked.value.text()


def _request_of(play: Several, config: Config) -> Wanted:
    """Read the request the act wrote, and end the search the supervisor would have run for it.

    Args:
        play: The stores.
        config: The server's configuration.

    Returns:
        The request.
    """
    film = Wanted("Heat", MediaRef(tmdb_id=949), "movie", info_hash="c3" * 20)
    with play.acquire() as store:
        follow = store.follow.find_by_ref(film.ref, kind="movie")
    assert follow is not None and follow.id is not None
    film.follow = follow.id
    assert config.acquire.db_path is not None
    with closing(sqlite3.connect(config.acquire.db_path)) as stored:
        film.row = stored.execute("SELECT id FROM wanted WHERE followed_id = ?", (film.follow,)).fetchone()[0]
    with closing(sqlite3.connect(config.app_db_path)) as stored, stored:
        stored.execute("DELETE FROM run_request")
    return film


def _took_its_place(play: Several) -> None:
    """The dispatch files the new copy in place of the former one: the library holds one file of the film."""
    with play.library() as index:
        index.conn.execute(
            "DELETE FROM media_file WHERE id = (SELECT MIN(f.id) FROM media_file f "
            "JOIN media_release r ON r.id = f.release_id JOIN media_item i ON i.id = r.item_id WHERE i.title = 'Heat')"
        )


@pytest.mark.parametrize("width", [390, 1440])
def test_a_replacement_is_followed_to_its_end_and_nothing_contradicts_it(
    downloads: Downloads, app_server: AppServer, test_config: Config, signed_in_page: Page, width: int
) -> None:
    """Filed, its journey still said the copy in place would stay until then, and its sheet led nowhere."""
    sheet, origin = signed_in_page, app_server.origin
    sheet.set_viewport_size({"width": width, "height": 844})
    play = streaming(test_config, downloads)
    _asked(sheet, origin)
    film = _request_of(play, test_config)
    play.tell(AcquisitionChanged(media_ref=film.ref))
    lists = sheet.context.new_page()
    lists.goto(f"{origin}/acquisition?tab=now")

    def journey_says(said: str, never: str) -> None:
        """Open the journey from the sheet, as a person does, and read what becomes of the copy in place."""
        sheet.goto(origin + _SHEET)
        sheet.locator('[data-part="sheet/action"][data-panel]').first.click()
        panel = sheet.locator('[data-part="sheet"]').last
        panel.get_by_role("button", name="See the journey", exact=True).click()
        panel.get_by_text(said).wait_for()
        assert never not in panel.inner_text()

    card = lists.locator('[data-part="card"]', has_text="Heat")
    card.get_by_text("waiting for a search").wait_for()
    journey_says(_STAYS, _TOOK_ITS_PLACE)

    play.taken(film, 0.4)
    card.get_by_text("downloading · 40%").wait_for()
    play.arrived(film)
    card.get_by_text("identifying").first.wait_for()
    journey_says(_STAYS, _TOOK_ITS_PLACE)

    play.filed(film, [])
    _took_its_place(play)
    card.get_by_text("verifying in Plex").first.wait_for()
    assert play.held(film) == 1
    journey_says(_TOOK_ITS_PLACE, _STAYS)

    with closing(AppStore(test_config.app_db_path)) as store:
        journeys = FilmJourneys(test_config.app_db_path)
        FollowEnding(
            store.tunnels,
            lambda: build_acquire_store(test_config.acquire),
            journeys.on_their_way,
            _NoEndedShow(),  # type: ignore[arg-type]
            test_config.paths.data_dir,
        ).subscribe(play.bus)
        play.in_plex(film)
    card.wait_for(state="detached")
    lists.goto(f"{origin}/acquisition?tab=follows")
    lists.get_by_text("No follows.").first.wait_for()
    sheet.goto(origin + _SHEET)
    # ITS REPLACEMENT ENDED: another may be asked.
    sheet.locator("[data-replacefilm]").first.wait_for()
    assert sheet.locator('[data-part="sheet/action"][data-panel]').count() == 0
