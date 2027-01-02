"""A tracker's switch and its alert threshold changed from the Trackers page, to the end: saved, restarted, said.

The tap is made on the built application over the real v1 server, the save writes the test's own ``tracker.json5``,
and the restart the interface asks for is made (:mod:`tests.app_e2e.panel_world`). Every value is invented.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Final

import json5
import pytest

from tests.app_e2e.panel_world import Screen, Service, observe, own_files, screen, service

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = pytest.mark.app_e2e

__all__ = ["own_files", "service"]

_GIB: Final = 1024**3
_ROW: Final = '[data-part="trackers/entry"][data-tracker="c411"]'
_THRESHOLD: Final = "tracker.providers.c411.economy.alert_threshold"


def _written(served: Service) -> dict[str, object]:
    """C411's block as the file holds it now."""
    text = (served.files / "tracker.json5").read_text(encoding="utf-8")
    return json5.loads(text)["tracker"]["providers"]["c411"]


def _roster(view: Screen) -> None:
    """Open the Trackers page on its « Trackers » tab."""
    view.go("/trackers")
    view.tap('[data-trackers-tab="trackers"]')


def _account(served: Service) -> None:
    """C411's account, read a minute ago: a ratio of 1.10, under the threshold of 1.20."""
    observe(served.config, "c411", downloaded=100 * _GIB, uploaded=110 * _GIB, at=int(time.time()) - 60)


def _restart(view: Screen, served: Service) -> None:
    """Ask the restart from the bar, confirm it, and have it made."""
    view.tap("[data-restart]")
    view.until("Restart the service?")
    view.page.get_by_role("button", name="Restart", exact=True).last.click()
    served.restarted()
    view.until(gone=("Restart needed", "Restarting"))


def test_the_switch_turned_off_is_saved_restarted_and_said(service: Service, browser: Browser) -> None:
    """Off on the row: it waits for the restart, said there and on the panel; after it, the tracker is off."""
    _account(service)

    with screen(browser, service, service.session, "tracker-switch") as view:
        _roster(view)
        view.tap('[data-tracker-switch="c411"]')
        view.until("1 change pending", "Will write tracker.json5.")
        assert _written(service)["enabled"] is True  # nothing is written before the save
        view.tap("[data-save]")
        view.until("Deactivation saved: it will take effect after the restart.", part=_ROW)
        view.until("Restart needed")
        view.keep("saved")
        assert _written(service)["enabled"] is False
        view.tap('[data-tracker-open="c411"]')
        view.until("State Enabled — Deactivation saved: it will take effect after the restart.", part="#sheetin")
        view.keep("saved-panel")

        _roster(view)
        _restart(view, service)
        _roster(view)
        view.until("Disabled", part=_ROW, gone=("after the restart", "Downloaded"))
        assert view.page.locator(f"{_ROW} [data-tracker-switch]").get_attribute("aria-checked") == "false"
        view.keep("restarted")
        view.tap('[data-tracker-open="c411"]')
        view.until("State Disabled", part="#sheetin", gone=("after the restart", "Reachability"))
        view.keep("restarted-panel")


def test_the_threshold_changed_from_the_panel_is_saved_restarted_and_said(service: Service, browser: Browser) -> None:
    """1.20 to 1.00 from the tracker's panel: written, a restart owed; after it, the ratio is under no threshold."""
    _account(service)

    with screen(browser, service, service.session, "tracker-threshold") as view:
        _roster(view)
        view.until("Below the alert threshold of 1.20", part=_ROW)
        view.tap('[data-tracker-open="c411"]')
        view.tap(f'#sheetin [data-setting="tracker:{_THRESHOLD}"]')
        view.page.locator('#sheetin [data-part="field/input"]').last.fill("1.0")
        view.tap("[data-commitsetting]")
        view.until("1 change pending", "Will write tracker.json5.")
        view.tap("[data-save]")
        view.until("Saved — tracker.json5. A restart is needed for it to apply.")
        view.until("Restart needed")
        view.keep("saved")
        assert _written(service)["economy"]["alert_threshold"] == 1.0  # type: ignore[index]

        view.tap('[data-tracker-open="c411"]')
        view.until("Ratio alert threshold: 1", part="#sheetin")
        view.keep("saved-panel")

        _roster(view)
        _restart(view, service)
        _roster(view)
        view.until("Ratio 1.10", part=_ROW, gone=("Below the alert threshold",))
        view.keep("restarted")
        view.tap('[data-tracker-open="c411"]')
        view.until("Alert threshold 1.00", "Ratio alert threshold: 1", part="#sheetin", gone=("Alert threshold 1.20",))
        view.keep("restarted-panel")
