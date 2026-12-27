"""R-sheet-facts — the media sheet and the delete confirmation state what the server read (row 532).

Four defects of the dev audit, one cause: the maquette's arithmetic stood where a read belongs.

  D9   the sheet's header printed the route's own address (`/media/tmdb/14337`) where the medium's
       name belongs;
  D10  a film's sheet asked `/seasons`, a read the server answers 404, and retried it;
  D12  the « Fichier » row of a film was composed from its title (`Titre.2026.MULTi.1080p.mkv`),
       a name nobody had read;
  D13  « Voici exactement ce qui serait supprimé » printed `files * 0.41` Go and `files * 3`
       metadata files — a figure invented in a destructive confirmation.

WHAT IT HOLDS, on a film the library holds, at the phone width and out of the frame at a desktop
width, read on the drawn page and on the calls the layer answered:

  the header     names the medium (the title the sheet serves) and holds no `/media/` address;
  the seasons    no seasons read is asked for the film, whatever the sheet's wait;
  the file       the « Fichier » row states the name the files read answers, and not a composed one;
  the figures    the delete confirmation states the video count and size and the side files the
                 files read answers, not the old multiples of the count.

Every figure is read from the seed the layer composes the answer from (`library-files.json`), and
every word from `fr.json`: nothing here is typed but the subject's choice.
"""
import asyncio
import json
import pathlib
import sys

from playwright.async_api import async_playwright

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ACTED, SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page, read_at, shot

DESIGN = pathlib.Path(__file__).resolve().parents[1] / "design" / "src"
WORDS = json.loads((DESIGN / "i18n" / "fr.json").read_text(encoding="utf-8"))
FILES = json.loads((DESIGN / "mocks" / "seeds" / "library-files.json").read_text(encoding="utf-8"))
LIBRARY = json.loads((DESIGN / "mocks" / "seeds" / "library-items.json").read_text(encoding="utf-8"))

# The first film of the library with a TMDB identity: the seed says which, never this rule.
FILM = next(row for row in LIBRARY if row.get("kind") == "movie" and row.get("ids", {}).get("tmdb"))
ADDRESS = f"/media/tmdb/{FILM['ids']['tmdb']}"

BAR = '[data-part="screen/bar"]'
ROWS = '[data-part="screen"] [data-part="key-value"]'
DIALOG = "#dlg[data-open]"

# The sheet's own rows, read as label → value.
SHEET_ROWS = f"""() => Object.fromEntries([...document.querySelectorAll('{ROWS}')]
  .map((row) => [...row.children].map((cell) => cell.textContent.trim()))
  .filter((cells) => cells.length === 2))"""

# Brings the row of a label to the middle of its scroll container.
SCROLL_TO_ROW = f"""(label) => [...document.querySelectorAll('{ROWS}')]
  .find((row) => row.children[0]?.textContent.trim() === label)
  ?.scrollIntoView({{ block: 'center' }})"""

# What the layer answered, by operation id.
ANSWERED = "() => window.__mocks.answered().map((call) => call.operationId)"

# The sheet's own « Supprimer »: the confirmation is raised from the screen it is read on.
DELETE = '[data-part="sheet/action"][data-del]'


def size_word(bytes_):
    """Writes a byte count as the interface does, in binary gigabytes or, under one, megabytes (on 1024).

    Args:
        bytes_: The byte count.

    Returns:
        The figure and its unit, with a decimal comma.
    """
    unit, step = ("gib", 1024**3) if bytes_ >= 1024**3 else ("mib", 1024**2)
    return f"{bytes_ / step:.1f}".replace(".", ",") + f" {WORDS['screens']['torrents']['units'][unit]}"


async def read_sheet(page, errors, journal, where):
    """Opens the film's sheet and holds the header, the seasons and the file to what was read.

    Args:
        page: The page, past the startup screen.
        errors: The page's collected JS errors.
        journal: The verdicts.
        where: Where the page is drawn, for the verdicts' names.
    """
    before = len(await page.evaluate(ANSWERED))
    # OPENED AS A FILM'S CARD OPENS IT: the identity travels with its kind, so the address says
    # `?kind=movie` and the seasons read is not made before the sheet has even landed.
    await page.evaluate("([title, ids, kind])=>window.__screens.mediaSheet(title, { title, poster: null, ids, kind })",
                        [FILM["title"], FILM["ids"], FILM["kind"]])
    await page.wait_for_timeout(SETTLED * 3)

    asked = (await page.evaluate(ANSWERED))[before:]
    bar = (await page.inner_text(BAR)).replace("\n", " ")
    rows = await page.evaluate(SHEET_ROWS)
    name = rows.get(WORDS["screens"]["media"]["file"], "")
    composed = f"{FILM['title']}.{FILM['year']}.MULTi.1080p.mkv"

    journal.check(f"{where}: the header names the medium", FILM["title"] in bar, repr(bar))
    journal.check(f"{where}: the header holds no address", "/media/" not in bar and ADDRESS not in bar, repr(bar))
    journal.check(f"{where}: no seasons read is asked for a film", "readMediaSeasons" not in asked, str(asked))
    journal.check(f"{where}: the files read is asked once for the film", asked.count("readMediaFiles") == 1, str(asked))
    journal.check(f"{where}: « Fichier » states the name the read answers",
                  name == f"{FILM['title']}.{FILES['movie']['extension']}", repr(name))
    journal.check(f"{where}: « Fichier » is not composed from the title", name != composed, repr(name))
    # THE CAPTURE SHOWS THE ROW: the design note's toast is put away and the « Fichier » row is
    # brought to the middle of the screen, where the header and the row are read together.
    await page.evaluate("() => document.querySelector('#toastx')?.click()")
    await page.evaluate(SCROLL_TO_ROW, WORDS["screens"]["media"]["file"])
    await page.wait_for_timeout(SETTLED)
    await shot(page, f"sheet-facts-sheet-{where.replace(' ', '-')}")


async def read_delete(page, journal, where):
    """Opens the delete confirmation of the film and holds its figures to the files read.

    Args:
        page: The page, on the film's sheet.
        journal: The verdicts.
        where: Where the page is drawn, for the verdicts' names.
    """
    await page.click(DELETE)
    await page.wait_for_timeout(ACTED)
    # Its no-break spaces are the catalogue's own: only the line ends are folded.
    text = (await page.inner_text(DIALOG)).replace("\n", " ")
    verb = WORDS["verbs"]["library"]["delete"]
    figures = verb["videoFilesValue"].replace("{{files}}", "1").replace("{{size}}", size_word(FILES["movie"]["videoBytes"]))
    weight = verb["metadataValue"].replace("{{size}}", size_word(FILES["movie"]["sideBytes"]))
    sides = weight.replace("{{count}}", str(FILES["movie"]["sideFiles"]))
    invented = weight.replace("{{count}}", "3")

    journal.check(f"{where}: the confirmation states the size the read measured", figures in text, figures)
    journal.check(f"{where}: the confirmation states the side files the read counted", sides in text, sides)
    journal.check(f"{where}: the confirmation does not state the old multiple of the count", invented not in text, invented)
    await shot(page, f"sheet-facts-delete-{where.replace(' ', '-')}")
    await page.evaluate("() => document.querySelector('#dlg[data-open] [data-dialog-dismiss]')?.click()")
    await page.wait_for_timeout(ACTED)


async def main():
    journal = Journal("R-sheet-facts — the sheet and the delete confirmation state what the server read")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for where, opener in (("phone", open_page), ("desktop", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await read_at(page, "lib-grid", "() => true")
            await read_sheet(page, errors, journal, where)
            await read_delete(page, journal, where)
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
