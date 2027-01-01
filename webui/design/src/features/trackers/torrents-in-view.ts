// Which torrents the « Torrents » tab shows — ONE derivation for the list, its two pills and the panels they raise.
//
// TWO FILTERS THAT ADD UP: the tracker an entry runs on, and whether its obligation is over. What may be removed was
// found by eye, down a list where the two kinds alternate.
//
// OVER IS THE SERVER'S WORD (`deadlineState`), met, released or nothing owed (a cross-seed). EVERYTHING ELSE IS NOT OVER — owed, broken, or of
// rules nobody wrote: an unknown obligation is never told free.
import type { Schemas } from "../../lib/contract-schemas";

type Download = Schemas["Download"];

/** The obligation filters, in the order the panel offers them: every torrent, those free to go, the others. */
export const OBLIGATION_FILTERS = ["", "done", "open"] as const;

/** One of them. */
export type ObligationFilter = (typeof OBLIGATION_FILTERS)[number];

/** The states in which nothing is owed any more. */
const OVER: ReadonlySet<Download["deadlineState"]> = new Set(["met", "released", "nothingOwed"]);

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
 * The entries the filters keep, in the client's order. A RATIO TORRENT IS NEVER AMONG THEM: RWK's own tab lists it.
 *
 * @param entries Every entry.
 * @param filters What is asked for.
 * @returns Those kept.
 */
export function torrentsInView(entries: readonly Download[], { tracker, obligation }: TorrentFilters): Download[] {
  return entries.filter((entry) => entry.provenance !== "ratio"
    && (tracker === "" || entry.tracker === tracker)
    && (obligation === "" || OVER.has(entry.deadlineState) === (obligation === "done")));
}

/**
 * The torrents RWK keeps for the ratio alone, in the client's order.
 *
 * @param entries Every entry.
 * @returns Its own.
 */
export function ratioTorrents(entries: readonly Download[]): Download[] {
  return entries.filter((entry) => entry.provenance === "ratio");
}

/**
 * How much the entries weigh together: what they take, never what may go (`roomOf`). The copies of one torrent on several trackers share their files: one is counted.
 *
 * @param entries The entries.
 * @returns The bytes.
 */
export function weightOf(entries: readonly Download[]): number {
  const files = new Map(entries.map((entry) => [`${entry.name}:${entry.sizeBytes}`, entry.sizeBytes]));
  return [...files.values()].reduce((sum, bytes) => sum + bytes, 0);
}

/**
 * The room that removing entries whose obligation is over gives back. FILES A COPY STILL OWES GIVE NONE: the torrents of
 * one name are one folder on the disk, and removing it for the tracker that is over would break the other's obligation.
 *
 * @param over The entries in view, their own obligation over.
 * @param all Every entry of the client, whatever the filters hide.
 * @returns The bytes, and how many of the entries are held back by a copy elsewhere.
 */
export function roomOf(over: readonly Download[], all: readonly Download[]): { bytes: number; owedElsewhere: number } {
  const owed = new Set(all.filter((entry) => !OVER.has(entry.deadlineState)).map((entry) => entry.name));
  const free = over.filter((entry) => !owed.has(entry.name));
  return { bytes: weightOf(free), owedElsewhere: over.length - free.length };
}
