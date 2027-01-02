// A PANEL'S READ THAT AN EVENT MADE STALE is asked again, and the panel put back on the new fact.
//
// A producer is called, not mounted: its reads have no observer, so an invalidation only marks them, and the panel
// said the old fact until the page was reloaded (« Dernière vérification », 2026-12-26). The panel opens at once on
// what is held, the stale read is asked, and the panel is drawn again when it lands.
import { hashKey, type QueryClient } from "@tanstack/react-query";

import { accountQuery, heldRights, type Account } from "../lib/account";
import { isRequestFailure } from "../lib/query-client";
import { mayRead, rightsOf } from "../lib/rights";
import { followsEvents, furtherReadsOf, namedBy, needsFor, producerFor, type PanelNeed } from "../ui/panel/contract";

/** How long a read that failed is left alone by a panel drawn again, in milliseconds. */
const FAILED_REST_MS = 60_000;

/**
 * What a panel draws from: its needs, and what it reads beyond them.
 *
 * @param queryClient The cache.
 * @param kind The panel's kind.
 * @param subject Its subject.
 * @returns The reads.
 */
export function readsOfPanel(queryClient: QueryClient, kind: string, subject: string): PanelNeed[] {
  return [
    ...needsFor(kind, subject),
    ...furtherReadsOf(kind, subject, { held: (key) => queryClient.getQueryData(key as unknown[]) as never }),
  ];
}

/** The panel on screen, as its host knows it. */
export type OpenPanel = {
  /** What is open, what it named when it was drawn (`namedBy`) and what was drawn; null when nothing is open. */
  readonly open: () => { kind: string; subject: string; named?: string | null; drawn?: unknown } | null;
  /** Draws the open panel again from the cache. */
  readonly redraw: () => void;
};

/**
 * Whether the reader is writing in one of the open panel's fields: a redraw would take it away.
 *
 * A FIELD THAT ONLY HOLDS THE FOCUS is not written in: a role's panel gives it to the name as it opens, and followed
 * no event until the reader tapped elsewhere.
 *
 * @returns True while a field of the panel that was typed in, or a list, holds the focus.
 */
export function isTypingInPanel(): boolean {
  const focused = document.activeElement;
  if (focused === null || focused.closest?.("#sheet") == null) return false;
  if (focused.matches("select")) return true;
  if (!focused.matches("input, textarea")) return false;
  const field = focused as HTMLInputElement | HTMLTextAreaElement;
  return field.value !== field.defaultValue;
}

/**
 * Follows the cache for the open panel, for the kinds that ask for it (`followsEvents`).
 *
 * @param queryClient The cache the producers read.
 * @param host The panel on screen.
 * @returns What asks a panel's stale reads again, called when one opens on what is held.
 */
export function followStaleReads(queryClient: QueryClient, host: OpenPanel): (kind: string, subject: string) => void {
  const isStale = (key: readonly unknown[]) => queryClient.getQueryState(key)?.isInvalidated === true;

  // ITS NEEDS, AND WHAT IT DRAWS BEYOND THEM: a follow's panel kept its seasons' first count for as long as the page
  // lived, closed and opened again (preprod, 2026-12-30).
  const drawn = (kind: string, subject: string): PanelNeed[] => readsOfPanel(queryClient, kind, subject);

  // A PANEL DRAWN AGAIN leaves alone the read that just failed: each drawing would ask it once more, in a loop.
  const justFailed = (key: readonly unknown[]) => {
    const state = queryClient.getQueryState(key);
    return state?.status === "error" && Date.now() - state.errorUpdatedAt < FAILED_REST_MS;
  };

  // A PANEL OF FACTS OPENED BEFORE A NEED LANDED is drawn again once it has: a producer that answers without the read
  // said « runs automatically » over a detection switched off, for as long as the panel stayed. ITS NEEDS ALONE: what
  // it draws beyond them is read by the blocks that draw it.
  const neverLanded = (kind: string, subject: string): Set<string> => new Set(followsEvents(kind)
    ? needsFor(kind, subject)
      .filter((need) => {
        const state = queryClient.getQueryState(need.queryKey);
        return state?.data === undefined && state?.status !== "error";
      })
      .map((need) => hashKey(need.queryKey))
    : []);

  function readStaleNeeds(kind: string, subject: string, asked = false): void {
    const unread = asked ? new Set<string>() : neverLanded(kind, subject);
    const stale = drawn(kind, subject)
      .filter((need) => mayRead(need, heldRights) && (isStale(need.queryKey) || unread.has(hashKey(need.queryKey)))
        && (asked || !justFailed(need.queryKey)));
    if (stale.length === 0) return;
    void Promise.all(stale.map((required) => queryClient.prefetchQuery(required))).then(() => {
      // A READ THAT FAILED IS STILL STALE, or has still not landed: the panel keeps what it says, and is not asked again
      // in a loop.
      if (stale.every((required) => isStale(required.queryKey)
        || queryClient.getQueryData(required.queryKey) === undefined) || isTypingInPanel()) return;
      const open = host.open();
      if (open?.kind === kind && open.subject === subject) host.redraw();
    });
  }

  // ONCE THE EVENT HAS MARKED EVERY READ IT MOVES, never at the first: a journey is read off its card, and asked before
  // the queue was marked it answered the step before.
  let waiting = false;
  const readOnceMarked = () => {
    if (waiting) return;
    waiting = true;
    queueMicrotask(() => {
      waiting = false;
      const open = host.open();
      if (open !== null && followsEvents(open.kind)) readStaleNeeds(open.kind, open.subject, true);
    });
  };

  queryClient.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.action.type !== "invalidate") return;
    const open = host.open();
    if (open === null || !followsEvents(open.kind)) return;
    const moved = event.query.queryHash;
    if (drawn(open.kind, open.subject).some((required) => hashKey(required.queryKey) === moved)) readOnceMarked();
  });
  return readStaleNeeds;
}

/**
 * What a drawn panel offers to do: every act's target, wherever it stands in it.
 *
 * @param drawn The panel's description, or a part of it.
 * @returns The targets, as text.
 */
function actsOf(drawn: unknown): string[] {
  if (typeof drawn !== "object" || drawn === null) return [];
  const own = "target" in drawn && drawn.target ? [JSON.stringify(drawn.target)] : [];
  return [...own, ...Object.values(drawn).flatMap(actsOf)];
}

/** The first status of a server's own failure: under it, the server answered about the read itself. */
const SERVER_FAILURE = 500;

/**
 * Asks everything the open panel reads again, a right of the account having moved, and closes it where the server
 * serves its subject no more: it named what the right hid for as long as it stayed open (2026-12-30).
 *
 * IT ALSO CLOSES ONCE IT NAMES NO MORE what it named: a medium's panel can always be drawn, and stood on the title of
 * a follow the account saw no more, under a state nothing served.
 *
 * A READ REFUSED IS FORGOTTEN: the cache keeps the former answer beside a refusal, and as long as the page under the
 * panel observes it, it cannot be removed: it is then read as nothing. One that met no answer (the network,
 * a server that failed) proves nothing, and the panel stays.
 *
 * AN ACT THE RIGHT TOOK AWAY LEAVES AT ONCE, even from a panel events leave alone, a choice or a field being filled in
 * it: what was being chosen or written there could only be refused.
 *
 * @param queryClient The cache the producers read.
 * @param host The panel on screen.
 * @param close Closes it, and says why.
 */
export async function standAgain(queryClient: QueryClient, host: OpenPanel, close: () => void): Promise<void> {
  const asked = host.open();
  if (asked === null) return;
  const refused = new Set<string>();
  const held = <Result>(key: readonly unknown[]) =>
    (refused.has(hashKey(key)) ? undefined : queryClient.getQueryData<Result>(key as unknown[]));
  // WHAT IS ON SCREEN, not what the cache would draw: the account may have been read again before the event came.
  const offered = actsOf(asked.drawn);
  const forget = (required: PanelNeed) => {
    refused.add(hashKey(required.queryKey));
    queryClient.removeQueries({ queryKey: required.queryKey, exact: true, type: "inactive" });
  };
  // Whether each was answered, a refusal being an answer.
  const askAgain = (reads: readonly PanelNeed[]) => Promise.all(reads.map(async (required) => {
    // A READ THE ACCOUNT MAY MAKE NO MORE is refused without being asked: what it answered before is forgotten.
    const account = queryClient.getQueryData<Account>(accountQuery.queryKey);
    if (!mayRead(required, () => rightsOf(account))) {
      forget(required);
      return true;
    }
    try {
      await queryClient.fetchQuery({ ...required, staleTime: 0 } as Parameters<QueryClient["fetchQuery"]>[0]);
    } catch (failure) {
      if (!isRequestFailure(failure) || failure.status >= SERVER_FAILURE) return false;
      forget(required);
    }
    return true;
  }));
  // THE ACCOUNT FIRST: what it may read now says which of the panel's needs are asked at all.
  const unknown = [
    ...(await askAgain([accountQuery])),
    ...(await askAgain(needsFor(asked.kind, asked.subject))),
  ].includes(false);
  // WHAT IT DRAWS BEYOND ITS NEEDS is known from them, so asked after: one that failed is a line kept as it was, and
  // never what decides whether the panel stands.
  await askAgain(furtherReadsOf(asked.kind, asked.subject, { held }));
  const open = host.open();
  if (unknown || open?.kind !== asked.kind || open.subject !== asked.subject) return;
  const hidden = asked.named != null && namedBy(asked.kind, asked.subject, { held }) === null;
  const drawn = producerFor(asked.kind)?.(asked.subject, { held }) ?? null;
  const offers = new Set(actsOf(drawn));
  if (hidden || drawn === null) close();
  else if (offered.some((act) => !offers.has(act))) host.redraw();
  else if (followsEvents(asked.kind) && !isTypingInPanel()) host.redraw();
}
