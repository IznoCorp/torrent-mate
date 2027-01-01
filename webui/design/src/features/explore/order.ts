// THE ONE ORDER OF A LIST: films and shows together, and what may already be drawn while pages are still to come.
//
// THE SERVER ANSWERS ONE KIND AT A TIME, newest first. Two such lists are one by date, as far as both are known: a title
// older than the last one read of a list with more to come would move down when that list goes on, so it waits.
import { compareTitles } from "../../lib/title-order";
import type { ExploreTitle } from "./types";

/** The orders a reader may choose; none chosen is the newest first. */
export const SORTS = ["newest", "oldest", "title"] as const;
/** One of them, the opening one left out. */
export type Sort = Exclude<(typeof SORTS)[number], "newest">;

/**
 * The words of an order.
 *
 * @param sort The order, or none for the opening one.
 * @param ahead Whether the list is of titles to come.
 * @returns Their key, under the exploration pages'.
 */
export const sortWord = (sort: (typeof SORTS)[number] | undefined, ahead = false): string =>
  (ahead && (sort ?? "newest") === "newest" ? "sort.soonest" : `sort.${sort ?? "newest"}`);

/** One kind's titles as read so far, newest first, and whether there are more. */
export type PartRead = { titles: readonly ExploreTitle[]; more: boolean };

const dateOf = (title: ExploreTitle): string => title.releaseDate ?? (title.year === null ? "" : `${title.year}-01-01`);
/** Before every date: nothing of an unread list is known. */
const NOTHING_READ = "9999";

/**
 * How far down a part is known: the date of the last title read of it, or nothing when it is read whole.
 *
 * @param part The part.
 * @returns The date, or null.
 */
export function knownTo(part: PartRead): string | null {
  if (!part.more) return null;
  const last = part.titles.at(-1);
  return last === undefined ? NOTHING_READ : dateOf(last);
}

/**
 * Films and shows as one list, newest first, as far as its order is settled.
 *
 * @param parts Each kind's titles.
 * @returns The titles.
 */
export function together(parts: readonly PartRead[]): ExploreTitle[] {
  const ends = parts.map(knownTo);
  return parts
    .flatMap((part, place) => part.titles.filter((title) =>
      ends.every((end, other) => end === null || other === place || dateOf(title) > end)))
    .sort((one, other) => dateOf(other).localeCompare(dateOf(one)));
}

/**
 * A list in the order chosen.
 *
 * @param titles The titles, newest first.
 * @param sort The order, or none for the newest first.
 * @returns A new array.
 */
export function inOrder(titles: readonly ExploreTitle[], sort: Sort | undefined): ExploreTitle[] {
  if (sort === "oldest") return [...titles].sort((one, other) => dateOf(one).localeCompare(dateOf(other)));
  if (sort === "title") return [...titles].sort((one, other) => compareTitles(one.title, other.title));
  return [...titles];
}

/**
 * Titles to come: the nearest first, the undated last.
 *
 * @param titles The titles.
 * @returns A new array.
 */
export function nearestFirst(titles: readonly ExploreTitle[]): ExploreTitle[] {
  const when = (title: ExploreTitle) => title.releaseDate ?? NOTHING_READ;
  return [...titles].sort((one, other) => when(one).localeCompare(when(other)) || compareTitles(one.title, other.title));
}
