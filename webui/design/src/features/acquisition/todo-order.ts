// What « À traiter » shows, and in what order — ONE derivation, read by the tab,
// its filter pill's count and the filter panel's counts (§13).
//
// THE LIST IS FLAT (DECIDED 1 of maquette-blocked, the operator's word: « Liste à
// plat avec filtre. »): no section says what unblocks a card; its cause line
// does. The order by default is URGENCY — what needs his judgement, then the
// external blocks the engine lifts on its own, then the closures not yet seen —
// newest first inside each group. The filter keeps one cause; the sort may also
// order every card by its time alone.
import type { QueueCard } from "../../lib/engine-queue";
import type { TrackerOutage } from "../../lib/arrival-slots";
import { titleMatches } from "./title-search";

/** The filter's choices, in the order its panel offers them. */
export const TODO_FILTERS = ["all", "resolve", "plex", "step", "disks", "ratio", "unreachable", "closed"] as const;
export type TodoFilter = (typeof TODO_FILTERS)[number];

/** The sort's choices, in the order its panel offers them. */
export const TODO_SORTS = ["urgency", "newest", "oldest"] as const;
export type TodoSort = (typeof TODO_SORTS)[number];

/** A card's cause, as the filter names it. */
export type TodoCause = Exclude<TodoFilter, "all">;

// Which filter an external cause's token belongs to (maquette-blocked § 1.2).
const EXTERNAL_CAUSE: Record<string, TodoCause> = {
  insufficient_space: "disks",
  library_full: "disks",
  content_missing: "disks",
  ratio_below_threshold: "ratio",
  tracker_unreachable: "unreachable",
  provider_unreachable: "unreachable",
  plex_unreachable: "unreachable",
  client_unreachable: "unreachable",
};

// The urgency groups: his judgement, the engine's own lifts, the closures.
const JUDGEMENT = 0;
const EXTERNAL = 1;
const CLOSED = 2;
const GROUP: Record<TodoCause, number> = {
  resolve: JUDGEMENT, plex: JUDGEMENT, step: JUDGEMENT,
  disks: EXTERNAL, ratio: EXTERNAL, unreachable: EXTERNAL,
  closed: CLOSED,
};

/**
 * The rung a card is stopped on: blocked for his hand, or classified stopped
 * by the engine (`resumes` set).
 *
 * @param card The card.
 * @returns The rung, or undefined.
 */
function stoppedRung(card: QueueCard) {
  return (card.ladder ?? []).find((rung) => rung.state === "blocked" || rung.resumes != null);
}

/**
 * Why a card is in « À traiter », as the filter names it.
 *
 * THE ENGINE CLASSIFIES (BK1): an external block is one whose rung the engine
 * says resumes on its own; its token only says WHICH cause.
 *
 * @param card A card of « À traiter ».
 * @returns Its cause.
 */
export function causeOf(card: QueueCard): TodoCause {
  if (card.closure != null) return "closed";
  if (card.plexMatch !== undefined) return "plex";
  if (card.failedStep !== undefined) return "step";
  const rung = stoppedRung(card);
  if (rung?.resumes === "auto" && rung.reason !== undefined && EXTERNAL_CAUSE[rung.reason] !== undefined)
    return EXTERNAL_CAUSE[rung.reason];
  return "resolve";
}

/**
 * When a card stopped: its closure's time, else its rung's — epoch seconds.
 *
 * @param card The card.
 * @returns The time, or null when the answer carries none.
 */
export function stoppedAt(card: QueueCard): number | null {
  return card.closure?.at ?? stoppedRung(card)?.blockedSince ?? null;
}

/**
 * Newest first; a card with no time last, in the order it came.
 *
 * @param left One card's time.
 * @param right The other's.
 * @returns The comparison.
 */
function newestFirst(left: number | null, right: number | null): number {
  if (left === null || right === null) return (left === null ? 1 : 0) - (right === null ? 1 : 0);
  return right - left;
}

/**
 * The cards « À traiter » draws, filtered and ordered.
 *
 * @param cards Every card of the list (`todoCards`).
 * @param filter The filter in force.
 * @param sort The sort in force.
 * @param search What was typed in the filter zone; the cards whose title holds it are kept.
 * @returns The cards drawn, in their order.
 */
export function orderTodo(cards: QueueCard[], filter: TodoFilter, sort: TodoSort, search = ""): QueueCard[] {
  return orderTodoItems(cards, [], filter, sort, search).flatMap((item) => (item.card ? [item.card] : []));
}

/** One item « À traiter » draws: a medium's card, or a tracker's outage (ruling A of 2026-12-10). */
export type TodoItem = { card: QueueCard; outage?: undefined } | { card?: undefined; outage: TrackerOutage };

// AN OUTAGE IS AN EXTERNAL CAUSE THE ENGINE LIFTS ON ITS OWN: the filter « injoignable » keeps it.
const OUTAGE_CAUSE: TodoCause = "unreachable";

/**
 * An item's cause, as the filter names it.
 *
 * @param item The item.
 * @returns Its cause.
 */
function causeOfItem(item: TodoItem): TodoCause {
  return item.card ? causeOf(item.card) : OUTAGE_CAUSE;
}

/**
 * When an item stopped: a card's, else since when its tracker does not answer.
 *
 * @param item The item.
 * @returns The time, or null when the answer carries none.
 */
function stoppedAtItem(item: TodoItem): number | null {
  return item.card ? stoppedAt(item.card) : item.outage.since;
}

/**
 * Whether an item holds what was typed: a card by its title, an outage by its tracker's name.
 *
 * @param item The item.
 * @param search What was typed.
 * @returns True when it holds it.
 */
function itemMatches(item: TodoItem, search: string): boolean {
  return titleMatches(item.card ? item.card.title : item.outage.tracker, search);
}

/**
 * The items « À traiter » draws — its cards and its outages, ONE card per
 * tracker that does not answer — filtered and ordered as one list.
 *
 * @param cards Every card of the list (`todoCards`).
 * @param outages Every outage the queue serves (`outageCards`).
 * @param filter The filter in force.
 * @param sort The sort in force.
 * @param search What was typed in the filter zone.
 * @returns The items drawn, in their order.
 */
export function orderTodoItems(
  cards: QueueCard[], outages: TrackerOutage[], filter: TodoFilter, sort: TodoSort, search = "",
): TodoItem[] {
  const items: TodoItem[] = [...cards.map((card) => ({ card })), ...outages.map((outage) => ({ outage }))];
  const kept = items.filter((item) => (filter === "all" || causeOfItem(item) === filter) && itemMatches(item, search));
  const time = stoppedAtItem;
  if (sort === "newest") return kept.sort((left, right) => newestFirst(time(left), time(right)));
  if (sort === "oldest") return kept.sort((left, right) => {
    const [one, other] = [time(left), time(right)];
    if (one === null || other === null) return newestFirst(one, other);
    return one - other;
  });
  return kept.sort((left, right) => GROUP[causeOfItem(left)] - GROUP[causeOfItem(right)]
    || newestFirst(time(left), time(right)));
}

/**
 * How many cards each filter keeps.
 *
 * @param cards Every card of the list.
 * @param search What was typed in the filter zone: the pill says what the list shows, so each cause counts with it applied.
 * @param outages Every outage the queue serves: one card each, under « injoignable ».
 * @returns The count per filter, « all » included.
 */
export function todoCounts(cards: QueueCard[], search = "", outages: TrackerOutage[] = []): Record<TodoFilter, number> {
  const counts = Object.fromEntries(TODO_FILTERS.map((filter) => [filter, 0])) as Record<TodoFilter, number>;
  const items: TodoItem[] = [...cards.map((card) => ({ card })), ...outages.map((outage) => ({ outage }))];
  const found = items.filter((item) => itemMatches(item, search));
  counts.all = found.length;
  for (const item of found) counts[causeOfItem(item)] += 1;
  return counts;
}
