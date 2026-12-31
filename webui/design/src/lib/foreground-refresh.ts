// What a screen put away and taken back reads again.
//
// EVERY READ IS KEPT FOR EVER (`query-client.ts`, `staleTime: Infinity`) and refreshed by the
// stream's events. A reconnection replays the events it missed by cursor, so a read an event names
// catches up; a read NO event names stayed as it was first read until the page was loaded again.
// On a desk that is a reload away. An installed application on a phone is never loaded again: it is
// switched away from and back to, for hours, and showed the morning's figures in the evening.
//
// THE RETURN IS THE RELOAD NOBODY DOES. After an absence, every read is marked stale: those a screen
// draws are read again at once, the others when their screen opens.
//
// `visibilitychange` AND NOT `focus`, as the worker's update check listens: a phone's application is
// never focused in between. AND ONLY AFTER AN ABSENCE: a glance at a notification reads nothing.
import type { QueryClient } from "@tanstack/react-query";

import { isWithoutEvents } from "./live-exemptions";

/** How long a screen stays hidden before its return reads everything again. */
export const AWAY_MS = 60_000;

/** The part of a document this listens to. */
type Page = {
  visibilityState: string;
  addEventListener: (type: "visibilitychange", listener: () => void) => void;
  removeEventListener: (type: "visibilitychange", listener: () => void) => void;
};

/**
 * Reads every read again when the page comes back after an absence.
 *
 * @param client The cache the surfaces read.
 * @param page The document whose visibility is followed.
 * @param now The clock, in milliseconds.
 * @returns What stops the listening.
 */
export function installForegroundRefresh(
  client: QueryClient,
  page: Page,
  now: () => number = Date.now,
): () => void {
  let hiddenAt: number | null = null;
  const follow = () => {
    if (page.visibilityState !== "visible") {
      hiddenAt ??= now();
      return;
    }
    const away = hiddenAt === null ? 0 : now() - hiddenAt;
    hiddenAt = null;
    // Save what nothing refreshes by itself: a deletion's list is never swapped under its confirmation.
    if (away >= AWAY_MS) void client.invalidateQueries({ predicate: ({ queryKey }) => !isWithoutEvents(queryKey) });
  };
  page.addEventListener("visibilitychange", follow);
  return () => page.removeEventListener("visibilitychange", follow);
}
