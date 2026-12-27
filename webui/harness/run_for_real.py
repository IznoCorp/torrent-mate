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
  b8. A REAL RUN IS NEVER HELD: the network down at the confirmation, nothing waits to be
      sent, nothing leaves when the network is back, and the button's own place says so.
  b9. NOR BY THE OTHER BUTTON that runs for real (a command with no trial), while a trial
      still waits for the network.
  b10. THE CONFIRMATION LEFT OPEN CLOSES WITH THE BUTTON, the panel still open.
  b11. THE HALF HOUR IS READ AGAIN AT THE CONFIRMATION, and at the press (b12): a device
       that slept ran no timer, and nothing leaves on an old trial.
  b13. THE PAGE SHOWN AGAIN closes the button by itself.
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ACTED, PANEL_IN, SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

COMMAND = "library-clean"
# A command that writes and offers no trial: its « Lancer » runs it for real.
NO_TRIAL_COMMAND = "library-verify"
STATE = "maintenance-topic"
# A role that may run a command and may not delete, dialled on a test account.
ACCOUNT = "household-member-sees-all"
ROLE = "household-sees-all"
RIGHTS = ["library.read", "system.view", "pipeline.control"]
PAST_THE_TRIAL = "31:00"
# How long a device slept, in seconds: past the half hour, with no timer run.
SLEPT_S = 45 * 60

BLOCK = "#sheet [data-part='maintenance/real']"
REAL = "#sheet [data-run-for-real]"
DRY = "#sheet [data-maintenance-run]"
CONFIRM = "[data-part='dialog/button'][data-tone='danger']"
CONFIRM_WRITE = "[data-part='dialog/button']:not([data-dialog-dismiss])"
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

# THE LAYER'S OWN `fetch`, kept before any fault is put over it.
KEEP_FETCH = "() => { window.__plugged = window.fetch; }"
PLUG = "() => { window.fetch = window.__plugged; }"
# A NETWORK THAT DOES NOT ANSWER: the asks to run, dry or not as told, reject as offline.
UNPLUG = """(dry) => {
  window.fetch = async (input, init) => {
    const address = new URL(input.url ?? input, location.href);
    if (!address.pathname.endsWith('/run') || !String(init?.body).includes(`"dryRun":${dry}`))
      return window.__plugged(input, init);
    throw new TypeError('Failed to fetch');
  };
}"""
FORGET = "async () => { await window.__outbox.forget(); }"
WAITING = "async () => (await window.__outbox.waiting()).length"
DEPART = "async () => { await window.__outbox.depart(); }"
TOAST = "() => window.__toast.read().message?.message ?? ''"
CONFIRMING = "() => window.__dialog.isOpen()"
PANEL_UP = "() => window.__store.read().state.panelOpen === true"
SHOWN_AGAIN = "() => document.dispatchEvent(new Event('visibilitychange'))"


async def tap(page, selector):
    """Taps what a selector finds, by its own centre; says whether it could."""
    target = page.locator(selector).first
    if await target.count() == 0 or await target.is_disabled():
        return False
    await target.scroll_into_view_if_needed()
    # A tap where the last one landed waits for what a script's scroll, or a dialog, has just put there.
    await page.wait_for_timeout(SETTLED)
    await target.click()
    await page.wait_for_timeout(ACTED)
    return True


async def open_panel(page, dial=None, argument=None, command=COMMAND):
    """Opens the command's panel on a fresh layer, an account's dial turned first."""
    await page.evaluate("() => window.__mocks.reset()")
    await page.evaluate("(id) => window.__go(id)", STATE)
    await page.wait_for_timeout(SETTLED)
    if dial is not None:
        await page.evaluate(dial, argument)
        await page.evaluate("() => window.__queries.resetQueries()")
        await page.wait_for_timeout(SETTLED)
    await page.evaluate("(id) => window.__panel.produce('action', id)", command)
    await page.wait_for_timeout(PANEL_IN)


async def holds(page, journal, width):
    """Every hold, on one page."""

    async def words(key):
        return await page.evaluate(WORDS, f"panels.maintenance.real.{key}")

    await page.evaluate(KEEP_FETCH)
    await open_panel(page)
    before = await page.evaluate(READ)
    journal.check(f"{width} · b1: with no trial the button is closed, and says so",
                  before is not None and before["closed"] and before["said"] == await words("noTrial"), str(before))

    await tap(page, DRY)
    opened = await page.evaluate(READ)
    journal.check(f"{width} · b2: the trial opens it, under what the trial named",
                  not opened["closed"] and opened["state"] == "open" and "Harbor Lights" in (opened["named"] or ""),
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
    await page.evaluate(PLUG)

    await network_down(page, journal, width)
    await asleep(page, journal, width)


async def network_down(page, journal, width):
    """The holds of a network that does not answer."""
    unsent = await page.evaluate(WORDS, "verbs.maintenance.unsent")

    await open_panel(page)
    await tap(page, DRY)
    await page.evaluate(FORGET)
    asked = await page.evaluate(RUNS)
    await page.evaluate(UNPLUG, "false")
    await tap(page, REAL)
    confirmed = await tap(page, CONFIRM)
    waiting = await page.evaluate(WAITING)
    read = await page.evaluate(READ)
    await page.evaluate(PLUG)
    await page.evaluate(DEPART)
    await page.wait_for_timeout(ACTED)
    left = await page.evaluate(RUNS) - asked
    journal.check(f"{width} · b8: the network down, nothing is held and nothing leaves later",
                  confirmed and waiting == 0 and left == 0, f"{waiting} held, {left} sent later")
    journal.check(f"{width} · b8: and it is said under the button",
                  unsent != "verbs.maintenance.unsent" and read["refused"] == unsent, str(read["refused"]))

    await open_panel(page, command=NO_TRIAL_COMMAND)
    await page.evaluate(FORGET)
    asked = await page.evaluate(RUNS)
    await page.evaluate(UNPLUG, "false")
    # A COMMAND THAT WRITES ASKS FIRST: its « Lancer » is confirmed before anything leaves.
    pressed = await tap(page, DRY) and await tap(page, CONFIRM_WRITE)
    waiting = await page.evaluate(WAITING)
    said = await page.evaluate(TOAST)
    await page.evaluate(PLUG)
    await page.evaluate(DEPART)
    await page.wait_for_timeout(ACTED)
    left = await page.evaluate(RUNS) - asked
    journal.check(f"{width} · b9: nor by a command with no trial, which says so",
                  pressed and waiting == 0 and left == 0 and said == unsent,
                  f"{waiting} held, {left} sent later, said {said!r}")

    await open_panel(page)
    await page.evaluate(FORGET)
    await page.evaluate(UNPLUG, "true")
    await tap(page, DRY)
    waiting = await page.evaluate(WAITING)
    await page.evaluate(PLUG)
    await page.evaluate(FORGET)
    journal.check(f"{width} · b9: a trial still waits for the network", waiting == 1, f"{waiting} held")


async def sleep_device(page):
    """Moves the wall clock past the half hour without running one timer."""
    now = await page.evaluate("() => Date.now()")
    await page.clock.set_system_time(now / 1000 + SLEPT_S)


async def asleep(page, journal, width):
    """The holds of a half hour that ends where no timer says it."""

    async def tried():
        await open_panel(page)
        await tap(page, DRY)
        return await page.evaluate(RUNS)

    def closed(read):
        return read["closed"] and read["state"] == "expired"

    await tried()
    await tap(page, REAL)
    await page.clock.fast_forward(PAST_THE_TRIAL)
    await page.wait_for_timeout(ACTED)
    confirming = await page.evaluate(CONFIRMING)
    journal.check(f"{width} · b10: the confirmation left open closes with the button, the panel still up",
                  not confirming and await page.evaluate(PANEL_UP) and closed(await page.evaluate(READ)),
                  f"confirmation up {confirming}")
    await page.evaluate("() => window.__dialog.close()")

    asked = await tried()
    await tap(page, REAL)
    await sleep_device(page)
    confirmed = await tap(page, CONFIRM)
    read = await page.evaluate(READ)
    sent = await page.evaluate(RUNS) - asked
    journal.check(f"{width} · b11: confirmed after the half hour, nothing leaves and it says why",
                  confirmed and sent == 0 and closed(read), f"{sent} sent, {read['state']}")

    asked = await tried()
    # In view before the sleep: a scroll redraws the panel, and the button would have closed before the press.
    await page.locator(REAL).first.scroll_into_view_if_needed()
    await page.wait_for_timeout(SETTLED)
    await sleep_device(page)
    pressed = await tap(page, REAL)
    confirming = await page.evaluate(CONFIRMING)
    read = await page.evaluate(READ)
    sent = await page.evaluate(RUNS) - asked
    journal.check(f"{width} · b12: pressed after the half hour, no confirmation and nothing leaves",
                  pressed and not confirming and sent == 0 and closed(read),
                  f"confirmation up {confirming}, {read['state']}")
    await page.evaluate("() => window.__dialog.close()")

    await tried()
    await sleep_device(page)
    await page.evaluate(SHOWN_AGAIN)
    await page.wait_for_timeout(ACTED)
    read = await page.evaluate(READ)
    journal.check(f"{width} · b13: the page shown again closes the button by itself",
                  closed(read), read["state"])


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
