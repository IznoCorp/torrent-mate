// What « À traiter » holds, and how many of it are the account's: ONE derivation for the tab's list, its badge, its
// filter's counts and the bar's badge (§13). Each composed it alone, and the filter's panel had forgotten whose card
// stands for a medium two accounts asked for.
import { lostSeedCards, outageCards, standsFor, todoCards } from "../../lib/arrival-slots";
import type { QueueCard } from "../../lib/engine-queue";
import type { AcquisitionQueue } from "../../lib/queue";
import { isOwn, type Rights } from "../../lib/rights";
import { offeredFeet } from "./act-rights";
import { lostSeedFoot, outageFoot, triggerHoldFoot, type MediumCardFoot } from "./card-markup";
import { filingAbandonFoot } from "./filing-abandon";
import { todoFeet } from "./todo-feet";
import { orderTodoItems, type TodoItem } from "./todo-order";
import { triggerHolds, type TriggerHold, type TriggerOff } from "./trigger-wait";

/** Everything the tab draws: each item is one card. */
export type TodoList = {
  /**
   * The media stopped, one card each: the reader's own where several accounts asked for one. One that stands for
   * several journeys of its folder names them all (`standsFor`).
   */
  cards: (QueueCard & { standsFor?: string })[];
  /** The trackers that do not answer (ruling A): only those the account may read are served. */
  outages: ReturnType<typeof outageCards>;
  /** The automatic trigger's hold (row 403). */
  holds: TriggerHold[];
  /** The torrents whose files are gone. */
  lost: ReturnType<typeof lostSeedCards>;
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
    cards: todoCards(queue, (card) => isOwn(card, rights)).map((card) => {
      const named = standsFor(queue, card);
      return named === undefined ? card : { ...card, standsFor: named };
    }),
    outages: outageCards(queue),
    holds: triggerHolds(queue, off),
    lost: lostSeedCards(queue),
  };
}

/**
 * Whether a foot, or one of several, does something: a door that only shows the account a page is no act of its.
 *
 * @param feet The feet offered.
 * @returns True when one of them settles something.
 */
function acts(feet: MediumCardFoot | MediumCardFoot[] | undefined): boolean {
  return [feet ?? []].flat().some((foot) => foot.reads !== true);
}

/**
 * Whether the account has something to do of an item: at least one act its card offers it, whoever asked for the
 * title (the operator, 2026-12-31: « la pastille devrait montrer les actions qu'elle peut faire »).
 *
 * READ OFF THE FEET THE TAB DRAWS, never a second reading of the rights. Two items say their act elsewhere than on
 * a foot: a block that lifts by itself keeps « Abandonner » in its journey, and the trigger the configuration turned
 * off is turned on there.
 *
 * @param item The item.
 * @param rights The account's rights.
 * @returns True when it may do something of it.
 */
export function asksOf(item: TodoItem, rights: Rights): boolean {
  if (item.outage) return acts(outageFoot(item.outage, rights));
  if (item.lost) return acts(lostSeedFoot(item.lost, rights));
  if (item.hold) {
    return item.hold.reason === "configuration" ? rights.holds("configuration.write") : acts(triggerHoldFoot(item.hold, rights));
  }
  const abandon = item.card.closure == null ? filingAbandonFoot(item.card) : undefined;
  return acts(todoFeet(item.card, rights)) || (abandon !== undefined && acts(offeredFeet(abandon, item.card, rights)));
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
  const { cards, outages, holds, lost } = todoList(queue, rights, off);
  return orderTodoItems(cards, outages, "yours", "urgency", "", holds, lost, (item) => asksOf(item, rights)).length;
}
