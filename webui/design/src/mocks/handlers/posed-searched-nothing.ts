// A search that found nothing, posed for the harness (row 585): the row stands on « cherché » with its next
// search date, and its card says the verdict rather than the grab it has not reached.
//
// The backend serves it: `foundNothing` when the acquisition is `pending` and its last search concluded
// `no_candidates` / `no_matching_*`, and `nextSearchAt` from the row's own cadence tier
// (`personalscraper/app/tunnels/read_model.py`, `facts.py`).
import { mockState } from "../state";
import { forgetLadder, ladderOf, rungIndex } from "./ladder";

// The rung a search that found nothing leaves its row after: the grab it has not reached.
const GRABBED = "grabbed";
const PENDING = "pending";
const REQUESTED = "requested";
// One day, in epoch seconds.
const DAY = 24 * 3600;

/** The next search of each row posed, per state of the layer — renewed by a reset. */
const posed = new WeakMap<object, Map<string, number>>();

/**
 * Poses one acquisition's last search as concluded with nothing found, until the layer is next reset.
 *
 * @param subject The acquisition, by key.
 * @param nextInDays In how many days the row's own cadence searches it again.
 */
export function poseSearchedNothing(subject: string, nextInDays: number): void {
  const owner = mockState();
  const held = posed.get(owner) ?? new Map<string, number>();
  held.set(subject, Math.floor(Date.now() / 1000) + nextInDays * DAY);
  posed.set(owner, held);
  forgetLadder(subject);
  ladderOf(subject, { current: rungIndex(GRABBED), state: PENDING }, { from: REQUESTED });
}

/**
 * What the queue adds to the card of a row posed as searched with nothing found.
 *
 * @param subject The acquisition, by key.
 * @returns The two fields the card carries, or nothing for any other row.
 */
export function searchedNothingOf(subject: string): { foundNothing: true; nextSearchAt: number } | undefined {
  const nextSearchAt = posed.get(mockState())?.get(subject);
  return nextSearchAt === undefined ? undefined : { foundNothing: true, nextSearchAt };
}
