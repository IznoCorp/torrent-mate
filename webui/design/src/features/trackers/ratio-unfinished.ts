// RWK's torrents that have not finished arriving, and what they owe.
//
// ONE WITH A SINGLE SOURCE THAT LEFT MAY NEVER FINISH, and takes its place under the ceiling until a person removes it:
// nothing is removed by itself. IT OWES NOTHING, whatever its deadline says: the trackers RWK takes from count the
// seeding of a completed download alone (`acquire/obligations.py`, `owed_now`).
import type { Download } from "./queries";

/**
 * Whether a torrent has not finished arriving.
 *
 * @param entry The torrent.
 * @returns It, read from what arrived and never from its deadline, which speaks of a completed one.
 */
export function isUnfinished(entry: Pick<Download, "progress">): boolean {
  return entry.progress < 1;
}

/**
 * Whether nothing is owed on a torrent of RWK's.
 *
 * @param entry The torrent.
 * @returns True once its obligation is met or released, for a cross-seed, and for one that never finished arriving.
 */
export function owesNothing(entry: Pick<Download, "progress" | "deadlineState">): boolean {
  return isUnfinished(entry) || entry.deadlineState === "met" || entry.deadlineState === "released"
    || entry.deadlineState === "nothingOwed";
}

/**
 * Whether a torrent is one of RWK's that has not finished arriving: its card and its panel then say no debt.
 *
 * @param entry Any entry of the client.
 * @returns True for it alone.
 */
export function isRatioUnfinished(entry: Pick<Download, "progress" | "provenance">): boolean {
  return entry.provenance === "ratio" && isUnfinished(entry);
}

/**
 * The torrents that have not finished arriving, the oldest first: the likeliest never to.
 *
 * @param entries RWK's torrents.
 * @returns They; one whose date of adding is unknown comes last.
 */
export function unfinished(entries: readonly Download[]): Download[] {
  return entries.filter(isUnfinished)
    .sort((one, other) => (one.addedAt ?? Number.MAX_SAFE_INTEGER) - (other.addedAt ?? Number.MAX_SAFE_INTEGER));
}
