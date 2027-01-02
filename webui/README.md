# The prototype — this directory IS the product

`design/` is the v1 TorrentMate web UI, developed together with its backend, and it REPLACES the
shipped app: at v1's production release every v0 file goes at once and this directory takes its
place. Why, and what is in scope, is not restated here: the constitution is
`docs/reference/product-intent.md` (§ 15), the mission and the authority of this prototype are in
`CLAUDE.md` § Authority, the
target architecture and the lot order are `docs/reference/frontend-architecture.md`, and where
the work stands is `IMPLEMENTATION.md`. This file is the developer reference of the prototype.

**The design reference is the TOKENS and the COMPONENT CATALOGUE**, never one file:
`design/src/styles/theme.css` (the scale and the palette), `design/src/styles/base.css` (the base
layer), and the `variants.ts` of `design/src/ui/` and of each surface, where every drawing
decision is written beside the class that applies it.

## Layout

| Path | What |
| --- | --- |
| `design/` | the served root and a Vite project — `index.html`, `src/`, `assets/`, `sw.js` |
| `design/src/routes/` | one file per address: `/`, `/acquisition`, `/media`, `/discover`, `/trackers`, `/system`, `/maintenance`, `/settings`, `/settings/ranking`, `/account`, `/accounts`, `/accounts/new`, `/accounts/roles/new`, `/add`, `/media/$provider/$id`, `/quality/$name`, `/releases/$title`, `/resolution/$folder`, `/run/$runUid` |
| `design/src/app/` | the shell: frame, drawer, tab bar, layers, history bridge, page host, store, outbox, live relay |
| `design/src/features/` | one directory per surface (acquisition, library, media, releases, trackers, system, maintenance, settings, account) |
| `design/src/ui/` | the shared components and their `variants.ts` (card, chip, dialog, panel, popover, fact rows…) |
| `design/src/lib/` | shared logic without markup (addresses, clock, relay, gestures, navigation entries…) |
| `design/src/mocks/` | the mock layer that answers the contract in process (below) |
| `design/src/i18n/fr.json` | every interface string (below) |
| `contract/openapi.json` (repository root, not this directory) | the maquette's own data contract, beside `openapi.generated.json`, what v1 serves |
| `serve.py`, `host_identity.py`, `installable.py` | the design host (`tm-design.iznogoudatall.xyz`) — never served |

`npm run build` (in `design/`) emits `dist/` (gitignored): the envelope from `index.html`, the
module bundle under `dist/vite/`, the built worker `dist/sw.js`, and `dist/assets` linked to the
real files. `npm run typecheck` and `npm test` (vitest) are the fast checks.

## The shell, in one page

- **The router is the SINGLE writer of the URL and the history.** `go()` in the shell is the only
  caller of the router's `navigate()`, and it flushes after every call so
  one call writes one entry — the router batches its commits into a microtask, and two writes in
  one task would otherwise merge. Every other module speaks to history through
  `window.__bridge` (`app/history-bridge.ts`). Ownership of a history entry is decided by the
  entry's own SHAPE, never by matching the address against a list of routes.
- **`rewind(n)` settles several entries in one announced operation.** A multi-entry
  `history.go(-n)` coalesces into ONE popstate, so the announcement is raised once, never `n`
  times (raising it `n` times swallows the operator's next real Back).
- **Every page is drawn by the page host** (`app/page-host.tsx`) into `#view`, and a page draws the
  same whichever surface it was reached from. Nothing drives a page by
  mutating the store in place: an in-place write keeps the object's identity, nothing subscribed
  moves, and the measurement lands on whatever page was drawn before.
- **The panel is one component, opened through `window.__panel`.** A producer never builds markup:
  it hands `window.__panel.open(descriptor)` a typed descriptor of ordered blocks of declared kinds,
  and an undeclared block is refused.
- **What an outage refused is asked again by itself** (`lib/read-recovery.ts`): a read that failed with
  no answer, a 5xx, a 408 or a 429, and an answer that says a service was silent
  (`lib/silent-answers.ts`, one line per address). First after about ten seconds, then less and less
  often up to about a minute and a half, at once when the network or the page comes back, never while
  the page is hidden, never for a read nobody looks at (no screen, nor the open panel: it is marked stale for
  the next one), and never after a refusal (401, 403, 404, 409, 422). A read, and a write that may
  wait, are given up on after sixty seconds with no answer: the write then waits in the outbox. An empty
  list from a download client that did not answer is no list: read it through `listedEntries`
  (`lib/client-answer.ts`).
- **Screens are real routes** — the media sheet, the quality profile, `/add` (its `q` and `mode`
  are router-owned search params), the resolution and releases screens, a run — reached through
  `window.__screens`, cold by their address or from inside the app.
  An unknown subject renders the screen's own honest empty case instead of raising.
- **Scroll position follows the HISTORY ENTRY, not the address.** The shell keeps a map keyed by
  each entry's `key` (`app/scroll-restoration.ts`), reads the outgoing screen's offset while it is
  still in the DOM, and reapplies it once the incoming port exists and its images have settled.
- **The live host serves the BUILD.** `serve.py` compares the newest
  mtime of the build's inputs against `dist/index.html` and rebuilds under a lock before serving,
  so an edit is visible at the next reload; a failed build answers 503 with its own last words.

---

## Where a design change lives

**The prototype is the v1 frontend, developed together with its backend.** A design change
starts in the surface's own `variants.ts`, or in `src/styles/theme.css` when it is the vocabulary
that moves. An interface change shows on tm-design, the development environment, before it goes to production.

## The scale — a design constant is a STEP, and it is declared once

The scale is one block of tokens in `design/src/styles/theme.css`, and its steps are the only
design constants the application CSS spends.

| Family                                                                          | Steps     | What it answers for                                                                                                                                                                                     |
| ------------------------------------------------------------------------------- | --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--spacing-1…9`                                                                 | 9         | padding, gap and margin — one ramp, because a gap and a pad are the same distance seen twice                                                                                                            |
| `--text-1…8` + `--text-display`                                                 | 8 + 1     | the reading ladder, plus one display size cut against the tile it fills rather than against that ladder                                                                                                 |
| `--radius-1…4` + `--radius-full`                                                | 4 + 1     | corners; the pill is written once, so nobody re-invents `999px`                                                                                                                                         |
| `--duration-1…4`, `--duration-loop-1…3`, `--ease-standard`, `--ease-emphasized` | 4 + 3 + 2 | motion. Loop periods are named APART from response durations: a spinner is a rhythm, not an answer to a touch, and folding one onto the other makes the interface feel wrong in a way nobody can locate |

`scripts/check-css-tokens.py --arm scale` holds it, and it is a **wall rather than a budget**:
the first declaration on no step is refused, named by selector, property and literal, with the
step it sits nearest to so the reader can fold it in one edit.

Motion is held in **two dimensions**, because a curve is not a number and no pattern written for
lengths will ever see one: the duration must read a step of the ramp AND the easing must be one
of the two the scale names. A keyword easing, a `cubic-bezier(…)` written out beside the named
one, and a transition naming a duration and no easing at all — which renders the browser's
initial `ease`, a curve nobody chose — are each refused.

**Two selectors are exempt, by name and with their reason**, in the arm's own `EXEMPTIONS`
table: `.dcard .cap` reserves the footprint that clears the floating add button, and `.hero`
pulls its title up over the poster's melt. Both are measurements of a composition, not distances
anyone would want on a ramp.

**The block carries TWO marker names on one line**, `scale:start` and `login:scale:start`,
because it has two readers: the scale guard, and `serve.py`, which composes the standalone
sign-in page out of `login:*` chunks and must emit this one FIRST — a chunk folded onto a step
inherits a token the composed page would otherwise never declare.

**`--tm-bottom-bar-h` is the one custom property that is a MEASUREMENT rather than a decision** —
the bottom bar's drawn height, safe area included, known only once the bar is on screen. It is
published by the SHELL (`design/src/app/bar-height.ts`); its uses keep their `, 0px` fallback, because a runtime token
resolves to nothing until the script has run and the symptom is a flash.

## Traps this stylesheet paid for

- **The composed sign-in page does not get the application CSS** — a MARKER-reading check can stay green over
  a page missing a declaration it still serves; the login arm reads `serve.py`'s own `extract()`
  calls instead.
- **A contrast repair verified on one theme repairs one of the two** — measure a colour in BOTH
  themes, or half the palette is uncertified.
- **A `font:` shorthand declares a size without ever writing `font-size`** — an extractor that
  claims to cover a property must read shorthands too, or a hard zero can be true of what it read
  and false of the stylesheet.
- **A tone has THREE jobs and no colour does two of them well** — a signal, a label and a fill
  each need their own token (`--danger`, `--danger-text`, `--danger-fill`), decided once.
- **« Secondary » written as `opacity` is not a colour at all** — it blends into whatever sits
  behind it, so what reaches the eye is a tone the palette never declared.
- **`stopPropagation` does not stop a listener sitting BESIDE yours on the same node** — the tap
  registry answers in CAPTURE on `document`, so a swallower must call `stopImmediatePropagation`
  and be registered first, or the click it meant to swallow fires the verb under the finger.
- **After a TOUCH drag the browser suppresses the click itself** — a hold about the click that
  ends a drag drives it with a MOUSE, or it measures the browser, not the guard.
- **`offsetParent` cannot see a closed `<details>`** — Chrome hides its content with
  `content-visibility: hidden` and the boxes stay laid out, so a hold reading only `offsetParent` is
  green over a shut fold; ask `checkVisibility()` too.
- **The mock layer intercepts `fetch` INSIDE the page** — so a Playwright response listener sees
  nothing at all on the API routes it answers. On a build with the mocks, a claim about « the
  request that left » is read in the page, never in a network trace.

## What is real in here, and what is not

Read from the live system:

| Data                                                                                | Source                          |
| ----------------------------------------------------------------------------------- | ------------------------------- |
| Library titles, categories, counts (1,861 items)                                    | `library.db`                    |
| 12 follows with their true states                                                   | `acquire.db`                    |
| Incomplete series and their fractions                                               | `library.db`                    |
| Owned episode numbers, season by season (247 series, 9,218 episodes)                | `library.db`                    |
| Episode titles and air dates (9,779 episodes)                                       | TMDB                            |
| Staging contents                                                                    | the staging directory           |
| TMDB suggestions                                                                    | the engine, actually executed   |
| 319 wide visuals, 172 posters (64 of them at gallery definition), 55 cast portraits | TMDB / TVDB, re-encoded as WebP |
| 288 YouTube trailer ids                                                             | TMDB `/videos`                  |
| The search cadence                                                                  | the live scheduler              |

Not real: the release candidates on the "choose another release" screen — no tracker is
queried — and the timings and counts of the `loaded` scenario, which exist so density can be
judged.

**The copy ages by design.** The system keeps running: the scheduler searches twice a day and
increments each follow's attempt counter in `acquire.db`, so the seeded counters drift from it.
The seeds are edited by hand, as data.

**Two worlds** are carried by the layer: the exact state of the system (the default), and a
`loaded` one, dense, which the read asks for with `?scenario=loaded`.

---

## The mock layer — what it is

**The default build (`npm run dev`, `npm run build`) is NOT connected to a backend.** The mock
layer answers the maquette's own contract, in process; the unit tests read it too. The application
(`npm run build:app`) carries none of it. The design host's build is connected
(tm-design, `__DESIGN_HOST__`): `design/src/mocks/passthrough.ts` sends every operation that
`contract/openapi.generated.json` declares to the real v1 server (all 120 of the contract's today) and
leaves to the mocks only what v1 does not serve. Production's wiring belongs to the switchover.

**What it is.** `design/src/mocks/` — one module replaces `fetch` with a table of routes, one per
operation `contract/openapi.json` declares. No service worker: a worker's registration is asynchronous and
the first paint must already be answered. It is installed synchronously in the boot, behind the
build-time constant `__MOCKS_BUILT_IN__`.

**Where its data comes from.** `design/src/mocks/seeds/*.json`, first projected from the old
engine's data (a rename of keys and a regroup of arrays, nothing invented), and edited by hand.

**How a test drives it**: `resetMockState()` gives the seeded state back, and `mockDials` /
`trackerDials` (`design/src/mocks/state.ts`, `trackers-state.ts`) pose what no verb produces.

**A request no route claims FAILS and names itself** — 404 with the method and the path. Never a
silent empty object: a mock that answers something to everything is a mock that hides a missing
handler. (The design host's passthrough is not that: it takes only an operation the contract names
and v1 serves, before the table is read.)

**What holds it**: `design/src/mocks/contract-conformance.test.ts` and
`scripts/compare-contracts.py --check`.

---

## Rules the prototype itself re-taught, the hard way

- **A pinned COUNT in a unit test moves with a seed row.** Adding one row to a seed moves the
  figures `design/src/**/*.test.ts` pins; `npm test` says so.
- **The library's listing is PAGED, and `total` is not what the layer holds.** `total` answers the
  library's own 1 861; `loaded` is what the seeds carry. A reading that judges the seeds by one
  page, or by `total`, invents holes that are not there.
- **R7 — `minmax(0, 1fr)`, never `1fr`.** An `auto` grid track's floor is the item's intrinsic
  size, which can blow a fixed-width frame out past its bound.
- **R8 — an author `display` rule beats `[hidden]`.** Any class declaring a `display` must
  declare its own hidden case, or `el.hidden = true` does nothing.

## One card, one behaviour — and one panel per medium

This is the contract every list in the interface obeys. It is written here because
it is the kind of thing that gets re-decided per screen, and then the screens
disagree.

- The **poster** opens the media sheet. One tap, the most frequent path.
- The **card body** opens the bottom panel.
- A **gallery tile** is all poster, so the tap is already spoken for: there the
  panel answers a **long press**.
- The **panel carries every action** available for that medium — including any
  action also drawn inline on a card.
- An **inline action** exists only where a section exists _for_ that action
  (« À récupérer », « Ça coince »). It is a shortcut, never the only way in.

**The last two clauses are the ones that matter**: an action reachable from a single surface
disappears the moment that surface is displayed differently.

**The panel is derived, not passed in.** One builder reads what is true about the
medium — followed, incomplete, in the library, to grab, blocked, has a sheet —
and every action follows from that, which is what makes the panel reached from a
gallery identical to the panel reached from a card, by construction rather than
by vigilance.

An element states **which** panel it addresses (`data-panel="media:<kind>:<provider>:<id>"`) and
never how to build it. Addressing it by list index is forbidden: an index belongs
to the list on screen rather than to the medium, so it means something different
in each lens, and a numeric title (« 1917 ») read as an index opens the panel of
whatever film sits at that rank.

### Two builders, and a descriptor between them

The contract above is enforced by there being **one builder per shape**, not one per
screen:

| Shape         | Builder                        | Who uses it                                                  |
| ------------- | ------------------------------ | ------------------------------------------------------------ |
| Card          | `cardMarkup` (`ui/card-markup.ts`), `ui/card.tsx`'s parts | every list — urgency sections, follows, library, « À traiter », « En cours » |
| Tile          | `tileMarkup` (`ui/tile.ts`)    | every gallery — the library's three lenses, the follows grid, the suggestions |
| Release card  | `ReleaseCard`/`DecisionCard`   | the resolution and release screens — **not a medium**        |
| Selection row | `selectionRowMarkup` (`ui/rows.ts`) | a mode of the LIST, not a variant of the card |
| Commit row    | `commitRowMarkup` (`ui/rows.ts`), its gesture `lib/commit-swipe.ts` | a row a swipe DECIDES on release — Découvrir's list: left passes, right rejects. The swipe row (`swipeRowMarkup`) OPENS drawers and waits for a tap; the two differ on purpose |

**The card takes a descriptor of FACTS**, listed in the source next to the function:
title, kind, sub-line, reason, fraction, chip, caption, fresh, strip — and, added for
the torrent card (L16-bis), the figures on the state line (`details`), the figures on
the annotation line (`notes`), a line of marks (`marks`: a toned chip, a coloured dot
whose word is its label, or a plain figure) and a byte progress (`progress`, the
native `<progress>`, which is not the strip: the strip says which STEP, this says how
much of one). A view that
wants to show something not in that list is describing a fact the card does not yet
know about — the fix is to add the fact, never to pass ready-made markup. _An envelope
guarantees nothing about what it carries._ This is what keeps « one component with
variable display » from turning into a component with a dozen appearance flags.

**A tile is not a card with a flag.** It is a different layout — all poster, name
below — so it stays a separate builder. What the two share is the descriptor and the
behaviour contract, which is where the guarantees actually live.

**The panel is built the same way, and was the last envelope.** `openSheet` used to take
ready-made markup, so every surface assembled its own: three head shapes had grown that way —
one with a poster, one with an avatar, one with neither — two of them out of inline styles,
which belong to no stylesheet and are therefore exported nowhere. It now takes a descriptor
(title, meta, an optional poster or avatar, a chip) plus ORDERED blocks of declared kinds —
`note`, `faits`, `actions`, `saisons` — because the order is the caller's: a follow panel puts
its primary action above the season matrix and its secondary group below. A block type nobody
declared raises rather than drawing nothing.

There is one panel builder and no fallback: « nothing is known about this medium » is one of
the truths it derives from.

**Not everything that looks like a card is one.** A release candidate shares the markup
and is a different object: it has no sheet and no panel, because it is one candidate
among several for a medium already named on the screen. It says so with
`data-nonmedia`, so the check tells them apart by construction rather than by knowing
which screen draws which.

**Every list uses the same metrics** — poster 49 × 73.5, padding 9, radius 8, title 13.5, gap 10
. The 49 is derived from the card's anatomy: the poster fills the shape whose purpose is
RECOGNISING a medium (title, sub-line and synopsis, 72.9 px of content, two thirds of which is
49). Card HEIGHTS differ, and that is content. A list is a list: no surface keeps its own card.

**A reason never truncates** (§12). It wraps and the card grows; half a sentence is not
a reason.

### Galleries answer their container, not the window

Every gallery — the library's three lenses, the follows grid, Découvrir's posters — draws
the same tile at the same metrics.

The **column count follows the scrollport's width**, through a container query, and never
the window's:

| Scrollport | Columns |
| ---------- | ------- |
| < 460px    | 3       |
| ≥ 460px    | 4       |
| ≥ 620px    | 5       |
| ≥ 820px    | 6       |

A media query would read the viewport, so a 390px frame sitting on a 1280px desktop would be
told it has room for six columns it does not have. The container query asks the width actually
available, and the app gets the same answer because there the scrollport IS the window.

## It installs, and the invitation depends on the platform

`serve.py` serves a manifest, the brand icons and a service worker, so the prototype installs
to a home screen like the app does. **The worker precaches the SHELL** — the document,
the bundles and the icons — and nothing under `/api/` or the stream: a navigation goes to the
NETWORK first and falls back to the cache, so a design judged live is never served yesterday's
build; the update discipline reloads once when the served build stops matching the running one,
signalled by `/build.json` (never the commit, since the design host's tree stays dirty across a
whole editing session).

**The worker is BUILT, not written in `serve.py`** — its source is `design/sw.js`, the build
writes the actual bundle names with their content hashes into `design/dist/sw.js`. **The precache happens in TWO MOMENTS**, forced by the host: a
worker installs from whichever document is in front of it, which here is the SIGN-IN GATE (`/`
answers 401 there), so the install attempts everything and requires nothing — the running
application then asks for the shell to be completed (`cache-shell`), and a
completion that failed once repairs itself the next time.

**Over v0's worker, it does not wait.** v0 was installed on the same address and answers every
navigation from its own precache. A `workbox-precache*` cache says it was there: the worker then
takes over at once, deletes it, claims the open pages and reloads them once. Without
one, a newer worker waits for the reader as before. A page is asked past the browser's own HTTP cache: v0's
server gave its pages no lifetime, a browser kept them for days, and the page reloaded was v0's again.

**Another application put back at this address takes its place** (v0, on the way back): `/build.json` answers no build
and `/api/v1/health` is not found, so a page left open reloads once, installed or not.

**The invitation is actually offered, and it has two forms, not cosmetic variants:**

- **Android and desktop** capture `beforeinstallprompt` and prevent its default, replaying it on
  a gesture — the banner offers a button.
- **iOS Safari** fires nothing and offers no API — the banner _is_ the guide: it walks
  Partager → « Sur l'écran d'accueil » → Ajouter.

**It is proposed ONCE, right after the first sign-in, on every platform** (`app/install-state.ts`).
The host's sign-in page leaves a mark in session storage when v1 opens the session; the first boot
after it takes the mark and proposes — when the browser fires its prompt, which may come later — and
a person who was proposed it is never proposed it again (the « offered » mark is in `localStorage`,
so clearing site data proposes again; every storage access is guarded). **The same two forms live on
in Profil** — « Installer l'app » (the prompt, or the way by hand on iOS) — hidden once the app runs
installed, where the button becomes « Mettre à jour » when a newer version waits (a waiting worker,
or a served `build.json` that is not the running one), applied on demand and no longer by itself.

It sits above the tab bar, since a bottom-anchored close button lands unreachable under the fixed
bar. iOS also needs `apple-mobile-web-app-capable` and `apple-mobile-web-app-title` — it reads
neither the manifest's `display` nor its `short_name`.

**Each environment installs as its own application** (`installable.py`, `ENVIRONMENTS`):
production and the preprod as « TorrentMate » with the identity `/`, which is the one a phone that
had v0 already knows; the design host as « TorrentMate Design », in the manifest's `name`,
`short_name` and `id`, and in the iOS meta, so it never shares a home-screen entry with the shipped
app. **Each answers the same icon URLs with its own set**, one family of three in `design/assets`
(app plain, preprod cyan ring, design host yellow ring), the last drawn by
`webui/make-design-icons.py` so the ring cannot
drift between them; the MASKABLE variants take a circular ring inside the safe zone instead, since
a launcher crops to its own shape and Android prefers the maskable one for the home screen.

## A decision is a FOLDER, and the screen never forgets it

The scrape could not name what is inside it — that is the whole reason the question exists — so
what the operator is asked about is the thing on disk, set in the mono face and never cleaned
up. Its card promises neither a media sheet nor a panel, for the same reason a release candidate
promises neither: there is no medium here yet. It says so with `data-nonmedia`.

**The score is printed only when it separates.** « Lucky » is the case that settles it, and it is
real: four of its five candidates came back at exactly 1.00. Printing « 100 % » four times
suggests a ranking that does not exist and invites the operator to trust it. When the leaders
tie, the screen says so instead — and that sentence is the reason a human is being asked at all.

**A candidate wears only its own poster.** The lookup falls back to a year-stripped title
elsewhere, which is right for a medium with one identity and wrong here: it handed « Lucky
(2006) » the picture of « Lucky (2026) », on the one screen whose job is to tell four
nearly-identically-named series apart — while the row underneath said the provider had none.
Where a title is a proposition rather than an identity, only its own picture will do.

**Three ways out, and the third was missing.** Pick a candidate, search by hand, or LEAVE IT AS
IT IS. The last exists in the engine (`dismissed`) and existed nowhere in the interface, so a
folder whose automatic result was right had no way of being agreed with — one could only ever
contradict the machine. A pick takes the folder out of the queue.
« Laisser tel quel » means LATER: the folder stays queued, set
aside, in « Mis de côté », a folded section at the end of « À traiter » that counts neither in
the tab's number nor in the bar's badge.

Every exit returns to « À traiter », the tab open, whichever way the screen was reached — a pop
from the list, the page laid beneath on « À traiter » from a cold link. There is no « Suivant »
and no « n sur m en attente »: the tab's count carries the number.

The mocks' data is the ten real rows of `scrape_decision`, with
one ambiguity replayed as pending so the screen can be judged.

## Signing in is followed by a wait, and the wait is drawn

Two waits follow a sign-in, and both used to be blank: the browser fetching a document of
several megabytes, then the interface rendering out of it. The first belongs to the gate — it
still shows while the POST and the download run, so a tap on « Se connecter » answered with
nothing at all. The second belongs to the document.

One screen covers both. It is **declared first inside the frame**, and that is a correctness
property rather than tidiness: a browser paints what it has parsed, so a screen sitting after
the embedded artwork would appear only once the wait it exists to cover is over. It carries the
brand, an indeterminate bar — nothing here knows how far along the load is, and a bar that
pretended to would lie at every frame — and no control at all, because there is nothing to do
yet. The first render drops it, synchronously: a timer either uncovers a frame that is not
drawn or holds a ready interface, and both are visible.

The gate gets the same screen by **extraction**, the rule it already obeys for the login card,
and reveals it on submit.

**Leaving is the same story told backwards.** A message is not a destination. The session IS v1's
cookie, and the cookie belongs to v1, so v1 is asked to drop it **first** (`POST /api/v1/auth/logout`;
the host has no route of its own) and the entry screen only reflects what has already happened — an
entry form shown over a live cookie is contradicted by the next reload.
A sign-out is the browser's: the tab that asks tells the others first (`app/session-tabs.ts`), each sends the choice it still
holds, drops its drafts and goes to the sign-in page with no reason said. A session ended from another device, or by
itself, is told by no tab: each finds it out and says it.

**The sign-in page says why, and returns where you were.** The host asks v1 about the session a
request carries; v1's refusal carries a closed code, and the page says it in the interface's words —
`auth.required` « session expirée », `auth.access_disabled` « accès désactivé par un administrateur »,
`auth.account_deleted` « compte supprimé », `auth.password_reset` « mot de passe changé par un administrateur »,
these three told only to a browser that presents a session which was that account's
(`server.login.reason*` in `fr.json`/`en.json`; the in-app gate says the same from `screens.gate.*`).
A plain first visit says nothing, and a code that is no reason says nothing either. After a sign-in
the page goes to the address that was asked, not `/`, and only a same-origin path is honoured
(`v1_door.safe_return_path`: `//host`, a backslash, a scheme or a control character is `/`). A stale
`POST /login` is answered `303 /` with its body read and discarded — never echoed.

**The page offers the gate's two doors**, Plex first and the password behind its link
(`sign_in_doors.py`, driven by `design/boot/doors.js`): a visitor with no session receives nothing
of the application, and a Plex-linked account has no other way in.

**v1's own web process serves the same page** (`personalscraper web --interface <folder>`).
`npm run build:app` writes it, in both languages and for each reason, beside the application's build
(`gate_pages.py`, under `dist/gate/`), and `scripts/publish-interface.py <dist> <folder>` copies the
build into the folder served — links followed, the mocks' artwork left out. Everything but the
sign-in page and what it needs is behind the session (`personalscraper/http_v1/interface.py`). One build serves every environment: what names the application (the pages, the
manifest, the icons, the document) is written once per environment, and the process serves its own.

## The cut is by the nature of the trouble

Five surfaces, and what decides which one a panel belongs to is not the page it came from:

| A medium in trouble                      | **Acquisition › « À traiter »** |
| ---------------------------------------- | ------------------------------- |
| A tracker in trouble (ratio, obligation, cross-seed) | **Trackers**        |
| A machine in trouble                     | **Système**                     |
| A setting                                | **Configuration**               |
| A command run against the library        | **Maintenance**                 |

A tracker's trouble speaks where the tracker lives — its ratio under its own threshold, a refused
identifier, a broken obligation, a cross-seed that FAILED (never an ordinary mismatch, never « sans
correspondance ») — and the badge on the bar's « Trackers » tab says it (organisation ruling 12: each
thing speaks where it lives, one badge per tab, no notification box). The cross-seed (L17) lives on
the same page: each tracker's line and its switch in its panel, and a torrent's pairs, tracker by
tracker, in the torrent's panel.

`Contrôle` does not survive this cut **as it is**. Production stacks blocked media on top of disk
and provider health with nothing saying why they share a page; each of its **eight** panels
(`ToHandleList`, `ScrapeActivityPanel`, `LastRunDigest`, `StalledPanel`, `AcquisitionSummaryCard`,
`SchedulersPanel`, `CompactHealth`, `PipelineControls`) has a home under the rule. The full
placement of what remains, and the `/control` and `/pipeline` pages still owed, are L24's
(`docs/features/maquette-l24/DESIGN.md@b657c5957`).

**A state wears a BADGE, and it has four tones.** `success` — it works. `alert` — it does not, and
something must be done now. `warning` — important but not critical, a disk nearly full. `info` — a
fact that is neither a success nor a fault, which is what a QUANTITY is: « 1 863 titres » is neither
good nor bad, it is how big the library is. Badging a number green is how a green stops meaning
« it works ».

`alert` is the operator's word and `danger` is the stylesheet's; the mapping lives in ONE place.
**A tone has two jobs that one colour cannot do**: `--danger` is a FILL behind white text; a
label takes the tone's text variant, and all four clear AA in **both** themes.

**PM2 reports a scheduled job as `stopped` between two runs.** That is the literal truth about the
process and a lie about the system — repeated on screen it paints six red rows on a machine in
perfect health. A service is judged on whether it is UP, a scheduler on whether it RAN, and the two
lists never share a vocabulary.

**A command that DELETES cannot be run for real before it has been run blank.** Not a confirmation
dialog renamed: a dialog asks « are you sure », which is answered without reading, while a blank run
produces a list, which has to be looked at. A real deletion cannot be rehearsed here — staging writes
to the real disks — so what the interface owes is the look BEFORE, not a net after.

## A layer is not a route, and closing one leaves the page alone

The drawer, the media screen and the bottom panel each push a history entry so a back closes
them without eating a page. Closing one then pops that entry — and **that pop must not be read
as a navigation**. The entry underneath describes where one ALREADY is, so applying it undoes
whatever the close was accompanied by, and re-renders the page one is standing on.

Both halves of that were on screen at once. Tapping a drawer entry changed the page for a frame
and the drawer's own pop put it back, so every entry in the menu led nowhere. And closing a
bottom panel opened halfway down a list rebuilt the list and sent it home — nobody had reported
that one; the mutation proving the rule bites is what found it.

So an unwind **announces itself** and the popstate handler consumes the announcement, and a
drawer navigation settles history itself — its writes wait for the traversal to land
(`walk.afterUnwind`), never issued in the same task, where the asynchronous pop would land after
them and overwrite them.

**Where Retour goes is § 16 as amended, and every entry carries the trail that says it.** Each
history entry holds the pages under it from the floor up, with their indexes (`trail`,
`lib/navigation-entry.ts`; written by `app/trail.ts`), and the verb that switches the page says how
the tap lands (`app/frame-verbs.ts`, `landingOf`):

- **a bar page** (Acquisition, Médiathèque, Trackers, Découvrir) chosen from the bar or the menu
  UNWINDS the trail onto the floor, from any depth: Retour from it reaches the entry page, and
  the entry page's own Retour arms the exit guard;
- **a menu page** (Système, Maintenance, Réglages, Profil) chosen from the menu or the account
  menu STACKS on the page left, the drawer and any rubric open under it given back first: a back
  from the destination reaches where one was before opening the drawer;
- **a link inside a page**, a screen or a panel STACKS on what it was tapped on — the entry page
  included, so the guard arms only with the entry page at the bottom; a panel's entry is kept,
  and Retour gives the page and the panel back;
- **a page already on the trail** moves to its top and is never on it twice (the operator's
  ruling of 2026-09-30): Acquisition → Système → Acquisition → Réglages → Système gives back
  Réglages, then Acquisition.

**A fallback onto a phantom token is a landmine.** `background: var(--sidebar-accent, var(--primary))`
with `--sidebar-accent` defined nowhere paints the background in `--primary` — which is what the
label is coloured with. Contrast 1.00, a label in invisible ink. The token guard forbids only BARE
`var()`, so the fallback makes it look like a considered choice. Contrast is
measured as PAINTED, colours converted through a canvas and never parsed: `getComputedStyle`
returns the space the author wrote — `oklch()` here — and three numbers pulled out of it with a
regex built for `rgb()` mean nothing.

## A trap that cost real time: **screenshots are not proof**

**A capture is a reading aid, never a proof** — two captures of the same unmodified file can
disagree from animation and async-decode timing alone. Read bounding rectangles and computed
style instead.

## And one trap that no synthetic test can catch

**Swipe gestures must claim the horizontal axis with `touch-action: pan-y` on the row itself**
(never on an ancestor) — a passive listener that claims nothing lets the browser take the gesture,
and the swipe then works only under synthetic events, which are never cancelled; a real thumb
finds nothing. Only real browser input
(`Input.dispatchTouchEvent`), never a synthetic event object, can tell the two apart.

**Every gesture answers a pointer, not only a finger** — the interface is used from a desktop
browser too, at a phone width. Two consequences that follow: the end
of a drag is listened for on the window (a mouse release outside the frame never reaches a
listener bound to the scrollport), and images inside a draggable surface disable the browser's
native picture drag.

**A pointer stream is not a touch stream on the scrollport**, where `pan-y` is not available to
claim (it intersects down onto siblings that need both axes) — so the scrollport reads the finger
from touch events and everything else from pointer events, one implementation, two sources, never

---

## What checks the interface

- `npm run typecheck` and `npm test` (vitest, `design/src/**/*.test.ts*`): the logic and the markup.
- The repository's guards (`scripts/check-*.py`, run by `make check` and CI): the tokens, the type
  and spacing scale, the frame's ranks, the French of the code, the viewport directives.
- `tests/app_e2e/`, in CI: the built application against a real v1 server, in Chromium at 390 px —
  the sign-in, the surfaces' reads, and `test_main_screens.py`: every main screen without a page
  error, without sideways overflow, its bar and its primary button in reach.
- tm-design, read by hand, for what a finger or an eye judges: gestures, transitions, the desktop
  arrangement, contrast.

### Serving the prototype

The design host is `serve.py` on port **8712**, behind v1's session
(`tm-design.iznogoudatall.xyz`), started by PM2 (`torrentmate-design`). Never 8710, 8711 or 8712 for
a server of your own: the reverse proxy routes them to production, staging and the design host.
`serve.py` is read once, at boot: an edit to it shows after `pm2 restart torrentmate-design`. A
plain `python3 -m http.server` serves no page: every page sits on a real path, and it answers 404 to
each of them.

## Language of the source

Every comment in this directory — HTML, CSS, JavaScript, Python — is written **in English**,
and carries no reference to a work session, a phase, or a dated decision. It must read years
from now, out of context. Interface copy quoted inside a comment stays in French, because that
is what the screen says.

**So is everything else the source NAMES.** Identifiers, function and type names, **class
names — code and CSS alike** — **file and directory names**, and every message a tool prints:
English, on the day the thing is written.

Two things are NOT covered by that rule, and confusing them is how a rule goes quiet:

- **The French the app RENDERS.** A hold asserting « En cours » keeps asserting « En cours »
  — the interface speaks French. Translating a word inside a rendered vocabulary does not go
  red, it goes SILENT: `"des erreurs"` became `"des errors"` once and no rule noticed, because
  a rule that measures nothing passes.
- **Data and addresses.** `data-*` names and values, route paths, the
  follow/episode state tokens, the config keys the settings dictionaries are keyed by: those
  are contracts, and renaming one moves the contract rather than a name. The frozen ones are
  listed in `scripts/nofrench_lexicon.py`.

## The data-* vocabulary

**One attribute, `data-part`, its value namespaced by `/`**: `card`, `card/title`,
`card/poster`. The namespace names the owning DOM concept; the leaf names the role.
A test anchors on `data-*`, never on a style class (`docs/reference/frontend-architecture.md`, D4).

**Boolean state attributes carry no value**: `data-open`, `data-empty`, `data-blocked`,
`data-skeleton`… are read by their presence.

**In a component, a state attribute is `data-open={isOpen || undefined}` — never
`data-open={isOpen}`.** React renders `data-*` as strings, so `false` becomes the
string `"false"` and `[data-open]` then matches ALWAYS.

A NAMING attribute's VALUE is a name someone chose, so `scripts/check-no-french.py`
reads it (`nofrench_values.NAMING_ATTRIBUTES`: `data-part`, `data-region`, `data-tone`,
`data-action`, `data-side`). An ADDRESS is not a name: `data-go="profil"` names a page,
and the guard leaves it alone.

**An emission may be imperative.** An element built with `createElement` carries its anchor
beside the assignment, `element.dataset.part = "episode/popover"`, with a literal value: a
computed value is read by nothing.


## Where the interface's French lives

**No interface string lives in the code.** The shell's copy is in
`design/src/i18n/fr.json`, read through `react-i18next`:

```tsx
const { t } = useTranslation();
<h2 className="h2">{t("screens.profile.minResolution")}</h2>
```

- **Key convention**: `screens.<screen>.<slug>` for a screen's prose, `settings.labels.*` /
  `settings.subjects.*` / `settings.units.*` for the panel's three dictionaries, `common.*`
  for what several surfaces share, and `server.*` for the pages `serve.py` serves. The screen
  segment is the screen's ENGLISH name (`media`, `profile`, `add`), like its component and its
  file.
- **`serve.py` reads the SAME file.** The sign-in gate's title, the two 503 pages, the offline
  page and the manifest's description come from `fr.json`'s `server` namespace, read per
  request — the same discipline as the login screen's markup, which is EXTRACTED from the
  prototype rather than restated. One source, nothing to keep in step.
- **Extract, never retype.** Cut the string out of the JSX and paste it into `fr.json`. A
  retyped string is a defect even when it looks right: it renders correctly while the
  reference is broken, and the copy is the only place anyone ever looks.
- **A few literals stay French, and say why.** A data value, a `data-*` value, a route
  parameter: each carries a `// french-ok: <reason>` (or `# french-ok:`) pragma on its own
  line, the line above, or the line below. A pragma citing no reason is itself a violation.

**All of this is enforced in CI**: `python3 scripts/check-no-french.py` (strings, identifiers,
file names, class names; its arms are listed in its own docstring).
