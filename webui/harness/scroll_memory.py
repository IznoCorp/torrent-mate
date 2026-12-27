"""R94 — coming back lands where one left, on a PAGE as well as on a screen.

B-140, reported by the operator on 2026-08-26: scroll a page, open an item, come
back — the page is at the top. The application feel is to return where one left.

THE MECHANISM WAS ALREADY CAREFUL, and that is what made the defect survive.
`app/scroll-restoration.ts` keys positions by the history entry, saves the
outgoing position inside the history subscription — the only instant it is still
in the DOM — restores over a bounded retry across frames, waits for late images,
and restores on a RETURN only. Every one of those decisions is right. It read
one port out of two.

`activePort()` was `.screen.open .port`: the viewport of an OVERLAY SCREEN. The
main pages scroll inside `#port`, which is never within one. So on a main page
the save either stored nothing or stored the just-opened screen's offset under
the departing page's key, and the return found nothing to restore.

THE RELAY IS WHAT MAKES IT HURT, which is why it is repaired in this lot rather
than left in the register: content arriving under a reader who then opens an
item and comes back lands them at the top of a list that has also changed
length.

WHAT IT HOLDS:

  the page      scroll a main page, open an item, go back — the offset is
                restored.
  the screen    the same for an overlay screen, so the repair is not proved by
                breaking the case that already worked. A rule that held only the
                new half would go green over a fix that traded one port for the
                other, which is precisely the defect it is repairing.
  forward       arriving FORWARD on an address one has seen before starts at the
                top. That is the mechanism's own decision — a new visit begins
                where a new visit begins — and a repair that restored it too
                would be a different defect wearing the same fix.

WHAT IT DOES NOT READ, said before what it does:

  - It did not read a LAYER at all, and that is how a regression left this file
    and was caught by `drawer.py` instead. A drawer, a panel or a sheet opens
    OVER the page: `#port` keeps its element, its height and its offset, so
    there is nothing to remember. Saving across one stores the position the page
    had when the layer opened, and restoring it on the way out overwrites what
    the operator scrolled to since. It became reachable only when B-140's repair
    taught `activePort()` about `#port` AND B-178's repair stopped skipping a
    stored zero — two repairs that were each right and together wrong. The hold
    for it is below; `drawer.py` keeps its own, which is the second reader that
    found this one.
  - It does not read the retry budget, the image wait or the token
    invalidation. Those work; the defect was the selector, and a rule that
    re-asserted the parts that were right would report a pass about them every
    time the one broken part was fixed.
  - It does not read a real finger. A synthetic scroll is not a gesture, and
    gestures are L12's.
"""
import asyncio
import pathlib
import sys

from playwright.async_api import async_playwright

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import PAGE_PATHS, PHONE, Journal, open_page, browser_channel, chrome_launch_args

# The page viewport and the open screen's, by their `data-*` anchors — the same
# pair `app/scroll-restoration.ts` resolves, so the rule and the code read one
# contract rather than two spellings of it.
PAGE_PORT = "#port"

# The library's own address. `"/"` is the HOME page — acquisition — and this
# rule used to pin it, because `__go`'s reset replaces the address with home
# while drawing whatever state was asked for. An assertion that cannot tell the
# library from the home page cannot tell « came back » from « never left ».
# <sub>`grep -n \'lib: "/media"\' webui/design/src/lib/addresses.ts`</sub>
LIBRARY_PATH = "/media"
SCREEN_PORT = '[data-part="screen"][data-open] [data-part="viewport"]'

# The page the walk leaves FOR, by the side menu. A menu page stacks on the page
# left (§ 16 rule 2 as amended, DESIGN T1–T5), so Retour owes the library back;
# a bar page unwinds the trail to the entry page and owes nothing of the kind.
# Système because it is the menu's own and is long enough to hold the offset —
# the hold below measures that rather than trusting it.
AWAY = "sys"

# How far down to scroll before leaving. Far enough that landing at the top is
# unmistakable, close enough that any list of the library's length can reach it.
OFFSET = 300

# What « restored » means. The mechanism re-applies the offset over a bounded
# retry and the browser may clamp it by a pixel or two; a tolerance narrower
# than this would measure the clamp, and one wider would accept the top of a
# short page.
TOLERANCE = 12


# The list under the panel, and whether the panel stands over it.
UNDER_PANEL = """(port) => ({
  open: !!document.querySelector('#sheet')?.hasAttribute('data-open'),
  at: document.querySelector(port)?.scrollTop ?? -1,
  where: location.pathname + location.search})"""

# The first element of a selector a finger can reach as it stands, with no scroll.
REACHED = """(selector) => {
  for (const one of document.querySelectorAll(selector)) {
    const box = one.getBoundingClientRect();
    const at = {x: box.left + box.width / 2, y: box.top + box.height / 2};
    const hit = box.width > 0 && document.elementFromPoint(at.x, at.y);
    if (hit && (hit === one || one.contains(hit))) return at;
  }
  return null;}"""


async def tap(page, selector):
    """Taps the first element of a selector that stands under a finger, the list left where it is.

    Args:
        page: The page.
        selector: Where to look.
    """
    at = await page.evaluate(REACHED, selector)
    if at is not None:
        await page.touchscreen.tap(at["x"], at["y"])


async def walk_a_page(page):
    """Scrolls a page, leaves it for a side-menu page, and comes back.

    THE JOURNEY IS THE ONE THAT REPRODUCES, and it was found by measuring rather
    than by reasoning. The first version of this rule scrolled the library,
    OPENED A MEDIA SHEET and came back — and it passed with the defect restored,
    because a screen is `position: absolute` OVER the page: `#port` is never
    unmounted, its height does not change, and its offset survives with or
    without any memory at all. Measured: 300 px before, 300 during, 300 after.

    What really loses the position is a TOP-LEVEL PAGE SWITCH. The page's
    content is replaced, `#port` becomes a different length, and the browser
    clamps the offset to zero. Measured on the same build, one selector apart:
    back at 0 with `.screen.open .port`, back at 300 with the repair.

    RE-AIMED OUT LOUD (§ 16 rule 2 as amended, operator 09-29): the walk left by
    the bottom bar's « Découvrir », and a bar page now unwinds the trail to the
    entry page, so Retour landed on Acquisition by design. It leaves by the side
    menu instead, whose pages stack on the page left — the path where coming
    back is still owed.

    Args:
        page: The Playwright page, booted on the prototype.

    Returns:
        What the walk measured: the arrival, the offset left and the page's
        height, the page left for, and where Retour landed with its offset.
    """
    return await page.evaluate(
        """async ({ offset, away }) => {
             const wait = (ms) => new Promise((r) => setTimeout(r, ms));
             const port = () => document.querySelector("#port");
             const tab = (page) => document.querySelector(`#nav [data-page="${page}"]`);
             const current = () => {
               const active = document.querySelector('#nav [data-page][aria-current], '
                 + '#nav [data-page].on, #nav [data-page][data-on]');
               return active ? active.getAttribute("data-page") : null;
             };

             // NAVIGATED FOR REAL, never through `__go`. The driver calls
             // `window.__reset()`, which ends by replacing the address with
             // « / » — the HOME page, which is acquisition. So the library was
             // DRAWN while the address said home, and coming « back » to « / »
             // re-rendered nothing: this rule passed while the operator was
             // looking at Système, scrolled 300 px, on a page they never
             // scrolled. Its own address assertion pinned « / », which is not
             // the library's address at all.
             tab("lib").click();
             await window.__mocks.quiet();
             await wait(500);
             const arrived = { where: location.pathname, page: current() };
             if (!port()) return { reached: null, why: "no #port on the library" };
             port().scrollTop = Math.min(
               offset, port().scrollHeight - port().clientHeight);
             await wait(200);
             const left = port().scrollTop;
             const tall = port().scrollHeight;
             if (left < 20) return { reached: null, why: `page too short: ${left}` };

             // RE-AIMED OUT LOUD, a third time: § 16 rule 2 as amended
             // (operator 09-29) unwinds the trail to the entry page when a page
             // is chosen from the BOTTOM BAR, so Retour from « Découvrir » lands
             // on Acquisition BY DESIGN and a walk out by the bar can no longer
             // come back. The walk now leaves by the SIDE MENU: a menu page
             // stacks on the page left (DESIGN T1–T5), which is the path where
             // coming back is owed. It no longer opens an item first — that
             // push existed only because a bar tab replaced the page's entry,
             // and a menu page does not.
             const opener = document.querySelector(
               '[data-part="shell/header"] [data-drawer]');
             if (!opener) return { reached: null, why: "no drawer control" };
             opener.click();
             await wait(400);
             const entry = document.querySelector(`#drawer [data-navgo="${away}"]`);
             if (!entry) return { reached: null, why: `the menu offers no « ${away} »` };
             entry.click();
             await window.__mocks.quiet();
             await wait(700);
             const elsewhere = {
               offset: port().scrollTop,
               reachable: port().scrollHeight - port().clientHeight,
               where: location.pathname,
               away,
             };

             history.back();
             await window.__mocks.quiet();
             await wait(900);
             return { arrived, left, tall, elsewhere,
                      reached: port().scrollTop,
                      where: location.pathname, page: current(),
                      backTall: port().scrollHeight, why: "" };
           }""",
        {"offset": OFFSET, "away": AWAY})


async def hold(journal):
    """Walks a page and a screen, out and back."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser, **PHONE)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.evaluate("()=>window.__loadingDone?.()")

        # THE PAGE, left for another top-level page and returned to.
        walked = await walk_a_page(page)
        journal.check(
            "a main page can be scrolled and left for another",
            walked["reached"] is not None,
            walked["why"])
        if walked["reached"] is not None:
            journal.check(
                "the walk really reached the library, and really left it",
                walked["arrived"]["where"] == LIBRARY_PATH
                and walked["elsewhere"]["where"] == PAGE_PATHS[AWAY],
                f"it arrived at {walked['arrived']['where']!r} on tab "
                f"{walked['arrived']['page']!r} and left for "
                f"{walked['elsewhere']['where']!r}, where the menu's "
                f"{AWAY!r} lives at {PAGE_PATHS[AWAY]!r}")
            journal.check(
                "the other page could have held the offset and did not",
                walked["elsewhere"]["offset"] < TOLERANCE
                and walked["elsewhere"]["reachable"] >= OFFSET,
                f"the offset was {walked['elsewhere']['offset']} on a page with "
                f"{walked['elsewhere']['reachable']} px of reach — if it "
                "survived the departure, or if the other page were too short to "
                "scroll, this rule would pass with no memory at all")
            journal.check(
                "coming back to a PAGE lands where one left it, ON THAT PAGE",
                abs(walked["reached"] - walked["left"]) <= TOLERANCE
                and walked["where"] == LIBRARY_PATH
                and walked["page"] == "lib"
                and abs(walked["backTall"] - walked["tall"]) <= TOLERANCE,
                f"left at {walked['left']} on a {walked['tall']} px page, came "
                f"back to {walked['reached']} at {walked['where']!r} on tab "
                f"{walked['page']!r} with {walked['backTall']} px — the port a "
                "main page scrolls in is "
                "`#port`, and the selector this replaced could only ever find an "
                "open screen's (B-140)")

        # AND IT SURVIVES BEING DONE TWICE. A restoration that fires once and
        # then leaves its token stale would pass the hold above.
        # MOVED BEFORE THE SCREEN'S HOLD, out loud: that hold draws its screen
        # through `__go`, whose reset replaces the library's entry with « / »
        # while the entries pushed above it still say the library is there. A
        # walk made after it stacked Système on a trail that named an index
        # holding « / », and Retour landed there — a state no finger can make,
        # measured as a failure of the memory it was not about.
        again = await walk_a_page(page)
        journal.check(
            "and it still does the second time",
            again["reached"] is not None
            and abs(again["reached"] - again["left"]) <= TOLERANCE
            and again["where"] == LIBRARY_PATH,
            f"the second walk left at {again['left']} and came back to "
            f"{again['reached']} at {again['where']!r}")

        # THE SCREEN, so the repair is not proved by breaking what worked.
        on_screen = await page.evaluate(
            """async ({ port, offset }) => {
                 const wait = (ms) => new Promise((r) => setTimeout(r, ms));
                 window.__go("mediasheet-series");
                 await window.__mocks.quiet();
                 await wait(500);
                 const scroller = document.querySelector(port);
                 if (!scroller) return { reached: null, why: `no element at ${port}` };
                 scroller.scrollTop = Math.min(
                   offset, scroller.scrollHeight - scroller.clientHeight);
                 await wait(200);
                 const left = scroller.scrollTop;
                 if (left < 20) return { reached: null, why: `screen too short: ${left}` };
                 window.__screens.releases("Test");
                 await window.__mocks.quiet();
                 await wait(500);
                 window.__bridge.back();
                 await window.__mocks.quiet();
                 await wait(800);
                 const back = document.querySelector(port);
                 return { left, reached: back ? back.scrollTop : null, why: "" };
               }""",
            {"port": SCREEN_PORT, "offset": OFFSET})
        journal.check(
            "an overlay screen can be scrolled and something opened from it",
            on_screen["reached"] is not None,
            on_screen["why"])
        if on_screen["reached"] is not None:
            journal.check(
                "coming back to a SCREEN still lands where one left it",
                abs(on_screen["reached"] - on_screen["left"]) <= TOLERANCE,
                f"left at {on_screen['left']}, came back to "
                f"{on_screen['reached']} — this half worked before B-140's "
                "repair, and a repair that traded one port for the other would "
                "pass every hold above and fail here")

        # A LIST LEFT FROM A PANEL (2026-12-27): the sheet's entry stands on the panel's, and Retour lands on that one.
        # The « + » screen left 361 px down came back at 0 under its panel.
        await page.evaluate("()=>window.__go('acq-add-results')")
        await page.evaluate("()=>window.__mocks.quiet()")
        await page.wait_for_timeout(500)
        left = await page.evaluate("""async ({ port, offset }) => {
            const scroller = document.querySelector(port);
            if (!scroller) return null;
            scroller.scrollTop = Math.min(offset, scroller.scrollHeight - scroller.clientHeight);
            await new Promise((r) => setTimeout(r, 200));
            return scroller.scrollTop;}""", {"port": SCREEN_PORT, "offset": OFFSET})
        await tap(page, '[data-region="screen-add/body"] [data-panel^="add:"]')
        await page.wait_for_timeout(1100)
        await tap(page, "#sheetin [data-mediasheet]")
        await page.wait_for_timeout(1100)
        away = await page.evaluate("()=>location.pathname")
        await page.evaluate("()=>window.__bridge.back()")
        await page.evaluate("()=>window.__mocks.quiet()")
        await page.wait_for_timeout(1100)
        back = await page.evaluate(UNDER_PANEL, SCREEN_PORT)
        await page.evaluate("()=>window.__bridge.back()")
        await page.wait_for_timeout(900)
        closed = await page.evaluate(UNDER_PANEL, SCREEN_PORT)
        journal.check(
            "« Voir la fiche » of a scrolled list's panel really opened a sheet",
            left is not None and left >= OFFSET / 2 and away.startswith("/media/"),
            f"left at {left}, on {away!r}")
        journal.check(
            "Retour from that sheet gives the panel back over the list WHERE IT WAS LEFT",
            back["open"] and left is not None and abs(back["at"] - left) <= TOLERANCE,
            f"left at {left}, came back to {back}")
        journal.check(
            "and the list stays there once the panel is closed",
            not closed["open"] and left is not None and abs(closed["at"] - left) <= TOLERANCE,
            f"left at {left}, then {closed}")

        # A LAYER IS NOT A PAGE. Scrolling with one open, then closing it, must
        # leave the offset exactly where the operator put it.
        layered = await page.evaluate(
            """async ({ offset }) => {
                 const wait = (ms) => new Promise((r) => setTimeout(r, ms));
                 const port = () => document.querySelector("#port");
                 document.querySelector('#nav [data-page="lib"]').click();
                 await window.__mocks.quiet();
                 await wait(500);
                 port().scrollTop = 0;
                 // THE SHELL'S OWN CONTROL. `[data-drawer]` matches a second
                 // element elsewhere in the tree, so the selector is anchored
                 // inside the header the shell draws.
                 const opener = document.querySelector(
                   '[data-part="shell/header"] [data-drawer]');
                 if (!opener) return { after: null, why: "no drawer control" };
                 opener.click();
                 await wait(400);
                 // AND A LAYER REALLY OPENED. Without this the hold's pass state
                 // — « the offset is where I put it » — is the same state you
                 // get if the click and the back both did nothing, and the one
                 // property the whole behaviour keys on (`isLayer`, which reads
                 // the entry's `layer` stamp) went unread.
                 // READ THROUGH A NULL CHECK. `getComputedStyle(null)` throws,
                 // so a drawer that had been removed killed the rule instead of
                 // reddening the hold that names it.
                 const drawer = () => document.querySelector("#drawer");
                 const visible = () => drawer() !== null
                   && getComputedStyle(drawer()).visibility !== "hidden";
                 const layered = {
                   stamped: typeof history.state?.layer === "string",
                   drawn: visible(),
                 };
                 port().scrollTop = Math.min(
                   offset, port().scrollHeight - port().clientHeight);
                 await wait(150);
                 const whileOpen = port().scrollTop;
                 if (whileOpen < 20) return { after: null, why: "page too short" };
                 window.__bridge.back();
                 await wait(700);
                 // THE DRAWER'S CLOSING IS WAITED FOR ON THE PAGE, after the floor above, never ended by it
                 // (row 890). Its visibility steps to hidden when its own transition ends, a moment that
                 // moves with the device: under a CPU throttled twenty-fold it came after the 700 ms, and
                 // this read « closed: False » over a drawer that was closing. The floor is kept, so a late
                 // wrong restore is still caught; the page's word is what the read waits for.
                 const until = performance.now() + 5000;
                 while (visible() && performance.now() < until)
                   await new Promise((frame) => requestAnimationFrame(frame));
                 return { whileOpen, layered, after: port().scrollTop,
                          closed: !visible(),
                          why: "" };
               }""",
            {"offset": OFFSET})
        journal.check(
            "a layer really opened, and really closed",
            layered["after"] is not None
            and layered["layered"]["stamped"] and layered["layered"]["drawn"]
            and layered["closed"],
            (layered["why"] or
             f"the entry carried a layer stamp: {layered['layered']['stamped']}, "
             f"the drawer was drawn: {layered['layered']['drawn']}, and it "
             f"closed: {layered['closed']} — `isLayer` keys the whole behaviour "
             "on that stamp, and this hold read neither it nor the drawer"))
        journal.check(
            "a layer opening and closing leaves the page where it was",
            layered["after"] is not None
            and abs(layered["after"] - layered["whileOpen"]) <= TOLERANCE,
            (layered["why"] or
             f"scrolled to {layered['whileOpen']} with a layer open and came "
             f"back to {layered['after']} — a layer opens OVER the page and "
             "replaces nothing, so there is no position to put back and an "
             "older one written over it is a loss the operator caused nothing "
             "to happen for"))

        await context.close()
        await browser.close()
    journal.summary(errors)


def main():
    journal = Journal("R94 — coming back lands where one left, page as well as screen")
    asyncio.run(hold(journal))


if __name__ == "__main__":
    main()
