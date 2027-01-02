"""A secret written from its panel, then removed from it: to the env file and back, and shown or logged nowhere.

The tap is made on the built application over the real v1 server, which writes the test's own env file
(:mod:`tests.app_e2e.panel_world`). The value typed is invented.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final

import pytest
from dotenv import dotenv_values

from tests.app_e2e.panel_world import Screen, Service, own_files, screen, service

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Response

pytestmark = pytest.mark.app_e2e

__all__ = ["own_files", "service"]

_KEY: Final = "C411_API_KEY"
_VALUE: Final = "invented-c411-key-5f0b9e21a7"
_FIELD: Final = f'#sheetin [data-part="secret/input"][data-secret-key="{_KEY}"]'
_ROW: Final = f'[data-secret="{_KEY}"]'


def _held(served: Service) -> str | None:
    """The value the env file holds now."""
    return dotenv_values(served.files.parent / "secrets.env").get(_KEY)


def _secrets(view: Screen) -> None:
    """Open « Settings » on the secrets."""
    view.go("/settings")
    view.tap('[data-topic="secrets"]')
    view.page.locator(_ROW).wait_for()


def test_a_secret_written_then_removed_is_shown_and_logged_nowhere(
    service: Service, browser: Browser, capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    """Defined, then removed after the question: the row and the file follow, the value never comes back."""
    caplog.set_level(logging.DEBUG)
    answers: list[str] = []

    def heard(response: Response) -> None:
        if "/api/" in response.url and "/events" not in response.url:
            answers.append(response.text())

    with screen(browser, service, service.session, "secret") as view:
        view.page.on("response", heard)
        _secrets(view)
        view.until("not set", part=_ROW)
        view.tap(_ROW)
        view.page.locator(_FIELD).fill(_VALUE)
        assert view.page.locator(_FIELD).get_attribute("type") == "password"
        view.keep("typed")
        view.tap("#sheetin [data-replacesecret]")
        view.until("Key added.")
        view.until("Restart needed")
        view.until("set", part=_ROW, gone=("not set",))
        view.keep("written")
        assert _held(service) == _VALUE
        assert _VALUE not in view.page.content()

        view.tap(_ROW)
        view.until("set", part="#sheetin")
        assert view.page.locator(_FIELD).input_value() == ""
        view.keep("set-panel")
        view.tap("#sheetin [data-removesecret]")
        view.until("Remove")
        view.tap("[data-confirm-remove-secret]")
        view.until("Key removed.")
        view.until("not set", part=_ROW)
        view.keep("removed")
        assert not _held(service)
        _secrets(view)
        view.until("not set", part=_ROW)
        assert _VALUE not in view.page.content()

    assert answers and not any(_VALUE in body for body in answers)
    printed = capfd.readouterr()
    assert _VALUE not in printed.out + printed.err + caplog.text
    # The write was logged: the search above read the log that would have carried the value.
    assert "configuration_secrets_written" in printed.out + printed.err + caplog.text
    assert _VALUE not in (service.config.paths.data_dir / "app.db").read_bytes().decode("latin-1")
