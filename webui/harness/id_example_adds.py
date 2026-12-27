"""R517 — the example the identifier field shows, typed as it is, adds a medium (B-691).

« Pour l'ajout d'un suivi, par identifiant, il est noté « 1234 » comme exemple. Je
teste 1234 et cela ne fonctionne pas car ce n'est pas le format attendu pour un
identifiant TMDB, l'exemple « 1234 » est trompeur » (Laura, TM Bugs). The field
showed « 1234 » for TMDB and TVDB alike, an identifier no medium of the maquette
carries, and « Ajouter » was drawn disabled whatever was typed.

WHAT IS READ, for each source of the « + » screen's « Ou ajouter par identifiant »:
  1. empty, « Chercher » waits and the screen says why;
  2. the placeholder is an example in the source's own format;
  3. that example typed as it is enables « Chercher », which shows the medium
     by its title and follows NOTHING; its own « Ajouter » creates the follow:
     the layer answers the create, and the follows the surfaces read hold it;
  4. an identifier no medium carries is answered « not found », under the field;
  5. a TMDB number that names a series AND a film shows both and follows
     neither (played on dev, 2026-12-26: 603, typed for « Matrix », followed
     the series that came first): the one chosen is followed, alone, and asked
     for again it is said followed;
  6. a card's « Voir la fiche » opens the sheet of the medium the number named,
     by its identifier and its kind, and Retour brings back the panel, the field
     and the cards.
"""
import asyncio
import re

from common import PANEL_IN, SETTLED, Journal, browser_channel, chrome_launch_args, open_page, read_at
from playwright.async_api import async_playwright

# The medium each source's example names, as the provider search titles it.
EXPECTED = {
    "TMDB": "Star Wars : Les Aventures des Petits Jedi",
    "TVDB": "Star Wars : Les Aventures des Petits Jedi",
    "IMDB": "Star Wars : The Clone Wars",
}

# An identifier in a placeholder: « tt » and digits, or digits.
IDENTIFIER = re.compile(r"(tt\d+|\d+)")

# What the screen and the layer say of the identifier block.
READ = """() => ({
  placeholder: document.querySelector('#byidv')?.getAttribute('placeholder') ?? '',
  disabled: document.querySelector('[data-part="add/id-submit"]')?.disabled ?? null,
  found: [...document.querySelectorAll('[data-part="add/id-found"] [data-part="card/title"]')]
    .map((one) => one.textContent),
  waiting: !!document.querySelector('[data-part="add/id-waiting"]'),
  missing: document.querySelector('[data-part="add/id-missing"]')?.textContent ?? null,
  follows: (window.__queries.getQueryCache().getAll()
    .find((query) => query.queryKey[0] === '/api/v1/acquisition/followed' && query.queryKey.length <= 2)
    ?.state.data ?? []).map((follow) => follow.title),
  creates: window.__mocks.answered().filter((call) => call.operationId === 'createFollow')
    .map((call) => call.status),
})"""

# The act each medium found carries on its card.
ADD_ON_CARD = '[data-part="add/id-found"] [data-add]'

OPEN_BLOCK = "() => document.querySelector('[data-part=\"add/by-id\"] summary')?.click()"


async def open_block(browser, provider):
    """Opens the « + » screen's identifier block on one source, in a fresh context.

    A FRESH CONTEXT PER SOURCE: TMDB's and TVDB's examples name the same medium,
    and a follow the first created would answer the second « already followed ».

    Args:
        browser: The launched browser.
        provider: The source's switch label.

    Returns:
        The (context, page) pair.
    """
    context, page = await open_page(browser)
    await read_at(page, "acq-add-empty", "() => null", wait=PANEL_IN + SETTLED)
    await page.evaluate(OPEN_BLOCK)
    await page.click(f'[data-part="add/by-id"] [data-part="view/switch"] button:text-is("{provider}")')
    await page.wait_for_timeout(SETTLED)
    return context, page


async def main():
    journal = Journal("R517 — the identifier field's example adds a medium")
    errors = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        for provider, title in EXPECTED.items():
            context, page = await open_block(browser, provider)
            page.on("pageerror", lambda error: errors.append(str(error)))
            rest = await page.evaluate(READ)
            journal.check(f"{provider}: empty, « Chercher » waits and the screen says why",
                          rest["disabled"] is True and rest["waiting"], str(rest))
            found = IDENTIFIER.search(rest["placeholder"])
            example = found.group(1) if found else ""
            wanted = r"^tt\d+$" if provider == "IMDB" else r"^\d+$"
            journal.check(f"{provider}: the placeholder is an example in the source's format",
                          re.match(wanted, example) is not None, rest["placeholder"])
            await page.fill("#byidv", example)
            typed = await page.evaluate(READ)
            journal.check(f"{provider}: the example typed enables « Chercher »", typed["disabled"] is False,
                          str(typed["disabled"]))
            await page.click('[data-part="add/id-submit"]')
            await page.wait_for_function("() => window.__mocks.inFlight() === 0")
            await page.wait_for_timeout(SETTLED)
            shown = await page.evaluate(READ)
            journal.check(f"{provider}: « {title} » is shown, and nothing is followed yet",
                          shown["found"] == [title] and shown["creates"] == [], str(shown))
            await page.click(ADD_ON_CARD)
            await page.wait_for_function("() => window.__mocks.inFlight() === 0")
            await page.wait_for_timeout(SETTLED)
            done = await page.evaluate(READ)
            journal.check(f"{provider}: the tap creates the follow of « {title} »",
                          title in done["follows"] and any(status < 300 for status in done["creates"]),
                          f"creates {done['creates']}, follows hold it: {title in done['follows']}")
            await context.close()

        context, page = await open_block(browser, "TMDB")
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.fill("#byidv", "1234")
        await page.click('[data-part="add/id-submit"]')
        await page.wait_for_function("() => window.__mocks.inFlight() === 0")
        await page.wait_for_timeout(SETTLED)
        unknown = await page.evaluate(READ)
        journal.check("an identifier no medium carries is answered « not found »",
                      unknown["missing"] is not None and unknown["creates"] == [], str(unknown))
        await context.close()

        # ONE NUMBER, TWO MEDIA.
        context, page = await open_block(browser, "TMDB")
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.fill("#byidv", "12180")
        await page.click('[data-part="add/id-submit"]')
        await page.wait_for_function("() => window.__mocks.inFlight() === 0")
        await page.wait_for_timeout(SETTLED)
        both = await page.evaluate(READ)
        journal.check("a number that names two media shows both and follows neither",
                      both["found"] == ["Veronica's Closet", "Star Wars : The Clone Wars"] and both["creates"] == [],
                      str(both))
        # THE CANDIDATE IS CHECKED ON ITS SHEET, and the choice is found again.
        await page.click('[data-part="add/id-found"] [data-panel="add:id-0"]')
        await page.wait_for_timeout(PANEL_IN + SETTLED)
        await page.click('#sheet [data-mediasheet]')
        await page.wait_for_function("() => location.pathname.startsWith('/media/')", timeout=5000)
        address = await page.evaluate("() => location.pathname + location.search")
        journal.check("« Voir la fiche » opens the medium the number named", address == "/media/tmdb/12180?kind=show", address)
        await page.wait_for_timeout(PANEL_IN + SETTLED)
        await page.go_back()
        await page.wait_for_timeout(PANEL_IN + SETTLED)
        back = await page.evaluate(READ)
        back["typed"] = await page.input_value("#byidv")
        back["panel"] = await page.evaluate("() => document.querySelector('#sheet[data-open]')?.textContent ?? ''")
        journal.check("Retour finds the panel, the field and the cards",
                      back["typed"] == "12180" and back["found"] == both["found"] and "Veronica's Closet" in back["panel"],
                      str(back))
        await page.go_back()
        await page.wait_for_timeout(PANEL_IN + SETTLED)
        await page.click('[data-part="add/id-found"] [data-part="card"]:nth-of-type(2) [data-add]')
        await page.wait_for_function("() => window.__mocks.inFlight() === 0")
        await page.wait_for_timeout(SETTLED)
        chosen = await page.evaluate(READ)
        journal.check("the film chosen is followed, and the series is not",
                      "Star Wars : The Clone Wars" in chosen["follows"] and "Veronica's Closet" not in chosen["follows"]
                      and len(chosen["creates"]) == 1, str(chosen))
        await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
