"""« Check now » played whole: the tap, the figures as they fill in, and what every screen says once it has ended.

The tap is made on the built application over the real v1 server, and the check it queues runs through the worker's
body with the real detection, search and grab (:mod:`tests.app_e2e.acts_world`). Every title is invented.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.acquire.cost_limits import CostLimits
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
    from playwright.sync_api import Browser, Route

pytestmark = pytest.mark.app_e2e

__all__ = ["downloads_fixture"]

_SHEET: Final = f"/media/tvdb/{HARBOUR.tvdb_id}?kind=show"
_FIGURES: Final = '[data-part="levers/figures"]'
_CARD: Final = '[data-part="card"]'
_SCREEN: Final = '[data-part="screen"]'


def _played(downloads: Downloads, test_config: Config, out: int = 4) -> tuple[Several, Tracker]:
    """A show followed and held to its second episode, which the screens call up to date; then more air.

    Args:
        downloads: The client.
        test_config: The server's configuration.
        out: How many episodes are out when the check is asked.

    Returns:
        The stores, and what the check is answered.
    """
    play = streaming(test_config, downloads)
    play.member()
    hold(play, HARBOUR, [1, 2])
    follow(play, HARBOUR, 2)
    return play, Tracker(catalogue=airing(HARBOUR, out), releases=[(HARBOUR, 3), (HARBOUR, 4)])


def _tap(view: Screen) -> None:
    """Ask the check: from the « ⋮ » sheet on a phone, from System's pipeline on a desktop."""
    if view.name.endswith("-390"):
        view.go("/acquisition?tab=follows")
        view.until("Quiet Harbour", part=_CARD)
        view.page.locator("[data-more]").click()
    else:
        view.go("/system?section=pipeline")
    view.page.locator("[data-watch-now]").last.click()


def _status(uid_of: Several) -> list[tuple[int, str]]:
    """What the store holds of each request of the show."""
    with uid_of.acquire() as store:
        rows = store.wanted.list_for_followed(1, kind="episode")
    return sorted((row.episode or 0, row.status) for row in rows)


@pytest.mark.parametrize(("lang", "width"), [("en", 390), ("fr", 1280)])
def test_what_is_taken_is_said_alike_everywhere(
    downloads: Downloads, app_server: AppServer, browser: Browser, test_config: Config, lang: str, width: int
) -> None:
    """Two episodes detected, found and taken: the figures fill in, and the card, the sheet and the cards agree."""
    play, tracker = _played(downloads, test_config)
    words = {
        "en": {
            "going": "2 new films or episodes detected",
            "end": "2 new films or episodes detected, 2 available, 2 grabbed.",
            "card": ("2/4 · 2 on the way", "Being acquired"),
            "sheet": ("2 ON THE WAY", "Being acquired"),
            "moving": "downloading",
            "idle": "Nothing is blocked.",
            "owned": "Owned",
        },
        "fr": {
            "going": "2 nouveaux films ou épisodes détectés",  # french-ok: the rendered line
            "end": "2 nouveaux films ou épisodes détectés, 2 disponibles, 2 récupérés.",  # french-ok: rendered
            "card": ("2/4 · 2 en cours", "En cours d'acquisition"),  # french-ok: the rendered card
            "sheet": ("2 EN COURS", "En cours d'acquisition"),  # french-ok: the rendered sheet
            "moving": "téléchargement",  # french-ok: the rendered card
            "idle": "Rien n'est bloqué.",  # french-ok: the rendered line
            "owned": "Possédés",  # french-ok: the rendered sheet
        },
    }[lang]
    live: list[str] = []

    with screen(browser, app_server, play, "check-taken", lang, width) as view:
        _tap(view)

        def moved() -> None:
            """Read the line while the check goes."""
            view.page.wait_for_timeout(700)
            live.append(view.said(_FIGURES))
            view.keep(f"running-{len(live)}")

        tracker.moved = moved
        assert work(play, tracker) == [0]
        view.until(words["end"], part=_FIGURES)
        view.keep("ended")
        assert any(words["going"] in line and words["end"] not in line for line in live), live

        view.go("/acquisition?tab=follows")
        view.until(*words["card"], part=_CARD)
        view.keep("follows")
        view.go(_SHEET)
        view.until(*words["sheet"], part=_SCREEN)
        view.keep("sheet", at=words["owned"])
        view.go("/acquisition?tab=now")
        view.until("S01E03", "S01E04", words["moving"])
        assert view.page.locator(_CARD).count() == 2
        view.keep("in-progress")
        view.go("/acquisition?tab=todo")
        view.until(words["idle"])

    assert _status(play) == [(3, "grabbed"), (4, "grabbed")]


def test_nothing_new_is_said_and_asks_no_tracker(
    downloads: Downloads, app_server: AppServer, browser: Browser, test_config: Config
) -> None:
    """Nothing aired since: « nothing new », and the follow stays up to date."""
    play, tracker = _played(downloads, test_config, out=2)

    with screen(browser, app_server, play, "check-nothing", "fr", 390) as view:
        _tap(view)
        assert work(play, tracker) == [0]
        view.until("Rien de nouveau, 2 déjà possédés.", part=_FIGURES)  # french-ok: the rendered line
        view.keep("ended")
        view.go("/acquisition?tab=follows")
        view.until("2/2", "À jour", part=_CARD)  # french-ok: the rendered card
        view.go(_SHEET)
        view.until("Complétude 100 %", part=_SCREEN)  # french-ok: the rendered sheet
        view.keep("sheet", at="Possédés")  # french-ok: the rendered sheet
        view.go("/acquisition?tab=now")
        view.until("Rien en cours.")  # french-ok: the rendered line

    assert _status(play) == []


def test_a_limit_that_refuses_is_named_on_every_screen(
    downloads: Downloads, app_server: AppServer, browser: Browser, test_config: Config
) -> None:
    """Both releases are over the size of an episode: found by no screen, and held by every screen for that."""
    play, tracker = _played(downloads, test_config)
    tracker.limits = CostLimits(max_episode_gb=1, max_season_gb=50)

    with screen(browser, app_server, play, "check-limit", "en", 390) as view:
        _tap(view)
        assert work(play, tracker) == [0]
        view.until(
            "2 new films or episodes detected, 0 available, 0 grabbed.",
            "2 not grabbed — 2 releases above the maximum size of an episode (1 GB).",
            part=_FIGURES,
        )
        view.keep("ended")
        view.go("/acquisition?tab=follows")
        view.until("2/4 · 2 requested", "Waiting for a torrent", "above the maximum size", part=_CARD)
        view.keep("follows")
        view.go(_SHEET)
        view.until("2 REQUESTED", "waiting for a torrent", part=_SCREEN)
        view.keep("sheet", at="Owned")
        view.go("/acquisition?tab=todo")
        view.until("S01E03", "S01E04", "above 1 GB")
        view.keep("to-handle")

    assert _status(play) == [(3, "pending"), (4, "pending")]


def test_a_silent_tracker_is_said_as_an_error_and_never_as_nothing(
    downloads: Downloads, app_server: AppServer, browser: Browser, test_config: Config
) -> None:
    """The tracker does not answer: the line says the check failed and why, and no screen says « nothing found »."""
    play, tracker = _played(downloads, test_config)
    tracker.down = True

    with screen(browser, app_server, play, "check-silent", "fr", 1280) as view:
        _tap(view)
        assert work(play, tracker) == [1]
        view.until(
            "elle a échoué.",  # french-ok: the rendered line
            "aucun tracker n'a donné de réponse vérifiable",  # french-ok: the rendered line
            "2 nouveaux films ou épisodes détectés, 0 disponible, 0 récupéré.",  # french-ok: the rendered line
            part=_FIGURES,
        )
        view.keep("ended")
        view.go("/acquisition?tab=follows")
        view.until("sans conclusion", "Non vérifié", part=_CARD, gone=("rien trouvé",))  # french-ok: rendered
        view.keep("follows")
        view.go(_SHEET)
        view.until("non vérifié", part=_SCREEN, gone=("en attente de torrent",))  # french-ok: the rendered sheet
        view.keep("sheet", at="Possédés")  # french-ok: the rendered sheet

    assert _status(play) == [(3, "pending"), (4, "pending")]


def test_no_torrent_client_is_said_and_what_was_found_stays_to_grab(
    downloads: Downloads, app_server: AppServer, browser: Browser, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No client set: found and not taken, said with its reason, and « to grab » everywhere."""
    monkeypatch.setattr(test_config.torrent, "active", "")
    play, tracker = _played(downloads, test_config)
    tracker.client = False

    with screen(browser, app_server, play, "check-no-client", "en", 1280) as view:
        _tap(view)
        assert work(play, tracker) == [1]
        view.until("No torrent client is configured", "2 available, 0 grabbed.", part=_FIGURES)
        view.keep("ended")
        view.go("/acquisition?tab=follows")
        view.until("2/4 · 2 requested", "To grab", part=_CARD)
        view.keep("follows")
        view.go(_SHEET)
        view.until("To grab", "2 REQUESTED", part=_SCREEN)
        view.keep("sheet", at="Owned")

    assert _status(play) == [(3, "available"), (4, "available")]


def test_the_sheet_opened_before_the_schedules_are_read_does_not_promise_an_automatic_check(
    downloads: Downloads, app_server: AppServer, browser: Browser, test_config: Config
) -> None:
    """On a slow answer it said « runs automatically » right above « none: detection is switched off », for good."""
    play, _tracker = _played(downloads, test_config)

    with screen(browser, app_server, play, "check-slow-schedules", "en", 390) as view:
        held: list[Route] = []
        view.page.route("**/api/v1/maintenance/schedulers", held.append)
        view.go("/acquisition?tab=follows")
        view.until("Quiet Harbour", part=_CARD)
        view.page.locator("[data-more]").click()
        view.until("Check now", part='[data-part="sheet"]')
        deadline = time.monotonic() + 5
        while not held and time.monotonic() < deadline:
            view.page.wait_for_timeout(50)
        assert held, "the schedules were never asked"
        for route in held:
            route.continue_()
        view.page.unroute("**/api/v1/maintenance/schedulers")

        view.until("None: detection is switched off", part='[data-part="sheet"]')
        view.until(
            "it only runs on demand.", part='[data-part="sheet"]', gone=("Runs automatically at regular intervals.",)
        )
        view.keep("sheet")
