// WHETHER A LAYER IS OPEN — one fact, published for the one part of the frame
// that is placed by it.
//
// `app/focus.ts` already decides it: each time the markup says which layer is
// on top, it marks the rest of the frame `inert`. The message reads THAT
// decision rather than a second reading of the same attributes, so the two can
// never disagree about whether a layer is open.
//
// NOT IN THE STORE, for `app/message-presence.ts`'s measured reason: a store
// write re-renders every page, and a node replaced between a finger's press and
// its click loses the click (B-247). Its one subscriber is the message's host.
//
// AND HOW FAR DOWN THE FRAME A SCREEN'S OWN BAR REACHES. A screen keeps its way
// out — « Retour » — in a bar along its top, so a message placed at the top of
// the frame lay over it, and the tap did nothing for the message's five seconds.
// The offset is a MEASUREMENT, published the way `app/bar-height.ts` publishes
// the tab bar's height, and the message's `edge` reads it; it is zero whenever
// the layer on top is not a screen, and LEFT AS IT WAS when no layer is open:
// the message is at the bottom then and reads none of it — except a message
// still LEAVING the top, which must leave from the box it was drawn in.

let open = false;
/** Whether the layer on top is a window: a sheet, a drawer or a confirmation, not a screen with its own address. */
let windowOpen = false;
let observer: ResizeObserver | null = null;
/** Stops following the scrolls of the screen that was on top. */
let stopFollowing: (() => void) | null = null;
const listeners = new Set<() => void>();

/**
 * Publishes how far down the frame the open screen's bar reaches, and keeps it
 * current while that screen is on top.
 *
 * Measured from the top of the box the message is positioned in — its offset
 * parent — because that is what the message's `top` counts from. Measured from
 * the shell instead, it read -798 px: the shell is not that box, and the message
 * stayed over the bar. Written only when it changes, for `app/bar-height.ts`'s
 * reason.
 *
 * Args:
 *     layer: The layer on top, or null when none is open.
 */
function publishScreenBarBottom(layer: Element | null): void {
  observer?.disconnect();
  observer = null;
  stopFollowing?.();
  stopFollowing = null;
  // NOT RESET WHEN THE LAST LAYER CLOSES. Written back to zero there, a message
  // up on a closing screen crossed from below the bar to the frame's top in one
  // frame at full opacity, before its own fade had begun.
  if (layer === null) return;
  const bar = layer?.matches('[data-part="screen"]')
    ? layer.querySelector<HTMLElement>('[data-part="screen/bar"]')
    : null;
  // WHAT THE SCREEN KEEPS CLEAR UNDER ITS BAR (`data-message-below`): the add screen's search field and type
  // switch, which a message placed at the bar's foot covered until dismissed.
  const kept = bar ? layer.querySelector<HTMLElement>("[data-message-below]") : null;
  const publish = () => {
    const frame = document.getElementById("toast")?.offsetParent;
    let offset = 0;
    if (bar && frame) {
      const box = frame.getBoundingClientRect();
      const barFoot = bar.getBoundingClientRect().bottom - box.top;
      const keptFoot = kept ? kept.getBoundingClientRect().bottom - box.top : 0;
      // A KEPT PART SCROLLED AWAY, or one reaching past half the frame, moves nothing: the message never
      // leaves the top half for it. Read again at each scroll and each change of its size (below): measured
      // once, a message shown after the list was scrolled stood at the part's former foot.
      offset = Math.ceil(keptFoot > barFoot && keptFoot <= box.height / 2 ? keptFoot : barFoot);
    }
    const current =
      document.documentElement.style.getPropertyValue("--tm-screen-bar-bottom");
    if (current !== offset + "px")
      document.documentElement.style.setProperty("--tm-screen-bar-bottom", offset + "px");
  };
  publish();
  if (bar && typeof ResizeObserver !== "undefined") {
    observer = new ResizeObserver(publish);
    observer.observe(bar);
    if (kept) observer.observe(kept);
  }
  // THE KEPT PART SCROLLS WITH THE SCREEN'S LIST. A scroll does not bubble, so it is caught on its way down
  // (`capture`), whichever scrollport of the screen moves; nothing is written unless the offset changed. A
  // screen that keeps nothing clear is not followed: its bar does not move.
  if (kept) {
    const on = layer;
    on.addEventListener("scroll", publish, { capture: true, passive: true });
    stopFollowing = () => on.removeEventListener("scroll", publish, { capture: true });
  }
}

/**
 * Records which layer is on top, and tells whoever is watching when one opens
 * where none was or the last one closes.
 *
 * Args:
 *     layer: The drawer, a screen, the sheet or a confirmation — the one on
 *         top — or null when none is open.
 */
export function setLayerOpen(layer: Element | null): void {
  publishScreenBarBottom(layer);
  const on = layer !== null;
  windowOpen = layer !== null && !layer.matches('[data-part="screen"]');
  if (open === on) return;
  open = on;
  for (const listener of listeners) listener();
}

/** Whether a layer is open right now. */
export function readLayerOpen(): boolean {
  return open;
}

/** Whether the layer open right now is a window, which a page loaded again would close. */
export function readWindowOpen(): boolean {
  return windowOpen;
}

/**
 * Subscribes to the fact.
 *
 * Args:
 *     onChange: Called when a layer opens where none was, and when the last one
 *         closes.
 *
 * Returns:
 *     The unsubscription.
 */
export function subscribeToLayerOpen(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => listeners.delete(onChange);
}
