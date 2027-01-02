// Scroll follows the history entry.
//
// Its own file because it is its own subject: nothing else in the shell reads
// or writes a scroll offset, and nothing here knows what a route or a panel is.
import { history } from "./history-bridge";
import { places, type KeptPlaces } from "./kept-places";
import { walk } from "./page-switch";

/* ── SCROLL FOLLOWS THE HISTORY ENTRY ─────────────────────────────────────
   A screen opened OVER another one replaces it by UNMOUNTING it: the
   covered screen's DOM — and its scroll
   offset with it — is gone by the time one comes back to it, and the
   operator lands at the top of the list they had walked down.

   The memory is kept HERE, in the shell, and keyed per HISTORY ENTRY (the
   library stamps every entry with its own `key`), never per address: the
   same `/add?q=lucky` reached twice is two entries and two positions.
   Components stay unaware — nothing below is a prop, a hook or a context.

   Reading happens in the history subscription, which runs BEFORE React
   commits the new route: the outgoing screen is still in the DOM at that
   instant, which is the only moment its position can still be read.
   `[data-part="screen"][data-open]` resolves that screen, which is exactly
   the one about to be unmounted. With no screen open it is `#port`, the
   page's own viewport —
   see `activePort` for why that half was missing for a wave.

   WHAT THIS REPAIR DOES AND DOES NOT PAY OFF. `frontend-architecture.md` § 1
   lists three things that keep the semantic scroll index's door open, and one
   of them is « programmatic scrolling must have one path ». This function is
   now the one path for HISTORY-driven scrolling, which it was not — and that
   clause is still NOT paid: `app/focus.ts` writes `#port.scrollTop = 0` from
   the skip link, on the very element this function owns, and `ui/sheet.tsx`
   resets a panel's own offset. The claim first written here said the debt was
   settled, and a comment that says a debt is paid is worse than one that says
   nothing.

   IT ALSO CITED THE WRONG ENTRY. The three clauses belong to B-140; B-104 is
   about the generated contract types living under `mocks/`. The wrong number
   was inherited from `frontend-architecture.md` § 1, which makes the same
   mistake in the sentence that describes this very defect.

   Restoring mirrors the legacy re-apply: once as soon as the port exists,
   then once more when the late-loading posters have settled — the restored
   list is briefly too short and the browser clamps the offset back to 0. */
const scrollPositions = new Map<string, number>();
// A navigation that lands while a restoration is still waiting for its frames
// or its images invalidates it: the position belonged to the entry one has
// just left.
let restoreToken = 0;
// THE ENTRY OF THE PAGE ONE STANDS ON, under a layer as well — a layer's own
// entry has no position, so the page underneath is the one a departure leaves.
let pageKey: string | null = null;
// THE PAGE EACH LAYER WAS OPENED OVER, by the layer's entry: a return that lands
// on the layer's entry lands on that page, whose content is drawn again.
const layerPages = new Map<string, string | null>();
// The entry whose stored position stands: `holdLeavingOffset` has just written it, or `passOverEntry` says that its
// page was never drawn. The history write that follows must not overwrite that position with what the port shows.
let heldKey: string | null = null;

/**
 * Says whether a history entry is a LAYER — a drawer, a panel, a sheet.
 *
 * A LAYER NEVER REPLACES THE PAGE'S CONTENT. It opens over it; `#port` keeps
 * its element, its height and its offset throughout, so there is nothing to
 * remember and nothing to put back while the page stays the same. Saving across one stores the position the
 * page had when the layer OPENED, and restoring it on the way out overwrites
 * whatever the operator has scrolled to since.
 *
 * IT ONLY BECAME REACHABLE WITH B-140's REPAIR. While `activePort()` knew one
 * port out of two it returned null here and nothing was stored — and the stored
 * zero was skipped again by `if (remembered)`, which B-140's own entry called a
 * second, latent defect. Repairing both at once made the pair live: a page
 * scrolled to 300 with a drawer open came back to 0. Found by the wave gate,
 * which is what the wave gate is for.
 *
 * @param state The entry's state, as the history library stamps it.
 * @returns True when the entry is a layer rather than a page.
 */
function isLayer(state: unknown): boolean {
  return typeof (state as { layer?: unknown } | undefined)?.layer === "string";
}

function entryKey(state: unknown): string | null {
  const stamped = state as { key?: string; __TSR_key?: string } | undefined;
  return stamped?.key ?? stamped?.__TSR_key ?? null;
}

function activePort(): HTMLElement | null {
  // IT KNEW ONE PORT OUT OF TWO (B-140). It was `.screen.open .port` — the
  // viewport of an OVERLAY SCREEN — and the main pages do not scroll in one:
  // they scroll inside `#port`, which is never within a `.screen.open`. So on a
  // main page the save either stored nothing (the query returned null) or
  // stored the just-opened screen's offset under the departing page's key.
  // Either way the return found nothing to restore, and the operator landed at
  // the top of the list they had walked down.
  //
  // ANCHORED ON `data-*`, NEVER ON A STYLE CLASS (D4). `.port` is a class
  // Tailwind variants own and L07 has already moved once; `data-part` and
  // `data-open` are names chosen to be read.
  //
  // THE OPEN SCREEN WINS, and the order is the whole of the function. A screen
  // is what is about to be unmounted at the instant the history subscription
  // runs, so its position is the one that can still be read — and while one is
  // open the page underneath is not what the operator is looking at.
  return document.querySelector<HTMLElement>(
    '[data-part="screen"][data-open] [data-part="viewport"]',
  ) ?? document.getElementById("port");
}

function restoreScroll(y: number, token: number, until = 0): void {
  // The router commits its re-render on its own schedule, so the port of the
  // screen being restored does not exist yet at subscription time. A bounded
  // retry over a few frames is what waits for it without polling forever.
  // Enough frames for a query to land and its rows to be drawn.
  let framesLeft = 30;
  // A DOCUMENT JUST LOADED has the application and its first reads to wait for, which no count of frames tells.
  const mayWait = () => --framesLeft > 0 || performance.now() < until;
  const attempt = () => {
    if (token !== restoreToken) return;
    const port = activePort();
    if (!port) {
      if (mayWait()) requestAnimationFrame(attempt);
      return;
    }
    port.scrollTop = y;
    // AND IF IT WAS CLAMPED, THE CONTENT IS NOT ALL THERE YET. A list whose
    // rows arrive from a query is short at this instant, and the browser
    // refuses an offset past the end — silently, by moving it. It used to be
    // whole before the first frame, because it came from a fixture; the same
    // bounded retry the port itself needs is what waits for it now. Measured:
    // a walk back landed at 177 px where it had left at 300.
    if (port.scrollTop < y && mayWait()) {
      requestAnimationFrame(attempt);
      return;
    }
    // WHERE THE RESTORE LANDED, which is the only position the late re-apply
    // may still correct (B-490). A LAZY poster's `load` is not the content
    // arriving: it is the READER arriving — the browser fetches it when the
    // list is scrolled down to it. Re-applying unconditionally put the reader
    // back at the arrival offset as the last poster came into range, the top of
    // the list when they had left from there. An offset the browser clamped
    // for want of content has not moved since the write; one the reader moved
    // has, and it is theirs.
    const landed = port.scrollTop;
    const images = [...port.querySelectorAll("img")].filter(
      (image) => !image.complete,
    );
    let pending = images.length;
    images.forEach((image) =>
      image.addEventListener(
        "load",
        () => {
          if (
            --pending <= 0 &&
            token === restoreToken &&
            port.scrollTop === landed
          )
            port.scrollTop = y;
        },
        { once: true },
      ),
    );
  };
  requestAnimationFrame(attempt);
}

/**
 * Remembers the offset of the page being left, before a verb scrolls it away.
 *
 * THE SUBSCRIPTION ALONE COULD NOT, on a page switch. A landing verb draws the
 * destination at the top — `#port.scrollTop = 0` — BEFORE it writes history,
 * so by the time the subscription read the port the offset was already gone,
 * and it stored the top under the departing page's key. A page kept its
 * position only when something had been PUSHED over it first (an item, a
 * screen), whose own save caught the offset while it was still there. Leaving
 * by the side menu pushes a LAYER first, which neither half saves across by
 * design, and the menu page then REPLACES that layer's entry: Retour from
 * Système reached the library's entry with nothing stored under it and landed
 * at the top. The bar hid this while its tabs replaced the page's entry;
 * § 16 as amended made the menu page stack, and the loss showed.
 *
 * Called by the frame's landing verbs at the one instant the offset is still
 * the page's: after the decision to leave, before the port is reset.
 */
export function holdLeavingOffset(): void {
  const port = activePort();
  if (!pageKey || !port) return;
  scrollPositions.set(pageKey, port.scrollTop);
  heldKey = pageKey;
}

/**
 * Says that the entry just landed on is stepped off at once, without its page being shown.
 *
 * A RETOUR THE UNSAVED CHANGES HOLD lands on the page below and steps forward again: the page drawn never changed.
 * Without this, the offset of the page kept was stored as the one of the page below, which came back there once the
 * reader had left at last; and the restoration of the page below scrolled the page kept.
 *
 * Called as `walk.passOverEntry`, after this module has heard of the landing (it subscribes before the ladder) and
 * before the step forward.
 */
function passOverEntry(): void {
  heldKey = pageKey;
  restoreToken += 1;
}

/** How long a list may take to be drawn again after a reload, in milliseconds. */
const RELOADED_WITHIN = 8_000;

/** Reads every place remembered, the page shown's own included. */
function readPlaces(): KeptPlaces {
  const port = activePort();
  const at = new Map(scrollPositions);
  if (pageKey && port) at.set(pageKey, port.scrollTop);
  return { at: [...at], page: pageKey };
}

/**
 * Takes the places back in the document the reload made: the page shown comes back where it was read, and those under it
 * on the way back. The reader's own hand stops it.
 *
 * @param kept What `readPlaces` told before the reload.
 */
function adoptPlaces(kept: KeptPlaces): void {
  for (const [key, y] of kept.at) scrollPositions.set(key, y);
  const y = pageKey !== null && pageKey === kept.page ? scrollPositions.get(pageKey) : undefined;
  if (!y) return;
  const token = restoreToken;
  const theirs = () => {
    if (token === restoreToken) restoreToken += 1;
  };
  for (const hand of ["pointerdown", "wheel", "keydown"]) globalThis.addEventListener(hand, theirs, { once: true, passive: true });
  restoreScroll(y, token, performance.now() + RELOADED_WITHIN);
}

/**
 * Starts remembering and restoring the scroll offset per history entry.
 *
 * Called once from the boot. It subscribes for the document's lifetime — there
 * is nothing to unsubscribe, and a returned disposer nobody calls would be a
 * promise this module does not keep.
 */
export function installScrollRestoration(): void {
  const bootKey = entryKey(history.location.state);
  pageKey = isLayer(history.location.state) ? null : bootKey;
  walk.passOverEntry = passOverEntry;
  places.read = readPlaces;
  places.adopt = adoptPlaces;
  history.subscribe(({ action, location }) => {
    const nextKey = entryKey(location.state);
    const returning = action.type === "BACK" || action.type === "FORWARD" || action.type === "GO";
    // THE PAGE ARRIVED ON. A layer's entry has none of its own: opened, it stands over the page shown now; come back
    // to, over the page it was opened over.
    let nextPage = nextKey;
    if (isLayer(location.state) && nextKey !== null) {
      nextPage = (returning ? layerPages.get(nextKey) : undefined) ?? pageKey;
      layerPages.set(nextKey, nextPage);
    }
    // WHILE THE PAGE STAYS, NEITHER HALF RUNS. Opening a layer must not store the page's offset — the page is still on
    // screen and still scrolling — and closing one must not put an older offset back over it. A restoration under way
    // goes on: a return may land on a panel's entry and close it at once.
    if (nextPage === pageKey) {
      heldKey = null;
      return;
    }
    // A PAGE LEFT FROM ITS PANEL IS LEFT ALL THE SAME. « Voir la fiche » replaces the panel's entry by the sheet's, or
    // stacks on it; the position is the page's own, whichever entry was the last one. It was not kept, and Retour
    // brought a list back at its top.
    const port = activePort();
    if (pageKey && port && pageKey !== heldKey) scrollPositions.set(pageKey, port.scrollTop);
    heldKey = null;
    pageKey = nextPage;
    restoreToken += 1;
    // Only a RETURN restores: arriving forward on an address one has seen
    // before is a new visit, and it starts where a new visit starts.
    if (!returning) return;
    const remembered = pageKey ? scrollPositions.get(pageKey) : undefined;
    // A STORED ZERO IS A POSITION, not an absence. B-140's own register entry
    // named this as a second, latent defect in the same block, and the repair
    // closed the entry without touching it. It is latent because the top is where
    // a page starts anyway — until a surface's default position is not the top,
    // or the page host stops resetting `#port` on a draw.
    if (remembered !== undefined) restoreScroll(remembered, restoreToken);
  });
}
