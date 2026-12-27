"""R176 — a follow panel opened cold on a typed address reads the medium's identity.

THE DEFECT IT HOLDS. A medium the library holds and nobody follows has its
provider identity in ONE list read — the incomplete shows — and the follow
panel answers three questions from that identity: whether a sheet stands behind
the title (« Voir la fiche »), which episodes are owned, and which poster heads
the panel. The Médiathèque asks that read for its own list. Typed onto any
other page, the panel waited for an identity nobody had asked for: no « Voir la
fiche », the owned cells drawn from a `number <= owned` threshold that puts
every hole at the end of its season, and the initials where the poster was.
The named states all start on the Médiathèque, which is why none of them saw it.

WHAT IT READS, and each reading is the ELEMENT, never a box or a count:
  - the action row's own labels, for « Voir la fiche »;
  - every episode cell's `data-ep` (title|season|episode|state), against the
    SAME panel opened by its named state on the Médiathèque, where the page
    itself loads the identity. That warm drawing must first carry an INTERNAL
    hole — a missing episode before an owned one in the same season — which a
    threshold can never draw: without it the comparison would be two
    thresholds agreeing;
  - an `<img>` inside the panel head's poster. The initials fill the same box
    at the same size, so the box says nothing;
  - the query cache, for a medium's read built on an empty address by a panel
    about a medium no identity names (B-503).

THE TYPED ADDRESS, SINCE SERVED-STATE P2 (auditor, 2026-12-23, ruling on finding 11 a of torrent-mate#1416).
A title is no id: a typed `?panel=media:<title>` opens nothing, and that is SAID on the screen, never a silent
nothing. A medium nobody follows is addressed by its kind and provider id, `?panel=media:<kind>:<provider>:<id>`,
which its panel writes and a reload reopens (`src/app/panel-addresses-reopen.test.ts`). The panel above is opened
by its producer away from the Médiathèque, which holds the same cold reads. The typed half the rule held
stays held where an id is served: `?panel=follow:<key>` of a FOLLOWED medium reopens cold with its identity.

THE WAIT HAS A DEADLINE. The identity read lands in a few hundred milliseconds;
the typed panel is read as soon as it matches, and at the latest after
IDENTITY_DEADLINE — so a build that never asks the read is a named fall, not a
rule that holds the machine's browser mutex while it waits.
"""
import asyncio
import pathlib
import sys
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import PHONE, PROTOTYPE, SETTLED, Journal, open_page, browser_channel, chrome_launch_args

from playwright.async_api import async_playwright

# A medium the seeds hold as incomplete in the library and not as a follow.
TITLE = "Les aventures de Tintin"  # french-ok: a media title the seeds hold
# The named state that opens the same panel on the Médiathèque.
WARM_STATE = "followsheet-gaps"
# A page that does not ask the incomplete shows for itself. THE PANEL IS OPENED ON IT BY ITS PRODUCER,
# no longer by a typed address (served-state P2): a medium nobody follows has no follow key, and a typed
# `follow:<title>` opens nothing by ruling. The defect held is the same: the panel opened away from the Médiathèque, its reads cold.
TYPED_PATH = "acquisition"
SHEET_ACTION = "Voir la fiche"  # french-ok: the interface text this hold asserts
IDENTITY_DEADLINE = 4000
# A medium the seeds follow, with a catalogue and a poster: its follow key reopens it cold by a typed address.
FOLLOWED = "American Dad!"
# A follow key no seed carries: its typed address names nothing served.
GONE_KEY = "tvdb:999999999"
# The words the interface says of a medium's address it cannot reopen.
NOT_REOPENED = "Ce panneau ne se rouvre pas depuis l’adresse"  # french-ok: the interface text this hold asserts
# The words it says of a follow's address nobody serves any more.
FOLLOW_REMOVED = "son suivi a été retiré"  # french-ok: the interface text this hold asserts
POLL_INTERVAL = 100
MISSING_STATES = {"to_grab", "pending", "acquiring"}

PANEL = """(label)=>{
  const sheet = document.querySelector('#sheet');
  const actions = [...document.querySelectorAll('#sheet [data-part="sheet/action"]')]
    .map((action) => action.textContent.trim());
  const poster = document.querySelector('#sheet [data-part="sheet/poster"]');
  const image = poster ? poster.querySelector('img') : null;
  return {
    open: !!sheet && sheet.hasAttribute('data-open'),
    sheetAction: actions.some((action) => action.includes(label)),
    cells: [...document.querySelectorAll('#sheet [data-part="episode"]')].map((cell) => cell.dataset.ep),
    poster: !!poster,
    image: image ? (image.getAttribute('src') || '(no src)') : null,
    initials: poster && !image ? poster.textContent.trim() : null,
  };
}"""


# A medium the library holds under no provider identity.
UNIDENTIFIED = "BoJack Horseman"
# EVERY CACHE ENTRY OF A MEDIUM'S READS whose address is empty (B-503).
EMPTY_ADDRESS_READS = """()=>window.__queries.getQueryCache().getAll()
  .map((query) => query.queryKey)
  .filter((key) => key[0] === '/api/v1/media' && (key[1] === '' || key[2] === ''))
  .map((key) => JSON.stringify(key))"""


def internal_holes(cells):
    """Lists the missing episodes that come before an owned one in their season.

    Args:
        cells: The `data-ep` values, `title|season|episode|state`.

    Returns:
        The holes, as `season|episode`.
    """
    seasons = {}
    for cell in cells:
        _, season, episode, state = cell.rsplit("|", 3)
        seasons.setdefault(season, {})[int(episode)] = state
    holes = []
    for season, episodes in seasons.items():
        owned = [number for number, state in episodes.items() if state == "in_library"]
        last_owned = max(owned, default=0)
        holes += [f"{season}|{number}" for number, state in sorted(episodes.items())
                  if state in MISSING_STATES and number < last_owned]
    return holes


async def read_until(page, done, deadline):
    """Reads the panel until a reading satisfies `done`, or the deadline passes.

    Args:
        page: The page the panel is on.
        done: The predicate a reading must satisfy.
        deadline: The longest wait, in milliseconds.

    Returns:
        The last reading, and the milliseconds it took.
    """
    waited = 0
    reading = await page.evaluate(PANEL, SHEET_ACTION)
    while not done(reading) and waited < deadline:
        await page.wait_for_timeout(POLL_INTERVAL)
        waited += POLL_INTERVAL
        reading = await page.evaluate(PANEL, SHEET_ACTION)
    return reading, waited


async def main():
    journal = Journal("R176 — a follow panel opened cold on a typed address reads the medium's identity")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())

        # WARM: the page loads the identity itself. Read once the cells stop
        # moving — the owned numbers arrive after the panel does.
        context, page = await open_page(browser)
        await page.evaluate("(id)=>window.__go(id)", WARM_STATE)
        await page.wait_for_timeout(SETTLED)
        previous = None
        warm, _ = await read_until(page, lambda reading: False, 0)
        for _ in range(IDENTITY_DEADLINE // POLL_INTERVAL):
            if warm["sheetAction"] and warm["cells"] and warm["cells"] == previous:
                break
            previous = warm["cells"]
            await page.wait_for_timeout(POLL_INTERVAL * 3)
            warm, _ = await read_until(page, lambda reading: False, 0)
        await context.close()
        holes = internal_holes(warm["cells"])
        journal.check(
            "the panel opened by its named state on the Médiathèque draws an internal "
            "hole — the served owned numbers, which no threshold can draw, so the "
            "comparison below is not two thresholds agreeing",
            warm["open"] and warm["sheetAction"] and bool(holes),
            f"{len(warm['cells'])} cell(s), holes {holes[:4]}")

        # COLD: opened on a page that does not ask the identity read itself.
        context = await browser.new_context(**PHONE)
        page = await context.new_page()
        await page.goto(urllib.parse.urljoin(PROTOTYPE, TYPED_PATH), wait_until="load")
        await page.evaluate("()=>window.__loadingDone?.()")
        await page.evaluate("(title)=>window.__panel.produce('media', title)", TITLE)
        typed, waited = await read_until(
            page,
            lambda reading: reading["sheetAction"] and reading["cells"] == warm["cells"]
            and reading["image"] is not None,
            IDENTITY_DEADLINE)
        journal.check(
            "the typed address opens the follow panel",
            typed["open"], f"/{TYPED_PATH}")
        journal.check(
            "« Voir la fiche » is offered once the identity read lands",
            typed["sheetAction"], f"after {waited} ms (deadline {IDENTITY_DEADLINE} ms)")
        only_warm = sorted(set(warm["cells"]) - set(typed["cells"]))
        journal.check(
            "the owned cells are the served numbers, the same as on the Médiathèque",
            bool(typed["cells"]) and typed["cells"] == warm["cells"],
            f"{len(typed['cells'])} cell(s); differing {only_warm[:4]}")
        journal.check(
            "the panel head draws the poster as an image, not the initials",
            typed["image"] is not None,
            f"image {typed['image']}" if typed["image"] else f"initials « {typed['initials']} »")
        await context.close()

        # TYPED, BY A FOLLOW'S KEY: the address an id is served for reopens cold, its identity read.
        context = await browser.new_context(**PHONE)
        page = await context.new_page()
        await page.goto(urllib.parse.urljoin(PROTOTYPE, TYPED_PATH), wait_until="load")
        await page.evaluate("()=>window.__loadingDone?.()")
        await page.wait_for_timeout(SETTLED)
        key = await page.evaluate("(title)=>window.__followKeyOf(title)", FOLLOWED)
        await page.goto(urllib.parse.urljoin(PROTOTYPE, f"{TYPED_PATH}?panel=follow:{key}"), wait_until="load")
        await page.evaluate("()=>window.__loadingDone?.()")
        keyed, waited = await read_until(
            page, lambda reading: reading["sheetAction"] and bool(reading["cells"]) and reading["image"] is not None,
            IDENTITY_DEADLINE)
        keyed_title = await page.evaluate("()=>(window.__store.read().state.panelDescriptor||{}).title")
        journal.check(
            f"a typed `?panel=follow:<key>` of « {FOLLOWED} », followed, reopens its panel cold with its identity "
            "read — « Voir la fiche », its episode cells and its poster image",
            keyed["open"] and keyed_title == FOLLOWED and keyed["sheetAction"] and bool(keyed["cells"])
            and keyed["image"] is not None,
            f"key={key} title={keyed_title!r} after {waited} ms · action={keyed['sheetAction']} "
            f"cells={len(keyed['cells'])} image={keyed['image']}")
        await context.close()

        # TYPED, BY A TITLE: no address, and SAID on the screen.
        context = await browser.new_context(**PHONE)
        page = await context.new_page()
        await page.goto(urllib.parse.urljoin(PROTOTYPE, f"{TYPED_PATH}?panel=media:{urllib.parse.quote(TITLE)}"),
                        wait_until="load")
        await page.evaluate("()=>window.__loadingDone?.()")
        await page.wait_for_timeout(SETTLED)
        said = await page.evaluate(
            "()=>({open: window.__panel.isOpen(), toast: document.querySelector('#toastmsg')?.textContent ?? ''})")
        journal.check(
            f"a typed `?panel=media:<title>` of « {TITLE} », followed by nobody, opens nothing and says so on the screen",
            not said["open"] and NOT_REOPENED in said["toast"],
            f"open={said['open']} toast={said['toast']!r}")
        await context.close()

        # TYPED, BY AN ID NOBODY SERVES: opens nothing, and SAYS so on the screen (the auditor's round 2 on
        # torrent-mate#1416, point 1). The read answers first: until then the address is held, a beat later refused.
        context = await browser.new_context(**PHONE)
        page = await context.new_page()
        await page.goto(urllib.parse.urljoin(PROTOTYPE, f"{TYPED_PATH}?panel=follow:{urllib.parse.quote(GONE_KEY)}"),
                        wait_until="load")
        await page.evaluate("()=>window.__loadingDone?.()")
        await page.wait_for_timeout(SETTLED)
        gone = await page.evaluate(
            "()=>({open: window.__panel.isOpen(), toast: document.querySelector('#toastmsg')?.textContent ?? ''})")
        journal.check(
            f"a typed `?panel=follow:{GONE_KEY}`, a key no served follow carries, opens nothing and says the follow was removed",
            not gone["open"] and FOLLOW_REMOVED in gone["toast"],
            f"open={gone['open']} toast={gone['toast']!r}")
        await context.close()

        context, page = await open_page(browser)
        # B-503: a panel about a medium with NO identity asked the season
        # block's two reads with an empty provider and id — disabled, but
        # built, and left in the cache after the panel closed.
        await page.evaluate("()=>{window.__reset?.(); window.__go('acq-follows-list');}")
        await page.wait_for_timeout(SETTLED)
        await page.evaluate("(title)=>window.__panel.produce('media', title)", UNIDENTIFIED)
        await page.wait_for_timeout(SETTLED)
        opened = await page.evaluate("()=>!!document.querySelector('#sheet[data-open]')")
        empty = await page.evaluate(EMPTY_ADDRESS_READS)
        journal.check(
            f"a panel about « {UNIDENTIFIED} », which no identity names, builds no read on an empty address",
            opened and empty == [], f"panel open {opened} · {empty[:4]}")
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
