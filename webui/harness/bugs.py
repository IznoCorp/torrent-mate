"""Every reported defect has its test, written together with the fix.

RE-AIMED, count unchanged: the avatar opens the account panel through `data-account`,
the account's own name; the engine's value-dispatched `data-sheet="utilisateur"` was split
by owner, and acquisition's `plus` became a valueless `data-more`.
"""
import asyncio

from common import shot, browser_channel, chrome_launch_args, ready
from playwright.async_api import async_playwright


# « Voir la fiche » in the open panel's actions: whether it is offered, and a tap.
SEE_SHEET = """[...document.querySelectorAll('#sheet [data-part="sheet/action"]')]
  .find(x=>x.textContent.includes('Voir la fiche'))"""  # french-ok: the interface text the rule asserts
SEE_SHEET_OFFERED = "()=>!!" + SEE_SHEET
SEE_SHEET_CLICK = "()=>" + SEE_SHEET + "?.click()"


async def main():
  async with async_playwright() as p:
    b=await p.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
    c=await b.new_context(viewport={"width":390,"height":844},device_scale_factor=2,is_mobile=True,has_touch=True)
    pg=await c.new_page(); errs=[]; ko=[]
    pg.on("pageerror", lambda e: errs.append(str(e)))
    await pg.goto("http://127.0.0.1:8899/", wait_until="load")
    # The startup screen covers the frame for as long as the load it stands
    # for lasts. Nothing is being fetched here, so the harness closes that
    # wait through the same seam the app uses, rather than sleeping it out.
    await pg.evaluate("()=>window.__loadingDone?.()")
    await pg.evaluate("()=>window.__measure(true)")
    def chk(name, cond, detail=""):
        print(("  PASS" if cond else "  FAIL"), name, detail)
        if not cond: ko.append(name)

    # 1 — cadence translated into words
    await pg.evaluate("()=>window.__go('acq-follows-list')"); await pg.wait_for_timeout(300)
    cad = await pg.evaluate("""()=>document.querySelector('[data-part="cadence"]').textContent.trim()""")
    chk("1. cadence in words", "*" not in cad, f"→ « {cad} »")

    # 2 — « Voir la fiche » from a follow sheet. Its presence is a hold of its
    # own (B-510): a click on a missing button crashed the rule, and a crash
    # names no defect.
    await pg.evaluate("()=>window.__go('followsheet-gaps')"); await pg.wait_for_timeout(400)
    offered = await pg.evaluate(SEE_SHEET_OFFERED)
    chk("2. a follow sheet offers « Voir la fiche »", offered)
    await pg.evaluate(SEE_SHEET_CLICK)
    await pg.wait_for_timeout(700)
    # The media sheet left `#screen` for a real route (`/mediasheet/$title`, rendered
    # inside `#coquille`), so it is read by the identity it carries —
    # `data-key="mediaSheet:…"` — rather than by a layer id it no longer uses, or by
    # a bare `[data-part="screen"][data-open]` that cannot tell two stacked screens apart.
    r = await pg.evaluate("""()=>({sheet:document.querySelector('#sheet').hasAttribute('data-open'),
      screen:!!document.querySelector('[data-part="screen"][data-open][data-key^="mediaSheet:"]')})""")
    chk("2. media sheet from a follow sheet", r["screen"] and not r["sheet"], str(r))

    # 2b — from Découvrir
    await pg.evaluate("()=>window.__go('discover-full')"); await pg.wait_for_timeout(400)
    await pg.evaluate("()=>[...document.querySelectorAll('[data-panel]')].find(e=>e.dataset.panel.startsWith('sug:')).click()"); await pg.wait_for_timeout(400)
    offered = await pg.evaluate(SEE_SHEET_OFFERED)
    chk("2b. a Découvrir panel offers « Voir la fiche »", offered)
    await pg.evaluate(SEE_SHEET_CLICK)
    await pg.wait_for_timeout(700)
    r = await pg.evaluate("""()=>({sheet:document.querySelector('#sheet').hasAttribute('data-open'),
      screen:!!document.querySelector('[data-part="screen"][data-open][data-key^="mediaSheet:"]')})""")
    chk("2b. the same from Découvrir", r["screen"] and not r["sheet"], str(r))

    # 3 — changing page closes the media sheet
    await pg.evaluate("()=>window.__go('mediasheet-series')"); await ready(pg)
    await pg.evaluate("()=>document.querySelector('[data-page=lib]').click()"); await pg.wait_for_timeout(400)
    r = await pg.evaluate("""()=>({screen:!!document.querySelector('[data-part="screen"][data-open][data-key^="mediaSheet:"]'),
      page:state.page})""")
    chk("3. navigating closes the media sheet", not r["screen"] and r["page"]=="lib", str(r))

    # 4 — the cast carousel no longer blocks vertical scrolling
    await pg.evaluate("()=>window.__go('mediasheet-series')"); await pg.wait_for_timeout(400)
    ta = await pg.evaluate("""()=>getComputedStyle(document.querySelector('[data-part="cast"]')).touchAction""")
    chk("4. carousel allows both axes", "pan-y" in ta, f"touch-action: {ta}")

    # 5 — cast portraits
    n = await pg.evaluate("""()=>document.querySelectorAll('[data-part="cast"] [data-part="cast/avatar"] img').length""")
    chk("5. cast portraits", n >= 4, f"{n} photos")

    # 6 — the last action is no longer glued to the bar
    r = await pg.evaluate("""()=>{const sc=document.querySelector('[data-part="screen"][data-open][data-key^="mediaSheet:"] [data-part="viewport"]');
      const btn=[...sc.querySelectorAll('[data-part="sheet/action"]')].pop();
      const bar=document.querySelector('[data-part="shell/tab-bar"]').getBoundingClientRect();
      sc.scrollTop=sc.scrollHeight;
      return {gap:Math.round(bar.top-btn.getBoundingClientRect().bottom)};}""")
    await pg.wait_for_timeout(200)
    r2 = await pg.evaluate("""()=>{const sc=document.querySelector('[data-part="screen"][data-open][data-key^="mediaSheet:"] [data-part="viewport"]');
      const btn=[...sc.querySelectorAll('[data-part="sheet/action"]')].pop();
      return Math.round(document.querySelector('[data-part="shell/tab-bar"]').getBoundingClientRect().top - btn.getBoundingClientRect().bottom);}""")
    chk("6. gap under the last action", r2 >= 12, f"{r2}px at maximum scroll")
    await shot(pg, "bugs-sheet-bottom")

    # 7 — a search result leads to its media sheet
    await pg.evaluate("()=>window.__go('acq-add-results')"); await ready(pg)
    has = await pg.evaluate("""()=>!!document.querySelector('[data-part="result/list"] [data-part="card"] [data-part="card/poster"][data-mediasheet]')""")
    await pg.evaluate("""()=>document.querySelector('[data-part="result/list"] [data-part="card"] [data-part="card/poster"][data-mediasheet]').click()"""); await pg.wait_for_timeout(600)
    title = await pg.evaluate(
        """()=>document.querySelector('[data-part="screen"][data-open][data-key^="mediaSheet:"] [data-part="hero/title"]')?.textContent""")
    chk("7. result → media sheet", has and bool(title), f"→ « {title} »")

    # 8 — the resolution screen's way out exists
    await pg.evaluate("()=>window.__go('acq-resolution-none')"); await ready(pg)
    has = await pg.evaluate("()=>!!document.querySelector('[data-manual]')")
    await pg.evaluate("()=>document.querySelector('[data-manual]').click()"); await pg.wait_for_timeout(700)
    q = await pg.evaluate("()=>document.querySelector('#addq')?.value")
    chk("8. manual search pre-filled", has and bool(q), f"→ « {q} »")
    await shot(pg, "bugs-manual-search")

    # 9 — B-021: a nav control INSIDE a layer lands, and the layer leaves.
    # « Profil et préférences » in the user sheet navigates via data-go; the
    # sheet must close, the destination must take the layer's history entry,
    # and one back must reach the page one stood on before the sheet opened.
    # A fresh document: the journey starts at a real arrival, whose entry the
    # boot records — that entry is what the back below must land on. Driving
    # states over the previous checks' history would bury it.
    await pg.goto("http://127.0.0.1:8899/", wait_until="load")
    await pg.evaluate("()=>window.__loadingDone?.()")
    await pg.evaluate("()=>window.__measure(true)")
    await pg.wait_for_timeout(300)
    await pg.evaluate("""()=>document.querySelector('[data-part="avatar"][data-account]').click()""")
    await pg.wait_for_timeout(400)
    await pg.evaluate("()=>document.querySelector('#sheet [data-go=profile]').click()")
    await pg.wait_for_timeout(500)
    r = await pg.evaluate("""()=>({sheet:document.querySelector('#sheet').hasAttribute('data-open'),
      page:state.page,
      onTop:(()=>{const e=document.elementFromPoint(195,700);
        return e && e.closest('#sheet') ? 'sheet' : 'page'})()})""")
    chk("9. profile from the sheet — the sheet leaves", not r["sheet"] and r["page"]=="profile" and r["onTop"]=="page", str(r))
    await pg.go_back(); await pg.wait_for_timeout(600)
    r = await pg.evaluate("()=>({page:state.page, sheet:document.querySelector('#sheet').hasAttribute('data-open')})")
    chk("9b. one back reaches the page held before the sheet", r["page"]=="acq" and not r["sheet"], str(r))

    print("\nJS errors:", errs or "none")
    print("VERDICT:", "all reported defects are fixed" if not ko and not errs else f"remaining: {ko}")
    await b.close()
    # A script that only prints can never fail, and a script that cannot fail
    # proves nothing: the verdict has to reach the exit code.
    if ko or errs: raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
