// The items of a series still being acquired, as the queue's cards serve them (row 836, L11).
//
// THE RELEASES READ IS ASKED PER ITEM. Asked with the follow's key alone, the server reads a series' follow as a
// film and answers no candidate, while the search stored some for the season or the episode it searched. The
// page asks for each item a live card of the title serves — its season, and its episode where the card is one
// episode — and lists their candidates under their season.
import type { QueueCard } from "../../lib/engine-queue";
import { liveCards } from "../../lib/arrival-slots";

/** One item still being acquired: a whole season (no episode), or one episode of it. */
export interface WantedItem {
  /** The season, 1-based. */
  season: number;
  /** The episode, 1-based, or null for a whole season. */
  episode: number | null;
}

/**
 * The items of one title still being acquired, each once, season by season.
 *
 * @param queue The queue's answer, or undefined while it has not landed.
 * @param title The medium's title, as its cards serve it.
 * @returns The items, a whole season before its episodes; empty for a film, whose cards serve no season; null
 *     while the queue has not landed, so nothing is asked before what to ask is known.
 */
export function openItemsOf(
  queue: { inFlight: QueueCard[]; arrivals: QueueCard[]; blocked: QueueCard[] } | undefined,
  title: string,
): WantedItem[] | null {
  if (queue === undefined) return null;
  const seen = new Map<string, WantedItem>();
  for (const card of liveCards(queue)) {
    if (card.title !== title || card.season == null) continue;
    const item = { season: card.season, episode: card.episode ?? null };
    seen.set(`${item.season}:${item.episode ?? ""}`, item);
  }
  return [...seen.values()].sort((one, other) => one.season - other.season || (one.episode ?? 0) - (other.episode ?? 0));
}
