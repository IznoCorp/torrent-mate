// What holds a search its trackers did not conclude, said in words: ONE mapper for the queue card's « cherché » and
// for the follow, so a refused key or an outage never reads two ways (row 948).
import type { TFunction } from "i18next";

const KEYS = "surfaces.ladder.searchReasons";

/**
 * The sentence of a held search.
 *
 * @param reason The served reason (`BlockReason`).
 * @param tracker The trackers it names, joined; null when none is named.
 * @param t The translation function.
 * @returns The sentence; null for a reason no search is held by.
 */
export function searchHoldSentence(reason: string, tracker: string | null | undefined, t: TFunction): string | null {
  const key = `${KEYS}.${reason}`;
  if (!t(key, { defaultValue: "" })) return null;
  // NO TRACKER NAMED is said without one, never with an empty placeholder: the stored verdict alone proves a refusal.
  if (!tracker) {
    const unnamed = t(`${key}_unnamed`, { defaultValue: "" });
    if (unnamed) return unnamed;
  }
  return t(key, { tracker: tracker ?? "" });
}
