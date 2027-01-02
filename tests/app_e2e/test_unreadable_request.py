"""A damaged row played whole: its card says it at both widths, and asking again repairs it.

The row is written damaged in the server's own store; the ask is tapped on the built application and the search it
queues runs through the worker's body (:mod:`tests.app_e2e.acts_world`). Every title is invented.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.acquire.desired import source_criteria_from_json
from personalscraper.acquire.domain import WantedItem
from personalscraper.conf.models.config import Config
from tests.app_e2e.acts_world import (
    HARBOUR,
    Tracker,
    airing,
    downloads_fixture,
    follow,
    hold,
    screen,
    work,
)
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.several_world import Downloads, streaming

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = pytest.mark.app_e2e

__all__ = ["downloads_fixture"]

_CARD: Final = '[data-part="card"]'
_SAID: Final = "Réglages illisibles"  # french-ok: the rendered card
_ASK: Final = "Redemander"  # french-ok: the rendered button


@pytest.mark.parametrize("width", [390, 1440])
def test_a_damaged_row_is_said_on_its_card_and_asking_again_repairs_it(
    downloads: Downloads, app_server: AppServer, browser: Browser, test_config: Config, width: int
) -> None:
    """« À traiter » says it, its panel asks again, and the row is searched."""
    play = streaming(test_config, downloads)
    play.member()
    hold(play, HARBOUR, [1, 2])
    followed = follow(play, HARBOUR, 2)
    with play.acquire() as store:
        row = store.wanted.add(
            WantedItem(
                media_ref=HARBOUR,
                kind="episode",
                status="pending",
                enqueued_at=int(time.time()) - 3_600,
                season=1,
                episode=3,
                criteria_json="{damaged",
                followed_id=followed,
            )
        )
    tracker = Tracker(catalogue=airing(HARBOUR, 3), releases=[(HARBOUR, 3)])

    with screen(browser, app_server, play, "unreadable", "fr", width) as view:
        view.go("/acquisition?tab=todo")
        view.until(_SAID, part=_CARD)
        view.keep("card")
        # THE CARD HOLDS NO ACT: its panel does.
        assert view.page.locator(_CARD).last.get_by_role("button", name=_ASK, exact=True).count() == 0
        view.page.locator(_CARD).last.click()
        view.page.get_by_role("button", name=_ASK, exact=True).last.wait_for()
        view.keep("panel")
        view.page.get_by_role("button", name=_ASK, exact=True).last.click()
        assert work(play, tracker) == [0]
        view.go("/acquisition?tab=todo")
        view.until(gone=(_SAID,))

    with play.acquire() as store:
        item = store.wanted.get(row)
    assert item is not None
    source_criteria_from_json(item.criteria_json)  # reads again
    assert item.status == "grabbed"
