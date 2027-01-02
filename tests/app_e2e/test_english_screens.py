"""The application read in English, at a phone's width and on a desktop: no French left, no raw key, nothing cut.

The catalogue's own tests read its texts one by one; this one reads what the screens make of them: a date or a figure
written by the code, a sentence the server sends, a label that no longer fits once it is in English.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

#: The pages and the full screens, by address.
_SCREENS: Final = (
    "/acquisition?tab=follows",
    "/acquisition?tab=now",
    "/acquisition?tab=todo",
    "/media",
    "/trackers",
    "/trackers?list=trackers",
    "/trackers?list=rwk",
    "/discover",
    "/playback",
    "/system",
    "/system?section=schedulers",
    "/system?section=runs",
    "/system?section=index",
    "/maintenance",
    "/settings",
    "/settings/ranking",
    "/quality/global",
    "/account",
    "/accounts",
    "/accounts/roles/new",
    "/add",
    "/media/tmdb/949",
)

#: What a French text, or a key with no text, leaves on an English screen. The language's own name is French.
_NOT_ENGLISH: Final = re.compile(
    r"[«»]|\b(le|la|les|des|une|est|dans|pour|avec|aucun|aucune)\b"  # french-ok: the words that must not be read
    r"|\b(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|janvier|février|août|décembre)\b"  # french-ok: same
    r"|\d,\d(?!\d\d)|(?-i:\d\s?[GMTK]o\b)|\{\{|\bundefined\b|\bNaN\b"
    r"|^(screens|surfaces|panels|verbs|reasons|settings|common|states|navigation)\.[\w.]+$",
    re.IGNORECASE | re.MULTILINE,
)

#: The words drawn wider than their own box, cut or spilling: a scrolling row and a text read aloud alone are neither.
_CUT: Final = """() => [...document.querySelectorAll('button, h1, h2, h3, label, [role=tab]')]
  .filter((element) => element.checkVisibility() && !element.closest('[inert], .sr-only'))
  .filter((element) => element.clientWidth > 1 && element.scrollWidth > element.clientWidth + 2)
  .filter((element) => !['auto', 'scroll'].includes(getComputedStyle(element).overflowX))
  .filter((element) => getComputedStyle(element).textOverflow !== 'ellipsis')
  .filter((element) => ![...element.querySelectorAll('.sr-only')].some((hidden) => hidden.scrollWidth > 1)
    || [...element.childNodes].some((node) => node.nodeType === 3 && node.textContent.trim()))
  .map((element) => element.innerText.trim().slice(0, 60)).filter(Boolean)"""


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=["phone", "desktop"])
def test_every_screen_reads_in_english(app_server: AppServer, signed_in_page: Page, size: tuple[int, int]) -> None:
    """Each screen of an English reader is in English, and its words hold in their place."""
    page = signed_in_page
    page.set_viewport_size({"width": size[0], "height": size[1]})

    defects: dict[str, object] = {}
    for address in _SCREENS:
        page.goto(app_server.origin + address)
        page.locator("#splash").wait_for(state="hidden")
        page.wait_for_load_state("networkidle")
        text = page.locator("body").inner_text()
        found = {
            "language": page.evaluate("document.documentElement.lang") != "en",
            "not English": sorted({line for line in text.splitlines() if _NOT_ENGLISH.search(line)}),
            "cut": page.evaluate(_CUT),
            "sideways": page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"),
        }
        if any(found.values()):
            defects[address] = {name: value for name, value in found.items() if value}

    assert defects == {}
