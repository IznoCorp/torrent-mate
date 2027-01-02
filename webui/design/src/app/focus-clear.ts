// A CONTROL REACHED BY KEYBOARD STANDS CLEAR OF WHAT IS STUCK AT THE TOP OF ITS LIST.
//
// Going back up with Shift and Tab, the browser brings the control just inside the scroller, where the tabs and a table's
// head stay drawn over it: the reader held a card whose top, and its focus ring, were behind them. The foot is a rule of
// `styles/base.css`, the bars' heights being tokens.
import { stickyHead } from "../ui/sticky-head";

// What stays drawn at the top of a list. A control inside one is already in sight.
const STUCK = '[data-part="view/tabs"],[data-part="table/head"]';

/** The room left above the control, which its focus ring is drawn in. */
const BREATH_PIXELS = 4;

/**
 * Scrolls a list so the control just reached is not behind what is stuck at its top.
 *
 * @param target The control that took the focus.
 */
export function clearStuckHead(target: Element): void {
  const port = target.closest<HTMLElement>(".port");
  if (port === null || port === target || target.closest(STUCK) !== null) return;
  const head = stickyHead(port);
  if (head === 0) return;
  const hidden = port.getBoundingClientRect().top + head + BREATH_PIXELS - target.getBoundingClientRect().top;
  if (hidden > 0) port.scrollTop -= hidden;
}

/**
 * Watches the focus Tab moves. NOT THE ONE A SCRIPT GIVES: a layer that closes gives the focus back to what opened it,
 * and the list under it stays where it was.
 */
export function installFocusClear(): void {
  let tabbed = false;
  document.addEventListener("keydown", (event) => { tabbed = event.key === "Tab"; }, true);
  document.addEventListener("pointerdown", () => { tabbed = false; }, true);
  document.addEventListener("focusin", (event) => {
    if (tabbed && event.target instanceof Element) clearStuckHead(event.target);
  });
}
