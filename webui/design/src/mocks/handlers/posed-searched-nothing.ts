// A search that found nothing, posed for the harness (rows 585, 611): the row leaves « En cours », and its follow
// says when the pass searches it again.
//
// THE BACKEND SERVES IT SO. A `pending` acquisition whose last search concluded `no_candidates` /
// `no_matching_*` is in none of the queue's buckets (`personalscraper/app/tunnels/read_model.py`, `_bucket_of`:
// « En vol » holds what moves, the auditor's ruling of 2026-12-22), and its follow carries `nextSearchAt`, the
// sooner of its waiting rows' own cadence dates (`app/acquisition/follows.py`).
import { keyTitle } from "../../lib/arrival-slots";
import { mockState } from "../state";
import { askedFollows } from "./posed-asks";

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
}

/**
 * Whether a row is posed as searched with nothing found: the queue serves no card of it.
 *
 * @param subject The acquisition, by key.
 * @returns True when its last search concluded nothing is there yet.
 */
export function isSearchedNothing(subject: string): boolean {
  return posed.get(mockState())?.has(subject) === true;
}

/**
 * When the pass searches a follow's waiting rows again: the sooner of the dates of those posed.
 *
 * @param title The follow's title.
 * @returns The instant, epoch seconds, or undefined when none of its rows is posed.
 */
export function followNextSearchAt(title: string): number | undefined {
  const dates = [...(posed.get(mockState()) ?? new Map<string, number>())]
    .filter(([subject]) => keyTitle(subject) === title)
    .map(([, at]) => at);
  return dates.length === 0 ? undefined : Math.min(...dates);
}

/**
 * The scheduler's next fire where a search is posed: tomorrow at 3 h 40, a pass that skips the posed rows.
 *
 * The layer schedules no search at rest (`nextSearch: null`); a posed row needs a fire to be skipped by, as the
 * staging's one is (row 611).
 *
 * @returns The ISO 8601 instant of the fire, or null when no search is posed (nor a follow's rows counted, row 633).
 */
export function servedNextFire(): string | null {
  if ((posed.get(mockState())?.size ?? 0) === 0 && askedFollows().length === 0) return null;
  const fire = new Date();
  fire.setDate(fire.getDate() + 1);
  fire.setHours(3, 40, 0, 0);
  return fire.toISOString();
}
