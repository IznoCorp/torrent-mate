// What waits on the automatic trigger while it is off — ONE derivation, read by
// « En cours », « À traiter », its count and the bar's badge (§13).
//
// A DOWNLOAD THAT IS COMPLETE AND IN NO TUNNEL is taken by the automatic trigger
// alone: its ladder has « téléchargement » done and « arrivé » not reached. With
// the trigger off, nothing will take it, so it is not « En vol »: its card says
// it waits for the trigger, and why the trigger is off.
//
// THE HOLD IS ONE CARD OF « À TRAITER » (operator-method, « UNE liste « À traiter »
// porte TOUT ce qui est bloqué »), as a tracker's outage is (ruling A): its cause,
// where it is settled, and the downloads it holds, which the trigger takes on its
// own once it is back on — the media stay in « En cours », the reason on their card.
import type { components } from "../../contract/types";
import type { QueueCard } from "../../lib/engine-queue";
import { inFlightCards } from "../../lib/arrival-slots";

/** The pipeline status's address — Système's key, one cached answer. */
export const PIPELINE_STATUS_KEY = ["/api/v1/pipeline/status"];

/** The pipeline's status, as `readPipeline` answers it. */
export type PipelineStatus = components["schemas"]["Pipeline"];

/** Why the automatic trigger is off: the configuration, or a person in Système. */
export type TriggerOff = "configuration" | "person";

/** The trigger's hold, as « À traiter » draws it: why it is off, and how many downloads it holds. */
export type TriggerHold = { reason: TriggerOff; waiting: number };

/**
 * Why the automatic trigger is off, read off the pipeline's status.
 *
 * @param pipeline The status, or undefined while it is not read.
 * @returns The reason, or null when it is on or not known.
 */
export function triggerOff(pipeline: PipelineStatus | undefined): TriggerOff | null {
  // A STATUS NOT READ ASSERTS NOTHING: an account that may not read it sees the cards as before.
  if (pipeline?.watcherEnabled !== false) return null;
  return pipeline.watcherConfigured === false ? "configuration" : "person";
}

// The rungs a complete download in no tunnel stands between: the first passed, the second not reached.
const DOWNLOADING = "downloading";
const ARRIVED = "arrived";

/**
 * Whether a card is a complete download no tunnel has taken yet — the automatic trigger's to take.
 *
 * @param card A card on its way.
 * @returns True when « téléchargement » is done and « arrivé » not reached.
 */
function waitsOnTrigger(card: QueueCard): boolean {
  const ladder = card.ladder ?? [];
  const state = (rung: string) => ladder.find((one) => one.rung === rung)?.state;
  return state(DOWNLOADING) === "done" && state(ARRIVED) === "pending";
}

/**
 * The cards on their way, split into those in flight and those waiting on the trigger.
 *
 * @param cards The cards « En cours » draws, in their order.
 * @param off Why the trigger is off, or null when it is on.
 * @returns The two lists, each in the order given.
 */
export function splitOnTrigger(
  cards: readonly QueueCard[], off: TriggerOff | null,
): { flying: QueueCard[]; waiting: QueueCard[] } {
  if (off === null) return { flying: [...cards], waiting: [] };
  return { flying: cards.filter((card) => !waitsOnTrigger(card)), waiting: cards.filter(waitsOnTrigger) };
}

/**
 * The trigger's hold « À traiter » draws: ONE card while the trigger is off and holds a download,
 * none otherwise.
 *
 * @param queue The queue's answer, or undefined before it lands.
 * @param off Why the trigger is off, or null when it is on or not known.
 * @returns The hold, alone, or nothing.
 */
export function triggerHolds(
  queue: { inFlight: QueueCard[]; arrivals: QueueCard[] } | undefined, off: TriggerOff | null,
): TriggerHold[] {
  if (queue === undefined || off === null) return [];
  const waiting = splitOnTrigger(inFlightCards(queue), off).waiting.length;
  return waiting === 0 ? [] : [{ reason: off, waiting }];
}
