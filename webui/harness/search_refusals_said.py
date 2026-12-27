"""R857 — a follow whose last search kept nothing says why, on its card and on its releases screen, in the same words.

Row 857: a release without French audio is never taken, unless the quality profile accepts another language. Before
it, a search whose releases all lacked French audio and a search the trackers answered with nothing both read
« Cherché, rien trouvé. » or « Aucune release conforme au profil. », and the releases screen of the same follow said
« 0 candidat retenu » beside it. The server now serves the follow's `searchRefusals`: how many releases the search
found, how many each cause refused, the audio the search accepted, and on a show the row and the hour.

Row 970 adds the cause `title`: a release that names another film. A card says « toutes d'un autre film » where every
release found is of another film, and counts what remains where the rest were refused for their audio (five found,
three of another film: « 2 trouvées, aucune en français »).

What this holds, on the nine named states of `harness/states/search-refusals.ts` (every title invented), at 390 px
and as a desktop window:

1. each card of « Suivis » says its ruled sentence, read from fr.json with its count;
2. on a show, the sentence names the row searched, « S02E03 »;
3. a card whose releases were all refused for their audio offers the quality profile; the one the trackers answered
   with nothing does not;
4. the releases screen of the same follow says the card's sentence, and never « 0 candidat retenu ».

`TM_SHOTS` names a folder the captures are written to, one per state and width.

Red before the fix: the cards say « Aucune release conforme au profil. » and the releases screen « 0 candidats ».
"""
import asyncio
import json
import os
import pathlib

from common import SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page, ready
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
SCREEN = WORDS["screens"]["acquisition"]
LANGUAGE = SCREEN["refused"]["language"]
TITLE = SCREEN["refused"]["title"]
SHOTS = os.environ.get("TM_SHOTS")


def counted(key, count, sentences=LANGUAGE):
    """The ruled sentence of one key, in the plural form its count takes in French."""
    return sentences[f"{key}_{'one' if count <= 1 else 'other'}"].replace("{{count}}", str(count))


# Each card state: its follow, the sentence it says, and whether it offers the profile.
CARDS = (
    ("acq-refused-french-only", "Quiet Harbour", counted("vf", 3), True),
    ("acq-refused-french-or-subtitles", "Pale Orchard", counted("vfVostfr", 1), True),
    ("acq-refused-profile-languages", "Northern Relay", counted("profile", 2), True),
    ("acq-nothing-on-trackers", "Empty Lantern", SCREEN["noReleaseOnTrackers"], False),
    ("acq-refused-other-film", "Cobalt Meadow", counted("anotherFilm", 3, TITLE), False),
    # Five found, three of another film: the two left are counted, and the profile is the way out of them.
    ("acq-refused-other-film-and-language", "Amber Quay", counted("vf", 2), True),
    ("acq-refused-show-row", "Invented Lighthouse", counted("vf", 4), True),
)
# Each releases state: its follow and the sentence it says.
RELEASES = (
    ("releases-refused-french-only", "Quiet Harbour", counted("vf", 3)),
    ("releases-nothing-on-trackers", "Empty Lantern", SCREEN["noReleaseOnTrackers"]),
)
ZERO_COUNT = "0 " + WORDS["screens"]["releases"]["rescount_other"]

# The card a title heads, as an element.
CARD_OF = """(title) => {
  const heading = [...document.querySelectorAll('#view [data-part="card/title"]')]
    .find(one => one.textContent.trim() === title);
  return heading?.closest('[data-part="card"]') ?? null;
}"""
CARD_TEXT = "(title) => { const card = (%s)(title); return card ? card.textContent.replace(/[ \\n\\t]+/g, ' ').trim() : null; }" % CARD_OF
# Whether the swipe row around the card offers the quality profile.
CARD_PROFILE = """(title) => !!document.querySelector(`#view [data-profile="${CSS.escape(title)}"]`)"""
RELEASES_TEXT = """() => {
  const screen = document.querySelector('.screen.open[data-key^="releases:"]');
  return screen ? screen.textContent.replace(/[ \\n\\t]+/g, ' ').trim() : null;
}"""


async def go(page, journal, state):
    """Asks for a named state, waits until the page says it has arrived, and holds that it exists.

    THE FLOOR IS NOT THE ARRIVAL. A releases screen says « Recherche des releases… » until the queue it waits on
    answers; under a throttled CPU the read at `SETTLED` met that line instead of the sentence the rule holds
    (row 1004: `releases-nothing-on-trackers` at 390, shard 1/4 of run 51661658568). `ready` is the page saying that
    nothing is fetching, mutating or moving any more, so every reading below is of the state, not of its first frame.
    """
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    await page.wait_for_timeout(SETTLED)
    await ready(page)
    journal.check(f"the named state {state} exists", answer is None, answer or "")


async def shoot(page, name, title=None):
    """Writes a capture when a folder is named: the window, the card `title` heads centred in it.

    Args:
        page: The page.
        name: The capture's file name, without its extension.
        title: The card to centre; none captures the window as it stands.
    """
    if not SHOTS:
        return
    # The design host's note covers the surface: the capture is of the surface, not of it.
    if await page.locator("#toastx").count():
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.wait_for_timeout(400)
    if title is not None:
        await page.evaluate(f"(title)=>({CARD_OF})(title)?.scrollIntoView({{block:'center'}})", title)
        await page.wait_for_timeout(400)
    # No pointer over a control: a hovered edge draws a handle that is not part of the surface.
    await page.mouse.move(0, 0)
    await page.wait_for_timeout(400)
    await page.screenshot(path=str(pathlib.Path(SHOTS) / f"{name}.png"))


async def main():
    journal = Journal("R857 — a follow whose last search kept nothing says why, on its card and its releases screen")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            for state, title, sentence, profile in CARDS:
                await go(page, journal, state)
                card = await page.evaluate(CARD_TEXT, title) or ""
                journal.check(f"{width}: {state} — the card says « {sentence} »", sentence in card, card)
                if state == "acq-refused-show-row":
                    journal.check(f"{width}: {state} — the card names the row « S02E03 »", "S02E03" in card, card)
                offered = await page.evaluate(CARD_PROFILE, title)
                journal.check(f"{width}: {state} — the profile is {'offered' if profile else 'not offered'}",
                              offered is profile, str(offered))
                await shoot(page, f"{state}-{width}", title)
            for state, _title, sentence in RELEASES:
                await go(page, journal, state)
                text = await page.evaluate(RELEASES_TEXT) or ""
                journal.check(f"{width}: {state} — the releases screen says « {sentence} »", sentence in text, text)
                journal.check(f"{width}: {state} — never « {ZERO_COUNT} »", ZERO_COUNT not in text, text)
                await shoot(page, f"{state}-{width}")
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
