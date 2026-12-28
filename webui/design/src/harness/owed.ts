// THE ACTS A NAMED STATE STILL OWES — so a reader waits for them instead of betting a number.
//
// Some named states act on a timer of their own: a card is tapped once its read has
// answered, a panel's act is pressed once the panel has its data. The page cannot say
// by itself that such a timer is still owed, and a rule that read a state at a fixed
// delay read it mid-act — `responsive.py` caught « Marquer comme vu »'s panel still
// rising, with its scrim over the menu button (`acq-closure-panel`, `acq-closure-seen`,
// webkit at 390 px, develop and PR #687 alike). So every timer a state arms goes through
// `owed`, which counts it, and the readers (`common.py` READY, `responsive.py`) wait for
// the count to reach zero before they read.
//
// HARNESS ONLY: this module is reached from the named states, which are installed
// behind `__MOCKS_BUILT_IN__`.

import { onLeave } from "./drive";

const pending = new Set<number>();

function publish(): void {
  (window as unknown as { __owedActs: number }).__owedActs = pending.size;
}

/**
 * Runs an act after a delay, and says it is owed until it has run — or until its state is left.
 *
 * A nested `owed` armed by the act itself is counted before this one is released,
 * so a chain of acts reads as owed from its first link to its last.
 *
 * AN ACT IS ITS STATE'S, AND DIES WITH IT (row 768). An act that outlived its state ran
 * over whichever state the walk had reached: `persistence.py` drives the states back to
 * back, and `acq-superseded-pack-keeps-newer`'s journey, asked 400 ms after its drive, read
 * a later state's world, served no « Silo|S03 » there, and `ladderOf` threw at the page.
 *
 * @param act What the state does.
 * @param ms How long after it is asked for.
 * @returns The timer's id, to hand to `forgetOwed`.
 */
export function owed(act: () => void, ms: number): number {
  const timer = window.setTimeout(() => {
    try {
      act();
    } finally {
      pending.delete(timer);
      publish();
    }
  }, ms);
  pending.add(timer);
  publish();
  onLeave(() => forgetOwed(timer));
  return timer;
}

/**
 * Drops an act that is no longer owed — the next state was driven first.
 *
 * @param timer What `owed` returned.
 */
export function forgetOwed(timer: number): void {
  window.clearTimeout(timer);
  pending.delete(timer);
  publish();
}

/** How many frames an act done is still owed for: the view transition it starts is under way by then. */
const FRAMES_AFTER = 3;

/** What names a watch in `pending`: below zero, where no timer's id is. */
let watches = 0;

/**
 * Tries an act on every frame until it is done, and says it is owed meanwhile.
 *
 * A WATCH THE PAGE DID NOT COUNT WAS READ IN ITS GAP: on a slow runner the sheet's transition ended before its
 * « Corriger » was drawn, the reader took the sheet for the state, and the tap's own transition then covered the
 * bottom bar it was reading (`responsive.py`, webkit at 390 px, develop's own). It dies with its state, as a timer
 * does.
 *
 * @param attempt Does the act if it can be done now, and answers whether it did.
 * @param within How long it is tried for, in milliseconds: past it the state shows what it reached.
 */
export function owedOnceDrawn(attempt: () => boolean, within: number): void {
  watches -= 1;
  const watch = watches;
  const started = performance.now();
  const release = () => {
    pending.delete(watch);
    publish();
  };
  const settle = (frames: number) => {
    if (frames === 0) release();
    else window.requestAnimationFrame(() => settle(frames - 1));
  };
  const look = () => {
    if (!pending.has(watch)) return;
    if (attempt()) settle(FRAMES_AFTER);
    else if (performance.now() - started < within) window.requestAnimationFrame(look);
    else release();
  };
  pending.add(watch);
  publish();
  onLeave(release);
  look();
}
