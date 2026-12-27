"""R949 — a filing refused for want of proof of an identity says why, and names only a way out that exists.

The dispatch said « {{name}} : pas rangé, l'identité du dossier en place n'a pas pu être vérifiée »: a fact with no
way out. The reason now carries its cause, held here on named states at 390 and 1440 px:

THE CARD SAYS THE STEP AND A SHORT CAUSE; THE WHOLE SENTENCE WITH ITS WAY OUT IS SAID ON THE TWO PANELS AND THE RUN PAGE.

1. `acq-todo-identity-old-style`: the card of « À traiter » says « L'étape … a échoué : <the short cause> » (no name,
   no way out, no full stop) and offers « Relancer » and « Abandonner » — no « Re-scraper ce passage », which would
   not lift this cause;
2. `acq-todo-identity-staged-no-id`: the card says the same line for the folder to file, and offers « Relancer » and
   « Abandonner » only (a third foot, « Re-scraper ce passage », made the card taller than R47 allows its poster, and
   wrapped at 390 px beside the two others);
3. the BODY of each of those two cards opens its folder panel, and « Voir le parcours » there opens the journey panel;
   each says the whole sentence with its way out, once, above its acts (the journey panel's with « Re-scraper ce
   passage » among them); the panel of a card with no failed step says no failed step;
4. `run-detail-dispatch-identity-unverified`: the run page says the whole sentence in French, by the reason's typed
   `failedReason`, with the way out the old-style NFO has (the folder's sheet, « Re-scraper les métadonnées »), never
   the guard's English line.

The same three readings are held at 1440 px, out of the phone frame. `TM_SHOTS` names a folder the captures are
written to, one per state and width.

Red before the fix: the card says the whole sentence (about 300 characters, the title again), taller than the bound of
R47, and the run page says the dispatch was refused with the guard's raw English reason.
"""

import asyncio
import json
import os
import pathlib

from common import Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright
from searched_nothing_card import go, shoot

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
SURFACES, SCREENS, REASONS = WORDS["surfaces"], WORDS["screens"], WORDS["reasons"]
ACQUISITION = SCREENS["acquisition"]
# The film posed on a refused filing (`states/step-error.ts`), and the folder the run page names (`states/system.ts`).
FILM = "Fast Charlie"
FOLDER = "Le Phare des Sables (1962)"
# A foot whose label broke over more lines than this is squeezed: the touch floor is 44 px, two lines fit in 60.
TALLEST_FOOT = 60
# R47 lets a poster lose 40 % of its artwork at most: on a 2:3 poster the card is at most 1.5 / 0.6 = 2.5 poster widths tall.
CROP_BOUND = 2.5
# The raw English line of the guard, which no screen shows.
RAW = "Replace blocked"
RESCRAPE_FOOT = WORDS["panels"]["journey"]["rescrape"]
# The opening of the sentence a card stopped on a failed step says (« L'étape « … » a échoué »): none of it on a card
# that stopped on no step.
STEP_SAID = SURFACES["card"]["failedStep"].split("{{step}}")[0]
SEE_JOURNEY = WORDS["panels"]["follow"]["seeJourney"]
SHOTS = os.environ.get("TM_SHOTS")

# One card of « À traiter », by its title: its sentence and each foot.
TODO_CARD = """(title) => {
  const cards = [...document.querySelectorAll('#view [data-part="card"]:not([data-outage])')]
    .filter(one => one.querySelector('[data-part="card/title"]')?.textContent.trim() === title);
  const card = cards[0];
  if (!card) return null;
  return {
    cards: cards.length,
    reason: card.querySelector('[data-part="card/reason"]')?.textContent.trim() ?? '',
    feet: [...card.querySelectorAll('[data-part="card/foot"]')].map(foot => foot.textContent.trim()),
    boxes: [...card.querySelectorAll('[data-part="card/foot"]')].map(foot => {
      const box = foot.getBoundingClientRect();
      return { width: Math.round(box.width), height: Math.round(box.height), left: Math.round(box.left), right: Math.round(box.right) };
    }),
    cardRight: Math.round(card.getBoundingClientRect().right),
    cardHeight: Math.round(card.getBoundingClientRect().height),
    poster: Math.round(card.querySelector('[data-part="card/poster"]')?.getBoundingClientRect().width ?? 0),
    rescrape: card.querySelectorAll('[data-journey-rescrape]').length,
  };
}"""
# The body of one card of « À traiter », by its title, tapped: the journey panel it opens.
OPEN_PANEL = """(title) => {
  const card = [...document.querySelectorAll('#view [data-part="card"]:not([data-outage])')]
    .find(one => one.querySelector('[data-part="card/title"]')?.textContent.trim() === title);
  const body = card?.querySelector('[data-part="card/body"][data-panel]') ?? null;
  body?.click();
  return body !== null;
}"""
# The first card of « À traiter » that stopped on no step, its body tapped.
OPEN_PLAIN_PANEL = """(stepSaid) => {
  const card = [...document.querySelectorAll('#view [data-part="card"]:not([data-outage])')]
    .find(one => one.querySelector('[data-part="card/body"][data-panel]')
      && !(one.querySelector('[data-part="card/reason"]')?.textContent ?? '').includes(stepSaid));
  const body = card?.querySelector('[data-part="card/body"][data-panel]') ?? null;
  body?.click();
  return body !== null;
}"""
# The folder panel's act that opens the journey panel, tapped by its label.
SEE_JOURNEY_TAP = """(label) => {
  const act = [...document.querySelectorAll('#sheet [data-part="sheet/action"]')].find(one => one.textContent.trim() === label);
  act?.click();
  return act !== undefined;
}"""
# The open panel scrolled to its end, then where the sentence and the first act stand against the window: the capture
# shows both, or the check says which is out of view.
PANEL_IN_VIEW = """([start, label]) => {
  const sheet = document.querySelector('#sheet');
  for (const node of sheet.querySelectorAll('*')) if (node.scrollHeight > node.clientHeight + 1) node.scrollTop = node.scrollHeight;
  const note = [...sheet.querySelectorAll('*')].filter(node => node.children.length === 0 && node.textContent.trim().startsWith(start)).pop();
  const acts = [...sheet.querySelectorAll('[data-part="sheet/action"]')];
  const act = acts.find(one => one.textContent.trim() === label) ?? acts[0];
  const inside = node => node !== undefined && node !== null && (() => {
    const box = node.getBoundingClientRect();
    return box.top >= 0 && box.bottom <= window.innerHeight;
  })();
  return { note: inside(note), act: inside(act) };
}"""
# The open panel: its text, its acts in order, and where the sentence stands among them.
PANEL_READ = """() => {
  const sheet = document.querySelector('#sheet');
  if (!sheet || !sheet.hasAttribute('data-open')) return null;
  const text = sheet.innerText.replace(/[ \\n\\t]+/g, ' ').trim();
  const actions = [...sheet.querySelectorAll('[data-part="sheet/action"]')];
  return {
    text,
    actions: actions.map(one => one.textContent.trim()),
    firstActionAt: actions.length ? text.indexOf(actions[0].textContent.trim()) : -1,
  };
}"""
RUN_ERROR = "()=>document.querySelector('[data-part=\"run/error\"]')?.textContent.trim() ?? null"


def said(cause, name):
    """The whole sentence the catalogue words for a cause, as the run page renders it, without its closing full stop."""
    sentence = REASONS["step"]["dispatch"]["identity_unverified"]
    return sentence.replace("{{name}}", name).replace("{{causeSaid}}", REASONS["identityCause"][cause])


def short(cause):
    """The line the card says for a cause: the step and the short cause, as the interface renders it."""
    step = SCREENS["run"]["step"]["dispatch"]
    line = SURFACES["card"]["failedStepShort"]
    return line.replace("{{step}}", step).replace("{{reason}}", REASONS["short"]["step"]["dispatch"]["identity_unverified"][cause])


async def read_card(page, journal, cause, feet):
    """Holds a card refused for one cause: its cause in words, its feet, never the guard's raw line."""
    card = await page.evaluate(TODO_CARD, FILM)
    journal.check(f"« {FILM} » is in « À traiter »", card is not None, str(card))
    if card is None:
        return
    journal.check("on one card: the pose moved no seeded card beside it", card["cards"] == 1, str(card))
    line = short(cause)
    journal.check(f"it says the step and the short cause {cause} — « {line} »", card["reason"] == line, card["reason"])
    journal.check(
        "and neither the whole sentence, nor its title again, nor the old fact with no way out, nor the guard's line",
        said(cause, FILM) not in card["reason"] and FILM not in card["reason"] and RAW not in card["reason"]
        and REASONS["identityCause"]["unknown"] not in card["reason"],
        card["reason"],
    )
    journal.check(f"its feet are {feet}", card["feet"] == feet, str(card))
    print(f"  R949    {cause}: card {card['cardHeight']} px, poster {card['poster']} px, feet {card['boxes']}")
    journal.check(
        f"the card is no taller than R47's bound ({CROP_BOUND} poster widths) — {card['cardHeight']} px for a poster "
        f"{card['poster']} px wide",
        card["cardHeight"] <= CROP_BOUND * card["poster"],
        str(card),
    )
    journal.check(
        f"no foot is squeezed — none taller than {TALLEST_FOOT} px, none past the card's edge",
        all(box["height"] <= TALLEST_FOOT and box["right"] <= card["cardRight"] for box in card["boxes"]),
        str(card["boxes"]),
    )


async def read_old_style_remedy(page, journal):
    """Holds that the card names no remedy and offers no foot that pretends to one: the remedy is the run page's."""
    card = await page.evaluate(TODO_CARD, FILM)
    if card is None:
        return
    named = "Re-scraper les métadonnées"
    journal.check(f"the card names no « {named} » (the whole sentence says it)", named not in card["reason"], card["reason"])
    journal.check(
        f"and the card offers no « {RESCRAPE_FOOT} », which would not lift it", card["rescrape"] == 0, str(card)
    )


async def read_panel(page, journal, cause, name, rescrape):
    """Holds a panel: the whole sentence, once, above the acts; the rescrape among them where the panel is the journey's."""
    panel = await page.evaluate(PANEL_READ)
    journal.check(f"the {name} panel is open", panel is not None, "")
    if panel is None:
        return
    sentence = said(cause, FILM).rstrip(".")
    where = panel["text"].find(sentence)
    journal.check(f"it says the whole sentence of {cause} — « {sentence[:60]}… »", where >= 0, panel["text"])
    journal.check("and says it once", panel["text"].count(sentence) == 1, panel["text"])
    journal.check(
        "directly above the acts: before the first of them", 0 <= where < panel["firstActionAt"], str(panel["actions"])
    )
    journal.check(
        f"the act « {RESCRAPE_FOOT} » is {'in' if rescrape else 'not in'} the {name} panel",
        (RESCRAPE_FOOT in panel["actions"]) == rescrape,
        str(panel["actions"]),
    )
    view = await page.evaluate(PANEL_IN_VIEW, [sentence[:40], RESCRAPE_FOOT if rescrape else None])
    journal.check(f"the sentence is in view of the {name} panel once scrolled to its end", view["note"], str(view))
    journal.check(f"and so is its act « {RESCRAPE_FOOT if rescrape else 'first'} »", view["act"], str(view))
    journal.check(
        "and no line of it is empty or the guard's English line",
        RAW not in panel["text"] and "{{" not in panel["text"],
        panel["text"],
    )


async def read_panels(page, journal, cause, size, state):
    """Taps the card's body, holds the folder panel it opens, then « Voir le parcours » and holds the journey panel."""
    opened = await page.evaluate(OPEN_PANEL, FILM)
    journal.check(f"the body of « {FILM} » opens its folder panel", opened, "")
    if not opened:
        return
    await page.wait_for_timeout(700)
    await read_panel(page, journal, cause, "folder", False)
    await shoot_view(page, f"panel-folder-{state}-{size}")
    went = await page.evaluate(SEE_JOURNEY_TAP, SEE_JOURNEY)
    journal.check(f"« {SEE_JOURNEY} » is offered by the folder panel", went, "")
    if went:
        await page.wait_for_timeout(900)
        await read_panel(page, journal, cause, "journey", True)
        await shoot_view(page, f"panel-journey-{state}-{size}")
    await close_sheet(page)


async def close_sheet(page):
    """Closes the open panel and waits for its animation."""
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(400)


async def read_plain_panel(page, journal):
    """Holds that the panel of a card stopped on no step says no failed step."""
    opened = await page.evaluate(OPEN_PLAIN_PANEL, STEP_SAID)
    journal.check("a card stopped on no step opens its journey panel", opened, "")
    if not opened:
        return
    await page.wait_for_timeout(700)
    panel = await page.evaluate(PANEL_READ)
    journal.check("that panel is open", panel is not None, "")
    if panel is not None:
        journal.check("and says no failed step", STEP_SAID not in panel["text"], panel["text"])
    await close_sheet(page)


async def read_run(page, journal):
    """Holds the run page of a skipped filing: the cause in French, never the guard's English line."""
    text = await page.evaluate(RUN_ERROR) or ""
    expected = said("old_style_nfo", FOLDER)
    journal.check(f"the run says its whole cause — « {expected[:60]}… »", expected.rstrip(".") in text, text)
    named = "Re-scraper les métadonnées"
    journal.check(f"and the way out of an old-style NFO — « {named} »", named in text, text)
    page_text = await page.evaluate("()=>document.body.innerText")
    journal.check(f"the guard's English line — « {RAW} » — is nowhere on the screen", RAW not in page_text, text)


async def shoot_view(page, name):
    """Writes the window's capture, as the phone shows it: the run page is short, and a page grown to the tallest
    scroll container would be a capture of blank ground.
    """
    if not SHOTS:
        return
    await page.mouse.move(0, 0)
    await page.wait_for_timeout(400)
    await page.screenshot(path=str(pathlib.Path(SHOTS) / f"{name}.png"))


# The design note's hint toast, which the desktop frame can raise after the page settled: its close button.
DISMISS_HINT = """(hint) => {
  const toast = [...document.querySelectorAll('div,section,aside')]
    .find(node => node.children.length <= 4 && node.textContent.trim().startsWith(hint));
  toast?.querySelector('button')?.click();
}"""
HINT = WORDS["harness"]["menu"]["hint"]


async def readings(page, journal, size):
    """Holds the three states' readings on one window and captures each: the phone (390) and the desktop (1440)."""
    await go(page, journal, "acq-todo-identity-old-style")
    await page.evaluate(DISMISS_HINT, HINT)
    await read_card(page, journal, "old_style_nfo", [ACQUISITION["todoRequeueFoot"], ACQUISITION["abandonFoot"]])
    await read_old_style_remedy(page, journal)
    await shoot(page, f"todo-identity-old-style-{size}")
    await read_panels(page, journal, "old_style_nfo", size, "old-style")
    await go(page, journal, "acq-todo-identity-staged-no-id")
    await page.evaluate(DISMISS_HINT, HINT)
    feet = [ACQUISITION["todoRequeueFoot"], ACQUISITION["abandonFoot"]]
    await read_card(page, journal, "staged_no_id", feet)
    await read_old_style_remedy(page, journal)
    await shoot(page, f"todo-identity-staged-no-id-{size}")
    await read_panels(page, journal, "staged_no_id", size, "staged-no-id")
    await go(page, journal, "acq-todo-loaded")
    await page.evaluate(DISMISS_HINT, HINT)
    await read_plain_panel(page, journal)
    await go(page, journal, "run-detail-dispatch-identity-unverified")
    await read_run(page, journal)
    await shoot_view(page, f"run-dispatch-identity-unverified-{size}")


async def main():
    journal = Journal("R949 — a filing refused for want of proof of an identity says why, and names a real way out")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        context, page = await open_page(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await readings(page, journal, 390)
        await context.close()
        # 1100 px tall: the sidebar's own list (with the design notes) fits, and no row of it is clipped in the capture.
        context, page = await open_desktop(browser, 1440, 1100)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await readings(page, journal, 1440)
        await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
