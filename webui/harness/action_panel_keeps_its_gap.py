"""R-row224 — a panel's chip, and a setting's field, keep the panel's block gap under them (rows 224, 227).

The chip is an inline box closing the panel's identity, and the block that follows it carries a bottom
margin only: nothing stood between the two, so « supprime » sat ON the box's border. The other blocks of
these panels are `--spacing-7` apart, and so is this one. A panel's field brought no margin under it
either, and a short one above: it touched the box of values, stood 4 px over a secret's actions and
10 px under the chip.

WHAT IS READ, on a command that deletes, on one that only reads, on a secret's panel and on a setting
edited and not yet written — with a note and without one, under the field of a setting and of a secret,
and under the chip of an edited one on a read-only instance, which draws no field — at 1440 out of the
frame and at 390: `next.top - above.bottom` is the
project's `--spacing-7` token as the document resolves it, never the margin of the block under test,
which would read zero the day the class goes.
"""
import asyncio

from common import PANEL_IN, SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

# (named state, panel kind, subject, value waiting to be written, the part read, the block under it)
PANELS = (
    ("maintenance-topic", "action", "library-clean", None, "chip", "panel"),
    ("maintenance-topic", "action", "library-status", None, "chip", "panel"),
    ("settings-secrets", "secret", "TMDB_API_KEY", None, "chip", "rulenote"),
    ("settings-secrets", "setting", "paths:paths.staging_dir", "/Volumes/Staging", "chip", "rulenote"),
    ("settings-secrets", "setting", "scraper:scraper.language", None, "field", "panel"),
    ("settings-secrets", "setting", "scraper:scraper.fallback_language", "en-GB", "chip", "field"),
    ("settings-secrets", "secret", "TMDB_API_KEY", None, "secret/field", "sheet/actions"),
    ("settings-read-only", "setting", "scraper:scraper.language", "fr-CA", "chip", "panel"),
)
WIDTHS = {"desktop": None, "390": {"width": 390, "height": 844}}
# A sub-pixel layout rounds; more than this is another gap.
TOLERANCE_PX = 0.5

READ = """(part) => {
  const probe = document.createElement('div');
  probe.style.cssText = 'position:absolute;visibility:hidden;height:var(--spacing-7)';
  document.body.appendChild(probe);
  const gap = probe.getBoundingClientRect().height;
  probe.remove();
  const title = [...document.querySelectorAll('[data-part="sheet/title"]')].find(n => n.getClientRects().length);
  const above = title?.parentElement.querySelector(`:scope > [data-part="${part}"]`);
  const next = above?.nextElementSibling;
  const between = next ? next.getBoundingClientRect().top - above.getBoundingClientRect().bottom : null;
  return {gap, between, next: next ? next.dataset.part ?? next.classList[0] : null};
}"""

OPEN = """([kind, subject, value]) => {
  if (value !== null) { window.SETTINGS_STATE.modifs.set(subject, value); window.__store.touch(); }
  window.__panel.produce(kind, subject);
}"""


async def main():
    journal = Journal("R-row224 — a panel's chip, and a setting's field, keep the panel's block gap under them")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for name, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            for state, kind, subject, value, above, below in PANELS:
                await page.evaluate("(id)=>window.__go(id)", state)
                await page.wait_for_timeout(SETTLED)
                await page.evaluate(OPEN, [kind, subject, value])
                await page.wait_for_timeout(PANEL_IN)
                read = await page.evaluate(READ, above)
                journal.check(f"{name} · {subject}: the {above} has its {below} under it",
                              read["next"] == below and read["gap"] > 0, str(read))
                journal.check(f"{name} · {subject}: they are the panel's block gap apart",
                              read["between"] is not None and abs(read["between"] - read["gap"]) <= TOLERANCE_PX,
                              f"{read['between']}px between {above} and block, the panel's gap is {read['gap']}px")
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
