"""R68 — an unknown address breaks nothing, and an absent account is not invented.

Two surfaces production serves that the prototype did not draw, and they share
one discipline: answer honestly what you do not have.

· **A wrong address.** It is the one input an interface never controls — a
  stale bookmark, a shared link, a renamed route. The prototype answered it by
  looking up a page table that did not carry the id and calling `.render()` on
  nothing: a TypeError, and the whole frame stopped. That is the worst possible
  answer to a bookmark. It now renders, names what was asked for, and offers a
  way out (DOIT-7 — never a dead end).

· **The account surface.** Profil is the connected account and its preferences
  (ruling 14): the other accounts left it for « Comptes », so it draws no place
  for them at all.

Everything the account surface claims about the session is compared against
`web.json5` — the real file, not a number written beside it.

THE SURFACE'S TEXT IS READ RENDERED (`innerText`), NOT AS `textContent`, and the
two differ now. The facts are components: a label, a value and the next block
are sibling elements with no text node between them, so `textContent` glued
them into one word — « Adresse » + the address + the next sentence — and the
address pattern read that chimera as a second, invented account. `innerText`
separates blocks the way they are drawn. Nothing moved on screen, and the
oracle said so; only the text reading had to follow.

RE-AIMED, count unchanged: the avatar opens the account panel through `data-account`,
the account's own name; the engine's value-dispatched `data-sheet="utilisateur"` was split
by owner, and acquisition's `plus` became a valueless `data-more`.

RE-AIMED when the library, the maintenance actions and the account took the
contract's names: the account's address is read as `email`, where they were the
engine's short keys. The holds and what they compare are unchanged.
"""
import asyncio
import os
import pathlib
import re

from common import Journal, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

WEB = pathlib.Path(os.path.expanduser("~/.torrentmate/config/web.json5"))
# Where `web.session_idle_days` takes its default when `web.json5` does not set it.
WEB_MODEL = pathlib.Path(__file__).resolve().parents[2] / "personalscraper/conf/models/web.py"

READ = """() => ({
  overflow: document.querySelector('#port').scrollWidth - document.querySelector('#port').clientWidth,
  page: state.page,
  text: document.querySelector('#view').innerText.replace(/[ \\n\\t]+/g, ' ').trim(),
  empty: (document.querySelector('#view [data-part="empty-state"] b') || {}).textContent || '',
  exits: [...document.querySelectorAll('#view button')].map((b) => ({
    text: b.textContent.trim(),
    target: Object.keys(b.dataset).join(','),
    inert: b.disabled,
  })),
  facts: [...document.querySelectorAll('#view [data-part="flux"] [data-part="flux/row"]')].map((x) => ({
    l: x.querySelector('[data-part="flux/name"]').textContent.trim(),
    v: x.querySelector('[data-part="flux/value"]').textContent.trim(),
    k: x.dataset.fact || (x.querySelector('[data-part="flux/key"]') || {}).textContent || '',
  })),
})"""


def web_config():
    """Read the two account values this rule compares out of `web.json5`.

    Returns:
        None when `web.json5` is not on this machine; otherwise a dict with
        `username` (the configured name, or None if unset) and `idle_days`
        (`session_idle_days` as configured, falling back to the model's default
        when `web.json5` does not set it).
    """
    if not WEB.is_file():
        return None
    raw = WEB.read_text()
    # JSON5 with comments — the two values this rule compares are read by name
    # rather than by parsing a dialect no standard library knows.
    def field(name):
        m = re.search(rf'\b{name}\s*:\s*"?([^",\n]+)"?', raw)
        return m.group(1).strip() if m else None
    # A v1 session ends after `session_idle_days` unused; a file that does not
    # set it takes the model's default, read from the model rather than retyped.
    default = re.search(r"session_idle_days: int = Field\(default=(\d+)", WEB_MODEL.read_text())
    return {"username": field("username"),
            "idle_days": field("session_idle_days") or (default and default.group(1))}


async def main():
    journal = Journal("R68 — an unknown address, and an account that is not invented")

    async with async_playwright() as p:
        b = await p.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        ctx, pg = await open_page(b)
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))

        # ── a wrong address ────────────────────────────────────────────────
        # Driving to it and reading the frame are guarded SEPARATELY: when the
        # interface throws, the drive throws with it and the probe dies on a
        # traceback — a crash is a failure nobody can read, and the mutation
        # that restores this very defect proved it by reporting nothing at all.
        try:
            await pg.evaluate(
                "()=>applyState({page: 'cette-page-n-existe-pas', phase: 'ready'})")
        except Exception as trouble:  # noqa: BLE001 — the throw IS the finding
            errors.append(str(trouble))
        await pg.wait_for_timeout(350)
        try:
            lost = await pg.evaluate(READ)
        except Exception as trouble:  # noqa: BLE001
            errors.append(str(trouble))
            lost = {"overflow": 0, "page": None, "text": "", "empty": "",
                    "exits": [], "facts": []}
        journal.check("an unknown address does not bring the interface down",
                      not errors and len(lost["text"]) > 40,
                      f"{len(lost['text'])} characters · errors {errors}")
        # Everything after this measures the surface, so what the drive raised
        # is not carried into those verdicts as well.
        errors.clear()
        journal.check("it lands on a surface made for it",
                      lost["page"] == "404", lost["page"])
        journal.check("it NAMES the address that was asked for",
                      "cette-page-n-existe-pas" in lost["text"],
                      lost["text"][:90])
        journal.check("it says nothing is broken",
                      "cassé" in lost["text"], lost["text"][:90])
        exits = [s for s in lost["exits"] if s["target"] and not s["inert"]]
        journal.check("it offers at least one way out, and none is inert",
                      len(exits) >= 2 and len(exits) == len(lost["exits"]),
                      str([s["text"] for s in lost["exits"]]))
        journal.check("nothing spills past the frame", lost["overflow"] <= 0,
                      f"{lost['overflow']}px")

        # ── the account surface, reached the way one reaches it ────────────
        await pg.evaluate("()=>applyState({page: 'acq', phase: 'ready'})")
        await pg.wait_for_timeout(250)
        await pg.tap('[data-account]')
        await pg.wait_for_timeout(420)
        menu = await pg.evaluate(
            """()=>[...document.querySelectorAll('[data-part="sheet/actions"] [data-part="sheet/action"]')].map((b) => ({
                 text: b.textContent.trim(), inert: b.disabled,
                 target: Object.entries(b.dataset).map(([k, v]) => k + '=' + v).join(',')}))""")
        profile = [m for m in menu if "Profil" in m["text"]]
        journal.check("the user menu carries the profile entry",
                      bool(profile), str([m["text"] for m in menu]))
        journal.check("and it leads somewhere",
                      profile and not profile[0]["inert"] and profile[0]["target"],
                      str(profile))

        await pg.tap('[data-part="sheet/actions"] [data-part="sheet/action"]:has-text("Profil")')
        await pg.wait_for_timeout(420)
        account = await pg.evaluate(READ)
        journal.check("the menu entry does open the account surface",
                      account["page"] == "profile", account["page"])
        journal.check("Profil draws no place for the other accounts (ruling 14)",
                      "autres comptes" not in account["text"].lower() and not account["empty"], account["empty"])
        journal.check("nothing spills past the account's frame",
                      account["overflow"] <= 0, f"{account['overflow']}px")

        # ── what it claims is what `web.json5` holds ───────────────────────
        real = web_config()
        if real is None:
            journal.check("what the account states comes from web.json5", False,
                          "web.json5 absent — the comparison could not be made")
        else:
            usernames = [f["v"] for f in account["facts"] if f["k"] == "web.username"]
            journal.check("the username shown is the one in the configuration",
                          usernames == [real["username"]],
                          f"{usernames} vs {real['username']}")
            # v1's session lasts while it is used: its lifetime is the idle one,
            # never v0's fixed `session_ttl_hours`.
            durations = [f for f in account["facts"] if f["k"] == "web.session_idle_days"]
            journal.check("the session duration shown is v1's idle lifetime in the configuration",
                          bool(durations) and bool(real["idle_days"])
                          and re.match(rf"{real['idle_days']}\b", durations[0]["v"]) is not None,
                          f"{[d['v'] for d in durations]} vs {real['idle_days']} idle days")
            journal.check("the account states nothing of v0's session lifetime",
                          not [f for f in account["facts"] if f["k"] == "web.session_ttl_hours"])

        # No colleague is invented. What identifies an account here is an
        # address, so every address on the surface must be the real one — a
        # capitalised-words regex reads two adjacent headings as a person and
        # would have failed on « Vous Identifiant », which names nobody.
        addresses = set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", account["text"]))
        # The REAL address is the one the page was given — the account read in
        # the query cache. It was the dying engine's `ACCOUNT` literal until that
        # left it; re-aimed at the answer the page draws from, which is what
        # « invented » is measured against.
        real_one = await pg.evaluate(
            "()=>window.__queries.getQueryData(['/api/v1/auth/me'])?.email ?? null")
        # NOT OVER THE EMPTY SET (B-542): a surface drawing no address at all
        # held « no other account » trivially.
        journal.check("no other account is invented to fill the screen",
                      bool(addresses) and addresses <= {real_one},
                      f"{len(addresses)} address(es): {', '.join(sorted(addresses)) or 'none'}")

        journal.check("no JS error", not errors, str(errors))
        await ctx.close()
        await b.close()

    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
