// « Abandonner » on the card of a medium being filed: it copies, or waits for its disk.
//
// THE CARD OF « EN COURS » OFFERED NOTHING THERE, though the server takes the act, puts it in the queue and gives it
// back (dev, 2026-12-28). On any other rung the journey's sheet offers it: a card keeps its room for what it says.
import i18next from "i18next";
import { JOURNEY_ID, carriedId } from "../../lib/act-ids";
import { STAGED_MEDIUM, carriedMedium } from "../../lib/queue";
import type { QueueCard } from "../../lib/engine-queue";
import type { MediumCardFoot } from "./card-markup";

/**
 * The foot of a card whose medium is on its way to a disk.
 *
 * @param card The card.
 * @returns The foot, or undefined for a card no filing holds, or that serves no staged medium.
 */
export function filingAbandonFoot(card: QueueCard): MediumCardFoot | undefined {
  if (card.mediaId == null || !(card.ladder ?? []).some((rung) => rung.filing != null)) return undefined;
  return {
    label: i18next.t("screens.acquisition.abandonFoot"),
    attributes: {
      "data-journey-abandon": card.title, [`data-${STAGED_MEDIUM}`]: carriedMedium(card.mediaId),
      [`data-${JOURNEY_ID}`]: carriedId(card.journeyId),
    },
  };
}
