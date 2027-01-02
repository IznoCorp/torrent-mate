// What « À traiter » holds, and how many of it are the account's: ONE derivation for the tab's list, its badge, its
// filter's counts and the bar's badge (§13). Each composed it alone, and the filter's panel had forgotten whose card
// stands for a medium two accounts asked for.
import { longWaitCards, lostSeedCards, outageCards, todoCards } from "../../lib/arrival-slots";
import type { QueueCard } from "../../lib/engine-queue";
import type { AcquisitionQueue } from "../../lib/queue";
import { isOwn, type Rights } from "../../lib/rights";
import { offeredActs } from "./act-rights";
import type { CardAct } from "./card-markup";
import { outageCardAct, triggerHoldCardAct } from "./no-medium-cards";
import { filingAbandonCardAct } from "./filing-abandon";
import { todoActs } from "./todo-acts";
import { orderTodoItems, type TodoItem } from "./todo-order";
import { triggerHolds, type TriggerHold, type TriggerOff } from "./trigger-wait";

/** Everything the tab draws: each item is one card. */
export type TodoList = {
  /**
   * The media stopped, one card each: the reader's own where several accounts asked for one.
   */
  cards: QueueCard[];
  /** The trackers that do not answer (ruling A): only those the account may read are served. */
  outages: ReturnType<typeof outageCards>;
  /** The automatic trigger's hold (row 403). */
  holds: TriggerHold[];
  /** The torrents whose files are gone. */
  lost: ReturnType<typeof lostSeedCards>;
  /** The shows nothing has come of for two years, proposed to leave. */
  waits: ReturnType<typeof longWaitCards>;
};

/**
 * Lists what « À traiter » holds.
 *
 * @param queue The queue's answer.
 * @param rights The account's rights.
 * @param off Why the automatic trigger is off, null when it is on or not known.
 * @returns Its cards, by kind.
 */
export function todoList(queue: AcquisitionQueue, rights: Rights, off: TriggerOff | null): TodoList {
  return {
    cards: todoCards(queue, (card) => isOwn(card, rights)),
    outages: outageCards(queue),
    holds: triggerHolds(queue, off),
    lost: lostSeedCards(queue),
    waits: longWaitCards(queue),
  };
}

/**
 * Whether an act among several does something: a door that only shows the account a page is no act of its.
 *
 * @param acts The acts offered.
 * @returns True when one of them settles something.
 */
function settles(acts: readonly (CardAct | undefined)[]): boolean {
  return acts.some((act) => act !== undefined && act.reads !== true);
}

/**
 * Whether the account has something to do of an item: at least one act its card offers it, whoever asked for the
 * title (the operator, 2026-12-31: « la pastille devrait montrer les actions qu'elle peut faire »).
 *
 * READ OFF THE ACTS ITS PANEL LEADS WITH, never a second reading of the rights. Two items say their act elsewhere: a
 * block that lifts by itself keeps « Abandonner » in its journey, and the trigger the configuration turned off is
 * turned on there.
 *
 * @param item The item.
 * @param rights The account's rights.
 * @returns True when it may do something of it.
 */
export function asksOf(item: TodoItem, rights: Rights): boolean {
  if (item.outage) return settles([outageCardAct(item.outage, rights)]);
  // ITS PANEL IS ITS TORRENT'S, where it is removed.
  if (item.lost) return rights.holds("trackers.control");
  // KEPT OR LEFT, both are the follow's: served to whom may answer, and its rights lost ask nothing.
  if (item.wait) return rights.holds("acquisition.follow");
  if (item.hold) {
    return item.hold.reason === "configuration" ? rights.holds("configuration.write") : settles([triggerHoldCardAct(item.hold, rights)]);
  }
  const abandon = item.card.closure == null ? filingAbandonCardAct(item.card) : undefined;
  return settles([...todoActs(item.card, rights), ...(abandon === undefined ? [] : offeredActs([abandon], item.card, rights))]);
}

/**
 * Counts what « À traiter » asks of the account: what its first view (« Pour vous ») draws. A card it only reads is
 * drawn under « Tout » and counted by none.
 *
 * @param queue The queue's answer.
 * @param rights The account's rights.
 * @param off Why the automatic trigger is off.
 * @returns How many.
 */
export function todoCount(queue: AcquisitionQueue, rights: Rights, off: TriggerOff | null): number {
  const { cards, outages, holds, lost, waits } = todoList(queue, rights, off);
  return orderTodoItems(cards, outages, "yours", "urgency", "", holds, lost,
    (item) => asksOf(item, rights), waits).length;
}
