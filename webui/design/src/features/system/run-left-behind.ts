// Where « Ce que ce passage a laissé » points: at the passage's own card in
// « À traiter » when that tab holds it, else at the tab as a whole.
//
// A LINK NEVER LEADS TO A CARD THAT IS NOT THERE (row 906). The server names the
// journey one medium's passage climbed (`RunDetail.journeyId`); the card is
// pointed at only when the queue, as « À traiter » draws it, holds a card of
// that journey. A card handled since, one now « En cours », or a queue not
// answered yet or refused: no pointer at a card, and the passage that left
// something keeps the pointer at the tab it had.
import { stoppedCards } from "../../lib/arrival-slots";
import type { AcquisitionQueue } from "../../lib/queue";

// The tab « À traiter » is, as a landing's dial names it.
const TODO_TAB = "todo";

// Between the tab and the acquisition, in a dial (`acquisition/landing.ts`).
const DIAL_SEPARATOR = ":";

/** Where the pointer lands, and whether it names the passage's own card. */
export type LeftBehindPointer = { dial: string; card: boolean };

/**
 * The pointer « Ce que ce passage a laissé » draws, if any.
 *
 * @param journeyId The journey the passage climbed, as the server serves it; null for any other run.
 * @param left Whether the passage left something « À traiter » holds, by its own steps.
 * @param queue The queue as it answered; undefined while it has not, or when it was refused.
 * @returns The card's landing when « À traiter » holds the passage's card; the tab's when the passage left
 *   something; null otherwise.
 */
export function leftBehindPointer(
  journeyId: string | null | undefined,
  left: boolean,
  queue: AcquisitionQueue | undefined,
): LeftBehindPointer | null {
  const card = journeyId && queue ? stoppedCards(queue).find((one) => one.journeyId === journeyId) : undefined;
  if (card !== undefined) {
    // The landing finds a card by its acquisition; a card that names none is landed on by its tab.
    const dial = card.acquisitionId ? `${TODO_TAB}${DIAL_SEPARATOR}${card.acquisitionId}` : TODO_TAB;
    return { dial, card: true };
  }
  return left ? { dial: TODO_TAB, card: false } : null;
}
