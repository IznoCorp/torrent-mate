"""R533 — Maintenance's journal is read to its end from the screen.

The journal answers fifty rows at a time and the screen is what asks the rest, so
the query's definition read on its own says nothing of it.

  p1. AT THE PAGE'S FOOT THE ROWS GO FROM FIFTY TO THE TOTAL.
  p2. A REFUSED NEXT PAGE IS SAID UNDER THE ROWS HELD, and its button, taken by a
      finger once the server answers again, brings the rest.
  p3. A ROW JOURNALLED BETWEEN TWO PAGES HAS THE HELD PAGES READ AGAIN. Staged by
      answering the second page with a total one row longer, once: the first page
      is then asked a second time.

Each journey opens its own page, so no journal is held over from the one before.
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ACTED, SETTLED, Journal, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

ROWS = "#view [data-part='flux/row']"
REFUSED = "#view [data-part='load-error']"
PAGE = 50
# A refused read is retried by the cache before it is said.
SAID_WITHIN = 20000

TOTAL = """async () => (await (await fetch('/api/v1/maintenance/destructive-log')).json()).total"""

# THE PORT THE ROWS ARE IN, scrolled to its foot.
TO_FOOT = """(rows) => {
  const port = document.querySelector(rows).closest('.port');
  port.scrollTop = port.scrollHeight;
}"""

OUTCOME = """(outcome) => window.__mocks.setOperationOutcome('readDeletionJournal', outcome)"""

# ONE ROW MORE IN THE SECOND PAGE'S TOTAL, ONCE, and every offset asked kept.
GROW_ONCE = """() => {
  const answered = window.fetch;
  let grown = false;
  window.__journalAsked = [];
  window.fetch = async (input, init) => {
    const response = await answered(input, init);
    const address = new URL(input.url ?? input, location.href);
    if (!address.pathname.endsWith('/maintenance/destructive-log')) return response;
    const offset = address.searchParams.get('offset');
    window.__journalAsked.push(offset);
    if (grown || offset === '0' || offset === null) return response;
    grown = true;
    const body = await response.json();
    return new Response(JSON.stringify({ ...body, total: body.total + 1 }), {
      status: response.status,
      headers: response.headers,
    });
  };
}"""


async def settle(page):
    """Waits for the layer to be quiet and the page to have drawn.

    Args:
        page: The prototype's page.
    """
    await page.wait_for_timeout(ACTED)
    await page.evaluate("()=>window.__mocks.quiet()")
    await page.wait_for_timeout(SETTLED)


async def on_maintenance(browser, journal, errors):
    """Opens the prototype on Maintenance, the journal's first page drawn.

    Args:
        browser: The launched browser.
        journal: The rule's journal.
        errors: Where the page's own errors are collected.

    Returns:
        The context, the page and the journal's total.
    """
    context, page = await open_page(browser)
    page.on("pageerror", lambda error: errors.append(str(error)))
    await page.evaluate("()=>window.__go('maintenance')")
    await settle(page)
    total = await page.evaluate(TOTAL)
    drawn = await page.locator(ROWS).count()
    journal.check("the journal opens on its first page, and holds more than that page",
                  drawn == PAGE and total > PAGE, f"{drawn} drawn of {total}")
    return context, page, total


async def foot_brings_the_rest(browser, journal, errors):
    """p1 — the foot in view draws every row."""
    context, page, total = await on_maintenance(browser, journal, errors)
    await page.evaluate(TO_FOOT, ROWS)
    await settle(page)
    drawn = await page.locator(ROWS).count()
    journal.check("at the page's foot the rows go from fifty to the total", drawn == total,
                  f"{drawn} drawn of {total}")
    await context.close()


async def retry_brings_the_rest(browser, journal, errors):
    """p2 — a refused next page is said, and its retry brings the rest."""
    context, page, total = await on_maintenance(browser, journal, errors)
    await page.evaluate(OUTCOME, {"status": 503, "afterCalls": 0})
    await page.evaluate(TO_FOOT, ROWS)
    try:
        await page.locator(REFUSED).wait_for(timeout=SAID_WITHIN)
        said = True
    except Exception:  # noqa: BLE001 — the absence is the measurement
        said = False
    drawn = await page.locator(ROWS).count()
    journal.check("a refused next page is said under the rows held", said and drawn == PAGE,
                  f"said {said}, {drawn} drawn")
    if said:
        await page.evaluate(OUTCOME, {"status": 200, "afterCalls": 0, "failingCalls": 0})
        # THE PROTOTYPE'S BOOT NOTICE stands where the button is drawn: the finger closes it first.
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.evaluate(TO_FOOT, ROWS)
        await page.locator(f"{REFUSED} button").tap()
        await settle(page)
        drawn = await page.locator(ROWS).count()
        standing = await page.locator(REFUSED).count()
        journal.check("its button brings the rest, and the refusal leaves", drawn == total and standing == 0,
                      f"{drawn} drawn of {total}, {standing} refusal(s) standing")
    await context.close()


async def shifted_pages_are_read_again(browser, journal, errors):
    """p3 — pages that disagree on the total are read again."""
    context, page, total = await on_maintenance(browser, journal, errors)
    await page.evaluate(GROW_ONCE)
    await page.evaluate(TO_FOOT, ROWS)
    await settle(page)
    asked = await page.evaluate("()=>window.__journalAsked")
    drawn = await page.locator(ROWS).count()
    journal.check("a second page with a longer total has the first page asked again",
                  "0" in asked and drawn == total, f"offsets asked {asked}, {drawn} drawn of {total}")
    await context.close()


async def main():
    """Runs the three journeys."""
    journal = Journal("R533 — Maintenance's journal is read to its end from the screen")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors: list[str] = []
        await foot_brings_the_rest(browser, journal, errors)
        await retry_brings_the_rest(browser, journal, errors)
        await shifted_pages_are_read_again(browser, journal, errors)
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
