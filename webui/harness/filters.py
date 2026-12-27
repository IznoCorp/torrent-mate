"""Category filters must FILTER, and their parts must sum to the whole.

RE-AIMED when the library, the maintenance actions and the account took the
contract's names: a category's label and count are read as `label` and `count`,
a library row's title as `title`, where they were the engine's short keys. The
holds and what they compare are unchanged.

RE-AIMED when the engine served its leaf categories alone (K2-G5 = A): the lenses a pill
offers are the interface's grouping of those leaves, read through `window.__lensesOf`.

RE-AIMED OUT LOUD by maquette-blocked phase 6 (DESIGN § 1.9, DECIDED 1): the row
of category pills became ONE filter pill whose panel lists the categories. A
category is chosen the way a finger now chooses it — the pill, then the choice
in its panel (`#sheet [data-cat]`) — where it was a tap on its own pill. What
the rule holds and compares is unchanged.
"""
import asyncio
from common import shot, browser_channel, chrome_launch_args

from playwright.async_api import async_playwright

# The category chosen the way a finger chooses it: the filter pill, then the
# choice its panel offers.
CHOOSE = """async (id) => {
  document.querySelector('#view [data-part="pill/select"][data-library-filter-pill]').click();
  for (let tries = 0; tries < 40 && !document.querySelector(`#sheet[data-open] [data-cat=${JSON.stringify(id)}]`); tries++)
    await new Promise((resolve) => setTimeout(resolve, 50));
  document.querySelector(`#sheet[data-open] [data-cat=${JSON.stringify(id)}]`).click();
}"""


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
    await pg.evaluate("()=>window.__go('lib-grid')"); await pg.wait_for_timeout(400)

    # THE LENSES over the leaves the engine served (K2-G5 = A): a leaf no lens keeps would make
    # the parts fall short of the whole.
    cats = await pg.evaluate("()=>window.__lensesOf(window.__queries.getQueryCache().getAll().find(q=>q.queryKey[0]==='/api/v1/library/categories')?.state.data||[]).map(c=>({id:c.id,l:c.label,c:c.count}))")
    parts = sum(c["c"] for c in cats if c["id"] != "all")
    whole = next(c["c"] for c in cats if c["id"] == "all")
    print(f"category parts: {parts} · announced total: {whole}",
          "PASS" if parts == whole else "FAIL — the parts do not sum to the whole")
    if parts != whole: ko.append("category sum")

    for cat in cats:
        await pg.evaluate(CHOOSE, cat["id"])
        await pg.wait_for_timeout(600)
        r = await pg.evaluate("""()=>({shown:document.querySelectorAll('#libitems [data-part="tile"], #libitems [data-part="card"]').length,
          count:document.querySelector('#libcount')?.textContent.replace(/[ \\n\\t]+/g,' ').trim(),
          empty:!!document.querySelector('#libitems [data-part="empty-state"]'),
          coherent:[...document.querySelectorAll('#libitems [data-part="tile"]')].every(t=>{
            const o=(window.__queries.getQueryCache().getAll().filter(q=>q.queryKey[0]==='/api/v1/library/items').sort((l,r)=>r.state.dataUpdatedAt-l.state.dataUpdatedAt)[0]?.state.data?.pages??[]).flatMap(p=>p.items).find(x=>x.title===t.querySelector('[data-part="tile/title"]').textContent); return !!o;})})""")
        ok = r["shown"] > 0 or r["empty"]
        if not ok: ko.append(cat["l"])
        print(("  PASS" if ok else "  FAIL"), f"{cat['l']:16} {r['shown']:3} rendered · {r['count']}")

    # the filter combines with the search
    await pg.evaluate(CHOOSE, "tv"); await pg.wait_for_timeout(600)
    await pg.evaluate("()=>{const i=document.querySelector('#libq');i.value='dex';i.dispatchEvent(new Event('input',{bubbles:true}));}")
    await pg.wait_for_timeout(350)
    print("\ncombined (Séries + « dex »):", await pg.evaluate("()=>({n:(window.__queries.getQueryCache().getAll().filter(q=>q.queryKey[0]==='/api/v1/library/items').sort((l,r)=>r.state.dataUpdatedAt-l.state.dataUpdatedAt)[0]?.state.data?.pages??[]).flatMap(p=>p.items).length, titles:(window.__queries.getQueryCache().getAll().filter(q=>q.queryKey[0]==='/api/v1/library/items').sort((l,r)=>r.state.dataUpdatedAt-l.state.dataUpdatedAt)[0]?.state.data?.pages??[]).flatMap(p=>p.items).map(x=>x.title), count:document.querySelector('#libcount').textContent.replace(/[ \\n\\t]+/g,' ').trim()})"))
    await shot(pg, "filters")
    print("\nJS errors:", errs or "none")
    print("VERDICT:", "filters filter, and the parts sum to the whole" if not ko and not errs else f"remaining: {ko}")
    await b.close()
    # A script that only prints can never fail, and a script that cannot fail
    # proves nothing: the verdict has to reach the exit code.
    if ko or errs: raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
