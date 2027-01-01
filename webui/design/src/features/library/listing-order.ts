// THE ORDER OF THE LISTING ON SCREEN, for what acts on a stretch of it: a range of ticks follows the rows as the reader
// sees them, those the window does not draw included.
import { keyOf, type Row } from "./library-rows";

/** A listing: how many rows it has, and each of them, or nothing for one not read yet. */
type Listing = { count: number; rowAt: (rank: number) => Row | undefined };

let drawn: Listing = { count: 0, rowAt: () => undefined };

/**
 * Says what the listing on screen is.
 *
 * @param listing Its length and its rows.
 */
export function publishListing(listing: Listing): void {
  drawn = listing;
}

/**
 * The rows from one medium to another, both included, whichever comes first.
 *
 * @param from One medium's key.
 * @param to The other's.
 * @returns The rows; « unread » where one of them is not read yet; null where the listing does not show both.
 */
export function rowsBetween(from: string, to: string): Row[] | "unread" | null {
  let [first, last] = [-1, -1];
  for (let rank = 0; rank < drawn.count && (first < 0 || last < 0); rank += 1) {
    const row = drawn.rowAt(rank);
    const key = row === undefined ? undefined : keyOf(row);
    if (first < 0 && key === from) first = rank;
    if (last < 0 && key === to) last = rank;
  }
  if (first < 0 || last < 0) return null;
  const rows: Row[] = [];
  for (let rank = Math.min(first, last); rank <= Math.max(first, last); rank += 1) {
    const row = drawn.rowAt(rank);
    if (row === undefined) return "unread";
    rows.push(row);
  }
  return rows;
}
