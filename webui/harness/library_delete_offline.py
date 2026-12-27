#!/usr/bin/env python3
"""R764 — a library delete confirmed with no answer from the network leaves now or not at all.

The operator's ruling (product-intent § 1): a destroying write is never held and never replayed.
`lib-delete-offline` reads the delete dialog with the network up, takes the network away, and
confirms « Supprimer ». What a reader must then see, at a phone's width and at a desktop's:

1. NOTHING WAITS: the outbox holds no envelope, in its counter and on its disk, and the notice
   « Une action attend d'être envoyée au serveur » is not drawn.
2. THE ROW IS BACK: « Les Animaniacs » is still drawn in the list.
3. NOBODY KNOWS, AND IT SAYS SO: a lost answer may have deleted the folders, so the words are
   `verbs.library.deleteUnknown`, and no sentence that says the delete was kept or done.

A shot of the state at each width is written under `TM_SHOTS_DIR` when it is set (the pull request's
captures).
"""

import asyncio
import os

from common import Journal, browser_channel, chrome_launch_args, open_desktop, open_page, read_at
from playwright.async_api import async_playwright

STATE = "lib-delete-offline"
TITLE = "Les Animaniacs"

READ = """() => ({
  pending: window.__outbox.depth(),
  rows: [...document.querySelectorAll('[data-part="card/title"], [data-part="tile/title"]')]
    .map((node) => node.textContent.trim()),
  notice: document.querySelector('[data-part="shell/connection-notice"]')?.innerText ?? null,
  pendingMark: document.querySelector('[data-part="shell/connection-mark"]')?.getAttribute('data-pending') ?? null,
  toast: (window.__seenToasts || []).join(' | '),
  dialogOpen: document.querySelector('#dlg[data-open]') !== null,
})"""


async def check_at(journal, page, label):
    """Reads the state on one page and checks the three things above.

    Args:
        journal: The run's journal.
        page: The page, at the width under test.
        label: The width's name, for the messages.
    """
    seen = await read_at(page, STATE, READ)
    words = await page.evaluate("()=>window.__i18n.t('verbs.library.deleteUnknown')")
    kept = await page.evaluate("()=>window.__i18n.t('connection.waiting', { count: 1 })")
    on_disk = await page.evaluate("async()=>(await window.__outbox.waiting()).length")
    journal.check(
        f"{label}: nothing is held — no envelope in the counter or on disk",
        seen["pending"] == 0 and on_disk == 0,
        f"counter {seen['pending']}, disk {on_disk}",
    )
    journal.check(
        f"{label}: and the notice « une action attend » is not drawn",
        seen["pendingMark"] is None and (seen["notice"] is None or kept not in seen["notice"]),
        f"mark {seen['pendingMark']!r}, notice {seen['notice']!r}",
    )
    journal.check(f"{label}: the row is back", TITLE in seen["rows"], str(seen["rows"][:8]))
    journal.check(f"{label}: and the words that nobody knows show", words in seen["toast"], f"{seen['toast']!r} vs {words!r}")


async def shot(page, name):
    """Writes a capture of the page, the not-known toast on screen, when the run asks for them.

    The state is asked for again and the capture is taken the frame the toast reads the not-known
    words: the toast gives way to the next one within a second, and a capture taken after the
    checks would show the design hint instead.

    Args:
        page: The page.
        name: The file's stem.
    """
    folder = os.environ.get("TM_SHOTS_DIR")
    if not folder:
        return
    words = await page.evaluate("()=>window.__i18n.t('verbs.library.deleteUnknown')")
    await page.evaluate("(id)=>window.__go(id)", STATE)
    await page.wait_for_function(
        "(words) => document.getElementById('toast')?.textContent?.includes(words)", arg=words, timeout=8000
    )
    await page.screenshot(path=os.path.join(folder, f"{name}.png"))


async def main():
    journal = Journal("R764 — a library delete with no answer is not held (product-intent § 1)")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await check_at(journal, page, "390 px")
        await shot(page, "lib-delete-offline-390")
        journal.check("390 px: no error was raised", not errors, " · ".join(errors[:3]))
        await context.close()

        desktop, page = await open_desktop(browser, 1440, 900)
        await check_at(journal, page, "1440 px")
        await shot(page, "lib-delete-offline-1440")
        await desktop.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
