// Which torrents the « Torrents » tab shows — ONE derivation for the list, its two pills and the panels they raise.
//
// TWO FILTERS THAT ADD UP: the tracker an entry runs on, and whether its obligation is over. What may be removed was
// found by eye, down a list where the two kinds alternate.
//
// OVER IS THE SERVER'S WORD (`deadlineState`), met or released. EVERYTHING ELSE IS NOT OVER — owed, broken, or of
// rules nobody wrote: an unknown obligation is never told free.
import type { Schemas } from "../../lib/contract-schemas";

type Download = Schemas["Download"];

/** The obligation filters, in the order the panel offers them: every torrent, those free to go, the others. */
export const OBLIGATION_FILTERS = ["", "done", "open"] as const;

/** One of them. */
export type ObligationFilter = (typeof OBLIGATION_FILTERS)[number];

/** The states in which nothing is owed any more. */
const OVER: ReadonlySet<Download["deadlineState"]> = new Set(["met", "released"]);

/** What the page filters by. */
export type TorrentFilters = { tracker: string; obligation: ObligationFilter };

/**
 * The filters in force.
 *
 * @param state The interface's state.
 * @returns Them; a value no pill offers is no filter.
 */
export function torrentFilters(state: Record<string, unknown>): TorrentFilters {
  const obligation = state.trackersObligation;
  return {
    tracker: typeof state.trackersFilter === "string" ? state.trackersFilter : "",
    obligation: OBLIGATION_FILTERS.find((one) => one === obligation) ?? "",
  };
}

/**
 * The entries the filters keep, in the client's order.
 *
 * @param entries Every entry.
 * @param filters What is asked for.
 * @returns Those kept.
 */
export function torrentsInView(entries: readonly Download[], { tracker, obligation }: TorrentFilters): Download[] {
  return entries.filter((entry) => (tracker === "" || entry.tracker === tracker)
    && (obligation === "" || OVER.has(entry.deadlineState) === (obligation === "done")));
}

/**
 * How much the entries weigh together. The copies of one torrent on several trackers share their files: one is counted.
 *
 * @param entries The entries.
 * @returns The bytes.
 */
export function weightOf(entries: readonly Download[]): number {
  const files = new Map(entries.map((entry) => [`${entry.name}:${entry.sizeBytes}`, entry.sizeBytes]));
  return [...files.values()].reduce((sum, bytes) => sum + bytes, 0);
}
