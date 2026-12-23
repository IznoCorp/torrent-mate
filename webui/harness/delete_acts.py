"""R718 — every deletion control acts, by the served reference, and a sandbox's refusal is said in its own words.

The auditor's reading of tm-design (2026-12-23, row 718): the media sheet's « Supprimer de la médiathèque » opens
the confirmation and sends the deletion by the medium's provider reference; the panel's was INERT — enabled, tapped,
no dialog, no request — and a deletion or a rescrape the preprod's sandbox guard refused read as a plain failure.
Constitution § 8, « Rien en silence ».

1. ONE CONFIRMATION, THREE CONTROLS. The panel's act (`lib-delete-panel-confirm`), the sheet's button and the row's
   swipe each open the same dialog, headed with the medium's title and listing what would go. Confirmed from the
   panel, the medium the library held by its served reference is no longer held: the request named that reference.
2. THE DELETION REFUSED (`lib-delete-kept-outside-sandbox`): the dialog after the confirmation names the medium with
   « Suppression refusée : … hors des dossiers de cet environnement », never « a folder failed »; no toast says it
   was deleted; it is still held and its row still drawn.
3. THE RESCRAPE REFUSED (`media-rescrape-outside-sandbox`): the toast says the refusal in `refusals.media.outside_sandbox`'s
   words.
4. AT 369 PX, the refused line holds its title and its reason inside its own box.

The film is the seed's, picked by the page (`window.__heldFilm`), never named here.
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

# Taps the first element a selector finds, once drawn; true when one was found.
TAP = """async (selector) => {
  for (let frame = 0; frame < 120; frame++) {
    const found = document.querySelector(selector);
    if (found) { found.click(); return true; }
    await new Promise((next) => requestAnimationFrame(next));
  }
  return false;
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

        film = await page.evaluate("()=>window.__heldFilm()")
        title, ref = film["title"], film["ref"]
        heading = await say("verbs.library.delete.headingOne", title=title)
        exactly = await say("verbs.library.delete.exactly")

        # ── 2. the deletion refused, read first: no earlier toast in the page ─────────────────────────────────────────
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

        # ── 1. one confirmation, three controls ─────────────────────────────
        await go("lib-delete-panel-confirm")
        drawn = await page.evaluate(DRAWN)
        journal.check(
            "the panel's act opens the confirmation, headed with the medium's title",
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
            "confirmed from the panel, the medium held by its served reference is no longer held",
            confirmed and await page.evaluate(HELD, ref) is False,
            f"confirmed={confirmed}",
        )

        await go("lib-list")
        await page.evaluate(
            "(title)=>window.__screens.mediaSheet(title, window.__carriedFor(title) ?? undefined)", title
        )
        tapped = await page.evaluate(TAP, 'section[data-part="screen"] [data-del]')
        await page.wait_for_timeout(SETTLED)
        drawn = await page.evaluate(DRAWN)
        journal.check(
            "the sheet's button opens the same confirmation",
            tapped and drawn["heading"] == heading and exactly in drawn["text"],
            str(drawn)[:300],
        )

        await go("lib-list")
        await page.evaluate("(title)=>window.__store.write({ q: title })", title)
        await page.wait_for_timeout(SETTLED)
        key = f"{ref['provider']}:{ref['providerId']}"
        tapped = await page.evaluate(TAP, f'[data-swipeact="del"][data-del-ref="{key}"]')
        await page.wait_for_timeout(SETTLED)
        drawn = await page.evaluate(DRAWN)
        journal.check(
            "the row's swipe, carrying the served reference, opens the same confirmation",
            tapped and drawn["heading"] == heading and exactly in drawn["text"],
            str(drawn)[:300],
        )

        # ── 3. the rescrape refused ─────────────────────────────────────────
        await go("media-rescrape-outside-sandbox")
        toast = await page.evaluate("()=>document.querySelector('#toastmsg')?.textContent ?? ''")
        journal.check(
            "the rescrape refused is said in its own words",
            toast == await say("refusals.media.outside_sandbox"),
            repr(toast),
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
