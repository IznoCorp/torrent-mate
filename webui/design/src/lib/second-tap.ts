// THE SECOND TAP OF A DOUBLE TAP, once the first closed what it was made on.
//
// A confirmation closes at the tap, before it acts. The second tap of a double tap, a fraction of a second later and
// at the same point, then falls on whatever lay under it: « Couper l'accès » tapped twice opened a role's panel
// behind (dev, 2026-12-26), and the same point can as well hold an act. That tap is dropped: it was made on the
// confirmation, which already took it.

/** How long after a close a tap can still be the double tap's second, in milliseconds. */
const DOUBLE_TAP_MS = 400;

/** How far from the first a double tap's second can fall, in CSS pixels. */
const DOUBLE_TAP_PX = 32;

/** One tap: where, and when. */
export type Tap = { x: number; y: number; at: number };

/**
 * Whether a tap is the second of a double tap whose first closed a layer.
 *
 * @param first The tap that closed it.
 * @param next The tap that follows.
 * @returns True when it falls at the same place, at once.
 */
export function isSecondTap(first: Tap, next: Tap): boolean {
  return next.at - first.at <= DOUBLE_TAP_MS && Math.hypot(next.x - first.x, next.y - first.y) <= DOUBLE_TAP_PX;
}

/** The last tap a person made, and the one that closed a layer. */
let last: Tap | null = null;
let closing: Tap | null = null;

/** Says the tap being answered closed a layer: the next one at its place is not for what lies under. */
export function closedByTap(): void {
  closing = last;
}

/** Watches the taps, before anything answers them. */
export function installSecondTap(): void {
  window.addEventListener("click", (event) => {
    // A PERSON'S TAP ONLY: a click a program or a keyboard makes has no place, and is never a double tap's.
    if (!event.isTrusted || event.detail === 0) return;
    const tap = { x: event.clientX, y: event.clientY, at: event.timeStamp };
    if (closing !== null && isSecondTap(closing, tap)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    closing = null;
    last = tap;
  }, true);
}
