// THE JOURNEYS OF THE SHOW A SHEET IS ABOUT: « Voir le parcours », or « Voir les parcours (5) » where several run.
//
// ONE DERIVATION WITH ITS FOLLOW'S PANEL (`features/acquisition/journeys.ts`): the same journeys, the same list.
import { useAcquisitionQueue } from "../../lib/queue";
import { asMediaKind } from "../../lib/held-identity";
import { useStoreContent } from "../../lib/store-access";
import { ofMedium } from "../../lib/film-request";
import type { Action } from "../../ui/panel/contract";
import { journeysAct, journeysOf } from "../acquisition/journeys";

/**
 * The act that leads from a show's sheet to its journeys under way, drawn again when the queue is read again.
 *
 * @param title The show.
 * @param ids Its provider identity.
 * @returns The act, or null where no journey of it is under way.
 */
export function useShowJourneys(title: string, ids: Record<string, string | number>): Action | null {
  const scenario = useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""));
  const { data } = useAcquisitionQueue(scenario);
  return journeysAct(journeysOf(data, { title, ids, kind: "show" },
    (card) => asMediaKind(card.kind) !== "movie" && ofMedium(card, title, ids)));
}
