"""« Follow it again » on a show held and no longer followed, played whole: the sheet, the card, the tally.

The tap is made on the built application over the real v1 server, and the first pass it queues runs through the
worker's body with the real detection, search and grab (:mod:`tests.app_e2e.acts_world`). Every title is invented.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.conf.models.config import Config
from tests.app_e2e.acts_world import (
    HARBOUR,
    Screen,
    Tracker,
    airing,
    downloads_fixture,
    follow,
    hold,
    screen,
    work,
)
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.several_world import Downloads, Several, streaming

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = pytest.mark.app_e2e

__all__ = ["downloads_fixture"]

_SHEET: Final = f"/media/tvdb/{HARBOUR.tvdb_id}?kind=show"
_CARD: Final = '[data-part="card"]'
_SCREEN: Final = '[data-part="screen"]'
_AGAIN: Final = '[data-part="sheet/actions"] [data-follow]'


def _unfollowed(downloads: Downloads, app_server: AppServer, view: Screen, play: Several) -> None:
    """The show was followed, and its follow was removed as the interface removes it."""
    follow(play, HARBOUR, 4)
    answer = view.page.request.delete(
        f"{app_server.origin}/api/v1/acquisition/followed/tvdb:{HARBOUR.tvdb_id}",
        headers={"Origin": app_server.origin, "Idempotency-Key": "removed-before"},
    )
    assert answer.ok, answer.text()


def _held(downloads: Downloads, test_config: Config) -> Several:
    """The stores, with two episodes of the show in the library."""
    play = streaming(test_config, downloads)
    play.member()
    hold(play, HARBOUR, [1, 2])
    return play


@pytest.mark.parametrize(("lang", "width", "offered"), [("en", 390, True), ("fr", 1280, False)])
def test_following_again_searches_what_misses_and_every_screen_says_it(
    downloads: Downloads,
    app_server: AppServer,
    browser: Browser,
    test_config: Config,
    lang: str,
    width: int,
    offered: bool,
) -> None:
    """The two missing episodes are taken where the tracker offers them, and waited for where it does not."""
    play = _held(downloads, test_config)
    tracker = Tracker(catalogue=airing(HARBOUR, 4), releases=[(HARBOUR, 3), (HARBOUR, 4)] if offered else [])
    words = {
        "en": {
            "label": "Owned",
            "again": "Follow it again",
            "owned": "Owned 2",
            "card": ("2/4 · 2 on the way", "Being acquired"),
            "sheet": ("Owned 2", "2 ON THE WAY", "Being acquired"),
            "panel": ("2/4 episodes · 2 on the way", "Being acquired"),
        },
        "fr": {
            "label": "Possédés",  # french-ok: the rendered sheet
            "again": "Relancer le suivi",  # french-ok: the rendered button
            "owned": "Possédés 2",  # french-ok: the rendered sheet
            "card": ("2/4", "En attente de torrent", "rien trouvé"),  # french-ok: the rendered card
            "sheet": ("Possédés 2", "en attente de torrent"),  # french-ok: the rendered sheet
            "panel": ("2/4 épisodes", "Aucune release trouvée"),  # french-ok: the rendered panel
        },
    }[lang]

    with screen(browser, app_server, play, f"follow-again-{'found' if offered else 'none'}", lang, width) as view:
        _unfollowed(downloads, app_server, view, play)
        view.go(_SHEET)
        view.until(words["again"], words["owned"], part=_SCREEN)
        view.keep("sheet-before", at=words["label"])
        view.page.locator(_AGAIN).click()
        view.until(words["owned"], part=_SCREEN, gone=(words["again"],))
        view.keep("sheet-tapped", at=words["label"])
        assert work(play, tracker) == [0]
        view.until(*words["sheet"], part=_SCREEN, gone=(words["again"],))

        view.go("/acquisition?tab=follows")
        view.until(*words["card"], part=_CARD)
        view.keep("follows")
        view.page.locator(_CARD).first.click(position={"x": 250, "y": 30})
        view.until(*words["panel"])
        view.keep("panel")
        view.go(_SHEET)
        view.until(*words["sheet"], part=_SCREEN)
        view.keep("sheet-after", at=words["label"])


@pytest.mark.parametrize(("lang", "width"), [("en", 390), ("fr", 1280)])
def test_what_is_held_stays_held_while_the_new_follow_has_no_catalogue(
    downloads: Downloads,
    app_server: AppServer,
    browser: Browser,
    test_config: Config,
    lang: str,
    width: int,
) -> None:
    """A show never followed, whose provider lists no episode yet: the sheet said it held none the moment after."""
    play = _held(downloads, test_config)
    words = {
        "en": ("Follow it again", "Owned 2", "SEASON 1", "Pause"),
        "fr": ("Relancer le suivi", "Possédés 2", "SAISON 1", "Mettre en pause"),  # french-ok: the rendered sheet
    }[lang]
    again, owned, season, followed = words

    with screen(browser, app_server, play, "follow-again-no-catalogue", lang, width) as view:
        view.go(_SHEET)
        view.until(again, owned, season, part=_SCREEN)
        view.page.locator(_AGAIN).click()
        view.until(followed, part=_SCREEN)
        view.page.wait_for_load_state("networkidle")
        view.keep("sheet-tapped", at=owned.split()[0])
        view.until(owned, season, part=_SCREEN)
        view.go(_SHEET)
        view.until(followed, owned, season, part=_SCREEN)
        view.keep("sheet-reopened", at=owned.split()[0])
