"""R924 — Découvrir names the source its deck came from, and says nothing over a deck no source fed.

The deck is fed by the FIRST recommendation source that answers, in the configured order: TMDB fills it while
Trakt refuses the saved key. The server says which one fed it (`SuggestionPage.source`) and the line over the deck
words it, in Réglages' name for the provider.

WHAT IS READ, at 390 px and on a 1440 px desktop:

1. `discover-full` (the list) and `discover-deck` (the pile): the line says « Suggestions proposées par TMDB. »,
   once, above the surface's body, and stays inside the window's width;
2. `discover-no-source`: a deck no source fed carries no such line;
3. `discover-source-refused-old-deck` (row 916's note over an older deck): the line names the source the note says
   refuses our key, the one whose earlier refresh filled that deck, never another source;
4. `discover-source-refused-second-empty`: Trakt refuses, TMDB answered with nothing the deck can show, and Trakt's
   older deck stays: the note says no suggestion came from TMDB (`sourceRefusedRestSeveral`), never that the
   suggestions come from it, and the line still names Trakt;
5. `discover-source-refused-feeder-failed`: Trakt refuses, and TMDB, which fed the kept deck, did not answer at the last
   refresh: the note says `sourceRefusedRestSeveral` (a feeder is one whose own last outcome is « answered »), never
   `sourceRefusedOthers`, and the line still names TMDB, whose deck it is.

`TM_SHOTS` names a folder the captures are written to, one per reading.

Red before the change: no state shows the line, the server serving no source.
"""
import asyncio
import json
import pathlib

from common import Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright
from searched_nothing_card import go, shoot

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
# The provider the seeded deck's cards bear (`mocks/seeds/suggestions.json`), and the line naming it.
FED_BY = "tmdb"
LINE = WORDS["discover"]["deckSource"].replace("{{provider}}", WORDS["settings"]["labels"][FED_BY])
# The deck's states that hold cards, and the one no source fed.
FED = ("discover-full", "discover-deck")
UNFED = "discover-no-source"
# An older deck kept under a refusal, the note naming the refusing source, and the line that must name it too.
KEPT = "discover-source-refused-old-deck"
KEPT_LINE = WORDS["discover"]["deckSource"].replace("{{provider}}", WORDS["settings"]["labels"]["trakt"])
# The same older deck, TMDB having answered with nothing to show: the note's sentence, from the reader's own hour on
# (the words before it are the same in both), for the one it must say and the one it must not.
SECOND_EMPTY = "discover-source-refused-second-empty"
NAMES = {"provider": WORDS["settings"]["labels"]["trakt"], "others": WORDS["settings"]["labels"]["tmdb"]}


def worded(key):
    """The note's sentence `key` with Trakt and TMDB named, from where the reader's own hour ends."""
    text = WORDS["discover"][key]
    for name, value in NAMES.items():
        text = text.replace("{{" + name + "}}", value)
    return text.split("({{time}})")[1].strip()


FEEDER_FAILED = "discover-source-refused-feeder-failed"
SEVERAL, OTHERS = worded("sourceRefusedRestSeveral"), worded("sourceRefusedOthers")
NOTE_TEXT = """() => document.querySelector('[data-part="discover/source-refused"]')?.textContent ?? ''"""
# How long a surface is given to say what a read it asked for brought back.
ARRIVES = 6000
# Every source line on the page, with where it stands against the window and the surface's body.
LINES = """() => [...document.querySelectorAll('[data-part="discover/deck-source"]')].map(node => {
  const box = node.getBoundingClientRect();
  const body = document.querySelector('[data-region="discover/body"]')?.getBoundingClientRect();
  return {text: node.textContent.trim(), left: box.left, right: box.right, width: innerWidth,
          above: body ? box.bottom <= body.top + 1 : false, wraps: node.scrollWidth > node.clientWidth + 1};
})"""


async def read_lines(page, state):
    """Drives `state` and returns the source lines it shows, once the deck's read has arrived."""
    try:
        await page.wait_for_selector('[data-part="discover/deck-source"]', timeout=ARRIVES)
    except Exception:  # noqa: BLE001 — the reading below says what the surface holds instead.
        pass
    return await page.evaluate(LINES)


async def read(page, journal, frame):
    """Holds each state at one frame: the fed deck named once, inside the window; the unfed one silent."""
    for state in FED:
        await go(page, journal, state)
        lines = await read_lines(page, state)
        journal.check(f"{frame}, {state}: one line says « {LINE} »",
                      [one["text"] for one in lines] == [LINE], str(lines))
        journal.check(f"{frame}, {state}: the line stands above the body, inside the window",
                      len(lines) == 1 and lines[0]["above"] and lines[0]["left"] >= 0
                      and lines[0]["right"] <= lines[0]["width"] and not lines[0]["wraps"], str(lines))
        await shoot(page, f"{state}-source-{frame}")
    await go(page, journal, UNFED)
    await page.wait_for_timeout(ARRIVES // 6)
    lines = await page.evaluate(LINES)
    journal.check(f"{frame}, {UNFED}: no source line over a deck no source fed", lines == [], str(lines))
    await shoot(page, f"{UNFED}-source-{frame}")
    await go(page, journal, KEPT)
    lines = await read_lines(page, KEPT)
    journal.check(f"{frame}, {KEPT}: the line names the refusing source, « {KEPT_LINE} »",
                  [one["text"] for one in lines] == [KEPT_LINE], str(lines))
    await shoot(page, f"{KEPT}-source-{frame}")
    await go(page, journal, SECOND_EMPTY)
    lines = await read_lines(page, SECOND_EMPTY)
    note = await page.evaluate(NOTE_TEXT)
    journal.check(f"{frame}, {SECOND_EMPTY}: the note says « …{SEVERAL[:40]}… »", SEVERAL in note, note)
    journal.check(f"{frame}, {SECOND_EMPTY}: never « …{OTHERS[:40]}… »", OTHERS not in note, note)
    journal.check(f"{frame}, {SECOND_EMPTY}: the line still names Trakt, « {KEPT_LINE} »",
                  [one["text"] for one in lines] == [KEPT_LINE], str(lines))
    await shoot(page, f"{SECOND_EMPTY}-source-{frame}")
    await go(page, journal, FEEDER_FAILED)
    lines = await read_lines(page, FEEDER_FAILED)
    note = await page.evaluate(NOTE_TEXT)
    journal.check(f"{frame}, {FEEDER_FAILED}: the note says « …{SEVERAL[:40]}… »", SEVERAL in note, note)
    journal.check(f"{frame}, {FEEDER_FAILED}: never « …{OTHERS[:40]}… »", OTHERS not in note, note)
    journal.check(f"{frame}, {FEEDER_FAILED}: the line names TMDB, whose deck it is, « {LINE} »",
                  [one["text"] for one in lines] == [LINE], str(lines))
    await shoot(page, f"{FEEDER_FAILED}-source-{frame}")


async def main():
    journal = Journal("R924 — Découvrir names the source its deck came from")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        context, page = await open_page(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await read(page, journal, "390")
        await context.close()
        context, page = await open_desktop(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await read(page, journal, "1440")
        await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
