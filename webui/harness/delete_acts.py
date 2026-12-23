"""R718 — every deletion control that acts sends its own reference, and a sandbox's refusal is said in its own words.

The auditor's reading of tm-design (2026-12-23, row 718): the media sheet's « Supprimer de la médiathèque » opens
the confirmation and sends the deletion by the medium's provider reference; the panel's was INERT, and its address
is a title — the reference a title resolves to may be another medium's of that title. A deletion or a rescrape the
preprod's sandbox guard refused read as a plain failure. Constitution § 8, « Rien en silence ».

1. THE PANEL OFFERS NO DELETION (`lib-delete-panel-withheld`): it draws its acts, none of them a deletion.
2. ONE CONFIRMATION, TWO CONTROLS. The sheet's button (`lib-delete-sheet-confirm`) and the row's swipe
   (`lib-delete-row-confirm`) each open the same dialog, headed with the medium's title and listing what would go.
   Confirmed from the sheet, the medium the library held by its reference is no longer held.
3. THE DELETION REFUSED (`lib-delete-kept-outside-sandbox`): the dialog after the confirmation names the medium with
   « Suppression refusée : … hors des dossiers de cet environnement », never « a folder failed »; no toast says it
   was deleted; it is still held and its row still drawn.
4. THE RESCRAPE REFUSED (`media-rescrape-outside-sandbox`): the toast says `refusals.media.outside_sandbox`.
5. THE FILING REFUSED (`run-detail-dispatch-outside-sandbox`): the run page says `screens.run.dispatchOutsideSandbox`,
   never the guard's English line.
6. AT 369 PX, the refused line holds its title and its reason inside its own box.

The film is invented and seeded by the mock layer (`window.__inventedFilm`), never a seed's medium.
"""

import asyncio

from common import ACTED, SETTLED, Journal, browser_channel, chrome_launch_args, open_page
from playwright.async_api import async_playwright

HELD = """async (ref) => {
  const answer = await fetch(`/api/v1/library/membership?provider=${ref.provider}&providerId=${ref.providerId}`);
  return (await answer.json()).inLibrary;
}"""

# What the open dialog says, and what the screen still draws.
DRAWN = """() => {
  const dialog = document.querySelector('#dlg[data-open]');
  return {
    heading: dialog?.querySelector('h2, [data-part="dialog/heading"]')?.textContent?.trim() ?? null,
    text: dialog?.textContent ?? '',
    toast: document.querySelector('#toastmsg')?.textContent ?? '',
    rows: [...document.querySelectorAll('[data-del]')].map((one) => one.dataset.del),
  };
}"""

# What the open panel draws: whether it is open, how many acts it offers, and whether one is a deletion.
PANEL = """async () => {
  for (let frame = 0; frame < 120; frame++) {
    const acts = document.querySelectorAll('#sheet [data-part="sheet/action"]').length;
    if (acts > 0) break;
    await new Promise((next) => requestAnimationFrame(next));
  }
  return {
    open: !!document.querySelector('#sheet'),
    acts: document.querySelectorAll('#sheet [data-part="sheet/action"]').length,
    deletion: !!document.querySelector('#sheet [data-del]'),
  };
}"""

# The narrowest phone the interface is drawn for.
NARROW = {"width": 369, "height": 800}

# Each line of the open dialog that names the medium, with its box.
LINES = """(title) => {
  const dialog = document.querySelector('#dlg[data-open]');
  if (!dialog) return null;
  return [...dialog.querySelectorAll('p, li')]
    .filter((line) => line.textContent.includes(title))
    .map((line) => ({ text: line.textContent, scroll: line.scrollWidth, client: line.clientWidth }));
}"""


async def main():
    journal = Journal("R718 — every deletion control acts, by the served reference")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        async def say(key, **params):
            return await page.evaluate("([k, p])=>window.__i18n.t(k, p)", [key, params])

        async def go(state):
            # A TOAST AN EARLIER STATE LEFT is dismissed first: only what this state says is read.
            await page.evaluate("()=>document.querySelector('#toastx')?.click()")
            await page.evaluate("(id)=>window.__go(id)", state)
            await page.wait_for_timeout(SETTLED + ACTED + SETTLED)

        film = await page.evaluate("()=>window.__inventedFilm()")
        title, ref = film["title"], film["ref"]
        heading = await say("verbs.library.delete.headingOne", title=title)
        exactly = await say("verbs.library.delete.exactly")

        # ── 3. the deletion refused, read first: no earlier toast in the page ─────────────────────────────────────────
        await go("lib-delete-kept-outside-sandbox")
        drawn = await page.evaluate(DRAWN)
        separator = await say("verbs.library.delete.keptSeparator")
        refused = await say("verbs.library.delete.keptOutsideSandbox")
        failed = await say("verbs.library.delete.keptFailed")
        journal.check(
            "the dialog after the confirmation names the medium refused, in its own words",
            f"{title}{separator}{refused}" in drawn["text"] and failed not in drawn["text"],
            str(drawn)[:400],
        )
        journal.check(
            "no toast says it was deleted",
            await say("verbs.library.delete.done", title=title) not in drawn["toast"],
            repr(drawn["toast"]),
        )
        journal.check(
            "it is still held, and its row still drawn",
            await page.evaluate(HELD, ref) is True and title in drawn["rows"],
            str(drawn["rows"][:6]),
        )

        # ── 1. the panel offers no deletion ─────────────────────────────────
        await go("lib-delete-panel-withheld")
        panel = await page.evaluate(PANEL)
        journal.check(
            "the panel draws its acts, and none of them is a deletion",
            panel["open"] and panel["acts"] > 0 and not panel["deletion"],
            str(panel),
        )

        # ── 2. one confirmation, two controls ───────────────────────────────
        await go("lib-delete-row-confirm")
        drawn = await page.evaluate(DRAWN)
        journal.check(
            "the row's swipe, carrying its own reference, opens the confirmation headed with the medium's title",
            drawn["heading"] == heading and exactly in drawn["text"],
            str(drawn)[:300],
        )

        await go("lib-delete-sheet-confirm")
        drawn = await page.evaluate(DRAWN)
        journal.check(
            "the sheet's button opens the same confirmation",
            drawn["heading"] == heading and exactly in drawn["text"],
            str(drawn)[:300],
        )
        confirmed = await page.evaluate(
            "(label)=>{const b=[...document.querySelectorAll('#dlg[data-open] [data-part=\"dialog/button\"]')]"
            ".find((one)=>one.textContent.trim()===label); if(!b) return false; b.click(); return true;}",
            await say("verbs.library.delete.delete"),
        )
        await page.wait_for_timeout(ACTED + SETTLED)
        journal.check(
            "confirmed from the sheet, the medium held by its reference is no longer held",
            confirmed and await page.evaluate(HELD, ref) is False,
            f"confirmed={confirmed}",
        )

        # ── 4. the rescrape refused ─────────────────────────────────────────
        await go("media-rescrape-outside-sandbox")
        toast = await page.evaluate("()=>document.querySelector('#toastmsg')?.textContent ?? ''")
        journal.check(
            "the rescrape refused is said in its own words",
            toast == await say("refusals.media.outside_sandbox"),
            repr(toast),
        )

        # ── 5. the filing refused, on the run page ──────────────────────────
        await go("run-detail-dispatch-outside-sandbox")
        screen = await page.evaluate("()=>document.querySelector('section[data-part=\"screen\"]')?.textContent ?? ''")
        journal.check(
            "the run page says the filing refused plainly, never the guard's English line",
            await say("screens.run.dispatchOutsideSandbox") in screen and "Sandbox guard" not in screen,
            screen[:300],
        )

        journal.check("no page error", not errors, str(errors[:3]))
        await context.close()

        # ── 4. at 369 px, the refused line fits ─────────────────────────────
        narrow, page = await open_page(browser, viewport=NARROW)
        await page.evaluate("(id)=>window.__go(id)", "lib-delete-kept-outside-sandbox")
        await page.wait_for_timeout(SETTLED + ACTED + SETTLED)
        lines = await page.evaluate(LINES, title) or []
        journal.check(
            f"at {NARROW['width']} px, the refused line holds its title and its reason inside its own box",
            bool(lines) and all(line["scroll"] <= line["client"] for line in lines),
            str(lines)[:300],
        )
        await narrow.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
