"""R184 — B-297: what holds the pipeline is DRAWN, and its repair is a path.

THE CLAUSE. §13 asks that one question have one derivation, and §8 that a
« rien » carry its reason. The locks block answers four questions a person acts
on — is the pipeline held, is everything paused, is the automatic trigger
paused, and did a crash leave temporary entries behind — and each is useless
without what makes it decidable: an AGE. « Pris » alone says nothing one can
decide on; « Pris — il y a 4 jours » does.

WHAT IS READ, and the four holds are not the same question:

  1. THE FOUR FACTS ARE DRAWN, each with its own `data-part`, each carrying a
     value. Read on the DOM. A block that draws three of four is the failure
     this hold exists for — the missing one reads as « nothing to report »
     rather than as « not asked ».
  2. THE PENDING SWEEP SKELETONS ITS OWN BLOCK ONLY. Driven through the named
     state where the sweep has not finished: the other three rows still carry
     their values. A skeleton over the whole section would hide three facts
     that have already answered, which is the defect, not thoroughness.
  3. ZERO ORPHANS IS SAID. « Aucune. » — never an empty block. An empty block
     reads as « nothing happened » and §14 asks for « inconnue » over silence.
  4. THE REPAIR IS A PATH, NOT A BUTTON. B-297's own words: the repair stays a
     Maintenance command. So this block offers a cross-reference and no verb of
     its own — no mutating control anywhere inside it.

AND ITS SECOND HALF, THE AGREEMENT. Once the levers exist, the same rule reads
them against these facts: pause is offered only while the pause sentinel is
ABSENT, resume only while it is PRESENT. §13 — one question, one derivation. Two
fields that can disagree is the defect, not something the reader should
reconcile by looking twice.

AND THE AGREEMENT A HAND REACHES. A named state clears the reads' cache, so a
block read right after `__go` is always fresh — which is exactly where a stale
lock row cannot be seen. The walk below opens NO state door: it reads the block,
starts a maintenance command from Maintenance by a finger, comes back, pauses,
resumes, and cuts and restores the automatic trigger by the levers. At every
return each row agrees with the layer's locks read, and the locks read agrees
with the pipeline's own status — « Libre » over a running pipeline is the defect.

RE-AIMED OUT LOUD (OPEN 6, ruled A): « Lancer » and « Arrêter » a pass died with
Arrivées' bar, and no lever took them over. The lock is now taken by the path a
hand still has — a maintenance command, which holds it while it runs — and the
reading « after a hand stop » died with « Arrêter »: no finger releases the lock
any more, the command ends on its own.

RE-AIMED OUT LOUD: Système left the bottom bar (ruling 15); each walk to it opens
the menu, then taps its drawer entry, by a finger.
"""
import asyncio
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ACTED, Journal, SETTLED, open_page, browser_channel, chrome_launch_args

from playwright.async_api import async_playwright

# THE FIVE STATES THIS BLOCK CAN BE IN, by the id `window.__go` takes. Each is
# a fact of the machine rather than a phase of the read: a held lock, a stale
# one, a sweep still running, entries left behind, and everything free.
FREE = "locks-free"
HELD = "locks-held"
STALE = "locks-stale"
SWEEP_PENDING = "locks-sweep-pending"
ORPHANS = "locks-orphans"

# THE FOUR ROWS, by the `data-part` each carries. Named here so a failure says
# which fact was missing rather than « the block is wrong ».
# RE-AIMED: the automatic processing's row left this block — the page says that
# fact ONCE, in the levers, beside its control — so the trigger's reading below
# reads `levers/watcher-state`, its successor.
ROWS = ("locks/pipeline", "locks/pause-sentinel", "locks/sweep")

# WHAT A ROW SAYS, as the two things a fact row IS: a name and a value, read
# from the emitter's own parts rather than from the row's concatenated text.
# READING THE TEXT WHOLE WAS THE WEAKER HOLD, and it fell on its own arbitrary
# threshold: « Pause » beside « Inactive » reads as `PauseInactive`, which is a
# correct row and a short string. What this rule is about is that each fact
# carries a VALUE — so the value is what it reads.
ROW_FACT = """(part)=>{
  const row = document.querySelector(`[data-part="${part}"]`);
  if (!row) return null;
  const said = (selector) => {
    const node = row.querySelector(selector);
    return node ? (node.textContent || '').replace(/\\s+/g, ' ').trim() : '';
  };
  return {
    name: said('[data-part="flux/name"]'),
    value: said('[data-part="flux/value"]'),
    detail: said('[data-part="flux/detail"]'),
  };
}"""

# THE SWEEP'S BLOCK, read whole: it is a block and not a fact row — it holds a
# row, and under it the entries the sweep found.
SWEEP_TEXT = """()=>{
  const block = document.querySelector('[data-part="locks/sweep"]');
  return block ? (block.textContent || '').replace(/\\s+/g, ' ').trim() : null;
}"""

# THE BLOCK'S OWN CONTENT, for the holds that read it whole.
BLOCK_TEXT = """()=>{
  const block = document.querySelector('[data-part="locks"]');
  return block ? (block.textContent || '').replace(/\\s+/g, ' ').trim() : null;
}"""

# WHETHER A ROW IS A SKELETON rather than an answer. The skeleton is drawn by
# the shared primitive, so it is read by ITS marker and not by « the row has no
# text »: a row can be empty for reasons that are not a skeleton, and reading
# emptiness would call both the same thing.
IS_SKELETON = """(part)=>{
  const row = document.querySelector(`[data-part="${part}"]`);
  if (!row) return null;
  return Boolean(row.querySelector('[data-skeleton]') || row.matches('[data-skeleton]'));
}"""

# EVERY CONTROL INSIDE THE BLOCK, with what it would ask for. A cross-reference
# is a path — it carries `data-go` or `data-page` and asks the server for
# nothing — and anything else inside this block would be the repair button
# B-297 refuses.
CONTROLS = """()=>[...document.querySelectorAll(
  '[data-part="locks"] button, [data-part="locks"] a')]
  .map((node) => ({
    parts: node.dataset.part || '',
    go: node.dataset.go || node.dataset.page || '',
    text: (node.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 60),
  }))"""

# WHAT THE LAYER WAS ASKED FOR, so « the block drew four facts » cannot be true
# of a build that drew them from nothing. Read through the mocks' own record,
# because the layer replaces `fetch` and a request event would never fire.
ASKED = """()=>(window.__mocks?.answered?.() || [])
  .filter((call) => call.operationId === 'readLocks')
  .map((call) => call.status + ' ' + call.operationId)"""

# WHETHER A CONTROL IS ON SCREEN, for the agreement half.
PRESENT = """(part)=>Boolean(document.querySelector(`[data-part="${part}"]`))"""

# THE SENTENCE A ZERO WEARS. The interface's own word for « the sweep found
# nothing », which is a real answer and not an absence.
# RE-AIMED (torrent-mate#1086 review): a pill's word is lowercase beside the others.
NONE_SAID = "aucune"

# THE LAYER'S OWN ANSWERS, asked directly so the drawing is compared against
# what the server says and not against what the walk hoped for.
LAYER = """async ()=>{
  const locks = await (await fetch('/api/v1/maintenance/locks')).json();
  const status = await (await fetch('/api/v1/pipeline/status')).json();
  return {held: locks.pipelineLock.held, pause: locks.sentinels.pause,
          watcherPaused: locks.sentinels.watcherPaused, state: status.state,
          watcherEnabled: status.watcherEnabled};
}"""

# PRESSING A CONTROL THE WAY A FINGER DOES: scrolled into view, hit-tested at its
# centre, clicked only when nothing covers it.
PRESS = """(selector)=>{
  const control = document.querySelector(selector);
  if (!control) return {found: false, pressed: false, covered: ''};
  control.scrollIntoView({block: 'center'});
  const box = control.getBoundingClientRect();
  const hit = document.elementFromPoint(box.left + box.width / 2,
                                        box.top + box.height / 2);
  const mine = Boolean(hit) && (hit === control || control.contains(hit));
  // THE CONTROL IS CLICKED once the finger is proved to land on it: what the
  // point hits may be a drawing inside it (the menu button's SVG has no click).
  if (mine) control.click();
  return {found: true, pressed: mine,
          covered: mine ? '' : ((hit && (hit.dataset.part || hit.tagName)) || 'nothing')};}"""

# SYSTEM IS REACHED FROM THE DRAWER (ruling 15): the menu, then its entry.
MENU = '[data-drawer]'
SYSTEM_TAB = '#drawer [data-navgo="sys"]'
# THE MAINTENANCE COMMAND THAT TAKES THE LOCK: a real run of a query, which
# changes no file. Its panel covers the menu button, so Back closes it first.
MAINTENANCE_TAB = '#drawer [data-navgo="maint"]'
COMMAND_TOPIC = '[data-maintopic="query"]'
COMMAND = '[data-maintact="library-status"]'
RUN = '[data-maintenance-run]'
BACK = "back"

# WHETHER A FINGER WOULD REACH A CONTROL, without pressing it.
REACHABLE = """(selector)=>{
  const control = document.querySelector(selector);
  if (!control) return false;
  const box = control.getBoundingClientRect();
  const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
  return Boolean(hit) && (hit === control || control.contains(hit));}"""

# THE WORD A HELD LOCK AND AN ACTIVE PAUSE WEAR, the interface's own.
HELD_SAID = "pris"
# WHAT A STALE HOLDER IS TOLD (pipeline-lock-prep, question 4): there is no file and
# a dead holder blocks nothing, so the line says the process is gone and that the
# supervisor settles it — never that something stays or that nothing can start.
STALE_LINE = "Le processus qui l'a pris ne tourne plus ; le superviseur le constate à son prochain passage."
# ONE PAIR FOR EVERY MECHANISM ON OR OFF — read whole, since « actif » is inside « inactif ».
STATES = json.loads((pathlib.Path(__file__).resolve().parent.parent / "design" / "src" / "i18n" / "fr.json")
                    .read_text(encoding="utf-8"))["states"]

# WHAT COUNTS THE STATE DOORS, installed before the application assigns them.
COUNT_THE_DOORS = """(() => {
  window.__doorsOpened = [];
  let held;
  Object.defineProperty(window, "__go", {
    configurable: true,
    get: () => held,
    set: (value) => {
      held = typeof value === "function"
        ? (...args) => { window.__doorsOpened.push("__go"); return value(...args); }
        : value;
    },
  });
})();"""


async def drive(journal, page, state):
    """Drives one named state and holds that it is reachable at all.

    AN UNKNOWN ID IS A FALL, NEVER A CRASH. `window.__go` throws on a state the
    table does not declare, and a script that let the exception out would end in
    a traceback with no FAIL line — which reads as the instrument breaking
    rather than as the interface missing the state. So the throw is caught and
    recorded as the hold it is.

    Args:
        journal: The run's journal.
        page: The prototype's page.
        state: The named state's id.

    Returns:
        Whether the state could be driven.
    """
    try:
        await page.evaluate("(id)=>window.__go(id)", state)
        reached = True
        detail = ""
    except Exception as error:  # noqa: BLE001 — the message IS the measurement
        reached = False
        detail = str(error).splitlines()[0]
    journal.check(f"{state} is a state the table declares", reached, detail)
    await page.wait_for_timeout(SETTLED)
    return reached


async def press(journal, page, selector, claim):
    """Presses one control by a finger and holds that it was reachable.

    Args:
        journal: The run's journal.
        page: The prototype's page.
        selector: The control's selector.
        claim: What the hold says.

    Returns:
        Whether the control was pressed.
    """
    aim = await page.evaluate(PRESS, selector)
    journal.check(claim, aim["found"] and aim["pressed"], str(aim))
    await page.wait_for_timeout(ACTED)
    return aim["found"] and aim["pressed"]


async def agrees(journal, page, moment):
    """Holds that the drawn rows say what the layer answers, and the layer agrees with itself.

    Args:
        journal: The run's journal.
        page: The prototype's page, on Système.
        moment: Where in the walk the reading is taken, for the failure line.
    """
    lock = await page.evaluate(ROW_FACT, "locks/pipeline")
    pause = await page.evaluate(ROW_FACT, "locks/pause-sentinel")
    watcher = await page.evaluate(ROW_FACT, "levers/watcher-state")
    layer = await page.evaluate(LAYER)
    said_held = bool(lock) and HELD_SAID in lock["value"]
    # ENGAGED, THE PAUSE SAYS « en pause » — his word (09-30), not « actif »:
    # a pause that is on is a pause, and off it is « inactive », agreeing with « la pause ».
    said_pause = bool(pause) and pause["value"] == STATES["paused"]
    journal.check(f"{moment}: the pause sentinel says « {STATES['paused']} » or « {STATES['inactive_feminine']} », "
                  "no other word",
                  bool(pause) and pause["value"] in (STATES["paused"], STATES["inactive_feminine"]), f"{pause!r}")
    said_watcher_paused = bool(watcher) and watcher["value"] == STATES["inactive"]
    journal.check(f"{moment}: « Verrou du pipeline » says what the locks read answers",
                  bool(lock) and said_held is layer["held"], f"{lock!r}, layer {layer}")
    journal.check(f"{moment}: the layer's lock agrees with the pipeline's own state",
                  layer["held"] is (layer["state"] != "idle"), f"layer {layer}")
    journal.check(f"{moment}: the pause sentinel says what the locks read answers",
                  bool(pause) and said_pause is layer["pause"], f"{pause!r}, layer {layer}")
    journal.check(f"{moment}: the trigger sentinel says what the locks read answers",
                  bool(watcher) and said_watcher_paused is layer["watcherPaused"],
                  f"{watcher!r}, layer {layer}")
    journal.check(f"{moment}: the locks read's trigger sentinel agrees with the pipeline's own "
                  "trigger — one fact, two readers",
                  layer["watcherPaused"] is (not layer["watcherEnabled"]), f"layer {layer}")


async def agreement_by_hand(journal, browser):
    """Walks start, pause, resume and stop by a finger, reading the block at every return.

    Args:
        journal: The run's journal.
        browser: A launched browser.
    """
    context, page = await open_page(browser)
    await context.add_init_script(COUNT_THE_DOORS)
    await page.reload(wait_until="load")
    await page.evaluate("()=>window.__loadingDone?.()")
    await page.evaluate("()=>document.querySelector('#toastx')?.click()")
    await page.wait_for_timeout(SETTLED)

    steps = (
        (MENU, "the menu is opened by a finger", None),
        (SYSTEM_TAB, "Système is reached by a finger", "at rest"),
        (MENU, "the menu is opened again by a finger", None),
        (MAINTENANCE_TAB, "Maintenance is reached by a finger", None),
        (COMMAND_TOPIC, "its topic is opened by a finger", None),
        (COMMAND, "a maintenance command is opened by a finger", None),
        (RUN, "and its « Lancer » is pressed by a finger", None),
        (BACK, "", None),
        (MENU, "the menu is opened a third time by a finger", None),
        (SYSTEM_TAB, "Système is reached again by a finger", "after a maintenance command"),
        ('[data-part="levers/pause"]', "« Mettre tout en pause » is pressed", "after a pause"),
        ('[data-part="levers/resume"]', "« Reprendre » is pressed", "after a resume"),
        ('[data-part="levers/watcher"]', "the automatic trigger is cut by a finger",
         "after the trigger is cut"),
        ('[data-part="levers/watcher"]', "and turned back on by a finger",
         "after the trigger is back"),
    )
    for selector, claim, moment in steps:
        if selector == BACK:
            # THE COMMAND'S PANEL COVERS THE MENU BUTTON: Back, the way a phone
            # closes it, until the button answers a finger again.
            for _ in range(3):
                if await page.evaluate(REACHABLE, MENU):
                    break
                await page.go_back()
                await page.wait_for_timeout(SETTLED)
            continue
        if not await press(journal, page, selector, claim):
            break
        if moment is not None:
            await agrees(journal, page, moment)
    opened = await page.evaluate("()=>window.__doorsOpened")
    journal.check("and the walk opened no state door — `__go` called zero times",
                  opened == [], str(opened))
    await context.close()


async def main():
    """Reads the locks block in each of its five states."""
    journal = Journal("R184 — B-297: what holds the pipeline is drawn, "
                      "and its repair is a path")
    async with async_playwright() as playwright:
        # THE INSTALLED CHROME, as every rule here launches: the repository's
        # own browser, never a download this script would have to manage.
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)

        # 1 — THE FOUR FACTS, each with a value, in the ordinary state.
        await drive(journal, page, FREE)
        asked = await page.evaluate(ASKED)
        journal.check("the locks read is asked for", bool(asked), f"{asked}")
        for part in ROWS:
            fact = await page.evaluate(ROW_FACT, part)
            journal.check(f"{part} is drawn and carries a value",
                          bool(fact) and bool(fact["name"]) and bool(fact["value"]),
                          f"{fact!r}")

        # AND THE AGE IS SAID where the fact has one. A held lock without its
        # age is the defect this rule was written for: « Pris » is not a fact
        # anyone can act on.
        await drive(journal, page, HELD)
        held = await page.evaluate(ROW_FACT, "locks/pipeline")
        journal.check("a held lock says so AND says since when",
                      bool(held) and HELD_SAID in held["value"]
                      and len(held["value"].split(HELD_SAID)[-1].strip(" —")) > 2,
                      f"{held!r}")

        await drive(journal, page, STALE)
        stale = await page.evaluate(ROW_FACT, "locks/pipeline")
        journal.check("a stale lock is named as stale, not as held",
                      bool(stale) and "obsolète" in stale["value"], f"{stale!r}")
        journal.check("a stale lock says its holder is gone and the supervisor settles it",
                      bool(stale) and stale["detail"] == STALE_LINE, f"{stale!r}")

        # 2 — THE PENDING SWEEP SKELETONS ITS OWN BLOCK, and the other three
        # rows still answer.
        await drive(journal, page, SWEEP_PENDING)
        sweeping = await page.evaluate(IS_SKELETON, "locks/sweep")
        journal.check("the unfinished sweep draws a skeleton", sweeping is True,
                      f"{sweeping}")
        for part in ROWS[:-1]:
            other = await page.evaluate(IS_SKELETON, part)
            fact = await page.evaluate(ROW_FACT, part)
            journal.check(f"{part} still answers while the sweep is pending",
                          other is False and bool(fact) and bool(fact["value"]),
                          f"{fact!r}")

        # 3 — ZERO ORPHANS IS SAID, in the state where the sweep has finished
        # and found nothing.
        await drive(journal, page, FREE)
        sweep = await page.evaluate(SWEEP_TEXT)
        journal.check("a sweep that found nothing says so",
                      bool(sweep) and NONE_SAID in sweep, f"{sweep!r}")

        # AND AN ENTRY IS DRAWN WITH ITS AGE when the sweep found one.
        await drive(journal, page, ORPHANS)
        orphan = await page.evaluate(ROW_FACT, "locks/orphan")
        journal.check("an entry left behind is drawn, with its age",
                      bool(orphan) and bool(orphan["name"])
                      and any(word in orphan["value"]
                              for word in ("jour", "heure", "minute", "instant")),
                      f"{orphan!r}")

        # 4 — THE REPAIR IS A PATH. Every control inside the block leads
        # somewhere; none of them acts.
        controls = await page.evaluate(CONTROLS)
        journal.check("the block offers a way to the repair",
                      any(one["go"] for one in controls), f"{controls}")
        # AND THE HOLD IS NOT VACUOUS: « every control leads somewhere » is also
        # true of a block with no control at all, which is the shape of a green
        # line that measures nothing. The corpus is asserted in the same breath.
        journal.check("and no control inside it acts",
                      bool(controls) and all(one["go"] for one in controls), f"{controls}")

        # 5 — THE AGREEMENT. The levers and these facts answer one question
        # between them, so they cannot say different things about it.
        for state, sentinel_on, offered, hidden in (
            ("levers-running", False, "levers/pause", "levers/resume"),
            ("levers-paused", True, "levers/resume", "levers/pause"),
        ):
            if not await drive(journal, page, state):
                continue
            fact = await page.evaluate(ROW_FACT, "locks/pause-sentinel")
            said_on = bool(fact) and fact["value"] == STATES["paused"]
            journal.check(f"{state}: the pause sentinel reads as the state says",
                          said_on is sentinel_on, f"{fact!r}")
            journal.check(f"{state}: the lever offered agrees with that sentinel",
                          await page.evaluate(PRESENT, offered)
                          and not await page.evaluate(PRESENT, hidden),
                          f"{offered} present={await page.evaluate(PRESENT, offered)}, "
                          f"{hidden} present={await page.evaluate(PRESENT, hidden)}")

        await context.close()

        # 6 — THE AGREEMENT A HAND REACHES, in a page no state was driven in.
        await agreement_by_hand(journal, browser)
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
