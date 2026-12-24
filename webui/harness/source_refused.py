"""R916 — a recommendation source that refuses our key is said where it is listed, never read as « nothing to propose ».

Trakt, the only source of suggestions, refused the key at every call of the refresh: Découvrir showed an empty deck,
Système said nothing, Réglages a key « définie ». The refresh derives how its ask of each source ended, the server
serves it, and each screen reads it. Each reading holds a named state (`states/source-refused.ts`) at 390 px:

1. `discover-source-refused`: the deck says Trakt refuses our key, and never « Aucune suggestion pour le moment »;
2. `discover-source-refused-old-deck`: over an older deck, the note stands ABOVE the first card;
3. `discover-deck`: Trakt answered at the last refresh, and the note is gone;
4. `discover-source-unreachable`: an outage is said as such, never as a refusal;
5. `system-source-refused`: Système's dependencies list « Trakt (suggestions) » as refusing our key;
6. `settings-secret-refused`: Réglages' secret reads « refusée », not « définie »;
7. `settings-provider-refused`: Trakt's switch says Trakt refuses this key.

Then every reading again at 1440, out of the phone frame (readings 3 and 4 included: the outage is shot on the desktop
too, and so is the switch's note). `TM_SHOTS` names a folder the captures are written
to, one per reading and width, each the page whole.

Red before the fix: no named state of a refusing source exists, the deck says « Aucune suggestion pour le moment »,
Système lists no source, and the secret reads « définie ».
"""

import asyncio
import json
import pathlib

from common import SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright
from searched_nothing_card import go, shoot

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
DISCOVER, SCREENS, SETTINGS = WORDS["discover"], WORDS["screens"], WORDS["settings"]
PROVIDER = SETTINGS["labels"]["trakt"]
# How long a surface is given to say what a read it asked for brought back.
ARRIVES = 6000

VIEW_TEXT = "()=>document.querySelector('#view')?.innerText ?? ''"
REFUSED_NOTE = '#view [data-part="discover/source-refused"]'
UNREACHABLE_NOTE = '#view [data-part="discover/source-unreachable"]'
# The note's foot and the first card's head, whatever the view mode draws the deck as.
NOTE_OVER_CARD = """() => {
  const note = document.querySelector('#view [data-part="discover/source-refused"]');
  const card = document.querySelector(
    '#view [data-part="deck/card"][data-depth="0"], #view [data-part="suggestion/wrap"], #view [data-part="poster"]');
  return note && card ? { note: note.getBoundingClientRect().bottom, card: card.getBoundingClientRect().top } : null;
}"""


def worded(text, **values):
    """A sentence of the catalogue with its placeholders filled; `time` is left out, it is the reader's own hour."""
    for name, value in values.items():
        text = text.replace("{{" + name + "}}", value)
    return text.split("{{time}}")[0]


LEAD = worded(DISCOVER["sourceRefusedLead"], provider=PROVIDER)
REST = worded(DISCOVER["sourceRefusedRest"], provider=PROVIDER)
UNREACHABLE = worded(DISCOVER["sourceUnreachable"], provider=PROVIDER)
SYSTEM_LABEL = worded(SCREENS["system"]["source"]["label"], provider=PROVIDER)
SYSTEM_REFUSED = SCREENS["system"]["source"]["refused"]
CHIP = SCREENS["settings"]["secretRefused"]
SWITCH_NOTE = worded(SCREENS["settings"]["keyRefused"], provider=PROVIDER)
# The sample's foot, which counts a reserve « of 503 » the refusing source never filled.
SAMPLE_FOOT = DISCOVER["endOfReserve"].split("{{")[0]


async def said(page, words):
    """Waits until the view says `words`, and returns what it says: the wait gives a read its time, never a pass."""
    try:
        await page.wait_for_function(f"(words)=>({VIEW_TEXT})().includes(words)", arg=words, timeout=ARRIVES)
    except Exception:  # noqa: BLE001 — the reading below says what the view holds instead.
        pass
    return await page.evaluate(VIEW_TEXT)


async def unsaid(page, words):
    """Waits until the view no longer says `words`, and returns what it says: the wait gives a redraw its time."""
    try:
        await page.wait_for_function(f"(words)=>!({VIEW_TEXT})().includes(words)", arg=words, timeout=ARRIVES)
    except Exception:  # noqa: BLE001 — the reading below says what the view holds instead.
        pass
    return await page.evaluate(VIEW_TEXT)


async def read_deck(page, journal, width):
    """Holds the deck's note: said, above an older deck's first card, gone once the source answers."""
    await go(page, journal, "discover-source-refused")
    text = await said(page, LEAD)
    journal.check(f"{width}: the empty deck says « {LEAD} »", LEAD in text, text[:400])
    journal.check(f"{width}: and why — « {REST}… »", REST in text, text[:400])
    journal.check(f"{width}: never « {DISCOVER['emptyReserve']} »", DISCOVER["emptyReserve"] not in text, text[:400])
    text = await unsaid(page, SAMPLE_FOOT)
    journal.check(f"{width}: nor the sample's foot « {SAMPLE_FOOT}… »", SAMPLE_FOOT not in text, text[:400])
    await shoot(page, f"discover-source-refused-{width}")
    await go(page, journal, "discover-source-refused-old-deck")
    await said(page, LEAD)
    try:
        await page.wait_for_function(f"({NOTE_OVER_CARD})() !== null", timeout=ARRIVES)
    except Exception:  # noqa: BLE001 — the reading below says what is drawn instead.
        pass
    place = await page.evaluate(NOTE_OVER_CARD)
    journal.check(f"{width}: over an older deck, the note stands above the first card",
                  place is not None and place["note"] <= place["card"], str(place))
    await shoot(page, f"discover-source-refused-old-deck-{width}")


async def read_answered_and_outage(page, journal, width):
    """Holds that the note goes once the source answers, and that an outage is not said as a refusal."""
    await go(page, journal, "discover-deck")
    await page.wait_for_timeout(SETTLED)
    journal.check(f"{width}: the note is gone once the last refresh answered", await page.locator(REFUSED_NOTE).count() == 0)
    await go(page, journal, "discover-source-unreachable")
    text = await said(page, UNREACHABLE)
    journal.check(f"{width}: an outage says « {UNREACHABLE}… »", UNREACHABLE in text, text[:400])
    journal.check(f"{width}: and never that the key is refused", LEAD not in text and await page.locator(UNREACHABLE_NOTE).count() == 1,
                  text[:400])
    journal.check(f"{width}: never « {DISCOVER['emptyReserve']} »", DISCOVER["emptyReserve"] not in text, text[:400])
    text = await unsaid(page, SAMPLE_FOOT)
    journal.check(f"{width}: nor the sample's foot « {SAMPLE_FOOT}… »", SAMPLE_FOOT not in text, text[:400])
    await shoot(page, f"discover-source-unreachable-{width}")


async def read_system_and_settings(page, journal, width):
    """Holds Système's source row, Réglages' refused secret and Trakt's switch note."""
    await go(page, journal, "system-source-refused")
    text = await said(page, SYSTEM_LABEL)
    row = next((line for line in text.splitlines() if SYSTEM_LABEL in line), "")
    journal.check(f"{width}: Système lists « {SYSTEM_LABEL} » as « {SYSTEM_REFUSED} »",
                  SYSTEM_LABEL in text and SYSTEM_REFUSED in text[text.find(SYSTEM_LABEL):][:200], row or text[:400])
    await shoot(page, f"system-source-refused-{width}")
    await go(page, journal, "settings-secret-refused")
    text = await said(page, CHIP)
    secret = SETTINGS["secrets"]["TRAKT_CLIENT_ID"]
    at = text.find(secret)
    journal.check(f"{width}: the Trakt secret reads « {CHIP} »", at >= 0 and CHIP in text[at:at + 200], text[:600])
    await shoot(page, f"settings-secret-refused-{width}")
    await go(page, journal, "settings-provider-refused")
    text = await said(page, SWITCH_NOTE)
    journal.check(f"{width}: Trakt's switch says « {SWITCH_NOTE}… »", SWITCH_NOTE in text, text[:600])
    await shoot(page, f"settings-provider-refused-{width}")


async def main():
    journal = Journal("R916 — a source that refuses our key is said where it is listed")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        context, page = await open_page(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await read_deck(page, journal, 390)
        await read_answered_and_outage(page, journal, 390)
        await read_system_and_settings(page, journal, 390)
        await context.close()
        context, page = await open_desktop(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await read_deck(page, journal, 1440)
        await read_answered_and_outage(page, journal, 1440)
        await read_system_and_settings(page, journal, 1440)
        await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
