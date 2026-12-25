// THE LIVE ACQUISITION OF A FILM, read by the medium's key — what its sheet says « en cours » from.
//
// A film added, then un-followed while its download runs, has no follow and is not in the library
// yet: its sheet read « Dans votre médiathèque non », « Suivi inactif », and offered « Ajouter »
// over the running acquisition. Its card is live in the queue, and it is the medium's by its
// title or by a provider id it shares with it — the test the season rows use (`askedSeasons`) —
// and by its kind: a series' card is never a film's.
import { liveCards } from "../../lib/arrival-slots";
import type { QueueCard } from "../../lib/engine-queue";
import { useAcquisitionQueue, type AcquisitionQueue } from "../../lib/queue";
import { useStoreContent } from "../../lib/store-access";

/**
 * Whether a card is the medium's: by its title, else by a provider id it shares with the medium.
 *
 * @param card A live card.
 * @param title The medium, as the queue names it.
 * @param ids The medium's provider identity, when known.
 * @returns True when it is.
 */
export function ofMedium(card: QueueCard, title: string, ids: Record<string, unknown> | undefined): boolean {
  if (card.title === title) return true;
  const own = card.ids as Record<string, unknown> | null | undefined;
  if (own == null || ids == null) return false;
  return Object.entries(own).some(([provider, value]) => value != null
    && ids[provider] != null && String(ids[provider]) === String(value));
}

/**
 * The live card of a film: its acquisition, on its way or stopped for a hand.
 *
 * NEVER A SERIES' CARD. A series' folder card has no season either, a provider numbers films and
 * series apart (the same `tmdb` number names one of each) and two media may share a title: read
 * without its kind, such a card made the film's sheet say « en cours » and withdrew « Ajouter ».
 * A card nothing says the kind of (a folder no acquisition asked for) stays eligible.
 *
 * @param queue The queue as the server answered it.
 * @param title The medium, as the queue names it.
 * @param ids The medium's provider identity, when known: a card titled by its release is matched by it.
 * @returns The card, or null when no acquisition of the medium is live.
 */
export function liveCardOf(
  queue: AcquisitionQueue | undefined, title: string, ids?: Record<string, unknown>,
): QueueCard | null {
  if (queue === undefined) return null;
  return liveCards(queue)
    .find((card) => card.kind !== "show" && card.season == null && ofMedium(card, title, ids)) ?? null;
}

/**
 * The live card of a film, for its sheet: what says « acquisition en cours » and leads to the card.
 *
 * @param title The medium.
 * @param ids The medium's provider identity, when known.
 * @returns The card, redrawn when the queue is read again; null when none is live.
 */
export function useLiveCard(title: string, ids?: Record<string, unknown>): QueueCard | null {
  const scenario = useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""));
  const { data } = useAcquisitionQueue(scenario);
  return liveCardOf(data, title, ids);
}
