// design/src/app/focus.ts
// FOCUS, WHEN A LAYER OPENS AND WHEN IT CLOSES.
//
// A layer that opens without taking focus leaves a keyboard on the page behind
// it: Tab walks a list the reader cannot see, Escape has nothing to close, and
// a screen reader keeps announcing a surface the interface has covered. A layer
// that closes without GIVING focus back is worse — the caret lands at the top
// of the document and the reader begins again.
//
// WHAT IT OBSERVES, AND WHY IT NEEDS NOTHING FROM THE ENGINE. Every layer in
// this prototype already announces itself: `setOpen(element, on)` toggles the
// `data-open` attribute on `#drawer`, `#dlg` and `#scrim`, and the
// React side (`components/sheet.tsx`, the five screens) emits the same
// attribute itself. So this module watches an attribute that exists rather than
// asking anyone to call it. Nothing in the engine changes; the contract is
// markup, which is what makes this survive the engine's removal.
//
// WHY `inert` AND NOT `aria-hidden`. `aria-hidden` hides a subtree from a
// screen reader and leaves every control in it TABBABLE — the reader tabs into
// something that is no longer announced, which is a worse state than either
// half alone. `inert` removes the subtree from the tab order AND from the
// accessibility tree, in one attribute the platform implements.
//
// THE BACKGROUND IS THE FRAME'S OTHER CHILDREN, never the layer's ancestors.
// Marking `document.body` inert would mark the layer too.
import { setLayerOpen } from "./layer-presence";
import { closeLayers } from "./layers";
import { arrivalFocusRings, installModality, lastModality, POINTER_ARRIVAL } from "./input-modality";
import { isDesktop } from "./rail";
import { docked } from "../lib/docked-list";
import { bridge } from "../lib/shell-doors";

// The layer roots, in the stacking order the engine already unwinds — drawer,
// then screen, then sheet — so the topmost open layer is the last one here that
// carries `data-open`.
//
// A SCREEN IS SELECTED BY ITS PART, NEVER BY AN ID. Every screen is a
// `<section data-part="screen">` with no id at all, so an id selector would
// silently ignore every one of them. This was the shape of the first version
// of this file.
const SCREEN = '[data-part="screen"]';
const LAYERS = [
  "#drawer",
  SCREEN,
  "#sheet",
  "#dlg",
] as const;

// THE LAYERS THAT STAY IN THE DOCUMENT WHEN THEY CLOSE — a screen is unmounted
// instead. Closed is a class, not an absence (the exit has to slide), and the
// sheet keeps its last panel drawn: so a closed one is `inert`, or its buttons
// stay in the tab order and in the accessibility tree behind nothing (B-617).
const KEPT_WHEN_CLOSED = "#drawer, #sheet, #dlg";

// The tab bar, by the part its markup names.
const TAB_BAR = '[data-part="shell/tab-bar"]';
const HEADER = '[data-part="shell/header"]';

// A layer's own named entry point, asked for FIRST and on its own.
//
// IT USED TO BE THE FIRST ALTERNATIVE OF `ENTRY`, under a comment saying
// « `[autofocus]` first, so a layer can name its own entry point » — and a
// selector LIST has no priority: `querySelector` answers the first matching
// node in DOCUMENT order, whatever order the alternatives are written in. So a
// dialog whose destructive button comes before its way out got focus on the
// destructive button while carrying `autofocus` on the other, and the comment
// asserting otherwise had been there the whole time. Measured: the attribute
// rendered, `[autofocus]` matched one node, and `document.activeElement` was
// the other button.
// Disabled is excluded here as it is below: a named entry nobody can reach is
// not an entry, and focusing it would leave the reader with no way in at all —
// worse than the fallback it overrides.
//
// AND NOTHING PROVES THAT CLAUSE TODAY, which is said here rather than left for
// a reader to discover. A dialog action carries no `disabled` field at all, so
// no state this prototype can reach distinguishes `[autofocus]` from
// `[autofocus]:not([disabled])`: remove the qualifier and every gate stays
// green. It is written for the layer that will have one — a panel action HAS a
// `desactive` field, and the day a panel names its own entry the distinction
// becomes measurable. An unprovable guard is worth having when it costs one
// selector and its absence costs a reader the way in; what it is not worth is
// being counted as proved.
const NAMED_ENTRY = "[autofocus]:not([disabled])";

// Where focus goes when a layer names none: the first control the reader would
// reach anyway.
const ENTRY =
  "button:not([disabled]),[href],input:not([disabled])," +
  "select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex='-1'])";

type Restore = { layer: Element; trigger: HTMLElement | null };

// What a finger or a button last went down on. WHAT A TAP OPENS HAS NO FOCUSED TRIGGER — `activeElement`
// is the body after a press on a card — so the press itself says what to give focus back to.
let pressed: HTMLElement | null = null;

// A control focus can be given back to.
const FOCUSABLE = "button,[href],[tabindex]:not([tabindex='-1'])";

let stack: Restore[] = [];
let observer: MutationObserver | null = null;

function isOpen(node: Element): boolean {
  // `isConnected` FIRST, and it is not defensive noise. The drawer, the sheet
  // and the dialog stay in the document and lose `data-open` when they close;
  // a migrated screen is UNMOUNTED instead, and a detached node keeps every
  // attribute it had. Reading the attribute alone, the stack held a layer that
  // was open forever, nothing was ever unwound, and focus stayed where the
  // vanished screen had left it — on `<body>`.
  return node.isConnected && node.hasAttribute("data-open");
}

function openLayers(): Element[] {
  // `querySelectorAll`, because a selector here can match several elements:
  // the legacy screen and every migrated one answer to the same part.
  return LAYERS.flatMap((selector) =>
    [...document.querySelectorAll(selector)].filter(isOpen),
  );
}

/**
 * Marks everything except the open layer as `inert`, or clears it.
 *
 * The siblings walked are `.device`'s children — the shell's header, the
 * main region, the tab bar and the other layers. An ancestor can never be
 * inert: it contains the layer.
 *
 * @param layer The layer that owns focus, or null to clear every mark.
 */
function setBackgroundInert(layer: Element | null): void {
  // THE SAME DECISION, PUBLISHED: the message is placed by which layer is on
  // top (`app/layer-presence.ts`), and this is where that is decided.
  setLayerOpen(layer);
  const frame = document.getElementById("device");
  if (!frame) return;
  for (const child of Array.from(frame.children)) {
    // The React mount node holds the sheet AND the screens; marking it whole
    // would mark the very layer that is open. Its children are walked instead.
    const nodes = child.id === "shell" ? Array.from(child.children) : [child];
    for (const node of nodes) {
      // THE SCRIM IS NEVER INERT. It is not background — it is the layer's own
      // backdrop, and tapping it is how the layer closes on a phone. Marked
      // inert it stops receiving pointer events at all, so a tap outside the
      // drawer did nothing: `drawer.py` caught it as history that would not
      // move, which is what that hold is for.
      if (node.id === "scrim") {
        node.removeAttribute("inert");
        continue;
      }
      // THE MESSAGE IS NEVER INERT EITHER. It is not background: it answers a
      // verb pressed IN the layer, and it is ranked above every layer a verb is
      // pressed from so the answer is seen there. Marked inert it painted on top
      // and took no finger, so its close and its « Annuler » were controls that
      // did nothing while the layer that caused them was still open (B-381).
      if (node.id === "toast") {
        node.removeAttribute("inert");
        continue;
      }
      // THE TAB BAR IS NOT A SCREEN'S BACKGROUND. It is ranked ABOVE a screen
      // (50 over 45, `ui/variants/frame.ts`) and drawn over it, so marked inert
      // it painted on top and took no finger: on a media sheet opened from a
      // torrent's poster, a tap on « Acquisition » reached the cast's avatars
      // under it (B-609, C1's reader, 2026-09-30). Under the drawer, the sheet
      // and the confirmation — all ranked above it — it stays background.
      if (layer?.matches(SCREEN) && node.matches(TAB_BAR)) {
        node.removeAttribute("inert");
        continue;
      }
      // NOR IS THE TOP BAR, ON A DESKTOP: a screen stands under it (choice 1A), so the account stays reachable.
      // What the bar says of the page underneath is invisible, and an invisible control takes no key.
      if (isDesktop() && layer?.matches(SCREEN) && node.matches(HEADER)) {
        node.removeAttribute("inert");
        continue;
      }
      // ON A DESKTOP THE MENU IS PINNED BESIDE THE CONTENT (DECIDED 2): not a closed layer but
      // chrome. Beside a screen it stays reachable — a screen covers the page, never the menu —
      // and under a scrim (the sheet, the confirmation) it is background like the page.
      if (node.id === "drawer" && isDesktop()) {
        if (!layer || layer.matches(SCREEN)) node.removeAttribute("inert");
        else node.setAttribute("inert", "");
        continue;
      }
      const contains = layer ? node === layer || node.contains(layer) : false;
      // BESIDE ITS LIST THE SHEET IS A PART OF THE PAGE (choice 2B): reachable with it, background with it.
      const closed = node.matches(KEPT_WHEN_CLOSED) && !isOpen(node) && !node.hasAttribute("data-docked");
      if (!contains && closed) node.setAttribute("inert", "");
      else if (layer && !contains) node.setAttribute("inert", "");
      else node.removeAttribute("inert");
    }
  }
}

/**
 * Moves focus into a layer that has just opened.
 *
 * @param layer The layer's root.
 */
function focusInto(layer: Element): void {
  // THE FIRST CONTROL THAT IS DRAWN, never merely the first in the markup. The menu's fold
  // toggle leads its head and is `hidden` below the desktop threshold: `focus()` on an element
  // that is not rendered does nothing, so the phone's drawer opened with the caret on `<body>`.
  const drawnFirst = (selector: string) =>
    [...layer.querySelectorAll<HTMLElement>(selector)]
      .find((node) => node.getClientRects().length > 0) ?? null;
  const target = drawnFirst(NAMED_ENTRY) ?? drawnFirst(ENTRY);
  // WITHOUT SCROLLING: a layer opens at its top (`ui/sheet.tsx`). Focusing an
  // entry below the fold scrolled the journey sheet 177px the moment it opened,
  // and a sheet not at its top disarms its drag band — the swipe that closes
  // it scrolled instead (gestures.py, once L24's decision block grew the sheet).
  if (target) {
    // AFTER A TAP, OR BEFORE ANY KEY, THE RING STAYS OFF (N4, D-10): the mark is taken off when the control lets go.
    if (!arrivalFocusRings(lastModality())) {
      target.setAttribute(POINTER_ARRIVAL, "");
      target.addEventListener("blur", () => target.removeAttribute(POINTER_ARRIVAL), { once: true });
    }
    target.focus({ preventScroll: true });
    return;
  }
  // A layer with no control of its own still has to receive focus, or the
  // reader stays behind it. `tabindex="-1"` makes the root focusable by script
  // without adding a stop to the tab order.
  const root = layer as HTMLElement;
  root.setAttribute("tabindex", "-1");
  root.focus({ preventScroll: true });
}

/** Reconciles the focus stack with what the markup currently says is open. */
function reconcile(): void {
  const open = openLayers();
  const top = open.length ? open[open.length - 1] : null;
  const previous = stack.length ? stack[stack.length - 1] : null;

  if (top && previous?.layer === top) return;

  // Closing: unwind every entry whose layer is no longer open, giving focus
  // back to the trigger recorded when it opened.
  //
  // THE INERT MARK COMES OFF FIRST, and that ordering is the whole of it.
  // `focus()` on an element inside an `inert` subtree does nothing — silently,
  // with no error and no return value to check — and every trigger this
  // restores is in the background the layer had just made inert. Restoring
  // before clearing left the caret on `<body>` at every close, which is exactly
  // the defect the manager exists to prevent, reproduced by the manager.
  const unwinding = stack.length && !isOpen(stack[stack.length - 1].layer);
  if (unwinding && !top) setBackgroundInert(null);
  // What opened the lowest layer that closed, when another stays open under it.
  let opener: HTMLElement | null = null;
  while (stack.length && !isOpen(stack[stack.length - 1].layer)) {
    const closed = stack.pop() as Restore;
    if (open.length) {
      opener = closed.trigger;
      continue;
    }
    // THE TRIGGER MAY NOT EXIST ANY MORE, and for a screen it usually does not:
    // it was a poster in the library, and closing the screen re-renders the
    // list, so the node that was clicked is replaced by an equal-looking new
    // one. Focusing a detached element does nothing, so the caret would stay on
    // `<body>` — the very outcome this whole module exists to prevent, arrived
    // at by a different road than the `inert` one.
    //
    // The fallback is the main region rather than nothing: the reader lands
    // back in the content they came from instead of at the top of the document.
    // `preventScroll`, ON BOTH BRANCHES. Restoring focus is right; moving the
    // PAGE to do it is not. The browser scrolls a focused element into view by
    // default, so closing a layer opened from a row near the top of a list sent
    // the list back to its top — one scroll event, no re-render, nothing
    // rebuilt, and no instrument saw it for as long as the boot page was too
    // short to scroll. The focus still moves; only the browser's scroll is
    // suppressed. `ui/virtual-rows.tsx` already answers this the same way.
    if (closed.trigger?.isConnected)
      closed.trigger.focus({ preventScroll: true });
    // BESIDE ITS LIST, the row shown: the page focused whole was ringed whole.
    else (docked?.chosenControl() ?? document.getElementById("port"))?.focus({ preventScroll: true });
  }

  if (!top) {
    setBackgroundInert(null);
    return;
  }
  if (!stack.some((entry) => entry.layer === top)) {
    const active = document.activeElement;
    stack.push({
      layer: top,
      // The trigger is recorded BEFORE focus moves. `document.body` is what
      // `activeElement` reports when nothing is focused, and giving focus back
      // to the body is the same as giving it back to nowhere.
      trigger:
        active instanceof HTMLElement && active !== document.body ? active : pressed,
    });
    setBackgroundInert(top);
    focusInto(top);
    return;
  }
  setBackgroundInert(top);
  // BACK IN THE LAYER THAT STAYS: a confirmation left over a panel, a menu left over a screen. The control that opened
  // it has the keyboard again, or the layer's first one when it is gone. A reader who already moved is left there.
  // The browser takes the focus off what has just closed a moment later, so a focus still in there counts as lost.
  const active = document.activeElement;
  if (unwinding && (active === null || active === document.body || active.closest("[inert]") !== null)) {
    if (opener?.isConnected && opener.closest("[inert]") === null) opener.focus({ preventScroll: true });
    else focusInto(top);
  }
}

/**
 * Installs the layer focus manager. Idempotent — a second call is a no-op.
 *
 * Called once from the shell's boot, before the engine starts, so the first
 * layer an operator opens is already covered.
 */
export function installFocusManager(): void {
  if (observer) return;
  installModality();
  document.addEventListener("pointerdown", (event) => {
    pressed = (event.target as Element | null)?.closest?.<HTMLElement>(FOCUSABLE) ?? null;
  }, true);
  // A LAYER OPENED BY A KEY HAS ITS TRIGGER FOCUSED, or none: an older press is not it.
  document.addEventListener("keydown", () => { pressed = null; }, true);
  observer = new MutationObserver(reconcile);
  observer.observe(document.body, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ["data-open", "data-docked"],
  });
  // THE MENU CHANGES NATURE AT THE DESKTOP THRESHOLD — a layer below it, pinned chrome above —
  // so crossing it asks the marks again.
  matchMedia("(min-width: 64rem)").addEventListener("change", reconcile);
  // THE SKIP LINK IS DRIVEN HERE, not left to the browser. `<a href="#port">`
  // should move focus to a target carrying `tabindex="-1"`, and measured, it
  // does not in this prototype: the router owns the URL and the hash never
  // reaches the document's default handling, so the link scrolled and the caret
  // stayed on `<body>` — a skip link that moves the view and not the focus is
  // the commonest way to ship one that does nothing.
  document.addEventListener("click", (event) => {
    const target = event.target as Element | null;
    const link = target?.closest?.('[data-part="shell/skip-link"]');
    if (!link) return;
    event.preventDefault();
    const main = document.getElementById("port");
    if (!main) return;
    main.focus();
    main.scrollTop = 0;
  });

  // `keydown` on the document, in the CAPTURE phase: a layer's own handler must
  // not be able to swallow the one key that closes it.
  document.addEventListener(
    "keydown",
    (event) => {
      if (event.key !== "Escape") return;
      const open = openLayers();
      if (!open.length) return;
      event.preventDefault();
      // TWO VERBS, because the layers close two different ways and pretending
      // otherwise leaves one of them stuck. `closeLayers` closes the dialog,
      // the sheet and the drawer — the three the scrim covers — and it
      // deliberately does not close a SCREEN: a screen is a history entry, and
      // what closes one is a back. Sending Escape to `closeLayers` on a
      // screen did nothing at all, silently, with the background still inert.
      //
      // Both verbs are the ones the interface already has. Nothing new is
      // written here: a second closer would give one gesture two answers.
      const top = open[open.length - 1];
      if (top.matches('[data-part="screen"]')) bridge?.back();
      else closeLayers();
    },
    true,
  );
  reconcile();
}
