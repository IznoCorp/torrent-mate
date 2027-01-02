// What « À traiter » shows, and in what order — ONE derivation, read by the tab,
// its filter pill's count and the filter panel's counts (§13).
//
// THE LIST IS FLAT (DECIDED 1 of maquette-blocked, the operator's word: « Liste à
// plat avec filtre. »): no section says what unblocks a card; its cause line
// does. IT OPENS ON WHAT THE ACCOUNT CAN DO (the operator, 2026-12-31), the cards the badge
// counts; « Tout » adds those it only reads. The order by default is URGENCY — what needs his judgement, then the
// external blocks the engine lifts on its own, then the closures not yet seen —
// newest first inside each group. The filter keeps one cause; the sort may also
// order every card by its time alone.
import type { QueueCard } from "../../lib/engine-queue";
import { leftByTheTriage, type LongWait, type LostSeed, type TrackerOutage } from "../../lib/arrival-slots";
import { epochOfDay } from "../../lib/clock";
import type { TriggerHold } from "./trigger-wait";
import { monthMarks, NO_MARKS, type ScrollMarks } from "../../lib/scroll-marks";
import { saysSomething, searched } from "../../lib/title-search";

/** The filter's choices, in the order its panel offers them. */
export const TODO_FILTERS = ["yours", "all", "resolve", "plex", "step", "disks", "ratio", "unreachable", "closed"] as const;
export type TodoFilter = (typeof TODO_FILTERS)[number];

/** The sort's choices, in the order its panel offers them. */
export const TODO_SORTS = ["urgency", "newest", "oldest"] as const;
export type TodoSort = (typeof TODO_SORTS)[number];

/** A card's cause, as the filter names it. */
export type TodoCause = Exclude<TodoFilter, "yours" | "all">;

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

// The urgency groups: his judgement, the engine's own lifts, the closures, then the shows proposed to leave, which
// stop nothing.
const JUDGEMENT = 0;
const EXTERNAL = 1;
const CLOSED = 2;
const PROPOSED = 3;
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
export function stoppedRung(card: QueueCard) {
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
  // A DOWNLOAD COMPLETE THE TRIAGE LEAVES ALONE is read as a journey the triage closed is (row 866): no folder
  // stands behind it, so « Résoudre » would open an identity pick over nothing. Its words say what lifts it.
  if (leftByTheTriage(card)) return "closed";
  if (card.plexMatch !== undefined) return "plex";
  if (card.failedStep !== undefined) return "step";
  const rung = stoppedRung(card);
  // A STEP ERROR AT THE PLEX CHECK serves no `failedStep` (the check is no pipeline step), yet its rung
  // says `step_error`: only a relaunch or an abandon lifts it, never an identification.
  if (rung?.reason === "step_error") return "step";
  if (rung?.resumes === "auto" && rung.reason !== undefined && EXTERNAL_CAUSE[rung.reason] !== undefined)
    return EXTERNAL_CAUSE[rung.reason];
  return "resolve";
}

/**
 * Whether the card's door is the quality profile screen: a block of an acquisition whose search found releases and
 * whose profile rejected them all (`allFiltered`), with NO staged folder and NO tunnel behind it. Resolving a folder's
 * identity answers nothing there, so « Résoudre → » would open an arbitration with no folder in it, and the releases
 * screen lists none for it (the server stores no rejected candidate), so a door to it would promise what it cannot
 * show: the profile is what the operator can change (row 615, the auditor's order of 2026-12-22). Any other block with
 * no folder (a broken tracker key, a failed grab) keeps its own door: the profile lifts none of them.
 * Where the profile refused nothing (every release another medium, already tried…), `todoActs` offers no door to it.
 *
 * @param card A card of « À traiter ».
 * @returns True when the card's door is the quality profile screen.
 */
export function opensProfile(card: QueueCard): boolean {
  return card.allFiltered === true && causeOf(card) === "resolve" && card.mediaId == null && card.journeyId == null;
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

/**
 * One item « À traiter » draws: a medium's card, a tracker's outage (ruling A of 2026-12-10), the
 * automatic trigger's hold (row 403), a torrent whose files left the disk while it was owed, or a show nothing has
 * come of for two years.
 */
export type TodoItem =
  | { card: QueueCard; outage?: undefined; hold?: undefined; lost?: undefined; wait?: undefined }
  | { card?: undefined; outage: TrackerOutage; hold?: undefined; lost?: undefined; wait?: undefined }
  | { card?: undefined; outage?: undefined; hold: TriggerHold; lost?: undefined; wait?: undefined }
  | { card?: undefined; outage?: undefined; hold?: undefined; lost: LostSeed; wait?: undefined }
  | { card?: undefined; outage?: undefined; hold?: undefined; lost?: undefined; wait: LongWait };

/** Whether the account has something to do of an item (`asksOf`); every item, where nobody's rights are read. */
export type IsYours = (item: TodoItem) => boolean;

// AN OUTAGE IS AN EXTERNAL CAUSE THE ENGINE LIFTS ON ITS OWN: the filter « injoignable » keeps it.
const OUTAGE_CAUSE: TodoCause = "unreachable";
// THE TRIGGER'S HOLD IS AN EXTERNAL CAUSE: its downloads leave on their own once it is back on. No filter
// names it yet — « Tout » keeps it, and its group is the external causes'.
// A LOST SEED LIFTS ON NO WAIT: its files come back, or its torrent goes, by his hand. No filter names it
// either, and it stands with what needs his judgement. A SHOW PROPOSED TO LEAVE comes last: nothing waits
// on the answer, and no filter names it.

/**
 * An item's cause, as the filter names it.
 *
 * @param item The item.
 * @returns Its cause, or undefined for the trigger's hold, a lost seed and a show proposed to leave, which no
 *     filter names.
 */
function causeOfItem(item: TodoItem): TodoCause | undefined {
  if (item.card) return causeOf(item.card);
  return item.outage ? OUTAGE_CAUSE : undefined;
}

/**
 * An item's urgency group: its cause's, the external causes' for the trigger's hold, his judgement's for a
 * lost seed, the last for a show proposed to leave.
 *
 * @param item The item.
 * @returns The group.
 */
function groupOf(item: TodoItem): number {
  if (item.wait) return PROPOSED;
  if (item.lost) return JUDGEMENT;
  const cause = causeOfItem(item);
  return cause === undefined ? EXTERNAL : GROUP[cause];
}

/**
 * When an item stopped: a card's, an outage's since when its tracker does not answer, a lost seed's since when
 * its obligation is broken, a show proposed to leave at its last aired episode; the hold carries no time.
 *
 * @param item The item.
 * @returns The time, or null when the answer carries none.
 */
function stoppedAtItem(item: TodoItem): number | null {
  if (item.card) return stoppedAt(item.card);
  if (item.wait) return epochOfDay(item.wait.lastAired);
  return item.lost?.since ?? item.outage?.since ?? null;
}

/**
 * What an item is searched by: a card, a lost seed or a show by its title, an outage by its tracker's name; the hold names no
 * title, and is kept only while nothing is typed.
 *
 * @param item The item.
 * @returns The one text.
 */
function namesOf(item: TodoItem): [string | undefined] {
  return [item.card?.title ?? item.lost?.title ?? item.wait?.title ?? item.outage?.tracker];
}

/**
 * Every item of the list, before any filter: the cards, the outages, the trigger's hold, the lost seeds, the
 * shows proposed to leave.
 *
 * @param cards Every card of the list.
 * @param outages Every outage the queue serves.
 * @param holds The trigger's hold, if any.
 * @param lost The torrents whose files are gone.
 * @param waits The shows proposed to leave.
 * @returns The items, in that order.
 */
function itemsOf(
  cards: QueueCard[], outages: TrackerOutage[], holds: TriggerHold[], lost: LostSeed[], waits: LongWait[],
): TodoItem[] {
  return [
    ...cards.map((card) => ({ card })), ...outages.map((outage) => ({ outage })), ...holds.map((hold) => ({ hold })),
    ...lost.map((one) => ({ lost: one })), ...waits.map((wait) => ({ wait })),
  ];
}

/**
 * The items « À traiter » draws — its cards and its outages, ONE card per
 * tracker that does not answer — filtered and ordered as one list, the best answers to a search first.
 *
 * @param cards Every card of the list (`todoCards`).
 * @param outages Every outage the queue serves (`outageCards`).
 * @param filter The filter in force.
 * @param sort The sort in force.
 * @param search What was typed in the filter zone.
 * @param holds The automatic trigger's hold, when it is off and holds downloads (`triggerHolds`).
 * @param lost The torrents whose files left the disk while they were owed (`lostSeedCards`).
 * @param isYours Whether the account has something to do of an item: what « Pour vous » keeps.
 * @param waits The shows proposed to leave (`longWaitCards`).
 * @returns The items drawn, in their order.
 */
export function orderTodoItems(
  cards: QueueCard[], outages: TrackerOutage[], filter: TodoFilter, sort: TodoSort, search = "",
  holds: TriggerHold[] = [], lost: LostSeed[] = [], isYours: IsYours = () => true, waits: LongWait[] = [],
): TodoItem[] {
  const items = itemsOf(cards, outages, holds, lost, waits);
  const kept = items.filter((item) => filter === "all" || (filter === "yours" ? isYours(item) : causeOfItem(item) === filter));
  const time = stoppedAtItem;
  if (sort === "newest") kept.sort((left, right) => newestFirst(time(left), time(right)));
  else if (sort === "oldest") kept.sort((left, right) => {
    const [one, other] = [time(left), time(right)];
    if (one === null || other === null) return newestFirst(one, other);
    return one - other;
  });
  else kept.sort((left, right) => groupOf(left) - groupOf(right) || newestFirst(time(left), time(right)));
  return searched(kept, namesOf, search);
}

/**
 * How many cards each filter keeps.
 *
 * @param cards Every card of the list.
 * @param search What was typed in the filter zone: the pill says what the list shows, so each cause counts with it applied.
 * @param outages Every outage the queue serves: one card each, under « injoignable ».
 * @param holds The automatic trigger's hold: one card, counted in « all » alone.
 * @param lost The torrents whose files are gone: one card each, counted in « all » alone.
 * @param isYours Whether the account has something to do of an item: what « yours » counts.
 * @param waits The shows proposed to leave: one card each, counted in « all » and « yours » alone.
 * @returns The count per filter, « all » included.
 */
export function todoCounts(
  cards: QueueCard[], search = "", outages: TrackerOutage[] = [], holds: TriggerHold[] = [],
  lost: LostSeed[] = [], isYours: IsYours = () => true, waits: LongWait[] = [],
): Record<TodoFilter, number> {
  const counts = Object.fromEntries(TODO_FILTERS.map((filter) => [filter, 0])) as Record<TodoFilter, number>;
  const items = itemsOf(cards, outages, holds, lost, waits);
  const found = searched(items, namesOf, search);
  counts.all = found.length;
  counts.yours = found.filter(isYours).length;
  for (const item of found) {
    const cause = causeOfItem(item);
    if (cause !== undefined) counts[cause] += 1;
  }
  return counts;
}

/**
 * Where each month starts in the items as a sort orders them.
 *
 * @param ordered The items, in the order drawn.
 * @param sort The sort in force.
 * @param search The search typed, or empty.
 * @returns The months an item stopped in; none for « Urgence », ordered by cause, nor under a search.
 */
export function todoMarks(ordered: readonly TodoItem[], sort: TodoSort, search = ""): ScrollMarks {
  return sort === "urgency" || saysSomething(search) ? NO_MARKS : monthMarks(ordered.map(stoppedAtItem));
}
