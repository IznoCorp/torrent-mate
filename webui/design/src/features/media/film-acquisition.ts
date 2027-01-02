// THE LIVE ACQUISITION OF A FILM, for its sheet: the derivation is `lib/film-request.ts`, which the « + » screen reads too.
import type { QueueCard } from "../../lib/engine-queue";
import { checkedCardOf, liveCardOf } from "../../lib/film-request";
import { useAcquisitionQueue } from "../../lib/queue";
import { useStoreContent } from "../../lib/store-access";
import type { Medium } from "../../lib/same-medium";
import { unreadOf, type Unread } from "../../lib/unread";

/**
 * Whether what is being acquired could not be read: no card is then no answer.
 *
 * @returns Why, and how to read it again; null while the queue's read is out, and once it has answered.
 */
export function useRequestsUnread(): Unread | null {
  return unreadOf(useAcquisitionQueue(useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""))));
}

/**
 * The live card of a film, for its sheet: what says « acquisition en cours » and leads to the card.
 *
 * @param medium The sheet's medium.
 * @returns The card, redrawn when the queue is read again; null when none is live.
 */
export function useLiveCard(medium: Medium): QueueCard | null {
  const scenario = useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""));
  const { data } = useAcquisitionQueue(scenario);
  return liveCardOf(data, medium);
}

/**
 * The card of a film filed whose copy Plex still checks, for its sheet: what leads to its journey.
 *
 * @param medium The sheet's medium.
 * @returns The card, redrawn when the queue is read again; null when nothing filed is being checked.
 */
export function useCheckedCard(medium: Medium): QueueCard | null {
  const scenario = useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""));
  const { data } = useAcquisitionQueue(scenario);
  return checkedCardOf(data, medium);
}
