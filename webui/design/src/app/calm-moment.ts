// When a page may be loaded again without taking anything from the person in front of it.
//
// A TAB UPDATES ITSELF, and a reload takes with it the text being typed, the window open and the answer an act was
// waiting for. So it waits for a calm moment: no field in use, no window open, no act out nor message up, nothing typed
// that is not saved. A SCREEN IS NOT A WINDOW: its address brings it back, and a page left on one for a day would
// otherwise stay on its old interface all that day.
//
// ASKED AGAIN EVERY FEW SECONDS, never subscribed to: the sources are many, the wait is short, and a source that forgot
// to tell would hold the update for good.
import { anyActTaken } from "../lib/act-taken";
import { anyFlight } from "../lib/acts-in-flight";
import { pendingEdits } from "../lib/pending-edits-door";
import { anyDraft } from "../lib/screen-draft";
import { toast } from "../lib/shell-doors";
import { writeUnderWay } from "../lib/writes-under-way";
import { readWindowOpen } from "./layer-presence";

/** How long before a moment that was not calm is looked at again. */
const AGAIN = 3_000;

/** The inputs that hold nothing being typed: a tap is all of their use. */
const TAPPED: ReadonlySet<string> = new Set(["checkbox", "radio", "button", "submit", "reset"]);

/** What waits for a calm moment, by name: asked twice, it is done once. */
const waiting = new Map<string, () => void>();

/** Whether a field that takes text or a choice is in use. */
function inAField(): boolean {
  const on = globalThis.document?.activeElement as (Element & { type?: string; isContentEditable?: boolean }) | null;
  if (on == null) return false;
  if (on.tagName === "INPUT") return !TAPPED.has(on.type ?? "");
  return on.tagName === "TEXTAREA" || on.tagName === "SELECT" || on.isContentEditable === true;
}

/**
 * Whether the page drawn holds something entered and not sent: what a form marks `data-unsent` while it does, and a new
 * password, kept nowhere. A LIST'S FILTER IS NOT: the reload brings it back (`kept-over-reload.ts`).
 */
function unsentOnPage(): boolean {
  const page = globalThis.document;
  return page.querySelector("[data-unsent]") !== null
    || [...page.querySelectorAll<HTMLInputElement>('input[autocomplete="new-password"]')].some((field) => field.value !== "");
}

/**
 * Whether the page may be loaded again now.
 *
 * @returns True when nothing the person is doing, or was just told, would be lost.
 */
export function readCalm(): boolean {
  if (inAField() || readWindowOpen()) return false;
  // A MESSAGE UP says what an act came to, or offers to undo it: read before the page goes.
  if (writeUnderWay() || anyFlight() || anyActTaken() || toast?.read?.()?.shown === true) return false;
  return !unsentOnPage() && !anyDraft() && (pendingEdits()?.waiting() ?? 0) === 0;
}

/** Does what waits if the moment is calm, or looks again later. */
function tryNow(): void {
  if (!readCalm()) {
    globalThis.setTimeout(tryNow, AGAIN);
    return;
  }
  const acts = [...waiting.values()];
  waiting.clear();
  for (const act of acts) act();
}

/**
 * Does something at the next calm moment: at once when this one is.
 *
 * @param name What it is; asked again before it was done, the last asked is done alone.
 * @param act What to do.
 */
export function whenCalm(name: string, act: () => void): void {
  const alreadyLooking = waiting.size > 0;
  waiting.set(name, act);
  if (!alreadyLooking) tryNow();
}
