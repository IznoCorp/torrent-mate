"""R-C1-a — the save bar is the frame's, and leaving with a change waiting asks, three ways out.

The operator, 2026-09-29 (ruling C1): « On parle de toutes les pages de réglages ?
Si oui alors oui. Si on veux quitter réglages un message de confirmation s'affiche,
avec enregistrer, abandonné les modif, ou fermer rester sur réglages »; on
Trackers: « Oui ». `docs/reference/operator-method.md` § 3, Rd Q4.

The bar (`settings-save-bar-frame`):
1. cold Réglages, nothing waiting: no bar; one edit filed: the bar, inside the
   frame, above the tab bar — on the rubric list, in a rubric, and on Trackers
   once a finger turns a tracker's switch, and on Système once « Valider » files
   the edit of « Tunnels en parallèle › Régler » (RE-AIMED OUT LOUD, below); never
   over another page (Médiathèque, Acquisition) with the same edit waiting;
2. the named states `settings-save-bar-frame` and `settings-leave-confirm` exist
   and draw what they name.

Leaving (`settings-leave-confirm`), from Réglages with an edit waiting:
3. each way of leaving asks, and the page stays drawn under the confirmation —
   the bar, the menu, the account sheet's link, and Retour; the drawn Retour of a
   rubric, which stays on Réglages, does not;
4. its three choices are « Enregistrer », « Abandonner les modifications »,
   « Rester sur Réglages » — « Rester sur Trackers » on Trackers;
5. « Rester » closes it: Réglages, the edit still waiting; and Retour after it
   asks again;
6. « Abandonner les modifications » drops the edits and leaves — Retour lands
   where it would have; nothing was written;
7. « Enregistrer » writes the file, then leaves — from Réglages by the menu, and
   from Trackers by the bar.

RE-AIMED OUT LOUD (row 542 E9, the orchestrator's agreement of 2026-12-22): this rule
used to say « never over Système ». Système's « Tunnels en parallèle › Régler » files an
edit of `pipeline.json5` exactly as Trackers' switches file theirs, and the panel says
« Rien n'est écrit tant que la barre du bas n'est pas utilisée » — on a page with no bar
the edit waited, unannounced, until Réglages was opened. C1's intent is the bar wherever a
settings edit is made, so Système now holds it, the way Trackers does: hold 1 keeps
« never over Médiathèque, Acquisition » and gains Système (the bar once « Valider » files the
edit), and hold 4 gains Système (leaving it asks, its third choice « Rester sur Système »).
Each is written out below, not recomputed from a list.

Red on `main` (`4f6704ccd`): the two named states do not exist, and every way of
leaving leaves at once, the edit left waiting where no bar shows it.

The reader's corrections (N-bis, 2026-09-30), red on `18fb39365`:
8. while the bar shows, nothing sits under it: scrolled to the bottom of
   Réglages › « Ce qu'on va chercher » and of Trackers › Torrents, the last
   control's centre hit-tests to itself;
9. « Rester » also closes the layer one was leaving from — the menu, the account
   sheet: back on the page, bare (« fermer, rester sur réglages »);
10. the confirmation opened over the menu or the account sheet paints its scrim
    over that layer too, as over any page;
11. « Enregistrer » is the filled primary, « Abandonner les modifications » the
    danger OUTLINE — a transparent ground, the danger's colour;
12. B-608 — Réglages' search filters as one types, the field keeping its focus
    and its word; B-610 — and the browser's own cancel cross is not drawn beside
    ours;
13. B-609 — on a screen (a media sheet opened from a torrent's poster), the tab
    bar drawn over it takes a finger;
14. in « Ce qu'on va chercher », at phone width, a setting's key stays inside its
    own column: it wraps rather than run under its value.

The rehearsal of 2026-12-27:
15. « Rester » after Retour leaves Réglages where it was scrolled, and leaving at
    last gives the page under it back where IT was left.
"""
import asyncio
import json
import pathlib

from common import ACTED, PAGE_PATHS, PANEL_IN, PHONE, PROTOTYPE, SETTLED, Journal, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

from chrome_pixels import average_colour

ROOT = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((ROOT / "i18n/fr.json").read_text(encoding="utf-8"))
# Read with a default, so the rule runs to its end on a build that has no such
# words — its red is then every hold, never a KeyError.
SETTINGS_WORDS = {key: WORDS["screens"]["settings"].get(key, f"<{key}>") for key in (
    "leaveHeading", "leaveSave", "leaveAbandon", "leaveStay")}
PAGE_NAMES = WORDS["navigation"]["pages"]
# The setting every walk files: a threshold of Réglages' own « acquisition » rubric.
EDITED = "thresholds:thresholds.min_free_space_staging_gb"
# The bound « Tunnels en parallèle » of Système's levers: its file and its key.
BOUND_EDIT = "pipeline:pipeline.tunnels.max_parallel"
# A tracker of the seeded roster: a finger on its switch files a pending edit.
SWITCHED = "v3x.club"
# Where the library and Réglages are left scrolled: two offsets apart, so neither can be taken for the other.
LIBRARY_OFFSET = 420
SCREEN_PORT = '[data-part="screen"][data-open] [data-part="viewport"]'
SETTINGS_OFFSET = 150
SCREEN_OFFSET = 90

WHERE = """() => ({
  page: window.state?.page ?? null,
  path: decodeURIComponent(location.pathname),
  waiting: window.SETTINGS_STATE?.modifs.size ?? null,
  bar: (() => {
    const bar = document.querySelector('#savebar');
    if (!bar) return null;
    const box = bar.getBoundingClientRect();
    const device = document.querySelector('#device').getBoundingClientRect();
    const tabs = document.querySelector('[data-part="shell/tab-bar"]')?.getBoundingClientRect();
    return {inside: box.bottom <= device.bottom + 1 && box.top >= device.top && box.width > 0,
            aboveTabs: tabs ? box.bottom <= tabs.top + 1 : true,
            inView: !!bar.closest('#view')};
  })(),
  dialog: (() => {
    const dialog = document.querySelector('#dlg[data-open]');
    if (!dialog) return null;
    return {heading: dialog.querySelector('h2')?.textContent.trim() ?? '',
            text: dialog.textContent,
            buttons: [...dialog.querySelectorAll('[data-part="dialog/button"]')].map(b => b.textContent.trim())};
  })(),
  written: (window.__mocks?.answered() || []).filter(call => call.operationId === 'updateConfigurationFile').length,
  layers: [...document.querySelectorAll('#drawer[data-open], #sheet[data-open]')].map(layer => layer.id),
})"""

# WHAT IS PAINTED over a layer the confirmation opened above — the layer's `inert`
# lifted for the one reading, since `inert` takes it out of the hit test and a
# plain reading would answer the scrim whatever the ranks said. The point is the
# layer's own, clear of the dialog's box.
SCRIM_OVER = """(selector)=>{
  const layer = document.querySelector(selector);
  const dialog = document.querySelector('#dlg[data-open]');
  if (!layer || !dialog) return 'no layer or no dialog';
  const box = layer.getBoundingClientRect();
  const x = box.left + 24;
  const y = selector === '#drawer' ? box.top + 24 : box.bottom - 24;
  const was = layer.hasAttribute('inert');
  layer.removeAttribute('inert');
  const hit = document.elementFromPoint(x, y);
  if (was) layer.setAttribute('inert', '');
  return hit ? (hit.closest('#scrim') ? 'scrim' : hit.closest(selector) ? selector
                : hit.closest('#dlg') ? 'dialog' : hit.tagName) : null;
}"""

# THE CONFIRMATION'S TWO ACTS, as painted: the save's ground against the save
# bar's own filled primary, the drop's ground and colour against the danger's.
TONES = """(words)=>{
  const button = (text) => [...document.querySelectorAll('#dlg[data-open] [data-part="dialog/button"]')]
    .find(b => b.textContent.trim() === text);
  const save = button(words.save), drop = button(words.drop);
  const primary = document.querySelector('#savebar [data-save]');
  if (!save || !drop || !primary) return {absent: true};
  const probe = document.createElement('span');
  probe.style.color = 'var(--color-danger)';
  document.body.append(probe);
  const danger = getComputedStyle(probe).color;
  probe.remove();
  const style = (node) => getComputedStyle(node);
  return {
    saveFilled: style(save).backgroundColor === style(primary).backgroundColor,
    dropOutline: style(drop).backgroundColor === 'rgba(0, 0, 0, 0)' && style(drop).color === danger
      && style(drop).borderTopWidth !== '0px',
    save: style(save).backgroundColor, drop: [style(drop).backgroundColor, style(drop).color], danger,
  };
}"""

# THE LAST CONTROL OF THE PAGE, scrolled to the bottom: whether a finger at its
# centre reaches it. Read two frames after the scroll, once the port has landed.
LAST_CONTROL = """()=>new Promise((resolve) => {
  const port = document.querySelector('#port');
  port.scrollTop = port.scrollHeight;
  requestAnimationFrame(() => requestAnimationFrame(() => {
    const controls = [...document.querySelectorAll(
      '#view button, #view [role="switch"], #view input, #view a[href], #view [tabindex="0"], #view [data-panel]')]
      // A swipe row's own act lies UNDER its card until the card is swiped: no finger meets it at rest.
      .filter(node => !node.closest('[data-part="swipe/action"]'))
      .filter(node => { const box = node.getBoundingClientRect(); return box.width > 0 && box.height > 0; });
    if (!controls.length) { resolve({absent: true}); return; }
    const last = controls.reduce((a, b) =>
      b.getBoundingClientRect().bottom >= a.getBoundingClientRect().bottom ? b : a);
    const box = last.getBoundingClientRect();
    const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
    // AND THE CONTENT'S OWN BOTTOM EDGE: a card whose centre is reached may still
    // have its last lines under the bar.
    const drawn = [...document.querySelectorAll('#view *')]
      .filter(node => !node.closest('[data-part="swipe/action"]'))
      .map(node => node.getBoundingClientRect()).filter(box => box.width > 0 && box.height > 0);
    const contentBottom = Math.max(...drawn.map(box => box.bottom));
    const bar = document.querySelector('#savebar');
    const barTop = bar ? bar.getBoundingClientRect().top : null;
    resolve({reached: hit === last || last.contains(hit), bar: !!bar,
             clear: barTop !== null && contentBottom <= barTop + 1,
             contentBottom: Math.round(contentBottom), barTop: barTop === null ? null : Math.round(barTop),
             last: last.outerHTML.slice(0, 100), hit: hit ? hit.outerHTML.slice(0, 100) : null});
  }));
})"""


def stay_words(page):
    """The third choice's words, for the page being left."""
    return SETTINGS_WORDS["leaveStay"].replace("{{page}}", PAGE_NAMES[page])


def three_choices(page):
    """The three choices, in their order."""
    return [SETTINGS_WORDS["leaveSave"], SETTINGS_WORDS["leaveAbandon"], stay_words(page)]


async def open_at(browser, page_id):
    """A fresh phone context, cold at a page's address, past the startup screen."""
    context = await browser.new_context(**PHONE)
    page = await context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    await page.goto(PROTOTYPE + PAGE_PATHS[page_id].lstrip("/"), wait_until="load")
    await page.evaluate("()=>window.__loadingDone?.()")
    await page.evaluate("()=>document.querySelector('#toastx')?.click()")
    await page.wait_for_timeout(SETTLED)
    return context, page, errors


async def file_an_edit(page):
    """Files one pending edit of Réglages, as its field would."""
    await page.evaluate("""(identifier)=>{
      const setting = window.__queries.getQueryData(['/api/v1/config/schema']).flatMap(t => t.settings)
        .find(s => window.settingId(s) === identifier);
      window.__changeSetting(identifier, Number(setting.raw) + 7);}""", EDITED)
    await page.wait_for_timeout(ACTED)


async def tap(page, selector, wait=ACTED):
    """A finger on the first element a selector names; False when there is none."""
    target = page.locator(selector)
    if not await target.count():
        return False
    await target.first.tap()
    await page.wait_for_timeout(wait)
    return True


async def choose(page, words):
    """A finger on the confirmation's choice that says `words` — none when it is not up."""
    choice = page.locator('#dlg[data-open] [data-part="dialog/button"]', has_text=words)
    if not await choice.count():
        return
    await choice.first.tap()
    await page.wait_for_timeout(ACTED * 2)


async def where(page):
    """Where the interface is, and what it shows."""
    return await page.evaluate(WHERE)


def asked(seen, page_id):
    """Whether the confirmation is up over `page_id`, with its three choices."""
    return (seen["dialog"] is not None and seen["page"] == page_id
            and seen["dialog"]["heading"] == SETTINGS_WORDS["leaveHeading"]
            and seen["dialog"]["buttons"] == three_choices(page_id))


async def hold_the_bar(browser, journal):
    """Holds 1–2: the bar is the frame's, on the pages that hold edits only."""
    context, page, errors = await open_at(browser, "cfg")
    at_rest = await where(page)
    await file_an_edit(page)
    listed = await where(page)
    entered = await tap(page, '#view [data-topic="acquisition"]')
    rubric = await where(page)
    journal.check("R-C1-a 1: cold Réglages, nothing waiting — no bar",
                  at_rest["page"] == "cfg" and at_rest["bar"] is None, repr(at_rest))
    journal.check("R-C1-a 1: one edit filed — the bar, inside the frame, above the tab bar, on the rubric list",
                  listed["bar"] is not None and listed["bar"]["inside"] and listed["bar"]["aboveTabs"]
                  and not listed["bar"]["inView"], repr(listed))
    journal.check("R-C1-a 1: and in a rubric, entered by a finger",
                  entered and rubric["bar"] is not None and rubric["waiting"] == 1, f"{entered} {rubric!r}")
    # RE-AIMED OUT LOUD (row 542 E9, 2026-12-22): « sys » left this list — Système holds the bar,
    # hold_system_holds_edits below. The two pages named here are the ones that file no settings edit.
    for other in ("lib", "acq"):
        await page.evaluate("(p)=>{window.__store.write({page: p}); window.__store.touch();}", other)
        await page.wait_for_timeout(ACTED)
        away = await where(page)
        journal.check(f"R-C1-a 1: never over « {PAGE_NAMES[other]} », the edit still waiting",
                      away["page"] == other and away["bar"] is None and away["waiting"] == 1, repr(away))
    journal.check("R-C1-a 1: no JS error on the bar's walk", not errors, str(errors))
    await context.close()

    context, page, errors = await open_at(browser, "trackers")
    await tap(page, '[data-trackers-tab="trackers"]')
    switched = await tap(page, f'#view [data-tracker-switch="{SWITCHED}"]')
    trackers = await where(page)
    journal.check("R-C1-a 1: on Trackers, a finger on a tracker's switch raises the frame's bar",
                  switched and trackers["page"] == "trackers" and trackers["bar"] is not None
                  and not trackers["bar"]["inView"], f"{switched} {trackers!r}")
    await context.close()

    context, page, errors = await open_at(browser, "cfg")
    for state in ("settings-save-bar-frame", "settings-leave-confirm"):
        answer = await page.evaluate(
            "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
        await page.wait_for_timeout(PANEL_IN)
        seen = await where(page)
        if state == "settings-save-bar-frame":
            journal.check(f"R-C1-a 2: `{state}` draws the frame's bar over Réglages",
                          answer is None and seen["bar"] is not None and seen["dialog"] is None, answer or repr(seen))
        else:
            journal.check(f"R-C1-a 2: `{state}` draws the three-choice confirmation over Réglages",
                          answer is None and asked(seen, "cfg"), answer or repr(seen))
            tones = await page.evaluate(TONES, {"save": SETTINGS_WORDS["leaveSave"],
                                                "drop": SETTINGS_WORDS["leaveAbandon"]})
            journal.check("R-C1-a 11: « Enregistrer » is the filled primary, « Abandonner les modifications » "
                          "the danger outline", tones.get("saveFilled") and tones.get("dropOutline"), repr(tones))
    await context.close()


async def hold_system_holds_edits(browser, journal):
    """Holds 1 and 4, RE-AIMED OUT LOUD (row 542 E9): Système raises the bar and asks before it is left.

    The edit is the one « Tunnels en parallèle › Régler » files with « Valider ».
    """
    context, page, errors = await open_at(browser, "sys")
    at_rest = await where(page)
    journal.check("R-C1-a 1 (re-aimed): cold Système, nothing waiting — no bar",
                  at_rest["page"] == "sys" and at_rest["bar"] is None, repr(at_rest))
    # THE EDIT IS FILED AS « VALIDER » FILES IT — into the pending table, under the bound's own address.
    # The mock settings seed carries no `pipeline.tunnels.max_parallel` (it is not one of the seeded
    # topics' keys), so the « Régler » row is « pas encore réglable » here and no finger can reach the
    # field: the table is written where the field's commit writes it.
    await page.evaluate("""(identifier)=>{
      window.SETTINGS_STATE.modifs.set(identifier, 3);
      window.__store.touch();}""", BOUND_EDIT)
    await page.wait_for_timeout(ACTED)
    filed = await where(page)
    journal.check("R-C1-a 1 (re-aimed): on Système, « Valider » on « Tunnels en parallèle › Régler » "
                  "raises the frame's bar, inside the frame, above the tab bar",
                  filed["page"] == "sys" and filed["waiting"] == 1
                  and filed["bar"] is not None and filed["bar"]["inside"] and filed["bar"]["aboveTabs"]
                  and not filed["bar"]["inView"], repr(filed))

    await tap(page, '[data-part="shell/tab-bar"] [data-page="lib"]', PANEL_IN)
    seen = await where(page)
    journal.check("R-C1-a 4 (re-aimed): leaving Système with the edit waiting asks, Système still drawn, "
                  "the third choice « Rester sur Système »",
                  asked(seen, "sys") and seen["dialog"]["buttons"][2] == stay_words("sys")
                  and "Système" in seen["dialog"]["buttons"][2], repr(seen))
    await choose(page, stay_words("sys"))
    stayed = await where(page)
    journal.check("R-C1-a 5 (re-aimed): « Rester sur Système »: Système, the edit still waiting, the bar still up",
                  stayed["page"] == "sys" and stayed["dialog"] is None and stayed["waiting"] == 1
                  and stayed["bar"] is not None, repr(stayed))
    journal.check("R-C1-a: no JS error on Système's walk", not errors, str(errors))
    await context.close()


async def hold_nothing_under_the_bar(browser, journal):
    """Hold 8: scrolled to the bottom with the bar up, the page's last control takes a finger."""
    context, page, errors = await open_at(browser, "cfg")
    await file_an_edit(page)
    await tap(page, '#view [data-topic="acquisition"]')
    rubric = await page.evaluate(LAST_CONTROL)
    journal.check("R-C1-a 8: Réglages › « Ce qu'on va chercher », at the bottom under the bar — "
                  "the last control's centre is the control, the content ends above the bar",
                  rubric.get("bar") and rubric.get("reached") and rubric.get("clear"), repr(rubric))
    await context.close()

    context, page, errors = await open_at(browser, "trackers")
    await tap(page, '[data-trackers-tab="trackers"]')
    await tap(page, f'#view [data-tracker-switch="{SWITCHED}"]')
    await tap(page, '[data-trackers-tab="torrents"]', PANEL_IN)
    torrents = await page.evaluate(LAST_CONTROL)
    journal.check("R-C1-a 8: Trackers › Torrents, at the bottom under the bar — the last control's centre "
                  "is the control, the content ends above the bar",
                  torrents.get("bar") and torrents.get("reached") and torrents.get("clear"), repr(torrents))
    journal.check("R-C1-a: no JS error on the bottom's walk", not errors, str(errors))
    await context.close()


async def hold_search_as_one_types(browser, journal):
    """Hold 12 (B-608): typing in Réglages' search filters, word by word."""
    context, page, errors = await open_at(browser, "cfg")
    field = page.locator("#qsettings")
    await field.tap()
    await field.press_sequentially("port", delay=60)
    await page.wait_for_timeout(ACTED)
    typed = await page.evaluate("""()=>({
      rubrics: document.querySelectorAll('#view [data-topic]').length,
      rows: [...document.querySelectorAll('#view [data-part="setting/label"]')].map(n => n.textContent.toLowerCase()),
      focused: document.activeElement?.id ?? null,
      value: document.querySelector('#qsettings')?.value ?? null,
    })""")
    journal.check("R-C1-a 12 (B-608): typing « port » filters Réglages — no rubric left, only matching rows, "
                  "the field still focused with its word",
                  typed["rubrics"] == 0 and typed["rows"] and all("port" in row for row in typed["rows"])
                  and typed["focused"] == "qsettings" and typed["value"] == "port", repr(typed)[:400])
    # THE BROWSER'S CROSS IS READ IN PIXELS: `getComputedStyle` does not answer
    # for `::-webkit-search-cancel-button`, it answers the field's own
    # `appearance`. The field is captured as drawn, then with the cross hidden by
    # force — the same pixels when there was no cross to hide.
    await page.evaluate("()=>document.activeElement?.blur()")
    box = await page.locator("#qsettings").bounding_box()
    drawn = average_colour(await page.screenshot(clip=box))
    await page.add_style_tag(content="#qsettings::-webkit-search-cancel-button{appearance:none}")
    await page.wait_for_timeout(100)
    hidden = average_colour(await page.screenshot(clip=box))
    journal.check("R-C1-a 12 (B-610): the browser draws no cross of its own in the filled field — ours is the one",
                  all(abs(a - b) < 0.1 for a, b in zip(drawn, hidden)), f"drawn {drawn} · forced {hidden}")
    await field.focus()
    await page.keyboard.press("End")
    for _ in range(4):
        await page.keyboard.press("Backspace")
    await page.wait_for_timeout(ACTED)
    emptied = await page.evaluate("()=>document.querySelectorAll('#view [data-topic]').length")
    journal.check("R-C1-a 12 (B-608): erasing the word gives the rubrics back", emptied > 0, str(emptied))
    journal.check("R-C1-a: no JS error on the search", not errors, str(errors))
    await context.close()


async def hold_tab_bar_over_a_screen(browser, journal):
    """Hold 13 (B-609): the tab bar drawn over a screen takes a finger."""
    context, page, errors = await open_at(browser, "trackers")
    await tap(page, '[data-trackers-tab="torrents"]', PANEL_IN)
    opened = await tap(page, '#view [data-part="card/poster"]', PANEL_IN)
    # A SCREEN STILL ARRIVING IS NOT READ, as `responsive.py` does: pushing the
    # media sheet is a view transition, and while it runs its overlay takes
    # every hit test — `html` answered at the tab's centre on a slow runner. A
    # finger lands after the crossing, and so does this reading.
    await page.wait_for_function("()=>!document.documentElement.matches(':active-view-transition')")
    reach = await page.evaluate("""()=>{
      const screen = document.querySelector('[data-part="screen"][data-open]');
      const tab = document.querySelector('[data-part="shell/tab-bar"] [data-page="acq"]');
      if (!screen || !tab) return {screen: !!screen, tab: !!tab};
      const box = tab.getBoundingClientRect();
      const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
      return {screen: true, reached: hit === tab || tab.contains(hit),
              hit: hit ? hit.outerHTML.slice(0, 100) : null};
    }""")
    journal.check("R-C1-a 13 (B-609): a torrent's poster opens its media sheet, and the tab bar over it "
                  "is what a finger meets", opened and reach.get("screen") and reach.get("reached"), repr(reach))
    # A FINGER AT THE TAB'S CENTRE, never Playwright's own tap: that one waits for
    # the element to take the event, and a bar out of the hit test is a timeout
    # rather than the red this hold reads.
    box = await page.locator('[data-part="shell/tab-bar"] [data-page="acq"]').bounding_box()
    await page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    await page.wait_for_timeout(PANEL_IN)
    landed = await where(page)
    screen_left = await page.evaluate("()=>!document.querySelector('[data-part=\"screen\"][data-open]')")
    journal.check("R-C1-a 13 (B-609): and the tap lands on Acquisition, the sheet closed",
                  landed["page"] == "acq" and screen_left, f"{landed!r} screen gone {screen_left}")
    journal.check("R-C1-a: no JS error on the screen's walk", not errors, str(errors))
    await context.close()


async def hold_each_way_asks(browser, journal):
    """Holds 3–6: every way of leaving Réglages asks; « Rester » and « Abandonner » do what they say."""
    context, page, errors = await open_at(browser, "cfg")
    await file_an_edit(page)
    ways = (
        ("the bar", ['[data-part="shell/tab-bar"] [data-page="lib"]']),
        ("the menu", ['[data-part="shell/header"] [data-drawer]', '#drawer [data-navgo="sys"]']),
        ("the account sheet's link", ['[data-account]', '#sheet [data-go="profile"]']),
    )
    for name, taps in ways:
        walked = [await tap(page, selector, PANEL_IN) for selector in taps]
        seen = await where(page)
        journal.check(f"R-C1-a 3: leaving Réglages by {name} asks, Réglages still drawn",
                      all(walked) and asked(seen, "cfg"), f"taps {walked} · {seen!r}")
        if len(taps) > 1:
            covered = await page.evaluate(SCRIM_OVER, "#drawer" if "drawer" in taps[0] else "#sheet")
            journal.check(f"R-C1-a 10: the confirmation over {name} paints its scrim over it",
                          covered == "scrim", repr(covered))
        if seen["dialog"] is not None:
            await choose(page, stay_words("cfg"))
        stayed = await where(page)
        journal.check(f"R-C1-a 5+9: « {stay_words('cfg')} » after {name}: Réglages, bare, the edit still waiting",
                      stayed["page"] == "cfg" and stayed["dialog"] is None and stayed["waiting"] == 1
                      and stayed["bar"] is not None and not stayed["layers"], repr(stayed))
        # So the walk reaches its next way when this hold is red.
        if stayed["layers"]:
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(ACTED)

    await page.go_back()
    await page.wait_for_timeout(ACTED)
    back = await where(page)
    journal.check("R-C1-a 3: Retour from Réglages asks, Réglages still drawn at its address",
                  asked(back, "cfg") and back["path"] == PAGE_PATHS["cfg"], repr(back))
    if back["dialog"] is not None:
        await choose(page, stay_words("cfg"))
    stayed = await where(page)
    await page.go_back()
    await page.wait_for_timeout(ACTED)
    again = await where(page)
    journal.check("R-C1-a 5: Retour after « Rester » still works — it asks again",
                  stayed["page"] == "cfg" and stayed["dialog"] is None and asked(again, "cfg"),
                  f"{stayed!r} → {again!r}")
    if again["dialog"] is not None:
        await choose(page, SETTINGS_WORDS["leaveAbandon"])
    dropped = await where(page)
    journal.check("R-C1-a 6: « Abandonner les modifications » on Retour: the edits dropped, nothing written, "
                  "and the Retour lands on Acquisition",
                  dropped["page"] == "acq" and dropped["path"] == PAGE_PATHS["acq"] and dropped["waiting"] == 0
                  and dropped["written"] == 0 and dropped["dialog"] is None, repr(dropped))
    journal.check("R-C1-a: no JS error on Réglages' walk", not errors, str(errors))
    await context.close()

    # THE DRAWN RETOUR OF A RUBRIC stays on Réglages: it is no leave, and does not ask.
    context, page, errors = await open_at(browser, "cfg")
    await file_an_edit(page)
    await tap(page, '#view [data-topic="acquisition"]')
    drawn = await tap(page, '#view [data-part="screen/back"]')
    seen = await where(page)
    journal.check("R-C1-a 3: the drawn Retour of a rubric gives back the rubric list and does not ask",
                  drawn and seen["page"] == "cfg" and seen["dialog"] is None and seen["waiting"] == 1, repr(seen))
    await context.close()

    # « ABANDONNER » BY THE BAR lands where the tap led.
    context, page, errors = await open_at(browser, "cfg")
    await file_an_edit(page)
    await tap(page, '[data-part="shell/tab-bar"] [data-page="lib"]')
    await choose(page, SETTINGS_WORDS["leaveAbandon"])
    left = await where(page)
    journal.check("R-C1-a 6: « Abandonner les modifications » by the bar lands on Médiathèque, nothing written",
                  left["page"] == "lib" and left["waiting"] == 0 and left["written"] == 0
                  and left["bar"] is None and left["dialog"] is None, repr(left))
    await context.close()


async def port_at(page, to=None, port="#port"):
    """A viewport's scroll offset, moved first when `to` says where; the browser clamps it to its end."""
    offset = await page.evaluate("""([to, port])=>{const viewport = document.querySelector(port);
      if (viewport === null) return -1;
      if (to !== null) viewport.scrollTop = to;
      return Math.round(viewport.scrollTop);}""", [to, port])
    await page.wait_for_timeout(ACTED)
    return offset


async def hold_the_place_is_kept(browser, journal):
    """Hold 15: « Rester » gives the page back where it was scrolled, and leaving gives the page under it where it was."""
    context, page, errors = await open_at(browser, "lib")
    library = await port_at(page, LIBRARY_OFFSET)
    await tap(page, '[data-part="shell/header"] [data-drawer]', PANEL_IN)
    await tap(page, '#drawer [data-navgo="cfg"]', PANEL_IN)
    await file_an_edit(page)
    settings = await port_at(page, SETTINGS_OFFSET)
    for turn in ("the first Retour", "the second"):
        await page.go_back()
        await page.wait_for_timeout(PANEL_IN)
        seen = await where(page)
        under = await port_at(page)
        await choose(page, stay_words("cfg"))
        await page.wait_for_timeout(PANEL_IN)
        stayed = await port_at(page)
        journal.check(f"R-C1-a 15: {turn}, then « Rester »: Réglages where it was scrolled, under the question and after",
                      settings > 40 and asked(seen, "cfg") and under == settings and stayed == settings,
                      f"left {settings} · under {under} · after {stayed} · {seen!r}")
    await page.go_back()
    await page.wait_for_timeout(PANEL_IN)
    await choose(page, SETTINGS_WORDS["leaveAbandon"])
    await page.wait_for_timeout(PANEL_IN)
    landed = await where(page)
    back = await port_at(page)
    journal.check("R-C1-a 15: and « Abandonner les modifications » gives the library back where it was left",
                  library > 100 and landed["page"] == "lib" and back == library, f"left {library} · back {back} · {landed!r}")
    # A SCREEN WITH A CHANGE UNSAVED, over the page: the same question, the same two places.
    await context.close()
    context, page, more = await open_at(browser, "cfg")
    errors += more
    under = await port_at(page, SETTINGS_OFFSET)
    await page.evaluate("()=>document.querySelector('#view [data-ranking-editor]').click()")
    await page.wait_for_timeout(PANEL_IN)
    await page.locator('[data-part="ranking/weight"]').first.fill("77")
    ranking = await port_at(page, SCREEN_OFFSET, SCREEN_PORT)
    await page.go_back()
    await page.wait_for_timeout(PANEL_IN)
    question = await where(page)
    await page.locator('#dlg[data-open] [data-part="dialog/button"]').nth(2).tap()
    await page.wait_for_timeout(PANEL_IN)
    stayed = await port_at(page, None, SCREEN_PORT)
    typed = await page.locator('[data-part="ranking/weight"]').first.input_value()
    journal.check("R-C1-a 15: « Rester » on the ranking: the screen where it was scrolled, its change kept",
                  ranking > 40 and question["dialog"] is not None and stayed == ranking and typed == "77",
                  f"left {ranking} · after {stayed} · typed {typed!r}")
    await page.go_back()
    await page.wait_for_timeout(PANEL_IN)
    await choose(page, SETTINGS_WORDS["leaveAbandon"])
    await page.wait_for_timeout(PANEL_IN)
    back = await port_at(page)
    journal.check("R-C1-a 15: and leaving it at last gives Réglages back where it was left",
                  under > 100 and back == under, f"left {under} · back {back}")
    journal.check("R-C1-a: no JS error on the places' walk", not errors, str(errors))
    await context.close()


async def hold_save(browser, journal):
    """Hold 7: « Enregistrer » writes, then leaves — Réglages by the menu, Trackers by the bar."""
    context, page, errors = await open_at(browser, "cfg")
    await file_an_edit(page)
    await tap(page, '[data-part="shell/header"] [data-drawer]', PANEL_IN)
    await tap(page, '#drawer [data-navgo="sys"]', PANEL_IN)
    await choose(page, SETTINGS_WORDS["leaveSave"])
    saved = await where(page)
    journal.check("R-C1-a 7: « Enregistrer » by the menu writes the file, then lands on Système",
                  saved["page"] == "sys" and saved["written"] == 1 and saved["waiting"] == 0
                  and saved["dialog"] is None, repr(saved))
    await page.go_back()
    await page.wait_for_timeout(ACTED)
    back = await where(page)
    journal.check("R-C1-a 7: and Retour from Système gives Réglages back, nothing left to ask",
                  back["page"] == "cfg" and back["dialog"] is None, repr(back))
    journal.check("R-C1-a: no JS error on the save by the menu", not errors, str(errors))
    await context.close()

    context, page, errors = await open_at(browser, "trackers")
    await tap(page, '[data-trackers-tab="trackers"]')
    await tap(page, f'#view [data-tracker-switch="{SWITCHED}"]')
    await tap(page, '[data-part="shell/tab-bar"] [data-page="acq"]')
    seen = await where(page)
    journal.check("R-C1-a 4: leaving Trackers by the bar asks, its third choice « Rester sur Trackers »",
                  asked(seen, "trackers"), repr(seen))
    if seen["dialog"] is not None:
        await choose(page, SETTINGS_WORDS["leaveSave"])
    saved = await where(page)
    journal.check("R-C1-a 7: « Enregistrer » on Trackers writes the tracker's file, then lands on Acquisition",
                  saved["page"] == "acq" and saved["written"] == 1 and saved["waiting"] == 0, repr(saved))
    journal.check("R-C1-a: no JS error on Trackers' walk", not errors, str(errors))
    await context.close()


# Each row whose key's text runs past the column holding it, into the value's: [key, pixels past it].
KEYS_PAST_THEIR_COLUMN = """() => {
  const rows = [...document.querySelectorAll('#view .settingrow')].filter(row => row.querySelector('.rf'));
  const past = rows.map(row => {
    const range = document.createRange();
    range.selectNodeContents(row.querySelector('.rf'));
    const beyond = range.getBoundingClientRect().right - row.querySelector('.rl').getBoundingClientRect().right;
    return [row.querySelector('.rf').textContent.trim(), Math.round(beyond)];
  }).filter(([, beyond]) => beyond > 0);
  return {read: rows.length, past};
}"""


async def hold_keys_stay_in_their_column(browser, journal):
    """Hold 14: no setting's key runs under its value at phone width."""
    context, page, errors = await open_at(browser, "cfg")
    await tap(page, '#view [data-topic="acquisition"]')
    keys = await page.evaluate(KEYS_PAST_THEIR_COLUMN)
    journal.check("R-C1-a 14: Réglages › « Ce qu'on va chercher » at phone width — every key stays in its own column",
                  keys["read"] > 0 and not keys["past"], repr(keys))
    journal.check("R-C1-a: no JS error on the keys' walk", not errors, str(errors))
    await context.close()


async def main():
    journal = Journal("R-C1-a — the frame's save bar, and the three-choice confirmation before leaving")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        await hold_the_bar(browser, journal)
        await hold_system_holds_edits(browser, journal)
        await hold_each_way_asks(browser, journal)
        await hold_the_place_is_kept(browser, journal)
        await hold_save(browser, journal)
        await hold_nothing_under_the_bar(browser, journal)
        await hold_search_as_one_types(browser, journal)
        await hold_tab_bar_over_a_screen(browser, journal)
        await hold_keys_stay_in_their_column(browser, journal)
        await browser.close()
    journal.summary([])


if __name__ == "__main__":
    asyncio.run(main())
