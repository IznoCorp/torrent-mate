// A read that got no answer is asked again: nobody else would.
//
// AN EVENT IS SENT ONCE. Taken just before the server stopped, its read left while nothing answered; on the
// reconnection the event is not sent again, since it was received, and the screen kept what it showed until something
// else moved: two screens open side by side said two things for 34 s, under a green dot (played, 2026-12-31). Every
// deployment does it to each open screen, and so does a phone that loses the network for a second.
//
// AT THE RECONNECTION, AND BY A CLOCK. The socket may outlive a read that failed: no reconnection comes then.
import type { Query, QueryClient } from "@tanstack/react-query";

import { isWithoutEvents } from "../lib/live-exemptions";
import { isRequestFailure } from "../lib/query-client";
import { onReconnection } from "../lib/relay-condition";

/** How long after a failure its read is asked again; twice as long after each one that follows, up to the most. */
export const FIRST_AGAIN_MS = 2_000;
const MOST_AGAIN_MS = 30_000;

// From here up the answer is a failure of the service, not a decision on what was asked.
const SERVER_ERROR = 500;
const TOO_MANY = 429;

/**
 * Whether a read failed with no decision of the server: asked again, it may answer.
 *
 * @param query The read.
 * @returns It; false for a refusal, which another ask would only repeat, and for what nothing refreshes by itself.
 */
function unanswered(query: Query): boolean {
  const { status, error } = query.state;
  if (status !== "error" || isWithoutEvents(query.queryKey)) return false;
  return !isRequestFailure(error) || error.status >= SERVER_ERROR || error.status === TOO_MANY;
}

/**
 * Asks again, once, every read on screen that got no answer.
 *
 * @param client The cache the surfaces read.
 */
function askAgain(client: QueryClient): void {
  void client.refetchQueries({ type: "active", predicate: unanswered }, { cancelRefetch: false });
}

/**
 * Has the reads that got no answer asked again, at each reconnection and by a clock meanwhile.
 *
 * THE CLOCK LEAVES OUT A READ THAT NEVER ANSWERED: its screen says so and offers to try again, and would go back to
 * its skeleton at each turn. One not on screen is asked when its screen opens, as the failure marked it stale.
 *
 * @param client The cache the surfaces read.
 */
export function installFailedReads(client: QueryClient): void {
  const failures = new Map<string, number>();
  client.getQueryCache().subscribe((event) => {
    if (event.type === "removed") failures.delete(event.query.queryHash);
    if (event.type !== "updated") return;
    const { query, action } = event;
    if (action.type === "success") failures.delete(query.queryHash);
    if (action.type !== "error" || !unanswered(query) || query.state.data === undefined) return;
    const before = failures.get(query.queryHash) ?? 0;
    failures.set(query.queryHash, before + 1);
    setTimeout(() => {
      if (!query.isActive() || !unanswered(query)) return;
      void client.refetchQueries({ queryKey: query.queryKey, exact: true, type: "active" }, { cancelRefetch: false });
    }, Math.min(FIRST_AGAIN_MS * 2 ** before, MOST_AGAIN_MS));
  });

  onReconnection(() => askAgain(client));
}
