"""R535 — a draft beside the publication: offered where the tracker keeps them, read on its line, never as published.

The operator, 2026-12-08: where the tracker has drafts, « publier en brouillon »
beside « publier », with no validation asked; where it has none, « publier »
alone. K7 DESIGN § 2.13 (O-1, O-4 = A, G13 to G18). § 19 point 5, DOIT-2,
DOIT-4, NE-DOIT-PAS-1, 4 and 6.

THE WINDOW:
1. both acts: « Créer et publier » first, « Publier en brouillon » second,
   « Annuler » third, the sentence on the draft above them; at 390 px the three
   buttons stand full width, inside the screen, the sheet scrolling behind;
2. a tracker without drafts: the window as it was, two buttons, no sentence;
3. only what is filled in on the site is missing: the draft alone, then
   « Fermer »;
4. a draft asked sends ONE `uploadCrossSeed` whose act is `draft`, the pair
   reads « en file », then its line, with no finger on the page.

THE LINE:
5. a draft reads « brouillon sur … depuis le … », never « publié » nor « en
   attente de validation », in « sans correspondance », counted in no badge; its
   page opens in a new tab, and neither a search nor an upload is offered;
6. its card on the Torrents tab is marked « Brouillon »;
7. no longer found: the question and both answers;
8. « Supprimer le brouillon » and « Je l'ai supprimé » ask first, and nothing
   is called until confirmed.

Red before the move: no window offers a draft, no state is named.
"""
import asyncio
import json
import pathlib

from common import ACTED, SETTLED, Journal, browser_channel, chrome_launch_args, open_page
from playwright.async_api import async_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1] / "design/src"
ALL_WORDS = json.loads((ROOT / "i18n/fr.json").read_text(encoding="utf-8"))
VERBS = ALL_WORDS["verbs"]["crossSeed"]
PANEL = ALL_WORDS["screens"]["crossSeed"]["panel"]
UPLOADABLE = "e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb"
TRACKER = "v3x.club"
DIALOG = '[data-part="dialog"][data-open]'
BUTTONS = f'{DIALOG} [data-part="dialog/button"]'
ROW = f'#sheet[data-open] [data-part="torrents/cross-seed-row"][data-tracker="{TRACKER}"]'
# Long enough for the engine's queued upload to end (the layer's SEARCH_MILLISECONDS, 4 s).
UPLOAD_ENDS = 6000

# The open confirmation: its words, and each button's box against the dialog's.
WINDOW = f"""() => {{
  const dialog = document.querySelector('{DIALOG}');
  if (!dialog) return null;
  const frame = dialog.getBoundingClientRect();
  const buttons = [...dialog.querySelectorAll('[data-part="dialog/button"]')];
  return {{
    text: dialog.textContent,
    buttons: buttons.map(button => button.textContent.trim()),
    inside: buttons.every(button => {{
      const box = button.getBoundingClientRect();
      return box.left >= frame.left && box.right <= frame.right && box.bottom <= frame.bottom + 1;
    }}),
    widths: [...new Set(buttons.map(button => Math.round(button.getBoundingClientRect().width)))],
    scrolls: (() => {{ const body = dialog.querySelector('[data-part="dialog/body"]');
      return !!body && body.scrollHeight > body.clientHeight; }})(),
  }};
}}"""
# The pair's line, as drawn.
LINE = f"""() => {{
  const row = document.querySelector('{ROW}');
  if (!row) return null;
  const part = (name) => row.querySelector(`[data-part="torrents/${{name}}"]`);
  const see = part('cross-seed-draft-see');
  return {{
    state: row.dataset.state, failure: row.dataset.failure, text: row.textContent,
    date: part('cross-seed-date')?.textContent.trim() ?? null,
    detail: part('cross-seed-draft-detail')?.textContent.trim() ?? null,
    queued: part('cross-seed-upload-queued')?.textContent.trim() ?? null,
    see: see ? {{ target: see.target, rel: see.rel, words: see.textContent.trim() }} : null,
    acts: [...row.querySelectorAll('button')].map(button => button.dataset.part.split('/')[1]),
    overflows: row.scrollWidth > row.clientWidth,
  }};
}}"""
CALLS = """(ids) => (window.__mocks?.answered() || []).filter(call => ids.includes(call.operationId))
  .map(call => [call.operationId, call.status])"""
ASKED_ACTS = """async () => (window.__mocks?.crossSeedUploads() || []).map(one => one.act)"""
FAILED = """() => (window.__queries?.getQueryData(['/api/v1/trackers']) || [])
  .reduce((total, one) => total + one.crossSeed.failed, 0)"""
DRAFT_CARDS = """() => [...document.querySelectorAll('#view [data-part="torrents/row"]')]
  .map(row => row.querySelector('[data-part="torrents/origin"]'))
  .filter(dot => dot?.dataset.origin === 'draft').map(dot => dot.getAttribute('aria-label'))"""


def worded(sentence, tracker=TRACKER):
    """One sentence of the seed, naming its tracker."""
    return sentence.replace("{{tracker}}", tracker)


async def enter(page, state):
    """Drives a named state; returns the error it raised, or None."""
    answer = await page.evaluate(
        f"()=>{{try{{window.__go('{state}');return null}}catch(error){{return String(error)}}}}")
    await page.wait_for_timeout(SETTLED)
    await page.wait_for_timeout(ACTED)
    return answer


async def tap(page, selector):
    """A finger on the first element a selector names; False when there is none to touch."""
    target = page.locator(selector)
    if not await target.count():
        return False
    await target.first.tap()
    await page.wait_for_timeout(ACTED)
    return True


async def main():
    journal = Journal("R535 — a draft beside the publication: offered, asked, read on its line")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        # ── the window ───────────────────────────────────────────────────
        answer = await enter(page, "torrents-cross-seed-upload-confirm")
        both = await page.evaluate(WINDOW)
        journal.check("1 both acts: publish, then the draft, then « Annuler », the sentence on the draft said",
                      answer is None and both is not None
                      and both["buttons"] == [VERBS["uploadConfirm"], VERBS["draftConfirm"], VERBS["cancel"]]
                      and worded(VERBS["draftSentence"]) in both["text"], repr(answer or both and both["buttons"]))
        journal.check("1 the three buttons full width, inside the screen, the sheet scrolling behind them",
                      both is not None and both["inside"] and len(both["widths"]) == 1 and both["scrolls"],
                      repr(both and {key: both[key] for key in ("inside", "widths", "scrolls")}))

        answer = await enter(page, "torrents-cross-seed-upload-no-drafts")
        none = await page.evaluate(WINDOW)
        journal.check("2 a tracker without drafts: publish and « Annuler » alone, nothing said of a draft",
                      answer is None and none is not None
                      and none["buttons"] == [VERBS["uploadConfirm"], VERBS["cancel"]]
                      and worded(VERBS["draftSentence"], "draupnirr.xyz") not in none["text"],
                      repr(answer or none and none["buttons"]))

        answer = await enter(page, "torrents-cross-seed-upload-draft-only")
        only = await page.evaluate(WINDOW)
        missing = ALL_WORDS["screens"]["crossSeed"]["issues"]["language_unknown"]
        journal.check("3 a language missing: what is missing said, the draft alone, then « Fermer »",
                      answer is None and only is not None
                      and only["buttons"] == [VERBS["draftConfirm"], VERBS["close"]]
                      and VERBS["draftOnlyBlocked"] in only["text"] and missing in only["text"] and only["inside"],
                      repr(answer or only and only["buttons"]))

        # ── a draft asked, and kept ──────────────────────────────────────
        await tap(page, BUTTONS)
        asked = await page.evaluate(CALLS, ["uploadCrossSeed"])
        acts = await page.evaluate(ASKED_ACTS)
        queued = await page.evaluate(LINE)
        journal.check("4 the draft asked: ONE uploadCrossSeed, its act `draft`, the pair « en file »",
                      asked == [["uploadCrossSeed", 202]] and acts == ["draft"]
                      and queued is not None and queued["queued"], f"{asked} · {acts} · {queued}")
        await page.wait_for_timeout(UPLOAD_ENDS)
        kept = await page.evaluate(LINE)
        journal.check("4 its outcome arrives on its own: the line reads the draft",
                      kept is not None and kept["queued"] is None and kept["detail"] == PANEL["draftDetail"],
                      repr(kept))

        # ── the line ─────────────────────────────────────────────────────
        answer = await enter(page, "torrents-cross-seed-draft")
        draft = await page.evaluate(LINE)
        since = worded(PANEL["draftSince"]).split("{{date}}")[0]
        waiting = PANEL["publishedPending"].split("{{date}}")[1]
        journal.check("5 « brouillon … depuis le … », in « sans correspondance », never « publié » nor waiting",
                      answer is None and draft is not None and draft["state"] == "noMatch"
                      and (draft["date"] or "").startswith(since) and waiting not in draft["text"]
                      and "publié par vous" not in draft["text"], repr(answer or draft))
        journal.check("5 its page opens in a new tab; « Je l'ai publié » and « Supprimer », no search, no upload",
                      draft is not None and draft["see"] == {
                          "target": "_blank", "rel": "noopener noreferrer", "words": worded(PANEL["draftSee"])}
                      and draft["acts"] == ["cross-seed-draft-published", "cross-seed-draft-discard"]
                      and not draft["overflows"], repr(draft))
        # A draft the list found by its title alone has no recorded id: the service refuses to delete it.
        answer = await enter(page, "torrents-cross-seed-draft-found")
        found = await page.evaluate(LINE)
        journal.check("5 a draft found by its title alone: its page and « Je l'ai publié », no « Supprimer »",
                      answer is None and found is not None and found["acts"] == ["cross-seed-draft-published"]
                      and found["see"] is not None, repr(answer or found))
        await enter(page, "torrents-cross-seed-draft")
        counted = await page.evaluate(FAILED)
        await enter(page, "torrents-cross-seed-draft-missing")
        counted_missing = await page.evaluate(FAILED)
        await enter(page, "torrents-cross-seed-upload")
        baseline = await page.evaluate(FAILED)
        # The seed's pair is in error: a draft over it takes that failure away and adds none.
        journal.check("5 a draft, found or not, is in no failure count",
                      counted == counted_missing and counted <= baseline, f"{baseline} → {counted}, {counted_missing}")

        await enter(page, "torrents-cross-seed-draft")
        await page.evaluate("() => window.__panel.close?.()")
        await page.wait_for_timeout(ACTED)
        cards = await page.evaluate(DRAFT_CARDS)
        journal.check("6 its card on the Torrents tab is marked « Brouillon »",
                      cards == [ALL_WORDS["screens"]["torrents"]["draft"]], repr(cards))

        answer = await enter(page, "torrents-cross-seed-draft-missing")
        gone = await page.evaluate(LINE)
        journal.check("7 no longer found: the question and both answers",
                      answer is None and gone is not None and gone["detail"] == PANEL["draftQuestion"]
                      and gone["acts"] == ["cross-seed-draft-published", "cross-seed-draft-gone"]
                      and gone["see"] is None and not gone["overflows"], repr(answer or gone))

        # ── each removal asks first ──────────────────────────────────────
        for state, act, call in (
            ("torrents-cross-seed-draft", "cross-seed-draft-discard", "discardCrossSeedDraft"),
            ("torrents-cross-seed-draft-missing", "cross-seed-draft-gone", "settleCrossSeedUpload"),
        ):
            await enter(page, state)
            await tap(page, f'{ROW} [data-part="torrents/{act}"]')
            window = await page.evaluate(WINDOW)
            before = await page.evaluate(CALLS, [call])
            await tap(page, BUTTONS)
            after = await page.evaluate(CALLS, [call])
            line = await page.evaluate(LINE)
            journal.check(f"8 {act} asks first, then ONE {call}: the draft gone, both acts offered again",
                          window is not None and len(window["buttons"]) == 2 and before == []
                          and after == [[call, 200]] and line is not None and line["detail"] is None
                          and {"cross-seed-search", "cross-seed-upload"} <= set(line["acts"]),
                          f"{window and window['buttons']} · {before} · {after} · {line}")

        journal.check("no JS error", not errors, str(errors))
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
