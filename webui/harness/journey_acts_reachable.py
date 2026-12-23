"""R-row147c — the journey sheet's acts can be reached by scrolling to its end (row 147).

At 390x844 the journey sheet of a blocked release drew « Remettre en file » cut by the bottom edge
(report-142's capture, `journey-1-390.png`): the ladder of thirteen lines fills the sheet, and the acts
come after it. A sheet that scrolls shows its last act whole once scrolled to the end; one that does not
— or whose scrolled end still lies under the frame's edge — leaves the act cut for good.

WHAT IS READ, at 390x844 and at desktop width, on the journey sheet of the first card of « À traiter »:
the sheet's scroll container is scrolled to its end like a finger does, then EVERY act of the sheet must
lie inside the container's own box and inside the viewport, and the point at its centre must hit the act
(nothing covers it).
"""
import asyncio

from common import PANEL_IN, SETTLED, Journal, open_page, open_desktop, ready, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

WIDTHS = {"390x844": {"width": 390, "height": 844}, "desktop": {"width": 1440, "height": 900}}
# A sub-pixel layout rounds; more than this is a cut.
TOLERANCE_PX = 1

READ = """(tolerance) => {
  const sheet = document.querySelector('#sheetin');
  if (!sheet) return {open: false};
  sheet.scrollTop = sheet.scrollHeight;
  const box = sheet.getBoundingClientRect();
  const acts = [...sheet.querySelectorAll('[data-part="sheet/action"]')].map((act) => {
    const at = act.getBoundingClientRect();
    const hit = document.elementFromPoint(at.left + at.width / 2, at.top + at.height / 2);
    return {
      label: act.textContent.trim(),
      cutBelowSheet: Math.max(0, at.bottom - box.bottom),
      cutBelowViewport: Math.max(0, at.bottom - window.innerHeight),
      covered: !(hit === act || act.contains(hit)),
    };
  });
  return {open: true, scrolls: sheet.scrollHeight > sheet.clientHeight, height: box.height,
          viewport: window.innerHeight, acts, tolerance};
}"""


async def main():
    journal = Journal("R-row147c — the journey sheet's acts can be reached by scrolling to its end")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for name, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if name == "desktop" else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.evaluate("()=>window.__go('acq-now-loaded')")
            await page.wait_for_timeout(SETTLED)
            subject = await page.evaluate(
                """()=>{const now = window.__queue?.() || {};
                        const one = (now.blocked || [])[0] || (now.inFlight || [])[0];
                        return one ? one.title : "";}""")
            journal.check(f"{name}: the queue carries a medium whose journey can be opened", bool(subject), subject)
            await page.evaluate("(t)=>window.__ladderOf(t).then((id)=>window.__panel.produce('ladder', id))", subject)
            await page.wait_for_timeout(PANEL_IN)
            await ready(page)
            read = await page.evaluate(READ, TOLERANCE_PX)
            journal.check(f"{name}: the journey sheet is open", read["open"], str(read))
            if read["open"]:
                journal.check(f"{name}: the sheet offers acts", len(read["acts"]) > 0, str(read["acts"]))
                faults = [f"{act['label']}: {act}" for act in read["acts"]
                          if act["cutBelowSheet"] > TOLERANCE_PX or act["cutBelowViewport"] > TOLERANCE_PX
                          or act["covered"]]
                journal.check(f"{name}: scrolled to its end, every act is whole and reachable",
                              faults == [], "\n      ".join(faults))
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
