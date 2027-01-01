// What « Suivis » shows, and in what order — ONE derivation, read by the tab,
// its filter pill's count and the filter panel's counts (§13).
//
// THE ONE PILL OF EVERY LIST (DECIDED 1 of maquette-blocked, § 1.9): the filter
// keeps the series or the films; the sort orders them five ways, by the
// operator's round 3 q1 = C — « Urgence » (today's one fixed order: a follow
// just made, then the status's urgency, then the title), « A → Z », « Z → A »,
// « Suivi récemment » (the follow's creation, `addedAt`), « Prochaine sortie »
// (the next release, `nextAirDate`, a follow with none last). The two dates are
// BK8: the maquette carries them in its follows seed.
import { URGENCY } from "./follow-vocabulary";
import { TO_HANDLE } from "./follow-stop";
import { letterMarks, monthMarks, NO_MARKS, type ScrollMarks } from "../../lib/scroll-marks";
import { compareTitles } from "../../lib/title-order";
import { saysSomething, searched } from "../../lib/title-search";
import type { Follow } from "./types";

/** The filter's choices, in the order its panel offers them. */
export const FOLLOW_FILTERS = ["tout", "series", "movies"] as const; // french-ok: « tout » is the pill's id, a data value the markup and the rules carry
export type FollowFilter = (typeof FOLLOW_FILTERS)[number];

/** The sort's choices, in the order its panel offers them. */
export const FOLLOW_SORTS = ["urgency", "az", "za", "added", "nextRelease"] as const;
export type FollowSort = (typeof FOLLOW_SORTS)[number];

// A status the table does not name sorts after every one it does.
const UNKNOWN_URGENCY =Object.keys(URGENCY).length;

/**
 * Whether a follow is kept by a filter.
 *
 * @param follow The follow.
 * @param filter The filter in force.
 * @returns True when the follow is shown.
 */
export function followKept(follow: Follow, filter: FollowFilter): boolean {
  if (filter === "series") return follow.kind !== "movie";
  if (filter === "movies") return follow.kind === "movie";
  return true;
}

/**
 * How many follows each filter keeps.
 *
 * @param follows The follows the list counts — the paused ones left out by the caller.
 * @returns One count per filter.
 */
export function followCounts(follows: readonly Follow[]): Record<FollowFilter, number> {
  const counts = { tout: 0, series: 0, movies: 0 } as Record<FollowFilter, number>;
  for (const filter of FOLLOW_FILTERS) counts[filter] = follows.filter((follow) => followKept(follow, filter)).length;
  return counts;
}

/**
 * The follows the list looks among: the active ones (a paused follow waits,
 * folded at the end, outside the list and its counts) the search typed in the
 * filter zone finds, by the one rule of every list (`lib/title-search.ts`).
 *
 * ONE BASIS FOR THE PILL AND ITS PANEL (the orchestrator's ruling on the lot's
 * open point 4): the pill says what the list shows, the search applied
 * (§ 1.1 bis: « the number of cards it shows »), so each choice of its panel
 * counts what the list would show once chosen — with the same search.
 *
 * @param follows Every follow, as read.
 * @param search The search typed, or empty.
 * @returns The follows looked among.
 */
export function followsInView(follows: readonly Follow[], search: string): Follow[] {
  return searched(follows.filter((follow) => follow.status !== "disabled"), (follow) => [follow.title], search);
}

/**
 * The paused follows the fold under the list holds, looked among with the same search: the pill's filter and sort
 * apply to them next, so the fold's figure is of what is asked for.
 *
 * @param follows Every follow, as read.
 * @param search The search typed, or empty.
 * @returns The paused follows looked among.
 */
export function pausedInView(follows: readonly Follow[], search: string): Follow[] {
  return searched(follows.filter((follow) => follow.status === "disabled"), (follow) => [follow.title], search);
}

/**
 * Compares two titles as a French shelf files them, their article aside.
 *
 * @param left One follow.
 * @param right The other.
 * @returns The comparison.
 */
function byTitle(left: Follow, right: Follow): number {
  return compareTitles(left.title, right.title);
}

/** How urgent a follow is: one that waits for a person comes before every status. */
function urgencyOf(follow: Follow): number {
  return follow.stop === TO_HANDLE ? -1 : URGENCY[follow.status] ?? UNKNOWN_URGENCY;
}

/**
 * The urgency order, today's one fixed order: a follow just made first, then
 * the status's urgency, then the title.
 *
 * @param left One follow.
 * @param right The other.
 * @returns The comparison.
 */
function byUrgency(left: Follow, right: Follow): number {
  return (left.fresh ? 0 : 1) - (right.fresh ? 0 : 1)
    || urgencyOf(left) - urgencyOf(right)
    || byTitle(left, right);
}

/**
 * The next release first, a follow with none last; the title between equals.
 *
 * @param left One follow.
 * @param right The other.
 * @returns The comparison.
 */
function byNextRelease(left: Follow, right: Follow): number {
  const [one, other] = [left.nextAirDate, right.nextAirDate];
  if (one === other) return byTitle(left, right);
  if (one === null) return 1;
  if (other === null) return -1;
  // ISO `YYYY-MM-DD`: the text's order is the calendar's.
  return one < other ? -1 : 1;
}

const COMPARE: Record<FollowSort, (left: Follow, right: Follow) => number> = {
  urgency: byUrgency,
  az: byTitle,
  za: (left, right) => byTitle(right, left),
  // The newest follow first; the title between two made at the same second.
  added: (left, right) => right.addedAt - left.addedAt || byTitle(left, right),
  nextRelease: byNextRelease,
};

/**
 * The follows a filter and the search keep: the best answers to the search first, then in the order a sort asks.
 *
 * @param follows The follows.
 * @param filter The filter in force.
 * @param sort The sort in force.
 * @param search The search typed, or empty.
 * @returns A new array: the follows kept, ordered.
 */
export function orderFollows(follows: readonly Follow[], filter: FollowFilter, sort: FollowSort, search = ""): Follow[] {
  return searched(
    follows.filter((follow) => followKept(follow, filter)).sort(COMPARE[sort]), (follow) => [follow.title], search,
  );
}

/**
 * Where each landmark starts in the follows as a sort orders them.
 *
 * @param ordered The follows, in the order drawn.
 * @param sort The sort in force.
 * @param search The search typed, or empty.
 * @returns Letters for a title, months for a date; none for « Urgence », whose groups have no such landmark, nor
 *     under a search, whose best answers come first.
 */
export function followMarks(ordered: readonly Follow[], sort: FollowSort, search = ""): ScrollMarks {
  if (saysSomething(search)) return NO_MARKS;
  if (sort === "az" || sort === "za") return letterMarks(ordered.map((follow) => follow.title));
  if (sort === "added") return monthMarks(ordered.map((follow) => follow.addedAt || null));
  if (sort === "nextRelease") return monthMarks(ordered.map((follow) => follow.nextAirDate));
  return NO_MARKS;
}
