// The bar's gesture, in seconds. A FINGER SLIDES IT FROM WHERE IT IS, so a stray touch never jumps anywhere; a mouse
// points. Pulled far up, it cancels. The command leaves once, on release, and is the caller's.

/** How far a finger moves before the bar follows it. */
const SLACK = 7;
/** How far up a finger is pulled to cancel. */
const CANCEL_PULL = 90;
/** How close to the end a move may land: never on it, which would end the medium. */
const SHORT_OF_END = 3;
const BACK = 10;
const FORWARD = 30;

/** What is held from the press to the release. */
export type Hold = {
  mouse: boolean;
  /** Where the press was, on the page. */
  x: number;
  y: number;
  /** The place the medium was at, seconds. */
  from: number;
  length: number;
  /** The bar's left edge and width, on the page. */
  left: number;
  width: number;
  /** Whether the finger has already left the slack. */
  moved: boolean;
};

const within = (seconds: number, length: number) => Math.max(0, Math.min(length - SHORT_OF_END, seconds));

/**
 * What a move of the held pointer asks.
 *
 * @param hold What the press held.
 * @param x The pointer now.
 * @param y The pointer now.
 * @returns Whether the bar follows, the place asked, and whether a release would cancel it.
 */
export function dragged(hold: Hold, x: number, y: number): { moved: boolean; target: number | null; cancel: boolean } {
  const across = x - hold.x;
  if (!hold.mouse && !hold.moved && Math.abs(across) < SLACK) return { moved: false, target: null, cancel: false };
  const target = hold.mouse ? ((x - hold.left) / hold.width) * hold.length : hold.from + (across / hold.width) * hold.length;
  return { moved: true, target: within(target, hold.length), cancel: hold.y - y > CANCEL_PULL };
}

/**
 * Where a key takes the place.
 *
 * @param key The key pressed.
 * @param at The place now, seconds.
 * @param length The medium's length, seconds.
 * @returns The place asked, or null for a key the bar does not answer.
 */
export function keyStep(key: string, at: number, length: number): number | null {
  if (key === "ArrowLeft" || key === "ArrowDown") return within(at - BACK, length);
  if (key === "ArrowRight" || key === "ArrowUp") return within(at + FORWARD, length);
  if (key === "Home") return 0;
  if (key === "End") return within(length, length);
  return null;
}
