// What « En cours » shows, and in what order — ONE derivation, read by the tab,
// its filter pill's count and the filter panel's counts (§13).
//
// THE SAME ZONE AS « SUIVIS » (the operator: the filter and sort zone is on every
// tab). What an acquisition on its way can be told apart by is its kind and how
// far it has gone, so the filter keeps the series or the films and the sort
// orders the queue as the engine serves it, by progress, or by title.
import type { QueueCard } from "../../lib/engine-queue";
import { letterMarks, NO_MARKS, type ScrollMarks } from "../../lib/scroll-marks";
import { compareTitles } from "../../lib/title-order";
import { saysSomething, searched } from "../../lib/title-search";

/** The filter's choices, in the order its panel offers them. */
export const NOW_FILTERS = ["all", "series", "movies"] as const;
export type NowFilter = (typeof NOW_FILTERS)[number];

/** The sort's choices, in the order its panel offers them. */
export const NOW_SORTS = ["queue", "progress", "az", "za"] as const;
export type NowSort = (typeof NOW_SORTS)[number];

/**
 * Whether a card is kept by a filter.
 *
 * @param card The card.
 * @param filter The filter in force.
 * @returns True when the card is shown.
 */
function kept(card: QueueCard, filter: NowFilter): boolean {
  if (filter === "series") return card.kind !== "movie";
  if (filter === "movies") return card.kind === "movie";
  return true;
}

/**
 * How far a card has gone: the rungs of its ladder it has passed — the list the
 * queue serves and the card draws. A card with no ladder has passed none: the
 * card carries no strip (K4b-G2).
 *
 * @param card The card.
 * @returns The count of rungs done.
 */
function progressOf(card: QueueCard): number {
  return (card.ladder ?? []).filter((rung) => rung.state === "done").length;
}

/**
 * The place of a card in the queue's own order: when it was asked, one added by hand after them.
 *
 * NOT THE LIST THAT HOLDS IT: a download that arrives leaves the queue's rows for the arrivals, and its card jumped
 * under the others at the moment a finger came down on it.
 *
 * @param card The card.
 * @returns Its rank; the same for two cards nobody asked, which keep the order they are served in.
 */
function askedRank(card: QueueCard): number {
  const asked = Number(card.acquisitionId ?? NaN);
  return Number.isNaN(asked) ? Number.MAX_SAFE_INTEGER : asked;
}

const byTitle = (left: QueueCard, right: QueueCard) => compareTitles(left.title, right.title);

/**
 * The cards a filter and the search keep: the best answers to the search first, then in the order a sort asks.
 *
 * @param cards The cards on their way, in the order the queue serves them.
 * @param filter The filter in force.
 * @param sort The sort in force.
 * @param search What was typed in the zone.
 * @returns A new array: the cards kept, ordered.
 */
export function orderNow(cards: readonly QueueCard[], filter: NowFilter, sort: NowSort, search: string): QueueCard[] {
  const found = cards.filter((card) => kept(card, filter));
  if (sort === "queue") found.sort((left, right) => askedRank(left) - askedRank(right));
  if (sort === "progress") found.sort((left, right) => progressOf(right) - progressOf(left) || byTitle(left, right));
  if (sort === "az") found.sort(byTitle);
  if (sort === "za") found.sort((left, right) => byTitle(right, left));
  return searched(found, (card) => [card.title], search);
}

/**
 * How many cards each filter keeps, the search applied — the pill says what the
 * list shows, so each choice of its panel counts what the list would show.
 *
 * @param cards The cards on their way.
 * @param search What was typed in the zone.
 * @returns One count per filter.
 */
export function nowCounts(cards: readonly QueueCard[], search: string): Record<NowFilter, number> {
  const counts = { all: 0, series: 0, movies: 0 } as Record<NowFilter, number>;
  for (const filter of NOW_FILTERS) counts[filter] = orderNow(cards, filter, "queue", search).length;
  return counts;
}

/**
 * Where each letter starts in the cards as a sort orders them.
 *
 * @param ordered The cards, in the order drawn.
 * @param sort The sort in force.
 * @param search The search typed, or empty.
 * @returns The letters for a title; none for the queue's own order, the progress, or under a search.
 */
export function nowMarks(ordered: readonly QueueCard[], sort: NowSort, search = ""): ScrollMarks {
  return !saysSomething(search) && (sort === "az" || sort === "za") ? letterMarks(ordered.map((card) => card.title)) : NO_MARKS;
}
