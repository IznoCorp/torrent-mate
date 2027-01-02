// What a read that an outage refused is asked again by, with nobody's finger.
//
// A READ IS NEVER RETRIED BY THE CACHE (`query-client.ts`, `retry: false`): its failure is said at once. Said, it was
// then said FOR EVER: no event names a service that came back, and every screen kept « Impossible de charger… » until
// « Réessayer » was tapped or the page loaded again, hours after the service answered.
//
// ASKED ASIDE, so nothing moves while it still fails: the read's own question is sent beside the cache, and the cache
// reads again only once that one was answered. A screen in outage keeps its words and its button meanwhile.
//
// ONLY WHAT IS LOOKED AT: a screen's read, or the open panel's. What was read ahead and nobody opened is marked stale,
// and read afresh by whatever draws it next: a list's forty sheets, a provider down, were two thousand asks an hour.
//
// ONLY WHAT AN OUTAGE REFUSED. A refusal about the request (a right, an address nothing holds) is an answer: it would be
// the same one each time. A read over data already drawn counts too: what is drawn is then what was true before.
// AN ANSWER THAT SAYS A SERVICE WAS SILENT counts as well (`silent-answers.ts`): it is read well, and stays wrong.
import type { Query, QueryClient } from "@tanstack/react-query";

import { isWithoutEvents } from "./live-exemptions";
import { saysSilent } from "./silent-answers";

/** How long after its failure a read is asked again, doubled at each failure. */
export const FIRST_AGAIN_MS = 10_000;

/** The longest wait between two asks. */
export const LONGEST_AGAIN_MS = 60_000;

/** How much later than its turn an ask may come, as a part of the wait: a household's pages never ask all at once. */
export const SPREAD = 0.5;

const SERVER_FAILED = 500;

/** The statuses under 500 by which a server says « not now ». */
const NOT_NOW: ReadonlySet<unknown> = new Set([408, 429]);

/** The part of the browser this listens to. */
type Surroundings = {
  /** The document: nothing is asked while it is hidden. */
  page: { visibilityState: string; addEventListener: (type: "visibilitychange", listener: () => void) => void;
    removeEventListener: (type: "visibilitychange", listener: () => void) => void };
  /** The window: the network that comes back is the time to ask. */
  network: { addEventListener: (type: "online", listener: () => void) => void;
    removeEventListener: (type: "online", listener: () => void) => void };
  /** Whether the open panel draws a read, by its hash: a panel holds its reads with no observer. */
  inPanel: (hash: string) => boolean;
};

/**
 * Whether a read failed because something did not answer, rather than by an answer.
 *
 * @param failure What it was refused with.
 * @returns True for no network, a deadline, and a server that failed or asks to wait.
 */
export function isOutage(failure: unknown): boolean {
  const status = (failure as { status?: unknown } | null | undefined)?.status;
  return typeof status !== "number" || status >= SERVER_FAILED || NOT_NOW.has(status);
}

/**
 * Asks again, by itself, each read an outage refused, until it is answered.
 *
 * @param client The cache the surfaces read.
 * @param around The document, the window and the open panel.
 * @param chance A number from 0 to 1, drawn at each wait.
 * @returns What stops it.
 */
export function installReadRecovery(
  client: QueryClient, around: Surroundings, chance: () => number = Math.random,
): () => void {
  const waiting = new Map<string, { failures: number; timer: ReturnType<typeof setTimeout> | null }>();
  const cache = client.getQueryCache();

  const forget = (hash: string) => {
    const timer = waiting.get(hash)?.timer;
    if (timer) clearTimeout(timer);
    waiting.delete(hash);
  };

  /* One failure more: the next ask is farther. */
  const wait = (hash: string) => {
    const failures = (waiting.get(hash)?.failures ?? 0) + 1;
    forget(hash);
    const delay = Math.min(FIRST_AGAIN_MS * 2 ** (failures - 1), LONGEST_AGAIN_MS) * (1 + SPREAD * chance());
    waiting.set(hash, { failures, timer: setTimeout(() => void ask(hash), delay) });
  };

  const ask = async (hash: string) => {
    const held = waiting.get(hash);
    const query = cache.get(hash);
    if (held === undefined) return;
    if (query === undefined) return forget(hash);
    if (held.timer) clearTimeout(held.timer);
    held.timer = null;
    // HIDDEN, it waits for the return, which asks at once (below).
    if (around.page.visibilityState !== "visible") return;
    if (!query.isActive() && !around.inPanel(hash)) {
      forget(hash);
      return void client.invalidateQueries({ queryKey: query.queryKey, exact: true, refetchType: "none" });
    }
    const answered = await answers(client, query);
    if (waiting.get(hash) !== held || held.timer !== null) return;
    if (!answered) return wait(hash);
    // ANSWERED OR REFUSED BY A REAL ANSWER: the cache asks for itself, or the open panel does and is drawn again
    // (`panel-stale-read.ts`). Its own failure would start this again.
    void client.invalidateQueries({ queryKey: query.queryKey, exact: true });
  };

  const askAll = () => {
    if (around.page.visibilityState === "visible") for (const hash of [...waiting.keys()]) void ask(hash);
  };

  const unsubscribe = cache.subscribe((event) => {
    const { query } = event;
    if (event.type === "removed") return forget(query.queryHash);
    if (event.type !== "updated" || (event.action.type !== "success" && event.action.type !== "error")) return;
    if (!isOwed(query)) return forget(query.queryHash);
    // ITS TURN ALREADY COUNTED, it keeps it: a read events refresh every few seconds would push it away for ever.
    if (!waiting.get(query.queryHash)?.timer) wait(query.queryHash);
  });
  around.page.addEventListener("visibilitychange", askAll);
  around.network.addEventListener("online", askAll);
  return () => {
    unsubscribe();
    around.page.removeEventListener("visibilitychange", askAll);
    around.network.removeEventListener("online", askAll);
    for (const hash of [...waiting.keys()]) forget(hash);
  };
}

/**
 * Whether what a read holds now is an outage's doing.
 *
 * @param query The read, just answered or refused.
 * @returns True when it is to be asked again.
 */
function isOwed(query: Query): boolean {
  const { data, error, status } = query.state;
  // ONE NO EVENT MAY REFRESH is asked again only while it draws nothing: results on the screen are not moved.
  if (isWithoutEvents(query.queryKey)) return status === "error" && data === undefined && isOutage(error);
  return status === "error" ? isOutage(error) : saysSilent(query.queryKey, data);
}

/**
 * Sends a read's own question beside the cache.
 *
 * @param client The cache.
 * @param query The read.
 * @returns False while the outage lasts.
 */
async function answers(client: QueryClient, query: Query): Promise<boolean> {
  const { queryFn, initialPageParam } = query.options as {
    queryFn?: unknown; initialPageParam?: unknown;
  };
  // A READ WITH NO QUESTION OF ITS OWN in the cache (put there by hand) has nothing to ask aside.
  if (typeof queryFn !== "function") return true;
  try {
    const answer = await (queryFn as (context: object) => unknown)({
      client, queryKey: query.queryKey, signal: new AbortController().signal, meta: query.meta,
      pageParam: initialPageParam, direction: "forward",
    });
    // OVER A FAILURE, any answer is better than the failure: the screen then names the service that is silent.
    return query.state.status === "error" || !saysSilent(query.queryKey, answer);
  } catch (failure) {
    return !isOutage(failure);
  }
}
