"""R764 — a delete an earlier build left in the outbox is not sent at boot, and the boot says so once.

Product-intent § 1: a destroying write leaves now or not at all. A held envelope whose operation is
never held is forgotten from the store, not sent, and the notice names the gesture. This rule reads it
through the named state `outbox-unsent-at-boot` at phone width and desktop width:

1. the notice says the one gesture, in the interface's own words, and offers the acknowledgement;
2. nothing is left in the store, so nothing can depart later;
3. a reload — the next boot — finds nothing left to say, and no notice is drawn;
4. the acknowledgement clears the notice.
"""
import asyncio
import os

from common import Journal, browser_channel, chrome_launch_args, open_desktop, open_page, read_at
from playwright.async_api import async_playwright

STATE = "outbox-unsent-at-boot"

READ = """() => ({
  notice: document.querySelector('[data-part="shell/connection-notice"]')?.innerText ?? null,
  unsent: document.querySelector('[data-part="shell/connection-notice"]')?.getAttribute('data-unsent') ?? null,
  pendingMark: document.querySelector('[data-part="shell/connection-mark"]')?.getAttribute('data-pending') ?? null,
  action: document.querySelector('[data-part="shell/connection-notice"] [data-connection-action]')
    ?.getAttribute('data-connection-action') ?? null,
})"""
WORDS = """() => {
  const t = window.__i18n.t;
  const gesture = t('screens.media.delete');
  return { said: t('connection.unsent', { count: 1, gesture, gestures: gesture }), gesture,
           acknowledge: t('connection.acknowledge') };
}"""
ON_DISK = "async () => (await window.__outbox.waiting()).length"


async def shot(page, name):
    """Writes a capture of the page when the run asks for them.

    Args:
        page: The page.
        name: The file's stem.
    """
    folder = os.environ.get("TM_SHOTS_DIR")
    if folder:
        await page.screenshot(path=os.path.join(folder, f"{name}.png"))


async def check_at(journal, page, label, name):
    """Reads the state at one width, then the next boot, and checks what each says.

    Args:
        journal: The run's journal.
        page: The page, at the width under test.
        label: The width's name, for the messages.
        name: The captures' file stem.
    """
    seen = await read_at(page, STATE, READ)
    # Read with its no-break spaces as ordinary ones, as the notice is.
    words = {key: word.replace("\xa0", " ") for key, word in (await page.evaluate(WORDS)).items()}
    on_disk = await page.evaluate(ON_DISK)
    notice = (seen["notice"] or "").replace("\xa0", " ")
    journal.check(f"{label}: the notice says the delete was not sent, once, naming the gesture",
                  words["said"] in notice and notice.count(words["gesture"]) == 1 and seen["unsent"] == "1",
                  f"{notice!r} vs {words['said']!r}, data-unsent {seen['unsent']!r}")
    journal.check(f"{label}: it is not the « une action attend » notice, and it offers the acknowledgement",
                  seen["pendingMark"] is None and seen["action"] == "acknowledge"
                  and words["acknowledge"] in notice,
                  f"mark {seen['pendingMark']!r}, action {seen['action']!r}")
    journal.check(f"{label}: nothing is left in the store to depart later", on_disk == 0, f"{on_disk} envelope(s)")
    await shot(page, name)

    # THE NEXT BOOT: the document is loaded again over the same browser storage.
    await page.reload(wait_until="load")
    await page.wait_for_function("()=>typeof window.__go==='function'")
    await page.wait_for_timeout(1500)
    again = await page.evaluate(READ)
    journal.check(f"{label}: a reload says nothing — no notice about the unsent write",
                  again["unsent"] is None and (again["notice"] is None or words["gesture"] not in again["notice"]),
                  f"{again['notice']!r}, data-unsent {again['unsent']!r}")

    # AND THE ACKNOWLEDGEMENT CLEARS IT: asked for again, the state is acknowledged by the button.
    await read_at(page, STATE, READ)
    await page.click('[data-part="shell/connection-notice"] [data-connection-action="acknowledge"]')
    await page.wait_for_timeout(300)
    cleared = await page.evaluate(READ)
    journal.check(f"{label}: the acknowledgement clears the notice", cleared["unsent"] is None, f"{cleared!r}")


async def main():
    journal = Journal("R764 — a held delete found at boot is not sent, and said once (product-intent § 1)")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await check_at(journal, page, "390 px", "outbox-unsent-at-boot-390")
        journal.check("390 px: no error was raised", not errors, " · ".join(errors[:3]))
        await context.close()

        desktop, page = await open_desktop(browser, 1440, 900)
        await check_at(journal, page, "1440 px", "outbox-unsent-at-boot-1440")
        await desktop.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
