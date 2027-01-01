// WHERE A FOLLOW THAT COMES IS STOPPED, read off the queue's own cards: the ones « À traiter » draws and the medium's
// sheet reads. A film stopped on a failed step said « à traiter » on both, and « En cours d'acquisition » on its card in
// « Suivis » and on its panel, which read the follow's status alone.
import { heldUp, isBlock, liveCards } from "../../lib/arrival-slots";
import { asMediaKind } from "../../lib/held-identity";
import { followKeyOf, isOfMedium } from "../../lib/follow-key";
import type { AcquisitionQueue } from "../../lib/queue";
import type { Follow, FollowStop } from "./types";

/** The token of a follow whose journeys wait for a person. */
export const TO_HANDLE = "to_handle";

// The status of a follow something comes for, as the contract names it.
const ACQUIRING = "acquiring";

/**
 * What stops everything a follow has under way.
 *
 * ONE STOPPED BESIDE ONE THAT MOVES STOPS NOTHING: a show whose other season still downloads is being acquired.
 *
 * @param follow The follow.
 * @param queue The queue as it answered, if it has.
 * @returns `to_handle` where every card of it waits for a person, the reason that holds every one of them up
 *     (`pipeline_paused`, `medium_held`), or null.
 */
export function followStop(follow: Follow, queue: AcquisitionQueue | undefined): FollowStop | null {
  const key = followKeyOf(follow);
  // READ SHORT OF ITS LISTS, the queue says nothing.
  if (follow.status !== ACQUIRING || key === null || !Array.isArray(queue?.inFlight)
    || !Array.isArray(queue.arrivals) || !Array.isArray(queue.blocked)) return null;
  const cards = liveCards(queue).filter((card) => isOfMedium(card, key, asMediaKind(follow.kind)));
  if (cards.length === 0) return null;
  if (cards.every(isBlock)) return TO_HANDLE;
  const [held, ...others] = new Set(cards.map(heldUp));
  return others.length === 0 ? (held as FollowStop | null) : null;
}

/**
 * The follows, each with what stops it: every surface that words a follow reads them so.
 *
 * @param follows The follows read.
 * @param queue The queue as it answered, if it has.
 * @returns The same follows, a stopped one carrying `stop`.
 */
export function withStops(follows: Follow[], queue: AcquisitionQueue | undefined): Follow[] {
  return follows.map((follow) => {
    const stop = followStop(follow, queue);
    return stop === null ? follow : { ...follow, stop };
  });
}
