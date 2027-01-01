// The panels of the two cards of « À traiter » that stand for no medium: a tracker that does not answer, and the
// automatic trigger turned off while downloads wait on it. Each says its card's sentences whole, then its one door.
//
// NO TAP LEADS NOWHERE: their cards held a button and opened nothing; the button left the card (the operator,
// 2027-01-01), so the card opens where it went.
import { accountQuery, heldRights } from "../../lib/account";
import { outageCards, type TrackerOutage } from "../../lib/arrival-slots";
import { PIPELINE_KEY } from "../../lib/query-keys";
import { read } from "../../lib/query-client";
import { currentQueueQuery, type AcquisitionQueue } from "../../lib/queue";
import { registerProducer, type PanelBlock, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { asPanelAct } from "./card-acts";
import type { CardAct } from "./card-markup";
import {
  outageCardAct, outageChip, outageNamed, outageSaid, triggerHoldCardAct, triggerHoldChip, triggerHoldNamed, triggerHoldSaid,
} from "./no-medium-cards";
import { triggerHolds, triggerOff, type PipelineStatus, type TriggerHold } from "./trigger-wait";

/**
 * A card's chip, as a panel draws it.
 *
 * @param chip Its tone and its words.
 * @returns The two.
 */
const asChip = (chip: { tone: string; label: string }): [string, string] => [chip.tone, chip.label];

/**
 * What either panel holds: its sentences, then its door, where the account is offered one.
 *
 * @param said The sentences.
 * @param door The door.
 * @returns The blocks.
 */
function blocksOf(said: string, door: CardAct | undefined): PanelBlock[] {
  return [
    { type: "note", text: said },
    ...(door === undefined ? [] : [{ type: "actions" as const, actions: [{ ...asPanelAct(door), ton: "primary" }] }]),
  ];
}

/**
 * The outage of one tracker, as the queue held serves it.
 *
 * @param tracker The tracker's key.
 * @param cache What the query cache holds.
 * @returns It, or undefined once the tracker answers, or before the queue lands.
 */
function outageOf(tracker: string, cache: PanelCache): TrackerOutage | undefined {
  const queue = cache.held<AcquisitionQueue>(currentQueueQuery().queryKey);
  return queue === undefined ? undefined : outageCards(queue).find((one) => one.tracker === tracker);
}

/**
 * The trigger's hold, as the queue and the pipeline's status held say it.
 *
 * @param reason Why it is off.
 * @param cache What the query cache holds.
 * @returns It, or undefined once the trigger is back on, or while either is unread.
 */
function holdOf(reason: string, cache: PanelCache): TriggerHold | undefined {
  return triggerHolds(cache.held<AcquisitionQueue>(currentQueueQuery().queryKey),
    triggerOff(cache.held<PipelineStatus>(PIPELINE_KEY))).find((one) => one.reason === reason);
}

registerProducer("outage", {
  followsEvents: true,
  produce: (tracker, cache): PanelDescriptor | null => {
    const outage = outageOf(tracker, cache);
    if (outage === undefined) return null;
    const { title, held } = outageNamed(outage);
    return {
      address: `outage:${tracker}`, title, meta: held, puce: asChip(outageChip()),
      blocs: blocksOf(outageSaid(outage), outageCardAct(outage, heldRights())),
    };
  },
  needs: () => [accountQuery, currentQueueQuery()],
  holds: (tracker, cache) => outageOf(tracker, cache) !== undefined,
});

registerProducer("trigger-hold", {
  followsEvents: true,
  produce: (reason, cache): PanelDescriptor | null => {
    const hold = holdOf(reason, cache);
    if (hold === undefined) return null;
    const { title, held } = triggerHoldNamed(hold);
    return {
      address: `trigger-hold:${reason}`, title, meta: held, puce: asChip(triggerHoldChip()),
      blocs: blocksOf(triggerHoldSaid(hold), triggerHoldCardAct(hold, heldRights())),
    };
  },
  needs: () => [accountQuery, currentQueueQuery(),
    { queryKey: PIPELINE_KEY, queryFn: async () => read<PipelineStatus>(PIPELINE_KEY[0]) }],
  holds: (reason, cache) => holdOf(reason, cache) !== undefined,
});
