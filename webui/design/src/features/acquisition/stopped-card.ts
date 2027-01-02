// A card of « À traiter », drawn once while nothing it says moved: the tab redraws whole each time one of its reads
// answers, and a long list then composed every card again for the same words.
import i18next from "i18next";
import type { QueueCard } from "../../lib/engine-queue";
import { mediumCardMarkup, onSchedule } from "./card-markup";

/** One minute: a card says how long ago, and no finer than that. */
const MINUTE_MS = 60_000;

/** Each card's markup, and what it was drawn under. */
const drawn = new WeakMap<QueueCard, { under: string; markup: string }>();

/**
 * A stopped card's markup.
 *
 * @param card The card, as the queue serves it: another answer brings another card.
 * @param nextSearch The scheduler's next fire: null when none is scheduled, undefined while unread.
 * @returns The markup.
 */
export function stoppedCardMarkup(card: QueueCard, nextSearch: string | null | undefined): string {
  // WHAT ITS WORDS DEPEND ON BESIDE ITSELF: the language, whether a search is scheduled, and the time.
  const under = `${i18next.language}:${nextSearch === null}:${Math.floor(Date.now() / MINUTE_MS)}`;
  const known = drawn.get(card);
  if (known?.under === under) return known.markup;
  const markup = mediumCardMarkup(onSchedule(card, nextSearch), { list: "stopped" });
  drawn.set(card, { under, markup });
  return markup;
}
