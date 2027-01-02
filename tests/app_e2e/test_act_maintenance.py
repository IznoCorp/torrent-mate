"""Every maintenance command played whole at a phone's width: the tap, its trial, its run, what the screens say.

The tap is made on the built application; the request it queues is admitted by the real supervisor, which starts the
real worker, which starts the real command over an invented library (:mod:`tests.app_e2e.maintenance_world`). Each
test ends on the words the page keeps and on what the stores and the disk hold.

No command of the catalogue has an undo the interface can ask: « File by today's rules » only lists from the page, its
moves and their undo belong to the command line.
"""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

import pytest

from personalscraper.app.maintenance.actions import CATALOGUE, ActionRisk
from tests.app_e2e.maintenance_checks import CHECKS, Check
from tests.app_e2e.maintenance_seeds import SEEDS
from tests.app_e2e.maintenance_world import Play, config_files, play, redis_url, signed_in_page_of_the_play

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page

pytestmark = [pytest.mark.app_e2e, pytest.mark.real_redis]

__all__ = ["config_files", "play", "redis_url", "signed_in_page_of_the_play"]

#: How long a command may take, from its tap to its end on the page.
_RUN_TIMEOUT_S = 60.0

#: How long a person looks at a confirmation before they answer it.
_READ_MS = 1_000

_OUTCOME = '[data-part="maintenance/outcome"]'


def _plain(text: str) -> str:
    """One line of what a screen says."""
    return " ".join(text.split())


def _ended(page: Page, play: Play, action: str, dry: bool, before: int) -> str:
    """Tick the supervisor until the run just asked has ended on the page; answer what its panel says."""
    until = time.monotonic() + _RUN_TIMEOUT_S
    ran = page.locator(f"{_OUTCOME}:is([data-state=success], [data-state=warned], [data-state=error])")
    # Ticked until the page says the end: the supervisor settles the request after the command wrote its row, and
    # only that settlement is told to the page.
    while time.monotonic() < until:
        play.supervisor.tick_admission()
        runs = play.runs(action)
        if len(runs) > before and not play.open_requests() and ran.count():
            break
        page.wait_for_timeout(100)
    assert len(play.runs(action)) == before + 1, play.runs(action)
    uid, ran_dry, outcome, error = play.runs(action)[-1]
    assert (ran_dry, outcome in ("success", "warned")) == (int(dry), True), (outcome, error)
    page.locator(f'{_OUTCOME}[data-state="{outcome}"]').wait_for()
    return uid


def _panel(page: Page) -> Locator:
    """The command's panel."""
    return page.locator('[data-part="sheet"]').last


def _said(page: Page) -> str:
    """What the command's panel says."""
    return _plain(_panel(page).inner_text())


def _keep(page: Page, name: str) -> None:
    """Keep a picture where ``APP_E2E_SCREENS`` names a folder."""
    folder = os.environ.get("APP_E2E_SCREENS")
    if folder:
        page.locator(_OUTCOME).scroll_into_view_if_needed()
        page.wait_for_timeout(500)
        page.screenshot(path=f"{folder}/maintenance-{name}.png")


def _play(page: Page, play: Play, action: str, check: Check) -> dict[str, str]:
    """Open the command from its rubric, try it, run it; answer what the panel and the run's page said."""
    entry = CATALOGUE[action]
    page.goto(f"{play.server.origin}/maintenance?topic={entry.group.value}")
    page.locator(f'[data-maintact="{action}"]').click()
    said: dict[str, str] = {}
    if entry.dry_run:
        page.locator(f'[data-maintenance-run="{action}"][data-dry-run="true"]').click()
        _ended(page, play, action, True, 0)
        said["dry"] = _said(page)
        assert check.held(play.library) == check.before, "a dry run changed something"
        _keep(page, f"{action}-dry")
    before = len(play.runs(action))
    if entry.risk is ActionRisk.DESTRUCTIVE and entry.dry_run:
        page.locator("[data-run-for-real]:not([disabled])").click()
    else:
        page.locator(f'[data-maintenance-run="{action}"][data-dry-run="false"]').click()
    if entry.risk is not ActionRisk.RO:
        # A PERSON READS BEFORE THEY CONFIRM: a tap that ends the opening one's gesture asks nothing.
        page.wait_for_timeout(_READ_MS)
        page.locator('[data-part="dialog"]').get_by_role("button", name="Run for real").click()
    uid = _ended(page, play, action, False, before)
    said["real"] = _said(page)
    _keep(page, f"{action}-real")
    # THE RUN'S OWN PAGE, from the panel: it names the same end.
    page.locator(f'{_OUTCOME} ~ * [data-run="{uid}"], {_OUTCOME} [data-run="{uid}"]').first.click()
    page.locator('[data-part="run/outcome"]').wait_for()
    said["run"] = _plain(page.locator('[data-part="screen"]').last.inner_text())
    return said


@pytest.mark.parametrize("action", sorted(SEEDS))
def test_a_command_from_its_tap_to_what_the_screens_say(
    play: Play, signed_in_page_of_the_play: Page, action: str
) -> None:
    """Each command is tried where it can be, run, and read on its panel, on its run's page and in the library."""
    SEEDS[action](play.library)
    check = CHECKS[action]
    assert check.held(play.library) == check.before
    said = _play(signed_in_page_of_the_play, play, action, check)
    assert check.held(play.library) == check.after, said["real"]
    if "dry" in said:
        for words in ("Done as a blank run: nothing was modified", *check.dry):
            assert words in said["dry"], said["dry"]
    # What the command's own reading says, past what the dry run left on the panel.
    ended = said["real"][said["real"].rfind(" Done") :]
    if " Done" not in said["real"] or "blank run" in ended:
        ended = said["real"]
    for words in check.real:
        assert words in ended, said["real"]
        assert words in said["run"], said["run"]
    assert "succeeded" in said["run"] or "with warnings" in said["run"], said["run"]


#: A production client that names no share of its own: the worker refuses every run, before it writes any row.
_UNSCOPED = {
    "torrent.json5": {
        "torrent": {
            "active": "qbittorrent",
            "clients": {"qbittorrent": {"enabled": True, "host": "localhost", "port": 8080}},
        }
    }
}


@pytest.mark.parametrize("config_files", [_UNSCOPED])
def test_a_command_the_worker_refuses_is_said_never_to_have_started(
    play: Play, signed_in_page_of_the_play: Page
) -> None:
    """A request settled without a run leaves no row: the panel says so, and does not go on saying it runs."""
    page = signed_in_page_of_the_play
    page.goto(f"{play.server.origin}/maintenance?topic={CATALOGUE['library-status'].group.value}")
    page.locator('[data-maintact="library-status"]').click()
    page.locator('[data-maintenance-run="library-status"][data-dry-run="false"]').click()
    page.locator(f"{_OUTCOME}[data-state=running], {_OUTCOME}[data-state=queued]").wait_for()
    until = time.monotonic() + _RUN_TIMEOUT_S
    missing = page.locator(f"{_OUTCOME}[data-state=missing]")
    while time.monotonic() < until and not missing.count():
        play.supervisor.tick_admission()
        page.wait_for_timeout(100)
    assert play.open_requests() == []
    assert play.runs("library-status") == []
    assert "could not start" in _said(page), _said(page)
    assert "Running" not in _said(page), _said(page)
    _keep(page, "refused-phone")
    page.set_viewport_size({"width": 1280, "height": 800})
    _keep(page, "refused-desktop")
