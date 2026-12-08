"""R-row291 — « Lancer pour de vrai » opens on a recent trial, and only then (O-3 = A).

A command that deletes is offered for real once a trial of the SAME command succeeded in
the last thirty minutes, to an account that may delete from the library, after a
confirmation. Wherever the button is closed, the reason is said beside it.

WHAT IS READ, on `library-clean`'s panel, by a finger, at 390 and at 1440:

  b1. WITH NO TRIAL the button is closed and says so.
  b2. THE TRIAL TAKEN FROM THE PANEL OPENS IT, the panel still open, under what the trial
      named.
  b3. A PRESS ASKS A CONFIRMATION AND SENDS NOTHING; « Annuler » sends nothing either.
  b4. THE CONFIRMATION SENDS THE REAL RUN: the layer's pipeline, idle before, is not.
  b5. THIRTY MINUTES LATER THE BUTTON HAS CLOSED BY ITSELF, the panel never reopened.
  b6. A ROLE THAT MAY NOT DELETE, and an instance that forbids it, each keep it closed and
      say which — even after a trial.
  b7. WHAT THE SERVER REFUSES AFTER THE PRESS is said under the button.
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ACTED, PANEL_IN, SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

COMMAND = "library-clean"
STATE = "maintenance-topic"
# A role that may run a command and may not delete, dialled on a test account.
ACCOUNT = "household-member-sees-all"
ROLE = "household-sees-all"
RIGHTS = ["library.read", "system.view", "pipeline.control"]
PAST_THE_TRIAL = "31:00"

BLOCK = "#sheet [data-part='maintenance/real']"
REAL = "#sheet [data-run-for-real]"
DRY = "#sheet [data-maintenance-run]"
CONFIRM = "[data-part='dialog/button'][data-tone='danger']"
CANCEL = "[data-part='dialog/button'][data-dialog-dismiss]"

READ = """() => {
  const block = document.querySelector("#sheet [data-part='maintenance/real']");
  if (block === null) return null;
  const text = (part) => block.querySelector(`[data-part='${part}']`)?.textContent ?? null;
  return {
    state: block.dataset.state,
    closed: block.querySelector('[data-run-for-real]').disabled,
    said: text('maintenance/real-said'),
    named: text('maintenance/trial-output'),
    refused: text('maintenance/real-refusal'),
  };
}"""

WORDS = "(key) => window.__i18n.t(key)"
RUNS = """() => (window.__mocks.answered() || [])
  .filter((call) => call.operationId === 'runMaintenanceAction').length"""
PIPELINE = """async () => (await (await fetch('/api/v1/pipeline/status')).json()).state"""
DIALOGUE = """() => document.querySelector("[data-part='dialog/button']") !== null"""

FORBID = "() => window.__mocks.setForbiddenWrites(['library.delete'])"
DEMOTE = """([account, role, rights]) => {
  window.__mocks.setIdentity(account);
  window.__mocks.setRoleRights(role, rights);
}"""

REFUSE_REAL_RUNS = """() => {
  const answered = window.fetch;
  window.fetch = async (input, init) => {
    const address = new URL(input.url ?? input, location.href);
    if (!address.pathname.endsWith('/run') || !String(init?.body).includes('"dryRun":false'))
      return answered(input, init);
    return new Response(JSON.stringify({ title: 'refused', status: 409, detail: 'a dry run first', code: 'maintenance.dry_run_first' }), {
      status: 409,
      headers: { 'content-type': 'application/problem+json' },
    });
  };
}"""


async def tap(page, selector):
    """Taps what a selector finds, by its own centre; says whether it could."""
    target = page.locator(selector).first
    if await target.count() == 0 or await target.is_disabled():
        return False
    await target.scroll_into_view_if_needed()
    await target.click()
    await page.wait_for_timeout(ACTED)
    return True


async def open_panel(page, dial=None, argument=None):
    """Opens the command's panel on a fresh layer, an account's dial turned first."""
    await page.evaluate("() => window.__mocks.reset()")
    await page.evaluate("(id) => window.__go(id)", STATE)
    await page.wait_for_timeout(SETTLED)
    if dial is not None:
        await page.evaluate(dial, argument)
        await page.evaluate("() => window.__queries.resetQueries()")
        await page.wait_for_timeout(SETTLED)
    await page.evaluate("(id) => window.__panel.produce('action', id)", COMMAND)
    await page.wait_for_timeout(PANEL_IN)


async def holds(page, journal, width):
    """Every hold, on one page."""

    async def words(key):
        return await page.evaluate(WORDS, f"panels.maintenance.real.{key}")

    await open_panel(page)
    before = await page.evaluate(READ)
    journal.check(f"{width} · b1: with no trial the button is closed, and says so",
                  before is not None and before["closed"] and before["said"] == await words("noTrial"), str(before))

    await tap(page, DRY)
    opened = await page.evaluate(READ)
    journal.check(f"{width} · b2: the trial opens it, under what the trial named",
                  not opened["closed"] and opened["state"] == "open" and "would remove" in (opened["named"] or ""),
                  str(opened))

    asked = await page.evaluate(RUNS)
    pressed = await tap(page, REAL)
    dialogued = await page.evaluate(DIALOGUE)
    journal.check(f"{width} · b3: a press asks a confirmation and sends nothing",
                  pressed and dialogued and await page.evaluate(RUNS) == asked, f"dialog {dialogued}")
    await tap(page, CANCEL)
    journal.check(f"{width} · b3: « Annuler » sends nothing",
                  await page.evaluate(RUNS) == asked and await page.evaluate(PIPELINE) == "idle")

    await tap(page, REAL)
    confirmed = await tap(page, CONFIRM)
    state = await page.evaluate(PIPELINE)
    journal.check(f"{width} · b4: the confirmation sends the real run",
                  confirmed and await page.evaluate(RUNS) == asked + 1 and state != "idle", f"pipeline {state}")

    await page.clock.install()
    await open_panel(page)
    await tap(page, DRY)
    fresh = await page.evaluate(READ)
    await page.clock.fast_forward(PAST_THE_TRIAL)
    await page.wait_for_timeout(ACTED)
    late = await page.evaluate(READ)
    journal.check(f"{width} · b5: thirty minutes later it has closed by itself",
                  not fresh["closed"] and late["closed"] and late["state"] == "expired" and "30" in (late["said"] or ""),
                  f"{fresh['state']} then {late['state']}")

    for name, dial, argument, kind in (
        ("a role that may not delete", DEMOTE, [ACCOUNT, ROLE, RIGHTS], "right"),
        ("an instance that forbids it", FORBID, None, "instance"),
    ):
        await open_panel(page, dial, argument)
        await tap(page, DRY)
        read = await page.evaluate(READ)
        journal.check(f"{width} · b6: {name} keeps it closed and says so, a trial made",
                      read is not None and read["closed"] and read["said"] == await words(kind), str(read))

    await open_panel(page)
    await tap(page, DRY)
    await page.evaluate(REFUSE_REAL_RUNS)
    await tap(page, REAL)
    await tap(page, CONFIRM)
    refused = await page.evaluate(READ)
    expected = await page.evaluate(WORDS, "refusals.maintenance.dry_run_first")
    journal.check(f"{width} · b7: the server's refusal is said under the button",
                  refused["refused"] == expected, str(refused["refused"]))


async def main():
    journal = Journal("R-row291 — « Lancer pour de vrai » opens on a recent trial, and only then")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await holds(page, journal, width)
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
