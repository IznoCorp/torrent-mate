"""R774 — the rehearsal's screen readings: each card and screen says what is true of it, and offers what lifts it.

The readings of the rehearsal on the preprod (rows 597, 607, 611, 615 point 3, 757 and 759), each held on a named
state at 390 px:

1. `acq-todo-step-error-plex` (row 597): a tunnel a crashed step stopped at the Plex check says only a relaunch or
   an abandon lifts it, and its feet are « Relancer » and « Abandonner » — never « Résoudre → », which opened the
   identification of a medium already identified;
2. `run-detail-engine-refusal` (row 607): a run the Plex check refused says its cause in French, by its code and
   the folder it names — never the English line of the log;
3. `acq-todo-many-resolve` (row 615, point 3): a card stopped on its identification offers « Résoudre → », which
   opens the identification screen of ITS folder;
4. `acq-search-filtered-todo` and `acq-search-filtered-todo-scheduled` (row 757): a card whose search is to run
   again promises its next search only where one is scheduled — « prochaine recherche » beside « Recherche
   automatique : arrêtée » was a promise nothing kept;
5. `acq-searched-nothing-follows` and `acq-panel-unverified-seasons` (row 611): a show served unverified under a
   running schedule says ONE next search, its own day, on its card and nowhere a second one;
6. `mediasheet-series` (row 759): a backdrop the server lists and cannot serve is no backdrop — the banner says
   so (`data-backdrop-failed`) and paints no background; with the picture served it paints it.

`TM_SHOTS` names a folder the captures are written to, one per state.

Red before the fix: the card under a stopped schedule says « prochaine recherche le … », and the banner of a
backdrop that fails keeps its empty ground (no `data-backdrop-failed`).
"""
import asyncio
import json
import os
import pathlib

from common import SETTLED, Journal, browser_channel, chrome_launch_args, open_page
from playwright.async_api import async_playwright
from search_filtered_card import CARD, FOLLOWED
from searched_nothing_card import FOLLOW_CARD, UNCHECKED, day_in, go, read_slots, shoot

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
SURFACES, SCREENS = WORDS["surfaces"], WORDS["screens"]
ACQUISITION = SCREENS["acquisition"]
# The film posed on a crashed step, and the folder a refused run names (`states/step-error.ts`, `states/system.ts`).
STEP_ERROR_FILM = "Fast Charlie"
REFUSED_FOLDER = "Le Phare des Sables (1962)"
# The words of the engine's own line, which the screen never shows.
LOG_LINE = "names no id"
# In how many days the posed follow's own cadence searches it again (`states/search-filtered.ts`).
FILTERED_NEXT = 4
# Where the mock layer's wide visuals are served from.
HEROES = "**/assets/heroes/**"
SHOTS = os.environ.get("TM_SHOTS")

# One card of « À traiter », by its title: its reason, and each foot with what it carries.
TODO_CARD = """(title) => {
  const cards = [...document.querySelectorAll('#view [data-part="card"]:not([data-outage])')]
    .filter(one => one.querySelector('[data-part="card/title"]')?.textContent.trim() === title);
  const card = cards[0];
  if (!card) return null;
  return {
    cards: cards.length,
    reason: card.querySelector('[data-part="card/reason"]')?.textContent.trim() ?? '',
    feet: [...card.querySelectorAll('[data-part="card/foot"]')].map(foot => ({
      text: foot.textContent.trim(),
      resolution: foot.getAttribute('data-resolution'),
      requeue: foot.getAttribute('data-journey-requeue'),
      abandon: foot.getAttribute('data-journey-abandon'),
    })),
  };
}"""
# The cards offering « Résoudre → », each with the folder its door carries.
RESOLVE_DOORS = """() => [...document.querySelectorAll('#view [data-part="card/foot"][data-resolution]')]
  .map(foot => ({ text: foot.textContent.trim(), folder: foot.getAttribute('data-resolution') }))"""
OPEN_SCREEN = "()=>document.querySelector('[data-part=\"screen\"][data-open]')?.dataset.key ?? null"
RUN_ERROR = "()=>document.querySelector('[data-part=\"run/error\"]')?.textContent.trim() ?? null"
BANNER = """() => {
  const banner = document.querySelector('[data-part="hero"]');
  const ground = banner?.querySelector('[data-part="hero/background"]');
  return {
    failed: banner?.hasAttribute('data-backdrop-failed') ?? null,
    painted: ground ? getComputedStyle(ground).backgroundImage : null,
  };
}"""


async def read_step_error(page, journal):
    """Holds the card of a tunnel a crashed step stopped at the Plex check: its cause, and the two acts that lift it."""
    card = await page.evaluate(TODO_CARD, STEP_ERROR_FILM)
    journal.check(f"« {STEP_ERROR_FILM} » is in « À traiter »", card is not None, str(card))
    if card is None:
        return
    journal.check("on one card: the pose moved no seeded card beside it", card["cards"] == 1, str(card))
    cause = SURFACES["ladder"]["reasons"]["step_error"]
    journal.check(f"it says its cause — « {cause} »", cause in card["reason"], str(card))
    offered = [foot["text"] for foot in card["feet"]]
    expected = [ACQUISITION["todoRequeueFoot"], ACQUISITION["abandonFoot"]]
    journal.check(f"its feet are {expected}", offered == expected, str(card))
    journal.check(f"it offers no « {ACQUISITION['blockedFoot']} », no identification",
                  all(foot["resolution"] is None for foot in card["feet"])
                  and ACQUISITION["blockedFoot"] not in offered, str(card))


async def read_refused_run(page, journal):
    """Holds the refused run's screen: the cause in French by its code, never the log's English line."""
    said = await page.evaluate(RUN_ERROR) or ""
    expected = SCREENS["run"]["errors"]["nfo_no_id"].replace("{{folder}}", REFUSED_FOLDER)
    journal.check(f"the run says its cause — « {expected} »", expected in said, said)
    text = await page.evaluate("()=>document.body.innerText")
    journal.check(f"the log's English line — « {LOG_LINE} » — is nowhere on the screen", LOG_LINE not in text, said)


async def read_resolve_door(page, journal):
    """Holds « Résoudre → »: offered on a card stopped on its identification, and opening ITS folder's screen."""
    doors = await page.evaluate(RESOLVE_DOORS)
    journal.check(f"cards offer « {ACQUISITION['blockedFoot']} »",
                  len(doors) > 0 and all(door["text"] == ACQUISITION["blockedFoot"] for door in doors), str(doors))
    if not doors:
        return
    folder = doors[-1]["folder"]
    door = page.locator(f'#view [data-part="card/foot"][data-resolution="{folder}"]').last
    await door.evaluate("(node)=>node.scrollIntoView({block:'center'})")
    await door.click()
    await page.wait_for_timeout(SETTLED)
    screen = await page.evaluate(OPEN_SCREEN)
    journal.check("the door opens the identification screen — « resolution:… »",
                  screen is not None and screen.startswith("resolution:"), str(screen))
    text = await page.evaluate("()=>document.querySelector('[data-part=\"screen\"][data-open]')?.innerText ?? ''")
    journal.check(f"of its own folder — « {folder} » is named on it", folder in text, text[:200])


async def read_promise(page, journal, scheduled):
    """Holds what the card of « À traiter » says of its next search: its day under a schedule, nothing without one."""
    card = await page.evaluate(CARD, FOLLOWED)
    journal.check(f"« {FOLLOWED} » is in « À traiter »", card is not None, str(card))
    if card is None:
        return
    dated = SURFACES["card"]["searchFiltered"].replace("{{day}}", day_in(FILTERED_NEXT))
    if scheduled:
        journal.check(f"a search is scheduled: the card says its own day — « {dated} »", card["reason"] == dated, str(card))
    else:
        bare = SURFACES["card"]["searchFilteredBare"]
        journal.check(f"no search is scheduled: the card says « {bare} » and promises none",
                      card["reason"] == bare and "prochaine recherche" not in card["text"], str(card))


async def read_one_next_search(page, journal):
    """Holds that the unverified show's card says one next search, its own day, never the fire's slot beside it."""
    text = await page.evaluate(FOLLOW_CARD, UNCHECKED) or ""
    journal.check(f"« {UNCHECKED} » is in « Suivis »", text != "", text)
    lead = ACQUISITION["nextSearchOn"].split("{{day}}")[0].strip()
    journal.check(f"its card says one next search — « {lead} … » once", text.count(lead) == 1, text)
    slots = await read_slots(page, journal, f"« {UNCHECKED} »")
    journal.check(f"and never the fire's slot — « {slots} »", not any(slot in text for slot in slots), text)


async def read_unverified_panel(page, journal):
    """Holds the panel of the show served unverified: its squares say so, and it promises no second next search."""
    states = await page.evaluate(
        "()=>[...document.querySelectorAll('[data-part=\"season\"] [data-part=\"episode\"]')].map(cell=>cell.dataset.state)")
    journal.check("the panel paints squares « unverified »", "unverified" in states, str(sorted(set(states))))
    text = await page.evaluate("()=>document.querySelector('#sheet')?.innerText ?? ''")
    slots = await read_slots(page, journal, "the panel")
    journal.check(f"the panel does not say the fire's slot — « {slots} »", not any(slot in text for slot in slots), text[:300])


async def read_banner(browser, journal, errors):
    """Holds the banner of a sheet whose backdrop is served, then of one whose backdrop fails to load."""
    for served in (True, False):
        # NO WORKER: once it claims the page it answers the pictures itself, and the route below never sees them.
        context, page = await open_page(browser, service_workers="block")
        page.on("pageerror", lambda error: errors.append(str(error)))
        if not served:
            await page.route(HEROES, lambda route: route.abort())
        await go(page, journal, "mediasheet-series")
        banner = await page.evaluate(BANNER)
        if served:
            journal.check("a backdrop that loads is painted, and the banner does not say it failed",
                          banner["failed"] is False and "url(" in (banner["painted"] or ""), str(banner))
        else:
            journal.check("a backdrop that fails is no backdrop: the banner says so and paints no background",
                          banner["failed"] is True and banner["painted"] == "none", str(banner))
            await shoot(page, "hero-backdrop-failed-390")
        await context.close()


async def main():
    journal = Journal("R774 — the rehearsal's screen readings: what each card and screen says, what it offers")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        context, page = await open_page(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await go(page, journal, "acq-todo-step-error-plex")
        await read_step_error(page, journal)
        await shoot(page, "todo-step-error-plex-390")
        await go(page, journal, "run-detail-engine-refusal")
        await read_refused_run(page, journal)
        await shoot(page, "run-engine-refusal-390")
        await go(page, journal, "acq-todo-many-resolve")
        await shoot(page, "todo-resolve-door-390")
        await read_resolve_door(page, journal)
        await shoot(page, "todo-resolve-opened-390")
        await go(page, journal, "acq-search-filtered-todo")
        await read_promise(page, journal, scheduled=False)
        await shoot(page, "todo-search-stopped-390")
        await go(page, journal, "acq-search-filtered-todo-scheduled")
        await read_promise(page, journal, scheduled=True)
        await shoot(page, "todo-search-scheduled-390")
        await go(page, journal, "acq-searched-nothing-follows")
        await read_one_next_search(page, journal)
        await shoot(page, "follows-unverified-show-390")
        await go(page, journal, "acq-panel-unverified-seasons")
        await read_unverified_panel(page, journal)
        await shoot(page, "panel-unverified-show-390")
        await context.close()
        await read_banner(browser, journal, errors)
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
