"""R615 — a search whose releases all failed the profile says so, and its door opens the quality profile; Suivis says only what it knows.

Rehearsal findings 1, 3 and 6 (row 614): « LOLA » was searched, releases exist and his profile rejects every one.
Its card in « À traiter » read « 3 sur 8 · attrape » with « Résoudre → », which opened the identification of a
folder that does not exist; Suivis said « Aucune release conforme au profil. » of every pending follow (false for a
search that found nothing), « 0 recherche » of a follow nothing searched, and the hours of a search the schedulers
had stopped. The auditor's ruling of 2026-12-22: the card STAYS in « À traiter », stands on « cherché », says its
cause in words, and its door opens the quality profile screen (the auditor's order of 2026-12-22: the releases
screen lists none for it, so a door named for the releases would be a broken promise).

What this holds, at 390 px and as a desktop window:

1. `acq-search-filtered-todo`: the card stands on « 2 sur 8 », its chip says « hors profil », its reason says releases
   exist and none passes the profile, it never says « attrape » nor « rien trouvé »; its foot reads « Ouvrir le
   profil de qualité → » (`data-profile`), never the identification (`data-resolution`) nor the releases
   (`data-releases`), and tapping it opens the quality profile screen, not « Aucun média identifié » ;
2. `acq-search-filtered-follows`: the follow's card says no release passes the profile, the other pending follows say
   nothing was found (never « aucune release conforme »), no card says « 0 recherche », and the header says the
   automatic search is stopped, never the hours;
3. `acq-searched-nothing-follows` (a next fire is served): the header says the hours, never « arrêtée ».

The releases screen of the posed follow (reached by the panel's « Autre release », not by the door) keeps its empty note,
« Élargir le profil de qualité fera revenir des candidats écartés. », and claims no list of what was rejected.

`TM_SHOTS` names a folder the captures are written to, one per state and width.

Red before the fix: « attrape » with « Résoudre → », every pending follow « aucune release conforme », « 0 recherche ».
"""
import asyncio
import json
import os
import pathlib

from common import SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright
from searched_nothing_card import FOLLOW_CARD, go, shoot

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
SURFACES, SCREENS = WORDS["surfaces"], WORDS["screens"]
FOLLOWED = "Spider-Man : Brand New Day"
# A pending follow whose search found nothing, next to the posed one.
NOTHING_FOUND = "Wicker"
SHOTS = os.environ.get("TM_SHOTS")

CARD = """(title) => {
  const card = [...document.querySelectorAll('#view [data-part="card"]:not([data-outage])')]
    .find(one => one.querySelector('[data-part="card/title"]')?.textContent.trim() === title);
  if (!card) return null;
  const foot = card.querySelector('[data-part="card/foot"]');
  return {
    key: window.__seedKeyOf(card),
    chip: card.querySelector('[data-part="chip"]')?.textContent.trim() ?? '',
    figure: card.querySelector('.frac')?.textContent.trim() ?? '',
    reason: card.querySelector('[data-part="card/reason"]')?.textContent.trim() ?? '',
    foot: foot?.textContent.trim() ?? '',
    releases: foot?.getAttribute('data-releases') ?? null,
    profile: foot?.getAttribute('data-profile') ?? null,
    resolution: foot?.getAttribute('data-resolution') ?? null,
    text: card.textContent.replace(/[ \\n\\t]+/g, ' ').trim(),
  };
}"""
HEADER = "()=>document.querySelector('#view [data-part=\"cadence\"]')?.textContent.trim() ?? null"
EVERY_CARD = "()=>[...document.querySelectorAll('#view [data-part=\"card\"]')].map(c=>c.textContent.replace(/[ \\n\\t]+/g,' '))"


async def read_todo(page, journal, width):
    """Holds the card of « À traiter »: where it stands, what it says, where its door goes."""
    card = await page.evaluate(CARD, FOLLOWED)
    journal.check(f"{width}: « {FOLLOWED} » is in « À traiter »", card is not None, str(card))
    if card is None:
        return
    figure = SURFACES["ladder"]["figure"].replace("{{position}}", "2").replace("{{count}}", "8")
    journal.check(f"{width}: it stands on « cherché », « {figure} »", card["figure"] == figure, str(card))
    journal.check(f"{width}: its chip says « {SURFACES['ladder']['allFiltered']} »",
                  card["chip"] == SURFACES["ladder"]["allFiltered"], str(card))
    cause = SURFACES["card"]["searchFiltered"].split(" — ")[0]
    journal.check(f"{width}: it says its cause in words — « {cause} »", cause in card["reason"], str(card))
    journal.check(f"{width}: it says neither « attrape » nor « rien trouvé »",
                  SURFACES["ladder"]["rungsInProgress"]["grabbed"] not in card["text"]
                  and SURFACES["ladder"]["foundNothing"] not in card["text"], str(card))
    journal.check(f"{width}: its door is « {SCREENS['releases']['openProfile']} », the quality profile",
                  card["foot"] == SCREENS["releases"]["openProfile"] and card["profile"] == FOLLOWED
                  and card["releases"] is None and card["resolution"] is None, str(card))


async def open_door(page, journal, width):
    """Taps the door: the quality profile opens, never the identification of a folder that does not exist."""
    await page.locator(f'#view [data-part="card/foot"][data-profile="{FOLLOWED}"]').first.click()
    await page.wait_for_timeout(SETTLED)
    text = await page.evaluate("()=>document.body.innerText")
    screen = await page.evaluate("()=>document.querySelector('[data-part=\"screen\"][data-open]')?.dataset.key ?? null")
    journal.check(f"{width}: the door opens the quality profile screen — « profile:… »",
                  screen is not None and screen.startswith("profile:"), str(screen))
    journal.check(f"{width}: and not the identification — « {SCREENS['resolution']['noMediaIdentified']} » is absent",
                  SCREENS["resolution"]["noMediaIdentified"] not in text, text[:200])
    await shoot(page, f"search-filtered-profile-{width}")
    # The releases screen of that follow (reached by the follow panel's « Autre release », not by the door) lists none: the
    # server stores no candidate for an `all_filtered` search, and the screen says no release passes the profile.
    await page.evaluate("(title) => window.__screens.releases(title)", FOLLOWED)
    await page.wait_for_timeout(SETTLED)
    text = await page.evaluate("()=>document.body.innerText")
    retained = await page.evaluate("()=>document.querySelector('#view [data-part=\"result/count\"], [data-part=\"result/count\"]')?.textContent.trim() ?? null")
    journal.check(f"{width}: the releases screen lists no retained candidate — « 0 »",
                  retained is not None and retained.startswith("0"), str(retained))
    journal.check(f"{width}: and none to take — « {SCREENS['releases']['pickCurrent']} » is absent",
                  SCREENS["releases"]["pickCurrent"] not in text, text[:200])
    journal.check(f"{width}: it says no release passes the profile — « {SCREENS['acquisition']['noConformRelease']} »",
                  SCREENS["acquisition"]["noConformRelease"] in text, text[:200])
    # Its empty note promises nothing the screen cannot give: widening the profile brings candidates back, and no list of
    # what was rejected is claimed until one exists.
    body = SCREENS["releases"]["emptyBody"]
    journal.check(f"{width}: its empty note reads « {body} » and claims no list of rejected candidates",
                  body in text and "la liste dit" not in text and "the list says" not in text, text[:300])


async def read_follows(page, journal, width):
    """Holds Suivis: each pending follow says its own last search, and the header says the search is stopped."""
    posed = await page.evaluate(FOLLOW_CARD, FOLLOWED) or ""
    journal.check(f"{width}: « {FOLLOWED} » says no release passes the profile",
                  SCREENS["acquisition"]["noConformRelease"] in posed, posed)
    other = await page.evaluate(FOLLOW_CARD, NOTHING_FOUND) or ""
    journal.check(f"{width}: « {NOTHING_FOUND} » says nothing was found, never that the profile rejects",
                  SURFACES["card"]["searchVerdictBare"] in other and SCREENS["acquisition"]["noConformRelease"] not in other,
                  other)
    every = " ".join(await page.evaluate(EVERY_CARD))
    journal.check(f"{width}: no card says « 0 recherche »", "0 recherche" not in every, every[:200])
    header = await page.evaluate(HEADER)
    journal.check(f"{width}: the header says the automatic search is stopped — « {SCREENS['acquisition']['cadenceStopped']} »",
                  header == SCREENS["acquisition"]["cadenceStopped"], str(header))


async def read_header_with_a_fire(page, journal, width):
    """Holds the header where a next search is scheduled: the hours, never « arrêtée »."""
    header = await page.evaluate(HEADER) or ""
    journal.check(f"{width}: with a next search scheduled, the header says the hours",
                  header.startswith("Recherche automatique :") and SCREENS["acquisition"]["cadenceStopped"] not in header, header)


async def main():
    journal = Journal("R615 — a search whose releases all failed the profile says so; Suivis says what it knows")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await go(page, journal, "acq-search-filtered-todo")
            await read_todo(page, journal, width)
            await shoot(page, f"search-filtered-todo-{width}")
            await open_door(page, journal, width)
            await shoot(page, f"search-filtered-releases-{width}")
            await go(page, journal, "acq-search-filtered-follows")
            await read_follows(page, journal, width)
            await shoot(page, f"search-filtered-follows-{width}")
            await go(page, journal, "acq-searched-nothing-follows")
            await read_header_with_a_fire(page, journal, width)
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
