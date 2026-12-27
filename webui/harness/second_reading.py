"""R786 — the rehearsal's second reading: one fact is said in one way, on every screen that says it.

The readings of the second rehearsal on the preprod (rows 786 and 817), each held on a named state at 390 px:

1. `acq-panel-catalogue-known`: the panel of a followed show the library holds nothing of, whose seasons read
   lists no season, says the catalogue its sheet knows — never « le catalogue n'a pas encore été récupéré »;
2. `mediasheet-catalogue-not-held`: its sheet says the same catalogue in the same words, and each season says the
   episodes the catalogue lists — never « ? ép. »;
3. `screen-profile-no-candidate`: a quality page whose search stored no candidate says so — never « 0 sur 0 »;
4. `lib-incomplete-search-empty`: the count over « Incomplets » is of the rows the list shows, zero under a search
   that matches nothing;
5. `sheet-more-detection-off` and `sheet-more`: the « ⋮ » sheet says the detection runs by itself only while it does;
6. `discover-no-source`: a recommender whose key is there and which is not listed says so in Réglages' words;
7. `torrents-client-off` and Réglages: the torrent client that the configuration keeps off is « désactivé ou non configuré » on Trackers, and Réglages names its switch;
8. `system`: a scheduler's line says its last WHOLE pass, and « Exécutions » says which passes it does not list;
9. `accounts-role-create`: a right says which roles hold it by default — never « tous les rôles »;
10. `acq-follows-paused` (row 817): the act that pauses a follow says « Reprendre » on a follow already paused, on
    its row and in its panel — it toggles, and « Pause » there named the opposite of what a tap does.

13. `system-client-off`, `media-cross-seed-client-off` and `trackers-no-client` (row 806 and its fellows): a service the
    configuration keeps off is drawn as itself — Système says « désactivé » and never « jamais vérifié », the media sheet says
    its client is off, the Trackers tab says why a tracker with no client is off and its legend says the word — at 390
    and at 1440 px.

And two at 1440 px, out of the phone frame:

11. `mediasheet-long-cast`: the cast wraps — a pointer has no swipe, and the row was cut at the column's edge;
12. `acq-add-empty`: the « by identifier » box shares its edges with the search field above it.

`TM_SHOTS` names a folder the captures are written to, one per reading.

Red before the fix: the panel says « le catalogue n'a pas encore été récupéré », the quality page « 0 sur 0 », the
count over an empty « Incomplets » the lens' total, a paused follow's row « Pause », the cast runs past its box, and
the box is 14 px wider than the field on each side.
"""
import asyncio
import json
import os
import pathlib

from common import SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright
from searched_nothing_card import go, shoot

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
SCREENS, PANELS, COMMON, SETTINGS = WORDS["screens"], WORDS["panels"], WORDS["common"], WORDS["settings"]
# The show posed: what its seeded sheet lists (`states/second-reading.ts`, `mocks/seeds/media-sheets.json`).
SEASONS, EPISODES = 4, 44
# How many members the posed long cast holds (`mocks/handlers/media.ts`).
LONG_CAST = 14
# How long a surface is given to say what a read it asked for brought back.
ARRIVES = 6000
# How far two edges may stand apart and still be one edge.
SAME_EDGE = 1
# The folder the desktop captures are written to, when one is named.
SHOTS_ASKED = os.environ.get("TM_SHOTS")

SHEET_TEXT = "()=>document.querySelector('#sheet[data-open]')?.innerText ?? ''"
SCREEN_TEXT = "()=>document.querySelector('[data-part=\"screen\"][data-open]')?.innerText ?? ''"
VIEW_TEXT = "()=>document.querySelector('#view')?.innerText ?? ''"
PART_TEXT = "(part)=>document.querySelector(`[data-part=\"${part}\"]`)?.textContent.trim() ?? null"
# The sheet's catalogue line and its season rows, each with what it says of its episodes.
SHEET_CATALOGUE = """() => {
  const screen = document.querySelector('[data-part="screen"][data-open]');
  return {
    line: screen?.querySelector('[data-line="catalogue"]')?.textContent.trim() ?? null,
    seasons: [...(screen?.querySelectorAll('[data-part="season"]') ?? [])].map(one => one.innerText.replace(/[ \\n\\t]+/g, ' ').trim()),
  };
}"""
# The pause action of every follow's row: its words, and whether the row stands under « En pause ».
PAUSE_ACTIONS = """() => [...document.querySelectorAll('#view [data-part="swipe/action"][data-pause]')].map(act => ({
  title: act.dataset.pause,
  words: act.textContent.trim(),
  paused: act.closest('[data-part="section/paused"]') !== null,
  kind: (window.__followActions?.all() ?? []).find(one => one.title === act.dataset.pause)?.kind ?? null,
}))"""
SETTING_LABELS = "()=>[...document.querySelectorAll('#view [data-part=\"setting/label\"]')].map(one=>one.textContent.trim())"
# The cast: how far its content runs past its box, and whether a member stands outside it.
CAST = """() => {
  const cast = document.querySelector('[data-part="screen"][data-open] [data-part="cast"]');
  if (!cast) return null;
  const box = cast.getBoundingClientRect();
  const members = [...cast.children].map(one => one.getBoundingClientRect());
  return {
    members: members.length,
    past: cast.scrollWidth - cast.clientWidth,
    outside: members.filter(one => one.right > box.right + 1 || one.left < box.left - 1).length,
    rows: new Set(members.map(one => Math.round(one.top))).size,
  };
}"""
# The « by identifier » box against the search field above it.
BY_IDENTIFIER = """() => {
  const screen = document.querySelector('[data-part="screen"][data-open]');
  const field = screen?.querySelector('input[type="search"]')?.parentElement?.getBoundingClientRect();
  const box = screen?.querySelector('[data-part="add/by-id"]')?.getBoundingClientRect();
  if (!field || !box) return null;
  return { left: Math.round(box.left - field.left), right: Math.round(box.right - field.right), width: Math.round(box.width) };
}"""


def plural(family, count):
    """A counted word of `common`, in the plural form French takes for `count`."""
    return COMMON[f"{family}_{'one' if count < 2 else 'other'}"].replace("{{count}}", str(count))


CATALOGUE = f"{plural('catalogueSeasons', SEASONS)} · {plural('catalogueEpisodes', EPISODES)}"


async def said(page, script, words):
    """Waits until a surface says `words`, and returns what it says: the wait gives a read its time, never a pass."""
    try:
        await page.wait_for_function(f"(words)=>({script})().includes(words)", arg=words, timeout=ARRIVES)
    except Exception:  # noqa: BLE001 — the reading below says what the surface holds instead.
        pass
    return await page.evaluate(script)


async def read_catalogue(page, journal):
    """Holds the panel and the sheet of a show not held: one catalogue, said in the same words on both."""
    await go(page, journal, "acq-panel-catalogue-known")
    note = PANELS["follow"]["catalogueAiredUnknown"].replace("{{catalogue}}", CATALOGUE)
    text = await said(page, SHEET_TEXT, note)
    journal.check(f"the panel says the catalogue its sheet knows — « {note} »", note in text, text[:300])
    journal.check(f"and never « {PANELS['follow']['noSeasonData']} »", PANELS["follow"]["noSeasonData"] not in text, text[:300])
    await shoot(page, "panel-catalogue-known-390")
    await go(page, journal, "mediasheet-catalogue-not-held")
    await said(page, SCREEN_TEXT, CATALOGUE)
    sheet = await page.evaluate(SHEET_CATALOGUE)
    journal.check(f"the sheet says the same catalogue — « {CATALOGUE} »", CATALOGUE in (sheet["line"] or ""), str(sheet["line"]))
    journal.check(f"it lists {SEASONS} seasons, the specials left out", len(sheet["seasons"]) == SEASONS, str(sheet["seasons"]))
    unknown = SCREENS["media"]["listedAiredUnknown"].split("{{count}}")[1].strip()
    journal.check(f"each says the episodes its catalogue lists — « … {unknown} »",
                  len(sheet["seasons"]) > 0 and all(unknown in one for one in sheet["seasons"]), str(sheet["seasons"]))
    journal.check("and none says « ? »", all("?" not in one for one in sheet["seasons"]), str(sheet["seasons"]))
    await shoot(page, "sheet-catalogue-not-held-390")


async def read_quality(page, journal):
    """Holds the quality page of a search that stored no candidate: it says so, never a count of nothing."""
    await go(page, journal, "screen-profile-no-candidate")
    expected = SCREENS["profile"]["noCandidates"]
    await said(page, SCREEN_TEXT, expected)
    kept = await page.evaluate(PART_TEXT, "profile/kept")
    journal.check(f"no candidate is listed: the page says « {expected} »", kept == expected, str(kept))
    await shoot(page, "quality-no-candidate-390")


async def read_incomplete(page, journal):
    """Holds the count over « Incomplets »: of the rows shown, so zero under a search that matches nothing."""
    await go(page, journal, "lib-incomplete-search-empty")
    count = await page.evaluate(PART_TEXT, "count-line/count")
    rows = await page.evaluate("()=>document.querySelectorAll('#view [data-part=\"incomplete/row\"], #view [data-part=\"row\"]').length")
    journal.check("the search matches nothing: no row is drawn", rows == 0, str(rows))
    journal.check("and the count over the list says 0", count == "0", str(count))
    await shoot(page, "incomplete-search-empty-390")


async def read_detection(page, journal):
    """Holds what the « ⋮ » sheet says of the detection: that it runs by itself, only while it does."""
    standby = PANELS["standby"]
    # What only the promise says: the words of « meta » that « metaOff » does not share.
    promise = standby["meta"][_common_prefix(standby["meta"], standby["metaOff"]):].strip()
    await go(page, journal, "sheet-more-detection-off")
    text = await said(page, SHEET_TEXT, standby["metaOff"])
    journal.check(f"the detection is off: the sheet says « {standby['metaOff'][-60:]} »", standby["metaOff"] in text, text[:300])
    journal.check(f"and promises nothing — no « {promise} »", promise not in text, text[:300])
    journal.check(f"beside « {standby['noNext']} »", standby["noNext"] in text, text[:300])
    await shoot(page, "detection-off-390")
    await go(page, journal, "sheet-more")
    text = await said(page, SHEET_TEXT, standby["meta"])
    journal.check(f"the detection is on: the sheet keeps its promise — « {promise} »", standby["meta"] in text, text[:300])


def _common_prefix(left, right):
    """How many characters two sentences share from their start."""
    return next((index for index, pair in enumerate(zip(left, right)) if pair[0] != pair[1]), min(len(left), len(right)))


async def read_no_source(page, journal):
    """Holds Découvrir with no source: a recommender whose key is there says so, in the word Réglages uses."""
    await go(page, journal, "discover-no-source")
    cause = WORDS["discover"]["noSourceCause"]["not_configured"].split("{{secret}}")[1]
    await said(page, VIEW_TEXT, cause)
    lines = await page.evaluate("()=>[...document.querySelectorAll('[data-part=\"empty-state/source\"]')].map(one=>one.textContent.trim())")
    journal.check(f"a source whose key is there says « …{cause} »", any(cause in one for one in lines), str(lines))
    await shoot(page, "discover-no-source-390")


async def read_client(page, journal):
    """Holds the torrent client the configuration keeps off: said disabled or not configured on Trackers, its switch named in Réglages."""
    torrents = SCREENS["torrents"]
    await go(page, journal, "torrents-client-off")
    text = await said(page, VIEW_TEXT, torrents["clientOff"])
    journal.check(f"Trackers says « {torrents['clientOff']} »", torrents["clientOff"] in text, text[:300])
    journal.check(f"and why — « {torrents['clientOffBody'][:50]}… »", torrents["clientOffBody"] in text, text[:300])
    await shoot(page, "trackers-client-off-390")
    await go(page, journal, "settings-search")
    query, label = SETTINGS["subjects"]["qbittorrent"], f"{SETTINGS['subjects']['qbittorrent']} — {SETTINGS['labels']['enabled']}"
    await page.fill("#qsettings", query)
    await page.wait_for_timeout(SETTLED)
    labels = await page.evaluate(SETTING_LABELS)
    journal.check(f"Réglages, « {query} »: a row is named « {label} »", any(one.startswith(label) for one in labels), str(labels))
    await shoot(page, "settings-client-state-390")
    # The order of recommendations no code reads left the catalogue (row 808): Réglages lists no row for it.
    gone = "recommandations"  # french-ok: the word the removed order's label carried, searched to show it is gone
    await page.fill("#qsettings", gone)
    await page.wait_for_timeout(SETTLED)
    labels = await page.evaluate(SETTING_LABELS)
    journal.check(f"Réglages, « {gone} »: no row is an order of recommendations", not any("recommandations" in one.lower() for one in labels), str(labels))  # french-ok: the removed order's label
    await shoot(page, "settings-recommendation-order-gone-390")


async def read_system(page, journal):
    """Holds Système: each scheduler's line names its last WHOLE pass, and « Exécutions » says what it leaves out."""
    system = SCREENS["system"]
    await go(page, journal, "system")
    lead = system["lastPass"].split("{{when}}")[0].strip()
    text = await said(page, VIEW_TEXT, lead)
    journal.check(f"a scheduler's line says « {lead} … »", lead in text, text[:300])
    scope = system["runsScope"].replace("{{section}}", system["schedulers"])
    held = await page.evaluate(PART_TEXT, "runs/scope")
    journal.check(f"« Exécutions » says what it does not list — « {scope} »", held == scope, str(held))
    await shoot(page, "system-passes-390")


async def read_off(page, journal, width, shoot_as):
    """Holds the three screens that draw a switched-off service as itself: Système, the media sheet, the Trackers tab.

    Args:
        page: The page, at `width` CSS pixels.
        journal: The rule's journal.
        width: The viewport width, named in each check.
        shoot_as: Writes a capture of the page under a name.
    """
    system, torrents, trackers = SCREENS["system"], SCREENS["torrents"], SCREENS["trackers"]

    async def frame(words):
        """Brings the words the capture is about to the middle of the window, the design note's toast away."""
        if await page.locator("#toastx").count():
            await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.get_by_text(words, exact=False).first.evaluate("(node)=>node.scrollIntoView({block:'center'})")
        await page.wait_for_timeout(SETTLED)

    await go(page, journal, "system-client-off")
    text = await said(page, VIEW_TEXT, "qBittorrent")
    # THE CLIENT'S OWN ROW: « désactivé » is also the word of a scheduler that is off, so the whole page would pass.
    row = text.split("qBittorrent", 1)[1][:60] if "qBittorrent" in text else ""
    journal.check(f"{width}: Système says « {system['disabled']} » of the client that is off", system["disabled"] in row, row)
    journal.check(f"{width}: and never « {system['unknownNever']} » for it", system["unknownNever"] not in row, row)
    await frame(system["dependencies"])
    await shoot_as(page, f"system-client-off-{width}")
    await go(page, journal, "media-cross-seed-client-off")
    text = await said(page, SCREEN_TEXT, torrents["clientOff"])
    journal.check(f"{width}: the media sheet says « {torrents['clientOff']} »", torrents["clientOff"] in text, text[:300])
    await frame(torrents["clientOff"])
    await shoot_as(page, f"sheet-client-off-{width}")
    await go(page, journal, "trackers-no-client")
    text = await said(page, VIEW_TEXT, trackers["noClient"])
    journal.check(f"{width}: the Trackers tab says why a tracker with no client is off", trackers["noClient"] in text, text[:400])
    journal.check(f"{width}: and its legend says « {trackers['legendNoClient']} »", trackers["legendNoClient"] in text, text[:400])
    await frame(trackers["noClient"])
    await shoot_as(page, f"trackers-no-client-{width}")


async def window_shot(window, name):
    """Writes the window as it stands, when a folder is named: the capture is of what the reading framed."""
    if SHOTS_ASKED:
        await window.screenshot(path=str(pathlib.Path(SHOTS_ASKED) / f"{name}.png"))


async def read_role(page, journal):
    """Holds the new role's page: a right says the roles that hold it by default, never « tous les rôles »."""
    await go(page, journal, "accounts-role-create")
    holders = WORDS["access"]["holders"]["library"]["read"]
    text = await said(page, SCREEN_TEXT, holders)
    journal.check(f"the right to read the library says « {holders} »", holders in text, text[:400])
    await shoot(page, "role-create-390")


async def read_paused(page, journal):
    """Holds the pause act of a paused follow: « Reprendre » on its row and in its panel, the verb unchanged."""
    acquisition, follow = SCREENS["acquisition"], PANELS["follow"]
    await go(page, journal, "acq-follows-paused")
    await page.wait_for_timeout(SETTLED)
    rows = await page.evaluate(PAUSE_ACTIONS)
    paused = [one for one in rows if one["paused"]]
    journal.check("« En pause » folds follows, and other follows are listed", 0 < len(paused) < len(rows), str(rows))
    journal.check(f"a paused follow's row says « {acquisition['swipeResume']} »",
                  len(paused) > 0 and all(one["words"] == acquisition["swipeResume"] for one in paused), str(paused))
    active = {acquisition["swipePause"], acquisition["swipeStopSearching"]}
    journal.check(f"an active follow's row keeps {sorted(active)}",
                  all(one["words"] in active for one in rows if not one["paused"]), str(rows))
    if not paused:
        return
    resumes = {follow["resumeSeries"], follow["resumeSearchingFilm"]}
    for one in paused:
        await page.evaluate("(title)=>window.__panel.produce('media', title)", one["title"])
        await page.wait_for_selector('#sheet[data-open] [data-part="sheet/action"][data-pause]', timeout=ARRIVES)
        label = await page.evaluate("()=>document.querySelector('#sheet[data-open] [data-part=\"sheet/action\"][data-pause]')?.textContent.trim() ?? null")
        journal.check(f"the panel of « {one['title']} » says {sorted(resumes)}, never a pause", label in resumes, str(label))
        await shoot(page, f"panel-paused-{one['kind']}-390")
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(SETTLED)


async def read_desktop(browser, journal, errors):
    """Holds the two desktop readings at 1440: the cast whole on the page, the identifier box on the field's edges."""
    context, page = await open_desktop(browser)
    page.on("pageerror", lambda error: errors.append(str(error)))
    await go(page, journal, "mediasheet-long-cast")
    await page.wait_for_selector('[data-part="screen"][data-open] [data-part="cast"]', timeout=ARRIVES)
    await page.locator('[data-part="screen"][data-open] [data-part="cast"]').evaluate("(node)=>node.scrollIntoView({block:'center'})")
    await page.wait_for_timeout(SETTLED)
    cast = await page.evaluate(CAST)
    journal.check(f"1440: the sheet draws a cast of {LONG_CAST}", cast is not None and cast["members"] == LONG_CAST, str(cast))
    if cast is not None:
        journal.check("1440: the cast runs past its box nowhere, and no member stands outside it",
                      cast["past"] <= SAME_EDGE and cast["outside"] == 0, str(cast))
        journal.check("1440: it takes more than one row", cast["rows"] > 1, str(cast))
    if SHOTS_ASKED:
        await page.screenshot(path=str(pathlib.Path(SHOTS_ASKED) / "desktop-cast-1440.png"))
    await go(page, journal, "acq-add-empty")
    await page.wait_for_selector('[data-part="screen"][data-open] [data-part="add/by-id"]', timeout=ARRIVES)
    box = await page.evaluate(BY_IDENTIFIER)
    journal.check("1440: the « by identifier » box shares both edges with the search field",
                  box is not None and abs(box["left"]) <= SAME_EDGE and abs(box["right"]) <= SAME_EDGE, str(box))
    if SHOTS_ASKED:
        await page.screenshot(path=str(pathlib.Path(SHOTS_ASKED) / "desktop-add-by-identifier-1440.png"))
    await read_off(page, journal, 1440, window_shot)
    await context.close()
    # THE PHONE KEEPS ITS SWIPE: at 390 the cast is one row that scrolls, as it was.
    context, page = await open_page(browser)
    await go(page, journal, "mediasheet-long-cast")
    await page.wait_for_selector('[data-part="screen"][data-open] [data-part="cast"]', timeout=ARRIVES)
    cast = await page.evaluate(CAST)
    journal.check("390: the cast is still one row, which scrolls",
                  cast is not None and cast["rows"] == 1 and cast["past"] > SAME_EDGE, str(cast))
    await context.close()


async def main():
    journal = Journal("R786 — the rehearsal's second reading: one fact, said in one way on every screen")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        context, page = await open_page(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        for reading in (read_catalogue, read_quality, read_incomplete, read_detection, read_no_source, read_client,
                        read_system, read_role, read_paused):
            await reading(page, journal)
        await read_off(page, journal, 390, window_shot)
        await context.close()
        await read_desktop(browser, journal, errors)
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
