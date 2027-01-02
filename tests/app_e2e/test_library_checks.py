"""A library check launched alone from Maintenance, its findings read, one medium's sheet opened.

The tap is made on the built application over the real v1 server. No supervisor runs in this lane, so the play admits
the request the tap queued, runs the command it asks (``library-validate --check``) in this process on folders of
``tmp_path``, and settles it, telling each on the stream. Every title and id is invented.
"""

from __future__ import annotations

import os
import sqlite3
import time
from typing import TYPE_CHECKING, Final
from unittest.mock import patch

import pytest

from personalscraper.api.metadata._base import MediaDetails
from personalscraper.app.supervisor.events import RunAdmitted, RunSettled
from personalscraper.app.supervisor.model import Lane, MaintenanceJob, Settlement
from personalscraper.conf.models.config import Config
from tests._media_files import write_placeholder_media
from tests.app_e2e.acts_world import Screen, downloads_fixture, screen
from tests.app_e2e.conftest import AppServer, OfflineProviders
from tests.app_e2e.several_world import Downloads, Several, streaming
from tests.commands._e2e_helpers import run_cli
from tests.unit.app.library.world import FakeClient, FixtureIndex

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = pytest.mark.app_e2e

__all__ = ["downloads_fixture"]

_FILM: Final = "The Amber Tide"
_TMDB: Final = "7700001"
_PANEL: Final = "#sheet"
#: How long the interface lets what it has just drawn settle before it takes a tap there.
_TAP_HEARD_AFTER_MS: Final = 700
_OVERFLOWING: Final = """() => [...document.querySelectorAll('#sheet, html')]
  .filter((one) => one.scrollWidth > one.clientWidth + 1).length"""
_WORDS: Final = {
    "en": ("Checks", "Poster present", "Run this check", "Open the sheet", "Never run", "to look at"),
    "fr": ("Vérifications", "Affiche présente", "Lancer la vérification", "Voir la fiche", "Jamais lancée", "à revoir"),
}


@pytest.fixture
def shelved(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two films on the first disk with no poster, one of them identified, and a provider that knows it.

    Args:
        test_config: The server's configuration.
        monkeypatch: Pytest's monkeypatch fixture.
    """
    film = MediaDetails(provider="tmdb", provider_id=_TMDB, title=_FILM, year=2019, overview="", external_ids={})
    monkeypatch.setattr(OfflineProviders, "get", lambda _self, _provider: FakeClient(movies={_TMDB: film}))
    for disk in test_config.disks:
        disk.path.mkdir(parents=True, exist_ok=True)


def _shelve(config: Config) -> None:
    """Write the two films' folders, and index the identified one.

    Args:
        config: The server's configuration, its library seeded.
    """
    movies = config.disks[0].path / config.category("movies").folder_name
    for name in (f"{_FILM} (2019)", "Paper Lighthouse (2021)"):
        (movies / name).mkdir(parents=True)
        write_placeholder_media(movies / name / f"{name[:-7]}.mkv", 200_000_000)
    assert config.indexer.db_path is not None
    # The index is already migrated and holds its disks: the rows alone are written.
    index = FixtureIndex.__new__(FixtureIndex)
    index.conn = sqlite3.connect(str(config.indexer.db_path), isolation_level=None)
    index._created = 1_700_000_100
    item = index.item(_FILM, kind="movie", year=2019, tmdb=_TMDB)
    index.movie_file(item, f"movies/{_FILM} (2019)")
    index.attribute(item, "dispatch_path", str(movies / f"{_FILM} (2019)"))
    index.conn.close()


def _tap_in_panel(view: Screen, selector: str) -> None:
    """Tap a control of the open panel, once the panel takes taps.

    Args:
        view: The screen.
        selector: The control.
    """
    view.page.locator(selector).wait_for()
    view.page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    view.page.locator(selector).click()


def _work(play: Several) -> None:
    """Run the check the tap queued, as the supervisor and its worker would.

    Args:
        play: The stores and the stream.
    """
    with play.app() as app:
        until = time.monotonic() + 10
        while not app.runs.queued(Lane.JOBS) and time.monotonic() < until:
            time.sleep(0.05)
        (request,) = app.runs.queued(Lane.JOBS)
        assert request.asked_job == MaintenanceJob("library-validate", True, (("check", "poster_present"),))
        request.admit(os.getpid(), time.time())
        app.runs.save(request)
        play.tell(RunAdmitted(uid=request.uid, kind=request.kind))
        with patch("personalscraper.conf.loader.load_config", return_value=play.config):
            result = run_cli(["library-validate", "--check", "poster_present"])
        assert result.exit_code == 0, result.output
        ended = app.runs.get(request.uid)
        assert ended is not None
        ended.settle(Settlement.SUCCESS, time.time())
        app.runs.save(ended)
        play.tell(RunSettled(uid=ended.uid, kind=ended.kind, settlement=Settlement.SUCCESS))


@pytest.mark.usefixtures("shelved")
@pytest.mark.parametrize("lang", ["en", "fr"])
@pytest.mark.parametrize("width", [390, 1440])
def test_a_check_launched_alone_lists_its_findings(
    app_server: AppServer,
    browser: Browser,
    downloads: Downloads,
    test_config: Config,
    lang: str,
    width: int,
) -> None:
    """The check never ran, is launched, then lists both films: the identified one opens its sheet."""
    rubric, check, run, sheet, never, found = _WORDS[lang]
    _shelve(test_config)
    play = streaming(test_config, downloads)
    with screen(browser, app_server, play, "checks", lang, width) as view:
        view.go("/maintenance")
        view.page.get_by_role("button", name=rubric).first.click()
        view.until(check, never)
        view.keep("list-before")
        view.page.locator('[data-checkopen="poster_present"]').click()
        view.until(run, part=_PANEL)
        _tap_in_panel(view, '[data-checkrun="poster_present"]')
        _work(play)
        view.until(_FILM, "Paper Lighthouse", sheet, part=_PANEL)
        # The run over, the open panel offers it again without being opened again.
        view.page.locator('[data-checkrun="poster_present"]:not([data-gesture-held]):not([aria-busy])').wait_for()
        view.until(found, run, part=_PANEL)
        view.keep("findings")
        assert view.page.locator('[data-part="maintenance/check-finding"]').count() == 2
        assert view.page.evaluate(_OVERFLOWING) == 0
        view.page.keyboard.press("Escape")
        view.until(check, found, part='[data-part="maintenance/checks"]')
        view.keep("list-after")
        view.page.locator('[data-checkopen="poster_present"]').click()
        _tap_in_panel(view, f'{_PANEL} [data-mediasheet="{_FILM}"]')
        view.page.wait_for_url(f"**/media/tmdb/{_TMDB}?kind=movie")
        view.until(_FILM, part='[data-part="screen"]')
