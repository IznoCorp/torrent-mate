// What waits on the automatic trigger while it is off — ONE derivation, read by
// « En cours » and by « À traiter »'s empty text (§13).
//
// A DOWNLOAD THAT IS COMPLETE AND IN NO TUNNEL is taken by the automatic trigger
// alone: its ladder has « téléchargement » done and « arrivé » not reached. With
// the trigger off, nothing will take it, so it is not « En vol »: its card says
// it waits for the trigger, and why the trigger is off.
import type { components } from "../../contract/types";
import type { QueueCard } from "../../lib/engine-queue";

/** The pipeline's status, as `readPipeline` answers it. */
export type PipelineStatus = components["schemas"]["Pipeline"];

/** Why the automatic trigger is off: the server's configuration, or a person in Système. */
export type TriggerOff = "configuration" | "person";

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
