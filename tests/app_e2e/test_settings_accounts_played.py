"""« Comptes » and « Réglages », each act played from the tap to what every screen says at its end.

A real server streams its events, as the web process does: an Admin acts on one screen, and the screens the other
account left open are read without being loaded again. The settings are written in a configuration of the test's own.
Every account and value here is invented.

Played elsewhere, and not again: the role row, the sessions list, a refused setting and a page loaded again
(``test_account.py``, ``test_sweep_said.py``).
"""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

from personalscraper.app.composition import record_configuration_boot
from personalscraper.app.configuration.restart import BootProcess
from personalscraper.app.playback.model import Circle
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from personalscraper.subscribers.redis_stream import build_redis_publisher
from tests.app_e2e import conftest as lane
from tests.app_e2e.conftest import OWNER_EMAIL, AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page

pytestmark = pytest.mark.app_e2e

_EXAMPLE_CONFIG: Final = Path(__file__).resolve().parents[2] / "config.example"

#: Where a run keeps its screens, for a pull request to show them; none kept without it.
_SCREENS: Final = os.environ.get("APP_E2E_SCREENS")

_SIZES: Final = [(390, 844), (1440, 900)]
_SIZE_IDS: Final = ["phone", "desktop"]

#: How long a screen left open has to say what another did: less than the stream's ping, so an event told it.
_AT_ONCE_MS: Final = 5_000

#: How long the interface lets what it has just drawn settle before it takes a tap there.
_TAP_HEARD_AFTER_MS: Final = 700

_NAME: Final = "Invented Person"
_EMAIL: Final = "invented.person@example.org"
_PASSWORD: Final = "An invented Password 7!"
_NEW_PASSWORD: Final = "Another invented Password 8!"


@pytest.fixture
def config_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give the server a configuration directory of its own, copied from the examples.

    Args:
        tmp_path: The test's directory.
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The directory.
    """
    target = tmp_path / "config"
    shutil.copytree(_EXAMPLE_CONFIG, target)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(target))
    return target


@dataclass(frozen=True)
class _Served(AppServer):
    """The running server, and the configuration it runs on.

    Attributes:
        config: Its configuration.
    """

    config: Config


@pytest.fixture
def served(test_config: Config, published_client: Path, config_files: Path) -> Iterator[_Served]:
    """A server whose events are streamed as the web process streams them, its start recorded.

    Args:
        test_config: The synthetic configuration on a fresh ``tmp`` data directory.
        published_client: The served folder.
        config_files: The settings' directory.

    Yields:
        The running server.
    """
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"cookie_secure": False})})
    library = lane.SeededLibrary()
    token = lane.seed(config, library)
    bus = EventBus()
    assert build_redis_publisher(bus, config.web, origin="web") is not None
    record_configuration_boot(config, BootProcess.WEB, config_dir=config_files, event_bus=bus)
    app = build_standalone_v1_app(
        config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=bus,
        interface=published_client,
        providers=lane.OfflineProviders(),  # type: ignore[arg-type]
    )
    with lane.running(app) as origin:
        yield _Served(origin=origin, owner_session=token, library=library, config=config)


@pytest.fixture
def admin(served: _Served, context: BrowserContext, request: pytest.FixtureRequest) -> Page:
    """The owner's page, at the size the test is parametrized on.

    Args:
        served: The running server.
        context: The test's browser context.
        request: The test, whose ``size`` parameter is the screen's.

    Returns:
        A blank page.
    """
    context.add_cookies([{"name": SESSION_COOKIE, "value": served.owner_session, "url": served.origin}])
    page = context.new_page()
    _size(page, request.getfixturevalue("size"))
    return page


@pytest.fixture
def elsewhere(browser: Browser, size: tuple[int, int]) -> Iterator[BrowserContext]:
    """A second browser, another person's, signed in nowhere yet.

    Args:
        browser: The lane's browser.
        size: The screen's size.

    Yields:
        Its context.
    """
    opened = browser.new_context(locale="en-US", viewport={"width": size[0], "height": size[1]})
    opened.set_default_timeout(lane.PAGE_TIMEOUT_MS)
    try:
        yield opened
    finally:
        opened.close()


def _size(page: Page, size: tuple[int, int]) -> None:
    """Give a page its screen.

    Args:
        page: The page.
        size: Width and height.
    """
    page.set_viewport_size({"width": size[0], "height": size[1]})


def _keep(page: Page, name: str) -> None:
    """Keep the screen when the run is asked to.

    Args:
        page: The page.
        name: The screen's name.
    """
    if _SCREENS is not None:
        page.wait_for_timeout(600)
        page.screenshot(path=Path(_SCREENS) / f"{name}-{page.viewport_size['width']}.png")  # type: ignore[index]


def _write(page: Page, served: _Served, method: str, path: str, data: dict[str, Any] | None = None) -> Any:
    """Write through the server as the page's account does.

    Args:
        page: A signed-in page.
        served: The server.
        method: The HTTP method.
        path: The address under ``/api/v1``.
        data: The body.

    Returns:
        The answer.
    """
    headers = {"Origin": served.origin, "Idempotency-Key": f"played-{time.monotonic_ns()}"}
    return page.request.fetch(f"{served.origin}/api/v1{path}", method=method, data=data, headers=headers)


def _account(page: Page, served: _Served, role: str = "local-guest") -> str:
    """Create the invented account.

    Args:
        page: The Admin's page.
        served: The server.
        role: Its role.

    Returns:
        Its id.
    """
    body = {"name": _NAME, "email": _EMAIL, "role": role, "password": _PASSWORD}
    made = _write(page, served, "POST", "/accounts", body)
    assert made.ok, made.text()
    return str(made.json()["id"])


def _sign_in(context: BrowserContext, served: _Served, password: str = _PASSWORD) -> Page:
    """Sign the invented person in at the server's own page, and leave Profil open.

    Args:
        context: Their browser.
        served: The server.
        password: What they type.

    Returns:
        Their page, on ``/account``.
    """
    page = context.new_page()
    page.goto(served.origin + "/account")
    page.click('[data-part="login/password-disclosure"]')
    page.fill('#loginform input[name="username"]', _EMAIL)
    page.fill('#loginform input[name="password"]', password)
    page.click('[data-part="login/submit"]')
    page.locator('[data-part="flux"]').first.get_by_text(_EMAIL, exact=True).wait_for()
    page.wait_for_load_state("networkidle")
    return page


def _signs_in(page: Page, served: _Served, password: str) -> int:
    """Ask the server whether the invented person's password opens a session.

    Args:
        page: Any page.
        served: The server.
        password: The password.

    Returns:
        The status.
    """
    return _write(page, served, "POST", "/auth/login", {"email": _EMAIL, "password": password}).status


def _open_account(admin: Page, served: _Served, account: str) -> None:
    """Open « Comptes » and tap the account's row.

    Args:
        admin: The Admin's page.
        served: The server.
        account: The account's id.
    """
    admin.goto(served.origin + "/accounts")
    admin.locator(f'[data-panel="roster:{account}"]').click()
    admin.locator("#sheetin").get_by_text(_EMAIL).first.wait_for()
    admin.wait_for_timeout(_TAP_HEARD_AFTER_MS)


def _row(admin: Page, account: str) -> Any:
    """The account's row on « Comptes ».

    Args:
        admin: The Admin's page.
        account: The account's id.

    Returns:
        The row.
    """
    return admin.locator(f'[data-part="accounts/account"][data-account-id="{account}"]')


def _confirm(page: Page) -> None:
    """Tap the confirmation's button that does the act.

    Args:
        page: The page.
    """
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    page.locator('[data-part="dialog/button"][data-tone="danger"]').click()


def _told_it_ended(page: Page, name: str) -> None:
    """Wait for an open tab to say its session is over, then take its way to the sign-in page.

    Args:
        page: The page left open.
        name: What its screen is kept under.
    """
    notice = page.locator('[data-part="shell/connection-notice"][data-connection="refused"]')
    notice.wait_for(timeout=_AT_ONCE_MS)
    _keep(page, name)
    notice.get_by_role("button").click()
    page.locator('[data-part="login"]').wait_for()


# ── Comptes ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_an_account_created_is_listed_and_signs_in(
    served: _Served, admin: Page, elsewhere: BrowserContext, size: tuple[int, int]
) -> None:
    """The form is filled and sent: the list says the account, and its person reads their own profile."""
    admin.goto(served.origin + "/accounts")
    admin.locator('[data-part="accounts/account-create"]').click()
    admin.locator('[data-part="account-create/name"]').fill(_NAME)
    admin.locator('[data-part="account-create/email"]').fill(_EMAIL)
    admin.locator('[data-part="account-create/role"]').select_option("local-guest")
    admin.locator('[data-part="account-create/password"]').fill(_PASSWORD)
    admin.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    admin.locator('[data-part="creation/submit"]').click()

    admin.locator("#toastmsg", has_text=_NAME).wait_for()
    admin.locator('[data-part="accounts/account"]', has_text=_EMAIL).wait_for()
    assert admin.url == f"{served.origin}/accounts"
    _keep(admin, "created")
    _keep(_sign_in(elsewhere, served), "created-their-profile")


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_a_role_changed_is_said_at_once_on_the_account_s_open_tab(
    served: _Served, admin: Page, elsewhere: BrowserContext, size: tuple[int, int]
) -> None:
    """The Admin taps a role: the panel, the row and the person's open Profil all say it."""
    account = _account(admin, served)
    theirs = _sign_in(elsewhere, served)
    held = theirs.locator('[data-part="profile/right-held"]')
    assert held.count() == 1
    _open_account(admin, served, account)

    admin.locator(f'[data-account-role="{account}|requester"]').click()

    admin.locator("#toastmsg", has_text="Saved").wait_for()
    admin.locator(f'[data-account-role="{account}|requester"]:disabled').wait_for()
    theirs.wait_for_function(
        "() => document.querySelectorAll('[data-part=\"profile/right-held\"]').length === 6", timeout=_AT_ONCE_MS
    )
    _keep(theirs, "role-changed-their-profile")
    admin.reload()
    _row(admin, account).get_by_text("Requester").first.wait_for()
    _keep(admin, "role-changed")


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_a_role_s_right_given_and_taken_back_reaches_its_accounts_at_once(
    served: _Served, admin: Page, elsewhere: BrowserContext, size: tuple[int, int]
) -> None:
    """A right of the role is switched: the open tab of who holds the role gains it, then loses it."""
    _account(admin, served)
    theirs = _sign_in(elsewhere, served)
    admin.goto(served.origin + "/accounts")
    admin.locator('[data-panel="role:local-guest"]').click()
    admin.wait_for_timeout(_TAP_HEARD_AFTER_MS)

    for on, count in (("true", 2), ("false", 1)):
        admin.locator(f'[data-role-right="local-guest|system.view|{on}"]').click()
        other = "false" if on == "true" else "true"
        admin.locator(f'[data-role-right="local-guest|system.view|{other}"]').wait_for()
        theirs.wait_for_function(
            f"() => document.querySelectorAll('[data-part=\"profile/right-held\"]').length === {count}",
            timeout=_AT_ONCE_MS,
        )
        admin.locator('[data-panel="role:local-guest"]').get_by_text(str(count)).first.wait_for()
        _keep(theirs, f"right-{on}-their-profile")
        _keep(admin, f"right-{on}")
        admin.wait_for_timeout(_TAP_HEARD_AFTER_MS)


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_a_password_set_again_ends_the_account_s_open_tab_at_once(
    served: _Served, admin: Page, elsewhere: BrowserContext, size: tuple[int, int]
) -> None:
    """The Admin sets a provisional password: the sessions end, the old one opens nothing, the new one does."""
    account = _account(admin, served)
    theirs = _sign_in(elsewhere, served)
    _open_account(admin, served, account)
    field = admin.locator('#sheetin input[type="password"]')
    field.fill(_NEW_PASSWORD)
    admin.wait_for_timeout(_TAP_HEARD_AFTER_MS)

    field.press("Enter")

    admin.locator('#sheetin [role="status"]').first.wait_for()
    _keep(admin, "password-set")
    _told_it_ended(theirs, "password-set-their-tab")
    assert _signs_in(admin, served, _PASSWORD) == 401
    assert _signs_in(admin, served, _NEW_PASSWORD) == 200


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_a_password_changed_by_its_holder_ends_their_other_tab_at_once(
    served: _Served, admin: Page, elsewhere: BrowserContext, browser: Browser, size: tuple[int, int]
) -> None:
    """Changed in Profil on one device: the other device's open tab is signed out, the one that changed it is not."""
    _account(admin, served)
    theirs = _sign_in(elsewhere, served)
    second = browser.new_context(locale="en-US", viewport={"width": size[0], "height": size[1]})
    try:
        other = _sign_in(second, served)
        fields = theirs.locator('#view input[type="password"]')
        fields.nth(0).fill(_PASSWORD)
        for place in range(1, fields.count()):
            fields.nth(place).fill(_NEW_PASSWORD)
        theirs.wait_for_timeout(_TAP_HEARD_AFTER_MS)

        theirs.locator('[data-part="profile/password-submit"]').click()
        theirs.locator('[data-part="profile/password-changed"]').wait_for()

        _told_it_ended(other, "own-password-changed-other-tab")
        assert theirs.locator('[data-part="shell/connection-notice"]').count() == 0
        _keep(theirs, "own-password-changed")
    finally:
        second.close()
    assert _signs_in(admin, served, _NEW_PASSWORD) == 200


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_access_cut_ends_the_open_tab_at_once_and_given_back_lets_them_in(
    served: _Served, admin: Page, elsewhere: BrowserContext, size: tuple[int, int]
) -> None:
    """The row's switch: every session of the account ends, and it signs in again once the access is back."""
    account = _account(admin, served)
    theirs = _sign_in(elsewhere, served)
    admin.goto(served.origin + "/accounts")
    switch = _row(admin, account).locator('[data-part="accounts/access"]')
    switch.wait_for()
    admin.wait_for_timeout(_TAP_HEARD_AFTER_MS)

    switch.click()
    _confirm(admin)

    _row(admin, account).locator('[data-part="accounts/cut"]').wait_for()
    _told_it_ended(theirs, "access-cut-their-tab")
    _keep(admin, "access-cut")
    assert _signs_in(admin, served, _PASSWORD) != 200

    admin.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    switch.click()
    _row(admin, account).locator('[data-part="accounts/cut"]').wait_for(state="detached")
    assert _signs_in(admin, served, _PASSWORD) == 200


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_a_shared_profile_given_then_withdrawn_is_what_the_panel_says(
    served: _Served, admin: Page, size: tuple[int, int]
) -> None:
    """A profile of the home is given to the account: the panel says it, loaded again too, then takes it back."""
    store = AppStore(served.config.app_db_path)
    profile = store.playback.put_person(7, plex_id=None, name="Shared Screen", circle=Circle.HOME, now=time.time())
    store.close()
    account = _account(admin, served)
    _open_account(admin, served, account)
    given = admin.locator(f'[data-account-profile="{account}|{profile}|false"]')
    ungiven = admin.locator(f'[data-account-profile="{account}|{profile}|true"]')

    ungiven.click()

    given.wait_for()
    admin.reload()
    given.wait_for()
    given.scroll_into_view_if_needed()
    _keep(admin, "profile-given")
    admin.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    given.click()
    ungiven.wait_for()
    admin.reload()
    ungiven.wait_for()


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_an_account_deleted_leaves_the_list_and_its_open_tab_at_once(
    served: _Served, admin: Page, elsewhere: BrowserContext, size: tuple[int, int]
) -> None:
    """Confirmed: the row leaves, the person's tab is signed out, and the password opens nothing."""
    account = _account(admin, served)
    theirs = _sign_in(elsewhere, served)
    _open_account(admin, served, account)

    admin.locator(f'[data-account-delete="{account}"]').click()
    _confirm(admin)

    _row(admin, account).wait_for(state="detached")
    admin.locator("#toastmsg", has_text=_NAME).wait_for()
    _told_it_ended(theirs, "deleted-their-tab")
    _keep(admin, "deleted")
    assert _signs_in(admin, served, _PASSWORD) == 401


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_the_owner_s_admin_can_be_neither_deleted_nor_demoted_by_anyone(
    served: _Served, admin: Page, elsewhere: BrowserContext, size: tuple[int, int]
) -> None:
    """The account that keeps an Admin in place: its panel offers no such act, to itself nor to another Admin."""
    account = _account(admin, served)
    assert _write(admin, served, "PATCH", f"/accounts/{account}", {"role": "admin"}).ok
    roster = admin.request.get(served.origin + "/api/v1/accounts").json()
    owner = next(one["id"] for one in roster["accounts"] if one["email"] == OWNER_EMAIL)
    theirs = _sign_in(elsewhere, served)

    for page, name in ((admin, "owner-own"), (theirs, "owner-seen")):
        page.goto(served.origin + "/accounts")
        row = _row(page, owner)
        assert row.locator('[data-part="accounts/access"]').is_disabled()
        row.locator(f'[data-panel="roster:{owner}"]').click()
        roles = page.locator("#sheetin [data-account-role]")
        roles.first.wait_for()
        assert roles.count() == len(roster["roles"])
        assert all(role.is_disabled() for role in roles.all())
        assert page.locator("#sheetin [data-account-delete]").count() == 0
        _keep(page, name)
    assert _write(theirs, served, "DELETE", f"/accounts/{owner}").status == 403
    assert _write(theirs, served, "PATCH", f"/accounts/{owner}", {"role": "local-guest"}).status == 403


# ── Réglages ─────────────────────────────────────────────────────────────────


def _field(page: Page, part: str, identifier: str) -> Any:
    """A control of the open setting's panel.

    Args:
        page: The page.
        part: Its ``data-part``.
        identifier: ``<file>:<key>``.

    Returns:
        The control.
    """
    return page.locator(f'#sheetin [data-part="{part}"][data-field="{identifier}"]')


def _open_setting(page: Page, served: _Served, identifier: str) -> None:
    """From « Réglages », search a setting and tap its row.

    Args:
        page: A signed-in page.
        served: The server.
        identifier: ``<file>:<key>``.
    """
    page.goto(served.origin + "/settings")
    _find(page, identifier).click()
    page.locator("#sheetin [data-part='field']").first.wait_for()
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)


def _find(page: Page, identifier: str) -> Any:
    """Search a setting on « Réglages ».

    Args:
        page: A page on « Réglages ».
        identifier: ``<file>:<key>``.

    Returns:
        Its row.
    """
    page.locator('[data-part="settings/search"], input[type="search"]').first.fill(identifier.split(":")[1])
    row = page.locator(f'[data-setting="{identifier}"]')
    row.wait_for()
    return row


def _said(page: Page, identifier: str) -> str:
    """What the setting's row says of its value.

    Args:
        page: A page showing the row.
        identifier: ``<file>:<key>``.

    Returns:
        The words.
    """
    return str(page.locator(f'[data-setting="{identifier}"] [data-part="setting/value"]').inner_text())


def _validate(page: Page) -> None:
    """Tap « Validate » in the panel.

    Args:
        page: The page.
    """
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    page.locator("#sheetin [data-commitsetting]").click()
    page.wait_for_timeout(1_100)


def _save(page: Page) -> None:
    """Tap « Save » and wait for the server's answer to be said.

    Args:
        page: The page.
    """
    page.locator("[data-save]").click()
    page.locator("#toastmsg", has_text="Saved").wait_for()
    page.locator("[data-save]").wait_for(state="detached")


def _switch(page: Page, identifier: str, back: bool) -> None:
    """Turn the switch.

    Args:
        page: A page with the setting's panel open.
        identifier: ``<file>:<key>``.
        back: Whether the value is being put back.
    """
    _field(page, "field/toggle", identifier).click()


def _number(page: Page, identifier: str, back: bool) -> None:
    """Type the number.

    Args:
        page: A page with the setting's panel open.
        identifier: ``<file>:<key>``.
        back: Whether the value is being put back.
    """
    _field(page, "field/input", identifier).fill("4" if back else "5.5")


def _folder(page: Page, identifier: str, back: bool) -> None:
    """Type the folder.

    Args:
        page: A page with the setting's panel open.
        identifier: ``<file>:<key>``.
        back: Whether the value is being put back.
    """
    _field(page, "field/input", identifier).fill("/path/to/torrents/complete" if back else "/invented/complete")


def _list(page: Page, identifier: str, back: bool) -> None:
    """Add an entry, or remove the one added.

    Args:
        page: A page with the setting's panel open.
        identifier: ``<file>:<key>``.
        back: Whether the value is being put back.
    """
    if back:
        page.locator(f'#sheetin [data-deletefield="{identifier}"][data-index="1"]').click()
        return
    page.locator(f'#sheetin [data-addfield="{identifier}"]').click()
    _field(page, "field/list-input", identifier).fill("Invented Cartoons")


def _schedule(page: Page, identifier: str, back: bool) -> None:
    """Choose the schedule: every day at one time, or the one that was there.

    Args:
        page: A page with the setting's panel open.
        identifier: ``<file>:<key>``.
        back: Whether the value is being put back.
    """
    sheet = page.locator("#sheetin")
    sheet.locator('[data-part="field/schedule-kind"]').select_option("hours" if back else "day")
    if back:
        sheet.locator('[data-part="field/schedule-every"]').select_option("12")
    sheet.locator('[data-part="field/schedule-time"]').fill("03:20" if back else "04:15")


#: One setting of each kind of field: how it is edited, and whether its change owes a restart.
_KINDS: Final = {
    "switch": ("categories:anime_rule.enabled", _switch, True),
    "number": ("encoding:library.video.max_size_movie_gb", _number, True),
    "list": ("categories:categories.movies_animation.aliases", _list, True),
    "folder": ("paths:paths.torrent_complete_dir", _folder, True),
    "schedule": ("schedules:schedules.jobs.grab.cron", _schedule, False),
}


@pytest.mark.parametrize("kind", _KINDS)
@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_a_setting_changed_saved_read_again_and_put_back(
    served: _Served, admin: Page, size: tuple[int, int], kind: str
) -> None:
    """Each kind of field, to its end: the row says the saved value after a reload, a restart is said only if owed."""
    identifier, edit, owes = _KINDS[kind]
    _open_setting(admin, served, identifier)
    before = _said(admin, identifier)
    unavailable = admin.locator('[data-part="settings/restart-unavailable"]')
    notice = admin.locator('[data-part="settings/notice"]', has=unavailable)
    assert notice.count() == 0
    edit(admin, identifier, False)
    _validate(admin)
    _save(admin)
    after = _said(admin, identifier)
    assert after != before

    admin.reload()
    row = _find(admin, identifier)
    assert _said(admin, identifier) == after
    if owes:
        notice.wait_for()
    else:
        admin.wait_for_load_state("networkidle")
        assert notice.count() == 0
    _keep(admin, f"setting-{kind}-saved")

    row.click()
    admin.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    edit(admin, identifier, True)
    _validate(admin)
    _save(admin)
    admin.reload()
    _find(admin, identifier)
    assert _said(admin, identifier) == before
    admin.wait_for_load_state("networkidle")
    # PUT BACK, the files hold what the service started with: nothing is owed any more.
    assert notice.count() == 0
    _keep(admin, f"setting-{kind}-put-back")


@pytest.mark.parametrize("size", _SIZES, ids=_SIZE_IDS)
def test_two_accounts_changing_the_same_setting_are_both_told(
    served: _Served, admin: Page, elsewhere: BrowserContext, size: tuple[int, int]
) -> None:
    """One saves a setting the other holds an edit of: the other is told, and writes over it after a reload."""
    identifier = _KINDS["number"][0]
    account = _account(admin, served)
    assert _write(admin, served, "PATCH", f"/accounts/{account}", {"role": "admin"}).ok
    theirs = _sign_in(elsewhere, served)
    _open_setting(theirs, served, identifier)
    _field(theirs, "field/input", identifier).fill("7.5")
    _validate(theirs)

    _open_setting(admin, served, identifier)
    _field(admin, "field/input", identifier).fill("5.5")
    _validate(admin)
    _save(admin)

    theirs.locator('[data-part="settings/notice"]', has_text="5.5").first.wait_for(timeout=_AT_ONCE_MS)
    # IT SAYS WHAT « SAVE » WILL DO: nothing is written before the settings are read again.
    theirs.locator('[data-part="settings/changed-elsewhere"][data-save-writes="after-reload"]').wait_for()
    _keep(theirs, "setting-changed-elsewhere")
    theirs.locator("[data-save]").click()
    theirs.locator("[data-reloadsettings]").wait_for()
    _keep(theirs, "setting-conflict")
    admin.reload()
    _find(admin, identifier)
    assert "5.5" in _said(admin, identifier)
    theirs.wait_for_timeout(1_100)
    theirs.locator("[data-reloadsettings]").click()
    theirs.locator("[data-reloadsettings]").wait_for(state="detached")
    theirs.locator('[data-part="settings/changed-elsewhere"][data-save-writes="now"]').wait_for()
    # WHAT THEY TYPED IS KEPT: read again, it is theirs to save over what they have now been shown, or to cancel.
    theirs.wait_for_timeout(1_100)
    _save(theirs)
    admin.reload()
    _find(admin, identifier)
    assert "7.5" in _said(admin, identifier)
