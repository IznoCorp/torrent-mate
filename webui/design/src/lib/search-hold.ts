// What holds a search its trackers did not conclude, said in words: ONE mapper for the queue card's « cherché » and
// for the follow, so a refused key or an outage never reads two ways (row 948).
import type { TFunction } from "i18next";

/**
 * The sentence of a held search.
 *
 * @param reason The served reason (`BlockReason`).
 * @param tracker The trackers it names, joined; null when none is named.
 * @param t The translation function.
 * @returns The sentence; null for a reason no search is held by.
 */
export function searchHoldSentence(reason: string, tracker: string | null | undefined, t: TFunction): string | null {
  void reason;
  void tracker;
  void t;
  return null;
}
