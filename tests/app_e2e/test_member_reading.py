"""Every page, sheet and panel of the built client, read as a member and as a guest, at a phone's width and a desktop's.

The walk opens each address, taps each kind of control it finds once, and holds four things: nothing is asked of the
server that ``OPERATION_RIGHTS`` does not open to the account (a read, or the write behind a control's tap); nothing
names what the account does not open, nor says it is reserved, nor that viewings are kept; no screen is left empty
without a sentence; and a member is drawn nothing an Admin is not.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

import pytest

from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import AnyOf, Right
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.test_left_open import _session

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page, Request, Route

    from personalscraper.conf.models.config import Config

pytestmark = pytest.mark.app_e2e

_REPOSITORY: Final = Path(__file__).resolve().parents[2]
_INTERFACE: Final = _REPOSITORY / "webui" / "design" / "src"

#: Where a run keeps its screens, for a pull request to show them; none kept without it.
_SCREENS: Final = os.environ.get("APP_E2E_SCREENS")

_SIZES: Final = [(390, 844), (1440, 900)]

#: The two accounts of the walk, by the seeded role whose rights each carries.
_ROLES: Final = {"member": "household", "guest": "plex-guest"}

#: The pages, the screens over them, and the panels an address names, allowed to the account or not.
_ADDRESSES: Final = (
    "/",
    "/acquisition?tab=follows",
    "/acquisition?tab=now",
    "/acquisition?tab=todo",
    "/media",
    "/discover",
    "/playback",
    "/playback/1",
    "/account",
    "/add",
    "/media/tmdb/949",
    "/media/tvdb/404040",
    "/releases/Heat",
    "/quality/global",
    "/person/7",
    "/studio/7",
    "/saga/7",
    "/run/unknown",
    "/resolution/unknown",
    "/no-access",
    "/nowhere",
    "/trackers",
    "/system",
    "/maintenance",
    "/settings",
    "/settings/ranking",
    "/accounts",
    "/accounts/new",
    "/accounts/roles/new",
    "/media?panel=media:movie:tmdb:949",
    "/media?panel=follow:tvdb:404040",
    "/media?panel=journeys:show:tvdb:404040",
    "/media?panel=roster:role-plex-guest",
    "/media?panel=role:role-plex-guest",
    "/media?panel=tracker:lacale",
    "/media?panel=reassign:follow:show:tvdb:404040",
    "/media?panel=setting:acquire:enabled",
    "/media?panel=action:library-index",
)

#: The controls never tapped: each ends the session the walk reads with, changes the language it reads in, or folds
#: the side navigation, which is then kept folded over every later screen.
_NEVER: Final = (
    "data-signout",
    "data-session-end",
    "data-sign-out",
    "password",
    "data-language-choice",
    "shell/rail-toggle",
)

#: What the three exploration reads would ask a provider, answered with invented people and titles.
_TITLE: Final[dict[str, Any]] = {
    **{"kind": "movie", "tmdbId": 949, "title": "An Invented Film", "year": 2031, "releaseDate": "2031-01-01"},
    **{"poster": None, "roles": [], "group": "released", "upcoming": False, "state": "absent", "followed": False},
    **{"refused": False, "ids": {"tmdb": 949}},
}
_EXPLORED: Final[dict[str, dict[str, Any]]] = {
    "/api/v1/people/7": {
        **{"id": 7, "name": "An Invented Person", "portrait": None, "birthDate": None, "deathDate": None},
        **{"defaultJob": "acting", "jobs": [{"job": "acting", "movies": 1, "shows": 0}]},
    },
    "/api/v1/people/7/titles": {
        **{"kind": "movie", "job": "acting", "section": "released", "items": [_TITLE]},
        **{"page": 1, "pageCount": 1, "total": 1, "possessionUnknown": False, "kinds": {"movies": 1, "shows": 0}},
        **{"sections": {"released": 1, "upcoming": 0, "undated": 0, "self": 0, "minor": 0}},
    },
    "/api/v1/studios/7": {
        **{"id": 7, "of": "studio", "name": "An Invented Studio", "logo": None, "country": "", "headquarters": ""},
        **{"parent": None},
    },
    "/api/v1/studios/7/titles": {
        **{"kind": "movie", "section": "released", "all": False, "year": None, "items": [_TITLE]},
        **{"page": 1, "pageCount": 1, "total": 1, "complete": True, "possessionUnknown": False},
    },
    "/api/v1/sagas/7/titles": {"items": [_TITLE], "possessionUnknown": False},
}


def _rights(role: str) -> frozenset[Right]:
    """The rights of a seeded role, as the maquette seeds it from the constitution.

    Args:
        role: The role's id.

    Returns:
        Its rights.
    """
    seeded = json.loads((_INTERFACE / "mocks" / "seeds" / "accounts.json").read_text(encoding="utf-8"))
    return frozenset(Right(one) for each in seeded["roles"] if each["id"] == role for one in each["rights"])


def _operations() -> list[tuple[str, re.Pattern[str], str]]:
    """Every operation of the contract, by method and path.

    Returns:
        Method, pattern of the path, operation id; a literal path before a templated one.
    """
    contract = json.loads((_REPOSITORY / "contract" / "openapi.json").read_text(encoding="utf-8"))
    found = []
    for path, methods in contract["paths"].items():
        pattern = re.compile(re.sub(r"\\\{[^/]+?\\\}", "[^/]+", re.escape(path)) + "$")
        for method, operation in methods.items():
            if isinstance(operation, dict) and "operationId" in operation:
                found.append((method.upper(), pattern, str(operation["operationId"]), path.count("{")))
    return [(method, pattern, name) for method, pattern, name, _ in sorted(found, key=lambda one: one[3])]


_OPERATIONS: Final = _operations()


def _refused(method: str, path: str, held: frozenset[Right]) -> str | None:
    """The operation a request asks, when the account's rights do not open it.

    Args:
        method: The request's method.
        path: Its path.
        held: The account's rights.

    Returns:
        The operation's id, or None when it is open or no operation of the contract.
    """
    bare = path.removeprefix("/api/v1")
    for verb, pattern, name in _OPERATIONS:
        if verb == method and (pattern.match(path) or pattern.match(bare)):
            asked = OPERATION_RIGHTS[name]
            return name if isinstance(asked, AnyOf) and not asked.rights & held else None
    return None


def _closed_words(held: frozenset[Right]) -> re.Pattern[str]:
    """What an English screen must not say to this account: the name of a page or a setting it does not open.

    Args:
        held: The account's rights.

    Returns:
        The words, as a pattern.
    """
    catalogue = json.loads((_INTERFACE / "i18n" / "en.json").read_text(encoding="utf-8"))
    pages = catalogue["navigation"]["pages"]
    asked = {
        "play": {Right.PLAYBACK_VIEW, Right.PLAYBACK_COMMAND},
        "acq": {Right.ACQUISITION_REQUEST, Right.ACQUISITION_SEE_OTHERS},
        "discover": {Right.ACQUISITION_REQUEST},
        "trackers": {Right.TRACKERS_VIEW},
        "sys": {Right.SYSTEM_VIEW},
        "maint": {Right.SYSTEM_VIEW},
        "cfg": {Right.CONFIGURATION_VIEW},
        "accounts": {Right.ACCOUNTS_MANAGE},
    }
    words = [re.escape(pages[page]) for page, rights in asked.items() if not rights & held]
    if Right.CONFIGURATION_VIEW not in held:
        words += ["Secrets", "API key", "client ID", r"providers\.\w+"]
    said = [r"\breserved\b", r"\brestricted\b", "not allowed"]
    if Right.PLAYBACK_VIEW not in held:
        said += [r"\bviewings?\b", r"\bwatched\b", "seen by", "watch(ing)? history", "playback history"]
    return re.compile("|".join([rf"\b(?:{word})\b" for word in words] + said))


#: The surface on top: the open panel, else the top screen, else the page.
_SURFACE: Final = """() => {
  const top = document.querySelector('#sheet[data-open], #sheet[data-docked]')
    ?? [...document.querySelectorAll('[data-part="screen"][data-open]')].pop()
    ?? document.querySelector('main') ?? document.body;
  const rest = top.cloneNode(true);
  rest.querySelectorAll('button, h1, h2, h3, [role=tab], [role=tablist], input, .sr-only, [inert]')
    .forEach((one) => one.remove());
  return {
    said: rest.textContent.trim(),
    reading: Boolean(top.querySelector('[data-part="surface/reading"]')),
    items: top.querySelectorAll('input, img, [data-part="card"], [data-part="tile"], [data-part="card/title"]').length,
  };
}"""

#: The words of the screen. The appearance « System » is the device's own, not the page of that name.
_WORDS: Final = """() => {
  const own = [...document.querySelectorAll('[data-appearance]')];
  own.forEach((one) => { one.style.display = 'none'; });
  const words = document.body.innerText;
  own.forEach((one) => { one.style.display = ''; });
  return words;
}"""

#: Every control drawn and reachable, by what it is: its verbs and its part, never the words of one medium.
_CONTROLS: Final = """() => [...document.querySelectorAll('button, a[href], [role=button], [role=switch], summary')]
  .filter((one) => one.checkVisibility({ visibilityProperty: true }) && !one.closest('[inert]') && !one.disabled)
  .map((one, place) => {
    one.setAttribute('data-walk', String(place));
    const names = [...one.attributes].map((each) => each.name).filter((name) => name.startsWith('data-'))
      .filter((name) => !['data-walk', 'data-active', 'data-pointer-arrival'].includes(name)).sort();
    return { place, kind: [one.tagName.toLowerCase(), one.getAttribute('data-part') ?? '', ...names,
      one.getAttribute('data-page') ?? one.getAttribute('data-go') ?? ''].join(' ') };
  })"""

#: What a member is drawn that an Admin is not, and may be: each says the state of the account's own.
_OWN_PARTS: Final = frozenset(
    {
        "avatar/initial",
        "empty-state",
        "profile/notices-none",
        "profile/password",
        "profile/password-rule",
        "profile/password-submit",
        "profile/right-held",
        "profile/sessions-only-current",
        "surface/reading",
    }
)
_PARTS: Final = """() => [...document.querySelectorAll('[data-part]')]
  .filter((one) => one.checkVisibility({ visibilityProperty: true }) && !one.closest('[inert]'))
  .map((one) => one.getAttribute('data-part'))"""


class _Walk:
    """One account reading the application, and what its screens and requests did that they must not."""

    def __init__(self, page: Page, origin: str, held: frozenset[Right]) -> None:
        """Watch the page's requests.

        Args:
            page: The page, not opened yet.
            origin: The server.
            held: The account's rights.
        """
        self.page = page
        self.origin = origin
        self.held = held
        self.closed = _closed_words(held)
        self.defects: dict[str, set[str]] = {}
        self.parts: dict[str, set[str]] = {}
        self.at = ""
        self._out: set[Request] = set()
        page.on("request", self._asked)
        page.on("requestfinished", self._out.discard)
        page.on("requestfailed", self._out.discard)
        page.on("response", self._answered)
        page.route("**/api/v1/people/7**", self._explored)
        page.route("**/api/v1/studios/7**", self._explored)
        page.route("**/api/v1/sagas/7/titles**", self._explored)

    def _explored(self, route: Route) -> None:
        """Answer an exploration read as the server would, refused to an account without its right.

        Args:
            route: The request.
        """
        path = urlsplit(route.request.url).path
        if _refused(route.request.method, path, self.held) is None and path in _EXPLORED:
            route.fulfill(json=_EXPLORED[path])
        else:
            route.continue_()

    def _found(self, what: str) -> None:
        """Keep a defect where it was met.

        Args:
            what: What is wrong.
        """
        self.defects.setdefault(self.at, set()).add(what)

    def _asked(self, request: Request) -> None:
        """Hold a request to the account's rights.

        Args:
            request: The request.
        """
        path = urlsplit(request.url).path
        if not path.startswith("/api/"):
            return
        self._out.add(request)
        operation = _refused(request.method, path, self.held)
        if operation is not None:
            self._found(f"asks {operation}")

    def _answered(self, response: Any) -> None:
        """Keep a refusal the server answered.

        Args:
            response: The answer.
        """
        if response.status == 403:
            self._found(f"refused {response.request.method} {urlsplit(response.url).path}")

    def settle(self) -> None:
        """Wait until nothing has been asked of the server for a moment, and no placeholder stands."""
        quiet = 0
        for _ in range(60):
            self.page.wait_for_timeout(50)
            quiet = 0 if self._out else quiet + 1
            if quiet >= 4 and not self.page.evaluate(_SURFACE)["reading"]:
                return

    def open(self, address: str) -> None:
        """Open an address from nothing.

        Args:
            address: The address.
        """
        self.page.goto(self.origin + address)
        self.page.locator("#splash").wait_for(state="hidden")
        self.settle()

    def read(self) -> None:
        """Hold what stands on the screen now."""
        surface = self.page.evaluate(_SURFACE)
        # EMPTY IS WHAT STAYS EMPTY: a slow machine is between two drawings when it is asked once.
        for _ in range(50):
            if surface["reading"] or surface["said"] or surface["items"]:
                break
            self.page.wait_for_timeout(100)
            surface = self.page.evaluate(_SURFACE)
        if surface["reading"]:
            self._found("reads for ever")
        elif not surface["said"] and not surface["items"]:
            self._found("is empty and says nothing")
        text = self.page.evaluate(_WORDS)
        for line in text.splitlines():
            if self.closed.search(line):
                self._found(f"says « {line.strip()[:120]} »")


def _follow(page: Page, server: AppServer, key: str) -> None:
    """Follow the seeded show as the interface does, for the account the page is signed in with.

    Args:
        page: A signed-in page.
        server: The server.
        key: The write's idempotency key.
    """
    answer = page.request.post(
        f"{server.origin}/api/v1/acquisition/followed",
        data={"title": server.library.show, "kind": "show", "provider": "tvdb", "providerId": 404040},
        headers={"Origin": server.origin, "Idempotency-Key": key},
    )
    assert answer.status == 200, answer.text()


def _compare_with_the_admin(
    walk: _Walk, browser: Browser, config: Config, server: AppServer, size: tuple[int, int]
) -> None:
    """Hold each page the member was drawn against what an Admin is drawn there, on the same server.

    Args:
        walk: The member's walk, which keeps the defects.
        browser: The lane's browser: the Admin reads in a context of its own, which kept no view of the member's.
        config: The server's configuration.
        server: The server.
        size: The viewport.
    """
    token, _ = _session(config, "owner", None)
    context = browser.new_context(locale="en-US", viewport={"width": size[0], "height": size[1]})
    try:
        context.add_cookies([{"name": SESSION_COOKIE, "value": token, "url": server.origin}])
        admin = _Walk(context.new_page(), server.origin, frozenset(Right))
        # THE ADMIN FOLLOWS THE SAME SHOW: its own lists then hold what the member's hold.
        _follow(admin.page, server, "the-admin-follows-too")
        for address, member_parts in walk.parts.items():
            # A REFUSED ADDRESS AND AN EMPTY LIST are the member's own: an Admin is drawn more, or other, there.
            if "empty-state" in member_parts:
                continue
            admin.open(address)
            if _SCREENS is not None:
                name = re.sub(r"[^a-z0-9]+", "-", address.lower()).strip("-") or "home"
                admin.page.screenshot(path=Path(_SCREENS) / f"admin-{size[0]}-{name}.png")
            more = member_parts - set(admin.page.evaluate(_PARTS)) - _OWN_PARTS
            if more:
                walk.at = address
                walk._found(f"draws {sorted(more)}, which an Admin is not drawn")
        admin.page.unroute_all(behavior="ignoreErrors")
    finally:
        context.close()


@pytest.mark.parametrize("size", _SIZES, ids=["phone", "desktop"])
@pytest.mark.parametrize("who", sorted(_ROLES))
def test_every_surface_reads_as_the_account_may(
    app_server: AppServer,
    test_config: Config,
    context: BrowserContext,
    browser: Browser,
    who: str,
    size: tuple[int, int],
) -> None:
    """Each address, then each kind of control once: nothing refused, named, reserved or silently empty."""
    held = _rights(_ROLES[who])
    token, _ = _session(test_config, _ROLES[who], held)
    context.add_cookies([{"name": SESSION_COOKIE, "value": token, "url": app_server.origin}])
    page = context.new_page()
    page.set_default_timeout(5_000)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    if Right.ACQUISITION_FOLLOW in held:
        # A FOLLOW OF ITS OWN, so the account's lists and its show's sheet hold something to tap.
        _follow(page, app_server, "the-member-follows")
    walk = _Walk(page, app_server.origin, held)

    tapped: set[str] = set()
    for address in _ADDRESSES:
        walk.at = address
        walk.open(address)
        walk.read()
        if "?panel=" not in address:
            walk.parts[address] = set(page.evaluate(_PARTS))
        if _SCREENS is not None:
            name = re.sub(r"[^a-z0-9]+", "-", address.lower()).strip("-") or "home"
            page.screenshot(path=Path(_SCREENS) / f"{who}-{size[0]}-{name}.png")
        # EACH KIND OF CONTROL ONCE over the whole walk; what its tap opens is read, its own controls in turn.
        waiting = [one["kind"] for one in page.evaluate(_CONTROLS) if one["kind"] not in tapped]
        for kind in dict.fromkeys(waiting):
            if kind in tapped or any(word in kind for word in _NEVER):
                continue
            tapped.add(kind)
            walk.at = address
            walk.open(address)
            control = next((one for one in page.evaluate(_CONTROLS) if one["kind"] == kind), None)
            if control is None:
                continue
            walk.at = f"{address} > {kind}"
            page.locator(f"[data-walk='{control['place']}']").dispatch_event("click")
            walk.settle()
            walk.read()
            for inside in page.evaluate(_CONTROLS):
                if inside["kind"] in tapped or any(word in inside["kind"] for word in _NEVER):
                    continue
                tapped.add(inside["kind"])
                target = page.locator(f"[data-walk='{inside['place']}']")
                if target.count() != 1 or not target.is_visible():
                    continue
                walk.at = f"{address} > {kind} > {inside['kind']}"
                target.dispatch_event("click")
                walk.settle()
                walk.read()

    if who == "member":
        _compare_with_the_admin(walk, browser, test_config, app_server, size)
    page.unroute_all(behavior="ignoreErrors")

    for address, found in walk.defects.items():
        print("DEFECT", who, address, sorted(found))
    assert {address: sorted(found) for address, found in walk.defects.items()} == {}
