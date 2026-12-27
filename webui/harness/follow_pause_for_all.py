"""R-pause-for-all — a follow several accounts asked for says who asked and whom each pause pauses (row 875).

The auditor's reading, point 7: a follow panel showed « demandé par <account A> et <account B> » and two controls,
« Mettre en pause » and « Mettre en pause pour moi », with nothing saying the difference. Each control now says whom
it pauses: the generic one stops the follow for every requester and says « pour tous »; the account's own says
« pour moi ». The named state `follow-pause-for-all` poses it — an Admin who asked, reading a follow other accounts
asked for too — and no rule named it until this one.

THE NAMES ARE READ FROM THE ANSWER, never typed: the requesters come from the served follow, the words from `fr.json`,
and a follow of a film and one of a series do not share the generic pause's words (« Ne plus chercher, pour tous »,
« Mettre en pause pour tous »), so the kind is read from the answer too.

What this holds, at 390 px and as a desktop window (1440):

1. the state exists and the served follow carries more than one requester;
2. the panel says « demandé par <the requesters, joined by the language's list> » — who asked;
3. both pause controls are drawn: the generic one and the account's own;
4. the generic one says « pour tous », in the words of its kind, and never reads as the plain pause;
5. the account's own says « Mettre en pause pour moi »;
6. the two controls do not read alike — the difference is said, not left to the reader.

`TM_SHOTS` names a folder the captures are written to, one per width, named after the state:
`follow-pause-for-all-390.png`, `follow-pause-for-all-1440.png`.

Red when the pose is lost (one requester left: no line of who asked, the generic pause says no « pour tous »), or
when the generic pause's words stop saying whom it pauses.
"""
import asyncio
import json
import os
import pathlib

from common import PANEL_IN, SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page, ready
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
FOLLOW_WORDS = WORDS["panels"]["follow"]
ASKED = WORDS["surfaces"]["card"]["requester"]["asked"]
STATE = "follow-pause-for-all"
# The follow the state opens: the rights states' shared follow, a film in the seeds.
TITLE = "Kyma, l'onde mystérieuse"
SHOTS = os.environ.get("TM_SHOTS")
ARRIVAL_CEILING = 5000

# WHO ASKED AND WHAT KIND, from the answer the panel reads.
FOLLOW = """async (title) => {
  const one = (await (await fetch('/api/v1/acquisition/followed')).json()).find((follow) => follow.title === title);
  return one ? { kind: one.kind, status: one.status, requesters: (one.requesters ?? []).map((who) => who.name) } : null;
}"""
# THE JOINED NAMES, as the card's line joins them: the language's own list.
JOINED = """(names) => new Intl.ListFormat('fr', { type: 'conjunction' }).format(names)"""
# WHAT THE OPEN PANEL SAYS: its notes, and the text of each pause control.
SHEET = """() => {
  const sheet = document.querySelector('#sheet[data-open] #sheetin');
  if (!sheet) return null;
  const text = (node) => node ? node.textContent.replace(/[ \\n\\t]+/g, ' ').trim() : null;
  return {
    title: sheet.querySelector('[data-part="sheet/title"]')?.textContent.trim() ?? '',
    notes: [...sheet.querySelectorAll('p')].map(text),
    generic: text(sheet.querySelector('[data-part="sheet/action"][data-pause]')),
    own: text(sheet.querySelector('[data-part="sheet/action"][data-pause-own]')),
  };
}"""


async def go(page, journal, width):
    """Asks for the named state, and waits for its panel to be the open one, titled.

    THE FLOOR, THEN THE PAGE'S OWN WORD: `SETTLED` is the least a state is let to settle, `ready` waits until nothing
    fetches or moves, and the panel's own title says it arrived — a read taken on a number alone is a bet on the
    runner.

    Args:
        page: The page.
        journal: The rule's journal.
        width: The window's width, for the verdicts' names.

    Returns:
        What the open panel says, or None where none arrived.
    """
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", STATE)
    journal.check(f"{width}: the named state {STATE} exists", answer is None, answer or "")
    await page.wait_for_timeout(max(SETTLED, PANEL_IN))
    await ready(page)
    try:
        await page.wait_for_function(
            "()=>!!document.querySelector('#sheet[data-open] #sheetin [data-pause-own]')", timeout=ARRIVAL_CEILING)
    except Exception:  # the panel never drew its own pause: the checks below say so with what the page holds
        pass
    await ready(page)
    return await page.evaluate(SHEET)


async def shoot(page, name):
    """Writes the capture of the page as it stands, when a folder is named.

    Args:
        page: The page.
        name: The capture's file name, without its extension.
    """
    if not SHOTS:
        return
    # The design host's note covers the surface: the capture is of the surface, not of it.
    if await page.locator("#toastx").count():
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.wait_for_timeout(400)
    # No pointer over a control: a hovered edge draws a handle that is not part of the surface.
    await page.mouse.move(0, 0)
    await page.wait_for_timeout(400)
    await page.screenshot(path=str(pathlib.Path(SHOTS) / f"{name}.png"))


async def main():
    journal = Journal("R-pause-for-all — a follow several accounts asked for says who asked, and whom each pause pauses")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            sheet = await go(page, journal, width)
            follow = await page.evaluate(FOLLOW, TITLE) or {"kind": None, "status": None, "requesters": []}
            journal.check(f"{width}: the served follow carries several requesters", len(follow["requesters"]) > 1,
                          str(follow))
            journal.check(f"{width}: the panel is open, on the follow", sheet is not None and TITLE in sheet["title"],
                          str(sheet))
            sheet = sheet or {"notes": [], "generic": None, "own": None}
            who = ASKED.replace("{{name}}", await page.evaluate(JOINED, follow["requesters"]))
            journal.check(f"{width}: the panel says who asked, « {who} »", who in sheet["notes"], str(sheet["notes"]))
            journal.check(f"{width}: both pause controls are drawn",
                          sheet["generic"] is not None and sheet["own"] is not None, str(sheet))
            film = follow["kind"] == "movie"
            paused = follow["status"] == "disabled"
            key = ("resumeSearchingFilm" if film else "resumeSeries") if paused else ("stopSearchingFilm" if film else "pauseSeries")
            journal.check(f"{width}: the generic pause says it is for all, « {FOLLOW_WORDS[key + 'ForAll']} »",
                          sheet["generic"] == FOLLOW_WORDS[key + "ForAll"], str(sheet["generic"]))
            journal.check(f"{width}: the generic pause is never the plain pause, « {FOLLOW_WORDS[key]} »",
                          sheet["generic"] != FOLLOW_WORDS[key], str(sheet["generic"]))
            # THE ADMIN PAUSED NOTHING OF ITS OWN in this state: its own act pauses, never resumes.
            own = FOLLOW_WORDS["pauseOwn"]
            journal.check(f"{width}: the account's own pause says it is for oneself, « {own} »",
                          sheet["own"] == own, str(sheet["own"]))
            journal.check(f"{width}: the two controls do not read alike",
                          sheet["generic"] is not None and sheet["generic"] != sheet["own"],
                          f"{sheet['generic']} / {sheet['own']}")
            await shoot(page, f"{STATE}-{width}")
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
