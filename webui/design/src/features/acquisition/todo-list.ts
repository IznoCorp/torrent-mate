// What « À traiter » holds, and how many of it are the account's: ONE derivation for the tab's list, its badge, its
// filter's counts and the bar's badge (§13). Each composed it alone, and the filter's panel had forgotten whose card
// stands for a medium two accounts asked for.
import { lostSeedCards, outageCards, todoCards } from "../../lib/arrival-slots";
import type { QueueCard } from "../../lib/engine-queue";
import type { AcquisitionQueue } from "../../lib/queue";
import { isOwn, type Rights } from "../../lib/rights";
import { triggerHolds, type TriggerHold, type TriggerOff } from "./trigger-wait";

/** Everything the tab draws: each item is one card. */
export type TodoList = {
  /** The media stopped, one card each: the reader's own where several accounts asked for one. */
  cards: QueueCard[];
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
    cards: todoCards(queue, (card) => isOwn(card, rights)),
    outages: outageCards(queue),
    holds: triggerHolds(queue, off),
    lost: lostSeedCards(queue),
  };
}

/**
 * Counts what « À traiter » asks of the account: a card another account asked for is drawn read-only to a role that
 * sees everyone's, and counted by none (R-L18-g).
 *
 * @param queue The queue's answer.
 * @param rights The account's rights.
 * @param off Why the automatic trigger is off.
 * @returns How many.
 */
export function todoCount(queue: AcquisitionQueue, rights: Rights, off: TriggerOff | null): number {
  const { cards, outages, holds, lost } = todoList(queue, rights, off);
  return cards.filter((card) => isOwn(card, rights)).length + outages.length + holds.length + lost.length;
}
