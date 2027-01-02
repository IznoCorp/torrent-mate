# L10-ter — the model: the application's frame, part by part

**What this file is.** Invariant 10 of `docs/reference/frontend-architecture.md` has been binding
since L09 — « the frame does not name the domain » — and its subject, the frame, was never
defined. This is the definition. It is documentary and structural: **no rendering is drawn
here**, because the rendering of every part below is already validated by the operator (mission of
2026-08-19) and unchanged. What was missing was not an image but a model — which part exists,
where it lives under invariant 10, what it owns, what it must never know, and **who draws it
today**, which `docs/reference/frame-survey.md@b657c5957` measured.

**How to read a part.** Each carries five lines: *what it is* · *where it lives* (the directory
invariant 10 assigns, and the file) · *what it owns* · *what it never knows* · *today → target*,
naming the lot that moves it. « Today » is the survey's finding; « target » is the plan's.

---

## 1. Three words, fixed here so the rest can use them

- **The frame** is everything on screen that is not a surface's content: the document skeleton,
  the chrome (top bar, tab bar, action button, the bottom slot), the layers (drawer, screen, sheet,
  dialog, popover, toast, scrim), the entry (splash, login, install proposal, theme), and the
  machinery beneath them (boot, address, history and ladder, page host, focus, scroll, geometry,
  liveness, offline). Invariant 10 is about this list and nothing else.
- **A surface** is what a feature draws inside a slot the frame offers. Four kinds, and the kind
  decides the address (D1) and the ladder step (D1b): a **page** (`#view`, its own path, replaces
  on switch), a **screen** (a route over the page, its own path, pushes), a **panel** (the sheet,
  a descriptor of facts, addressed in the query when its subject is stable), and a **transient**
  (dialog, popover, toast — no address; Back closes a dialog, a timer or a tap closes the others).
  A fifth kind does not exist: a feature that needs one has found a hole in this model and says so
  in its wave's design rather than inventing a layer.
- **The template** is the contract between the two: the frame offers a slot, a table entry and a
  set of verbs; a feature supplies a component, a descriptor and its own query slice. **A new
  surface never edits the frame's code** — it adds a row to a table the frame reads (`routes/`,
  the navigation table, `PAGES` in the page host) and a folder under `features/`. That is the
  whole test of whether the template is finished: the day §18's ratio page lands with zero lines
  in `app/`, `ui/` or `lib/`, it is.

---

## 2. The frame, part by part

### Part 1 — The document

*What it is.* `webui/design/index.html`: the skeleton every module finds when it
evaluates, in an order that is itself a decision (the splash first so it paints first; the skip
link first in the frame; the layers last so they paint over the page; `#toast`'s live region
present before any text reaches it).
*Where it lives.* The document itself — outside every directory, which is right: it names no
module and no domain.
*What it owns.* The **ids that are contracts**: `#port`, `#view`, `#nav`, `#drawer`, `#dlg`,
`#toast`, `#scrim`/`#sheet` (rendered by React at these very ids), `#screen`, `#installbar`,
`#login`, `#splash`, `#fab`. The `pwa:start…end` block the login gate borrows. The viewport meta.
*What it never knows.* A page name, a title, a count. Its only words are the shell's own
(« Aller au contenu », the login labels) — and those are the `server` namespace's, served by
`serve.py` from `fr.json`.
*Today → target.* Correct as a skeleton. Two containers are declared EMPTY for the engine to fill
(`#nav`, `#drawer`) and one is dead (`#screen`). Target: the empty containers become React mount
points or disappear (a React tab bar renders `<nav id="nav">` itself, as `ui/sheet.tsx` renders
`#sheet`), `#screen` is removed with its three readers, and `theme-color` follows the theme
(B-233). **L15** for the containers and the meta; **L13** for `#screen`.

### Part 2 — The boot

*What it is.* `app/shell.tsx`: the order in which seams, store, cache, relay and root are
installed. It decides WHEN; the modules it calls decide WHAT.
*Where it lives.* `app/` — the application's shape, by definition.
*What it owns.* The order, and the single instant each owner is created (store, query client,
history).
*What it never knows.* An event name, a query key, a media title. It names FEATURES — seven
`install*` imports from `features/*` (`grep -o "install[A-Za-z]*" app/shell.tsx | sort -u`) — which
is the frame naming its parts once, the
same species as `router-tree.tsx`'s one import per page, blessed under invariant 10 by L10's
reading (`frontend-architecture.md` § 3, invariant 10, « re-measured at L10's close »).
*Today → target.* Already the frame's. It also re-parents `#shell` relative to `#screen`
(`shell.tsx:288–291`) — the one line that reads a dead node, gone with **L13**. The i18n bootstrap
(`src/i18n`, imported first for its side effect) is this part's too: the boot decides that the
words exist before the first component asks for them.

### Part 3 — The address model and the router

*What it is.* `lib/addresses.ts` (which page sits at which path, which screen belongs to which
parent, the tiers of D1), `app/router-tree.tsx` (which addresses exist), `routes/*` (one file per
address, thin).
*Where it lives.* `lib/` for the model, `app/` for the tree, `routes/` for the leaves — two of
invariant 10's three named exceptions, because an address IS a page's identity.
*What it owns.* Identity in the path, state in the query (D1); the parent floor under a cold
screen (D1b, rule 3); the sign-in address as a layer over a built frame.
*What it never knows.* How a page is drawn, or what its data is.
*Today → target.* Already the frame's, and complete. **Unchanged by any lot** — but see Part 5:
the page TABLE exists four times, and `PAGE_PATHS` here is one of the four.

### Part 4 — History and the ladder

*What it is.* Two halves today. `app/history-bridge.ts` owns the PRIMITIVES — `record`, `replace`,
`pushLayer`, `back`, `rewind`, `onBack` — on the one history instance the router also uses. The
engine owns the LOGIC: `onEngineBack` walks the ladder (drawer → `#screen` → sheet → page → exit
guard), `unwindLayer`/`__derouler` announce a layer's own pop so it is not read as a navigation,
`hideLayers` resets every layer for `__go`, `__closeLayers` says what a scrim tap closes.
*Where it lives.* `app/` — a ladder is the application's shape: it knows the NAMES of layers and
their rank, never what any layer shows.
*What it owns.* The ranking of layers; that opening pushes and adjusting replaces (D1b, rule 1);
that a top-level switch replaces (rule 2); the exit guard; the announcement of an unwind.
*What it never knows.* The content of any layer. A layer registers itself — a name, an `isOpen`,
a `close(pop)` — and the ladder walks registrations. The sheet already does exactly this through
`window.__panel`; the drawer and the dialog should register the same way.
*Today → target.* The ladder is missing a rung (**B-229**: the dialog pushes no entry and Back
does not close it, against D1's own third tier) and walks a dead one (`#screen`). Target: one
`app/layers.ts` holding the ranked registrations, the back handler, `closeLayers` and
`hideLayers`, with the engine calling it through the seam it already has. **The ranking is
frame; the move is behaviour** — so the drawer and dialog REGISTER in **L15** (a rung added,
held by a rule), and the handler **landed** in `app/layers.ts` at L13 — ranked registrations, the
back handler, `closeLayers` and `hideLayers`, out of the engine, carrying D-L13-1's shape
(`docs/reference/frontend-architecture.md` § 2).

### Part 5 — The page host and the page table

*What it is.* `app/page-host.tsx` portals a page into `#view`, names it for a screen reader,
marks `#port` busy, and announces the handover both ways. Beside it, **the table**: which pages
exist, at which path, with which label, icon, badge derivation, and whether they sit in the bar.
*Where it lives.* `app/` — and the table is invariant 10's third exception, « whatever table the
shell reads to compose navigation ».
*What it owns.* One owner for `#view` at a time (R77); the page heading; `aria-busy`.
*What it never knows.* What a page draws or fetches. It knows a page's NAME and its `Body`.
`app/not-found.tsx` is the one page the FRAME draws — the answer to an address nobody serves — and
it belongs here, not to a feature: it names no domain.
*Today → target.* **The table exists four times**, and a fact that exists four times is stale in
three of them: `PAGES_OF()` in the engine (id, label, icon, badge, `offBar`, `fab`), `NAVIGATION`
in the engine (the drawer's grouping — Supervision / Système / Configuration), `PAGES` in the page
host (id → component), `PAGE_PATHS` in `lib/addresses.ts` (id → path). Target: **one table,
`app/navigation.ts`** — id · path · component · label key (`fr.json`) · icon · group · in the bar
· has the action button · `badge()` — that the page host, the tab bar, the drawer and the address
model all read, and that a new page joins with one row. The badge derivation is a FUNCTION the row
points at, exported by the feature (`features/acquisition/queries.ts` already computes « to grab
+ to resolve »), so the frame names the feature once and never its counters. **L15.** After it,
the engine holds no copy: `PAGES_OF` and `NAVIGATION` are subtracted, and the engine's `render()`
asks the seam for `fab` and the 404 fallback, the way it asks `__address` for a path.

### Part 6 — The chrome

*What it is.* The top bar (brand, connection mark, burger, avatar), the tab bar, the floating
action button, and the **bottom slot** — the place above the tab bar where a feature may put a
bar of its own (today: the library's selection bar) and where the install proposal and the toast
also sit, all clearing the bar through `--tm-bottom-bar-h`.
*Where it lives.* `app/` for the bars (`app/top-bar.tsx`, `app/tab-bar.tsx`,
`app/action-button.tsx`, `app/bottom-slot.tsx`); `ui/` for what they are built from.
*What it owns.* Geometry — safe areas, the published bar height (R84, one publisher), **the
z-order**, which today is not a decision but an accumulation: the tab bar is `z-50`; above it the
drawer and the install card (`z-[55]`), the selection bar (51), the popover, the harness panel
and the login (60), the splash (70); **and below it the dialog (48) — a confirmation opens with
the tab bar over its lower edge (B-237)**. One ranked list, in one place, is what this part owns;
`md:hidden` on the bar; the current-page mark (`aria-current`); the slot's stacking.
*What it never knows.* What a badge counts, what a slot contains, what the action button does
on a given page (the table says whether there is one; the page says what it does).
*Today → target.* The top bar is static markup with one React child; the tab bar is **rebuilt
by the engine on every `render()`** (B-231) from the engine's table; the FAB is toggled by the
engine; the selection bar is created by the engine and appended to `#device`. Target: the four
are React, reading the one table of Part 5 and the store; the selection bar becomes the
library's component rendered into the frame's slot (a portal into `app/bottom-slot.tsx`'s node,
which is how `#view` already works). **L15.** Node identity across a page switch becomes a
property (§ 3, P2) and a rule holds it.

### Part 7 — The layers

*What it is.* The drawer, the screens, the sheet, the dialog, the popover, the toast, and the
scrim under three of them.
*Where it lives.* `ui/` for the primitives — `ui/sheet.tsx` exists; `ui/drawer.tsx`,
`ui/dialog.tsx`, `ui/popover.tsx`, `ui/toast.tsx` join it; `app/` for the HOSTS that hold the
verbs and the state: `app/panel-host.ts` exists, and it is the precedent — a descriptor of facts
crosses, the markup is the component's.
*What it owns.* Open and close, the history entry each kind takes (Part 4), the drawer's own
dismiss gesture (`app/drawer-gesture.ts`, E-002 — it stays a frame gesture and moves with the
drawer in L15), focus in and out
(`app/focus.ts`, which already watches `data-open` on all of them and needs nothing from the
engine), `inert` on the background, the accessible name (a dialog reads its own heading; a drawer
is « Menu »), **and the scrim — with ONE owner.** Today the scrim is raised by the engine for the
drawer and the dialog and by React for the sheet, on one shared element; `hideLayers` and
`closeDlg` each clear it as a side effect. Target: the layer host raises the scrim when any
scrim-backed layer is open and no one else writes it.
*What it never knows.* What a dialog asks. The two engine producers hand `openDlg` an HTML
string today; they hand it a descriptor — `{ heading, body, actions: [{ text, tone, target }] }`
— exactly as `panel.open` receives one. A toast is `{ message, undo? }`. A popover is
`{ anchor, content }` where content is the feature's component. A drawer is the navigation table
plus the appearance control plus the served identity — three things the frame owns anyway.
*Today → target.* Sheet and screens are React; drawer, dialog, popover, toast are the engine's.
**L15** converts the four, each behind a descriptor on the seam the engine already speaks
(`window.__panel`'s sibling verbs), each with its rule, oracle green — the sheet's own conversion
is the proof this is « one kind of change ». The ten panel PRODUCERS (the descriptors' authors)
are not layers and not chrome: they are Part 12's subject.

**A BOTTOM LAYER COVERS THE TAB BAR — dictated by the operator on 2026-08-30, from a screenshot
of the acquisition sheet, and corrected by the operator the same evening after the steward first
wrote the opposite.** Today the sheet is anchored at the screen's bottom edge (`bottomSheet`:
`bottom-0 z-[47]`) and rises BEHIND the tab bar (z-50), so the bar stays painted over the sheet's
foot and the sheet's body reserves the bar's height by a padding to keep its last action reachable.
The operator wants the sheet to rise from the screen's bottom edge **over** the bar: **while a
bottom layer is open the tab bar is not seen** — the layer ranks above it, the padding that
reserved the bar's height goes with the overlap it compensated, and the scrim and the bar are both
under the layer. Inherent to the template, not a property of one sheet: every bottom layer (the
sheet, the dialog already at 56) paints over the chrome. It changes nothing of interaction —
`app/focus.ts` already marks `#nav` `inert` under a modal, and B-237 measured that the bar's
buttons were never hit-testable over one. P31 is the property; B-248 is the entry; L15 carries it
as a behaviour change in its own commit. The words are the operator's; the reading was the
steward's, wrong once, and this is the corrected one.

### Part 8 — Focus, scroll and geometry

*What it is.* `app/focus.ts` (focus enters a layer and returns), `app/scroll-restoration.ts`
(position per history entry), `app/bar-height.ts` (the runtime token).
*Where it lives.* `app/` — all three already.
*What it owns.* The focus stack; the scroll memory keyed by entry; one publisher of
`--tm-bottom-bar-h`.
*What it never knows.* A route, a panel, a domain. All three read the document and the history.
*Today → target.* Already the frame's. One debt stays written where it is: « programmatic
scrolling has one path » (plan § 1, the semantic index's door) is NOT paid — `focus.ts` writes
`#port.scrollTop` from the skip link and the engine writes `scrollTop` at **eleven** sites
(`grep -c "\.scrollTop = " legacy.js`), `applyState` on every page switch among them
(`legacy.js:9656`). Target: `scroll-restoration.ts` exports the one verb and every caller uses
it; the sheet resetting ITS OWN port is not a second path (a layer's port is not `#port`) and is
written down as such. The engine's writes go with **L13** (or with the producer that owns each, in
**L19**); the skip link's goes when the index is scheduled, and not before — churn with no defect
is churn. **Pull-to-refresh** (`#ptr` — `index.html:258`, the gesture in `design/src/lib/pull-gesture.ts` since L12, wired at `legacy.js:32182`) is this part's: a gesture on
`#port` that knows nothing of what refreshes — it MOVED with the gesture vocabulary, into
`design/src/lib/pull-gesture.ts`.

### Part 9 — The entry

*What it is.* The splash (paints first, stays until the interface has rendered), the login gate
(a layer over a built frame, at `/login`), the install proposal (two platforms, two forms — R51),
the appearance (read from `localStorage` before first paint by the inline script the login gate
borrows).
*Where it lives.* `app/` — `app/splash.ts`, `app/sign-in.tsx`, `app/install.ts`,
`app/appearance.ts`; the inline script stays in the document because it must run before any
module does.
*What it owns.* When the splash lifts (`__loadingDone`); the gate's show/hide and its address;
who is asked to install and when (never over the gate, never when standalone, not twice a
session); **standalone-mode detection** (`display-mode: standalone`, read today only by the install
offer at `legacy.js:9878`) as the one place that knows whether browser chrome exists around the
application; the theme's three values and the meta that follows them (B-233).
*What it never knows.* What is behind the gate. The gate posts to `/api/auth/login` and reads a
yes or a no; rights (§17) are a feature's to read from `/api/auth/me`, never the gate's.
*Today → target.* All four are engine logic over static markup (`legacy.js:9678–9915`, `10116`).
L13 currently names « `/login` and the splash as components » among the engine's residue. **They
move to L15 with the rest of the frame** — they are the frame, and §17 (L18) redraws the gate for
Plex SSO and cannot do so while the gate is engine code (D5 allows no addition there).

### Part 10 — Liveness and data

*What it is.* `lib/relay.ts` and its siblings, `app/live-updates.ts`, `app/connection-notice.tsx`,
`lib/query-client.ts`, `app/store.ts`, `mocks/`.
*Where it lives.* As it is — L08 to L10 placed each under invariant 10 and measured it.
*What it owns.* Server state in the cache and nowhere else (invariant 4); the address in the
router; **only ephemeral interface state in the store** — which page, which tab, which lens, a
panel's descriptor, selection mode, phase. The relay's condition drawn once, outside the router.
*What it never knows.* An event name or a key (`features/*/live.ts` own those).
*Today → target.* Done. **Unchanged.** One consequence for the parts above: a layer's open state
(`panelOpen`) is already store state, so the drawer's and the dialog's become the same —
`drawerOpen`, `dialogDescriptor` — and the engine reads them through the seam rather than the
DOM, as `panel.isOpen()` already does.

### Part 11 — The `window.__*` seams

*What it is.* The names the shell publishes on `window` for the modules mounted apart from it
(`__address`, `__bridge`, `__panel`, `__screens`, `__store`…).
*What it never knows.* No seam exists to drive or measure the interface from outside.

### Part 12 — What is NOT the frame and the engine still owns: the producers and the verbs

*What it is.* Ten `panel.open(…)` producers (every sheet's content: the follow sheet, the journey,
the « ⋮ », the account menu, a setting, the seasons, the acquisition status), the Découvrir feed
(list, poster, deck, footer), the episode popover's content, **and the 71 `data-*` verbs the
document-level delegation handles** (`legacy.js:10136–10894`; four more `dataset.*` keys are read
outside that span, by the gestures) — the actions those surfaces offer. `app/engine-data.ts` (34
domain words: what the engine reads with no component to ask for it) is this part's seam and dies
with the last producer.
*Where it lives.* `features/<domain>/` — a producer is a function from the cache to a descriptor,
and it belongs with what makes it change.
*What it owns.* What a surface says and offers.
*What it never knows.* How the frame draws it.
*Today → target.* All in the engine, all reading the sixty fixture families L13 was told belong
« to surfaces the engine still draws ». They belong to surfaces the engine still PRODUCES, and
D5's « surface by surface » applies to them exactly as it did to the pages: each producer moves to
its feature with its share of the fixture dying, oracle green. **No lot owes this today** (B-236);
**L19** does from here. The delegation's verbs move with their producers where a producer owns
them (`data-cancelsetting` is the settings feature's) and to `app/` where they are the frame's
(`data-drawer`, `data-navgo`, `data-sheet`).

### Not assigned to a part, and said so — `lib/queue.ts`

Invariant 10's own text deferred one arbitration « to the next wave »: whether a shared domain
module (`lib/queue.ts`, 169 domain words by the invariant's count, 6 by the arm's) belongs in a
`domain/` bucket rather than in `lib/`. **Decided here, and it is the phase's to decide under
§ 7.1**: no bucket yet. A bucket with one member is a folder for a KIND of file, which the tree
rule forbids; the ratchet (`check-frame-domain.py`) holds the count from rising; and L16 adds the
second shared domain module (a tracker is read by the acquisition and by the media sheet), which is
the day a `domain/` bucket has two members and a reason. L16's design takes it up.

### Part 13 — Offline and the worker (BUILT by L11; this is the model it was built from)

*What it is.* The service worker, the offline shell, the queue of mutations that have not left yet, the
platform entry points (share target, link handling).
*Where it lives.* `app/` for registration, update discipline and the queue; the worker source
beside `index.html`; the manifest and the worker route in `serve.py` until switchover.
*What it owns.* The cached SHELL — the document, the bundles, the icons, the fonts — and nothing
under `/api/` or the stream (`NetworkOnly`, as `docs/production/web-ui.md@a50cf558d` § PWA has it); the update discipline
(`registerType: 'prompt'`, check on load / visibility / 15 min / a live-stream hello naming another commit, one reload, at a calm moment, which brings back the words typed in a list's filter: `app/kept-over-reload.ts`). **L11 changed the
SIGNAL and the ORDER, and both are recorded where they were decided**: the comparison is
`/build.json` against a build identity baked into the bundle, never `/api/version` — the mock layer
replaces the page's network call and answers only the contract, so a poll there could not fail; and
the reload follows `controllerchange` rather than the poll, because `registration.update()` resolves
when a worker begins INSTALLING and reading `waiting` straight after it swaps nothing. The queue's
exactly-once departure.
*What waits in the queue* (`app/outbox.ts`, IndexedDB). A mutation the network did not take, and a choice still
offering « Annuler », kept from its tap (`keepWrite`, `lib/query-client.ts`): sent when the offer ends, at once when the
page is hidden or left, or by the next start, always under one `Idempotency-Key`, which the server applies once. What the
network did not take is tried again by itself, after 2 s then less and less often up to each minute, whatever the browser
says of the network; one tab sends at a time (a Web Lock), and what each act came to is said by its feature or the notice. An
« Annuler » is marked in `localStorage`, the only store a page being left has time to write (`app/kept-marks.ts`). A
mutation that destroys never waits (`lib/write-holding.ts`), and one leaves under its owner's session or not at all. A
save whose end is owed even to a page loaded again (`saidAfterReload` in that table: a configuration file, an account, a
role) is kept there too until it is answered: the next page asks again under the same key and says the first answer.
*What the device remembers beside it.* The outcomes a person asked for and was not told yet (`lib/asked-outcomes.ts`,
`localStorage`): a Plex check, a relaunch, a follow's or a season's search, a medium's rescrape, an act that waits its turn,
a maintenance command, a cross-seed, the service's restart, a provisional password (that it was sent, never the password). Said once,
by one tab however many are open, forgotten at sign-out or after a day. Each feature takes up its own; it is not the queue's.
*What it never knows.* What a mutation IS. The queue holds opaque envelopes (a key, a request, its owner, the instant
before which it stays) and replay calls the same mutation function. **L11 kept the intent and moved the writer**: `send()` is
the one seam every mutation call site already passes through, so enqueuing there is the same
behaviour with one writer — a rule re-applied at every call site is a rule that will be missing from
the next.
*Today → target.* **Done by L11.** The sentence this cell used to carry — « the design host's
worker caches nothing, deliberately » — was amended in the README by the wave that overturned it:
a navigation goes to the NETWORK first and falls back to the cache, so the failure that decision
named is removed rather than tolerated. And the shell is completed by the RUNNING application
rather than at install, because the only document a phone can install from is the sign-in gate,
where `/` itself answers 401 (B-259).

---

## 3. « As close to a mobile application as possible », as properties a rule can read

The dictated objective is a mood until it is a list. Each row: the property, **the instrument that
reads it** (exists · to build · device-only), whether it holds today, and the lot that owns it.
**A property with no conceivable instrument is not on the list** — it was restated until one was,
or dropped and named in § 3.1.

**The instruments named `R…` are not in the repository** (they are read at `02c7ad05a`): those
properties are read by hand on tm-design. The scripts named in the column still run in CI, and
`tests/app_e2e/test_main_screens.py` reads every main screen at 390 px.

**Seven rows were refreshed by L15 and five by L11, each in the wave that made them move** — § 7.1's duty, not an
amendment: what the phase DECIDED is untouched and only the measurement under it changed. P1, P2,
P3, P14, P21, P28 and P31 read `true` with the rule that says so; P10 says it survived the two bars
becoming components. **And P1's instrument is not the one this table specified**: the column read
« `performance.getEntriesByType("navigation").length` stays 1 », which holds ONE ENTRY PER DOCUMENT
— so a full navigation makes a new document where the count is one again, and the reading cannot
come out the other way. A sentinel on `window` and the `load` event are what separate the two.

| # | Property | Instrument | Today | Lot |
| --- | --- | --- | --- | --- |
| P1 | **One document.** No full navigation between any two named states: a sentinel planted on `window` survives the walk, and no `load` event fires | R100 — and NOT `performance.getEntriesByType("navigation").length`, which holds one entry PER DOCUMENT and reads 1 either way | **true, and measured** (L15) | — |
| P2 | **A persistent chrome.** The tab bar's button nodes keep identity across a page switch and a store bump (`isSameNode`) | R100 | **true** since L15 — the bar is a component (B-231's cause removed) | — |
| P3 | **Back walks the ladder**, every rung: drawer, sheet, dialog, page, exit guard — each layer closes on Back and nothing else pops | R59 (four holds for the dialog since L15), R65, R69, R82, R94 | **true** — B-229 closed by L15 | — |
| P4 | **Opening pushes, adjusting replaces** (D1b) | R69 | true | — |
| P5 | **A declared transition between sibling surfaces**: a page switch runs inside `document.startViewTransition`, the rules are `::view-transition-*` in `base.css`, none is a script (D9) | **R115** — reads `document.getAnimations()` mid-switch under `no-preference` and NONE under `reduce` (invariant 14), and holds that the OLD snapshot is the page being left, by a name that exists on one side only | **true** since L12 — `grep -c "view-transition" design/src/styles/base.css` → 34, none of them scripted | — |
| P6 | **A shared element carries the poster from the card into the panel** — it carries a `view-transition-name` on the card and on the sheet. **TITLE AMENDED 2026-08-31** (operator): it read « survives navigation », which its own body never said and which sent L12 looking for a shared element on a route change. `startViewTransition` animates any DOM change, not only a navigation; the panel pushes its own history entry and is addressable, so the long press is where the poster travels. The media screen keeps its wide fanart DEFINITIVELY, and there is nothing honest to share between a 2:3 poster and a banner | **none, and none is owed** — the rule that would have held it (`::view-transition-old(carried-poster)`) was built and removed with the drawing | **REFUSED BY THE OPERATOR, 2026-08-31.** L12 built the carry (`5f24d829`) and the operator withdrew it after watching it on his own phone (`a6be3a6e`); `grep -rn "carried-poster" webui` reads 0 at HEAD. What replaced it is transition A, which shares nothing: the arriving fanart fades while the body rises, on the reasoning already in this row — there is nothing honest to share between a 2:3 poster and a wide banner. **This row is not « to build »**; it is a property the operator looked at and declined, and it is written that way so no later wave re-proposes it as unfinished work | — |
| P7 | **The shell opens offline**: the worker precaches the document and the bundles, and a named state renders with the server gone | **R105** — and NOT `context.set_offline`, which does not reach the requests a service worker makes in Chromium: measured that way the rule is green because the NETWORK answered. R105 raises its own scratch server and STOPS it | **true** since L11 | — |
| P8 | **A mutation issued offline departs exactly once** on reconnection | **R107**, 16 holds — on the mock layer's `setOffline`, which REJECTS the way an outage does rather than answering a status | **true** since L11 | — |
| P9 | **Installable, and the handler of its own links**: manifest `display`, `id`, icons, and the entry points L11 names | R51, R52, and **R108** for the three Q4 elected — declared in the manifest, and `/add?q=` proved to pre-fill. The half only a device settles is DECLARED as device-only and NOT yet exercised — `REPORT.md` says so, and no dated device record exists | **true** in the manifest; the operating-system half is device-only | — |
| P10 | **Safe areas**: the two bars pad by `env(safe-area-inset-*)` and nothing else positions by a distance to an edge | static read of the bars' classes (the compositor guard's shape); the rendered check is device-only | true in the markup, and still true after L15 moved both bars into components | — |
| P11 | **Dynamic viewport**: the frame is `100dvh`, no `100vh` anywhere | `check-css-tokens.py`-shaped static read | **true** since L12 — `base.css:67` is `height: 100dvh`, and `100vh` is refused across the tree by `scripts/check-viewport-directives.py`; the only `100svh` is `harness.css`, which ships nowhere | — |
| P12 | **Contained overscroll** on `#port` | the compositor-CSS guard | true | — |
| P13 | **No zoom on focus**: every field ≥ 16 px | R83 | true | — |
| P14 | **Pinch-zoom allowed**: neither directive, on any host | axe 1.4.4 on every named state (`window.__states()`, 87 on 2026-08-30) **and `scripts/check-viewport-directives.py`**, which reads markup, script AND stylesheet — axe can only see a directive PRESENT on the document it audits, and B-230's was written into a branch that never fired here | **true, and no longer a landmine** — B-230 closed by L15 | — |
| P15 | **Touch targets at the floor** (WCAG 2.5.8) | axe `target-size` | true, 0 violations | — |
| P16 | **Gestures survive the compositor**: every gesture proved under a real touch stream AND a real mouse | R55, R98, `deck.py`, `drag.py`, `mouse.py`, and since L12 **R112** — the long press and the pull-to-refresh under a real touch stream AND a real mouse, including a mouse `pointercancel`, which no driver raises and which had never been driven | **true** for the gestures measured, and the set is larger | — |
| P17 | **The keyboard resizes the content, not the viewport**: `interactive-widget=resizes-content` | static read of the meta, and it is a RULE: `scripts/check-viewport-directives.py` requires the directive on every host | **true** since L12 — B-234 closed, `index.html:20` | — |
| P18 | **Scroll restored per history entry**, pages included | R94 | true | — |
| P19 | **An action answers the finger before the network**: every mutation optimistic with a rollback | L09's rules | true where wired | — |
| P20 | **Reduced motion is a designed state** for every transition and gesture | R80 under both preferences; and per transition **R115**, which drives every arrival under `no-preference` AND `reduce` and holds that under `reduce` NO view transition animates — peak 0, which an absent stylesheet also satisfies, so the pressed state is read as a DRAWN state (a darkening, no movement) rather than as an absence | **true** for what exists, and L12's four transitions are inside it | — |
| P21 | **The status bar follows the theme**: `theme-color` differs under `data-theme="light"` | R102, which compares the meta against the PAINTED ground through a canvas | **true** — B-233 closed by L15 | — |
| P22 | **Never « connected » over a dead link** | R95 | true | — |
| P23 | **No chrome flash at boot**: splash first, bar height published before first paint | R53, R84 | true | — |
| P24 | **No unvirtualised long list** (1 861 titles) | **R117** — counts the rendered rows against the total the window declares, drives a real touch scroll, and reads the window's MEASURED lane count rather than a typed one | **true** since L12 — `@tanstack/react-virtual` behind `ui/virtual-rows.tsx`, the operator having reversed D9's rule 2 to allow it. The paging by `IntersectionObserver` is still there and is a different mechanism: it decides what is LOADED, the window decides what is DRAWN | — |
| P25 | **No tap flash**: `-webkit-tap-highlight-color: transparent` on every interactive element | the compositor-CSS guard, whose floor for the property moved from 0 to 1 in the same move | **true** since L12 — `base.css:84`, declared ONCE on the root because the property is inherited, so no component has to remember to carry it | — |
| P26 | **A long press selects no text** on a tile or a card (`user-select: none`) | the compositor-CSS guard, and the real-touch long press `selection.py` already drives | **true** since L12 — declared on the surfaces that actually ARM a press (`[data-panel]`, and the `.card`/`.sugwrap` containing one), which is deliberately not every card: a resolution card arms none and its release name must stay selectable. The guard's floor is 7, measured by raising it until it bit | — |
| P27 | **Standalone hides browser-only chrome**: what exists only because a browser is around it is absent under `display-mode: standalone` | **R109**, a controlled PAIR — an iPhone user agent WITHOUT standalone must be offered the banner, WITH it must not. `Emulation.setEmulatedMedia` carries no `display-mode` in this Chrome, so the query is answered in the page: it proves the application's branch, not Chrome's | **true** since L11 | — |
| P28 | **Focus survives a redraw**: `document.activeElement` is the same node across a page switch and a store bump | R100, with P2's | **true** since L15 | — |
| P29 | **No layout shift when a poster loads**: every poster box declares its size (`aspect-ratio` or width/height) | **R114**. The probe WITHHOLDS every poster request until the layout is recorded, then releases — a fixture that answers instantly measures nothing — and it establishes that the posters actually landed, because an image that never arrives never pushes anything | **true** since L12 — the gallery's last tile moves 0.0 px when the images arrive | — |
| P31 | **A bottom layer covers the tab bar**: while the sheet is open the bar is not seen — the sheet's rank is above the bar's, its box starts at the screen's bottom edge, and `elementFromPoint` at the bar's centre answers the sheet | R101, with the bar's `inert` LIFTED for the length of one reading: `inert` takes an element out of hit-testing as well as out of the focus order, so a plain reading answers the sheet at 47 exactly as at 52 — the overlap needs no producing here, because the sheet is anchored on the screen's bottom edge | **true** — the sheet is z-52 and reserves nothing (B-248 closed by L15) | — |
| P30 | **Back-forward cache is not evicted**: `pageshow.persisted` is true after a walk out and back | **R110**, and it is a STATIC ratchet by necessity — Chrome refuses the cache whenever a DevTools client is attached, and Playwright is always one, so a runtime reading cannot tell « the page was rebuilt » from « this browser never keeps pages ». It reads that nothing registers `beforeunload` or `unload`; the runtime half is device-only | **true** in the tree, unmeasured at runtime | — |

### 3.1 Discarded, and why

- **« Feels native », « fluid », « snappy ».** No instrument; restated into P2, P5, P19.
- **« 60 fps ».** A headless browser's frame timing says nothing about a phone's; L12's « interaction
  budget measured on a real device » is a device-only PROTOCOL — a written run with a date, like
  the oracle's certification — and it is not a gate. Kept in L12's Done-when as written.
- **« The app remembers where I was across a restart »** (per-page stacks). Considered and rejected
  in D1b; not a property.
- **Orientation**. `tests/app_e2e` measures 390 × 844 only. Measurable, and not a property of « a mobile application »
  specifically: the accessibility tier's to extend, recorded here so the omission is a choice. Font scaling is read
  since 2027-01-02: `tests/app_e2e/test_large_text_and_keyboard.py`, every main screen at 130 % and 200 %
  (`interface-behaviours.md` « What every reader can use »).

---

## 4. B-142 — the instrument nothing has, and the mapping it needs

Three instruments compare the interface to what exists; none reads `product-intent.md`. The arm
that would needs one thing no grep can produce: **a declared mapping from each clause to the
surface serving it**. That mapping is `docs/reference/product-intent-map.md`, written by this
phase, one row per DOIT and NE-DOIT-PAS clause, each carrying a verdict and — where the verdict
is « to draw » — the lot that owes it. It is a directive file: the operator amends it, an agent
proposes.

**The arm's shape, so the lot that builds it builds the right one.** It reads the constitution's
numbered clauses **inside the two sections « Ce que l'interface DOIT faire » and « Ce que
l'interface NE DOIT PAS faire » only** — `^\d+\. \*\*(DOIT|NE-DOIT-PAS)-\d+` over the whole file
matches 24 lines for 23 clauses, because §19's fourth point begins « 4. **NE-DOIT-PAS-8 est la
limite dure.** » — reads the map, and refuses: a clause with no row; a `served`, `served,
unproved` or `partly` row naming a surface that does not exist in the tree (a route path absent
from `routes/`, a feature absent from `features/`) — `to draw` and `outside the interface` rows
name none and are exempt from that check; a `to draw` row, or the « to draw » half of a `partly`
row, naming no lot, or a lot absent from the plan; a `served` row naming no proof. **And one thing
it cannot do, said so nobody expects it**: it cannot tell whether a named proof READS the clause —
two rows of the first map named a print statement and a rule about PM2 processes as proof, and
only a reader found them. That check is a review's, at every amendment of the map. It prints one line per clause and never a
count alone. **Two traps it must not fall into, both paid for**: it must not be seeded « served »
from what exists (the map was written clause by clause against the tree, and five of its rows
say « to draw »); and a refusal carries its reason, or it gets worked around. It is placed in
**L15** — the first lot after this phase — because a specification nobody is allowed to build is
a sentence, and this phase is not allowed to build it (brief, « You implement nothing »).

---

## 5. The tension, settled the way the steward proposed

The method says the maquette is modified first; this phase implements nothing. **Documentary, with
structure mock-ups** — the tables above are the structure: parts, boundaries, ownership, the four
kinds of surface, the one table. No rendering mock-up was drawn, because the rendering of every
part is validated and does not change; a frame lot that moved a pixel would be a lot the oracle
refuses. If the operator wants a drawn structure diagram, it is one artifact away and changes no
decision here.
