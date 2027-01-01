// The decisions the scrape could not make alone — the candidates screen's read.
//
// ACQUISITION'S, because an arrival is an acquisition card and the screen that
// names it opens from that card. The read goes
// through the query cache — invariant 4 — and is never issued from a
// `useEffect` — invariant 5.
//
// THE KEY IS THE ADDRESS, deliberately: two surfaces reading one resource share
// its invalidations.
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import { unreadOf } from "../../lib/unread";
import type { Right } from "../../lib/rights";
import { useRights } from "../../lib/account";
import type { FiledDecision, Subject } from "../../lib/decision-resolution";
import { openedJourney, openedMedium, pendingDecisionOf, type JoinedCard } from "./pending-decision";
import type { PendingDecision, SettledDecision } from "./types";
import { DECISIONS_KEY } from "../../lib/query-keys";

/** What the decisions read answers with, once it wears the engine's names. */
export type Decisions = {
  pending: PendingDecision[];
  settled: SettledDecision[];
};

/**
 * The decisions the scrape could not make alone, on both sides of resolution.
 *
 * @returns The query, its decisions already in the engine's names.
 */
export function useDecisions() {
  return useQuery({ ...DECISIONS_QUERY, enabled: useRights().holdsAny(DECISIONS_RIGHTS) });
}

/** The rights the decisions are read under, any of them (`readDecisions`). */
export const DECISIONS_RIGHTS: readonly Right[] = ["acquisition.request", "acquisition.see.others"];

/**
 * Whether the decisions are still to come: their first read is out and has not failed once.
 *
 * NOT ONCE IT HAS FAILED, nor while it is then read again: what waits for them would wait for as long as nothing answers.
 *
 * @returns True until they are read, or their read fails.
 */
export function useDecisionsAwaited(): boolean {
  const read = useDecisions();
  const rights = useRights();
  // NOT FOR AN ACCOUNT THAT DOES NOT READ THEM: nothing is coming.
  if (rights.known && !rights.holdsAny(DECISIONS_RIGHTS)) return false;
  return read.isPending && read.failureCount === 0 && unreadOf(read) === null;
}

/** The decisions read as a query definition, for a panel that needs it before it draws. */
export const DECISIONS_QUERY = {
  queryKey: DECISIONS_KEY,
  right: DECISIONS_RIGHTS,
  queryFn: async () => {
    const answer = await read<{ pending: PendingDecision[]; settled: SettledDecision[] }>("/api/v1/decisions/");
    return {
      pending: answer.pending,
      settled: answer.settled,
    } satisfies Decisions;
  },
};

/**
 * Publishes the pending decisions for a synchronous reader.
 *
 * WHY A SEAM AND NOT AN IMPORT. The engine (`engine/legacy.js@c0a5062ac`) answered « does this folder
 * have a pending decision » from inside a click handler, which cannot await — and
 * it was the same question the resolution screen asks. §13 of the constitution:
 * two surfaces answering one question read the SAME code, or they will
 * diverge and the operator will see two truths.
 *
 * It reports an empty list before the query has answered, which is the answer
 * this lookup already gave for a folder with no decision. It dies with the
 * engine's own branch at L13.
 *
 * @param queryClient The cache the surfaces read.
 */
export function installDecisionLookup(queryClient: QueryClient): void {
  pendingDecisions = () =>
    (queryClient.getQueryData(DECISIONS_KEY) as Decisions | undefined)?.pending ?? [];
  settledDecisions = () =>
    (queryClient.getQueryData(DECISIONS_KEY) as Decisions | undefined)?.settled ?? [];
}

/**
 * The staged medium the decision waiting on a folder names.
 *
 * THE DECISION IS JOINED TO THE FOLDER AS THE RESOLUTION SCREEN JOINS IT (`pending-decision.ts`): by the
 * staged medium the folder's cards share, never by the decision's `folder`, which the server serves as the
 * absolute staging path and which is not the card's title.
 *
 * @param folder The folder (a card's title).
 * @param cards Every card the cache holds.
 * @returns Its `mediaId`; null where it names none; undefined where no decision waits on the folder.
 */
export function pendingMediumOf(
  folder: string,
  cards: readonly JoinedCard[] = [],
): string | null | undefined {
  const pending = pendingDecisions?.() ?? [];
  return pendingDecisionOf(pending, folder, openedMedium(folder, undefined, cards))?.mediaId;
}

/**
 * The decision waiting on a filed medium a folder names: one with no staged medium,
 * answered by its own id.
 *
 * @param folder The folder the arbitration was opened on: the library folder, or a card's title.
 * @param carried The staged medium the door carried: a card that names one is a staged folder's.
 * @param cards Every card the cache holds.
 * @returns The decision and its journey; undefined where the folder is a staged one, or nothing waits on it.
 */
export function filedDecisionOf(
  folder: string,
  carried: string | null | undefined,
  cards: readonly JoinedCard[],
): FiledDecision | undefined {
  if (typeof carried === "string") return undefined;
  const medium = openedMedium(folder, carried, cards);
  const waiting = pendingDecisionOf(pendingDecisions?.() ?? [], folder, medium, openedJourney(folder, medium, cards));
  return waiting === null || waiting.mediaId !== null ? undefined
    : { decisionId: waiting.id, journeyId: waiting.journeyId };
}

/**
 * The library folder of the filed medium a journey corrects: what the arbitration is opened on from its card.
 *
 * @param journey The journey its card carries, or null.
 * @returns The folder; undefined where no decision with no staged medium waits on that journey.
 */
export function filedFolderOf(journey: string | null): string | undefined {
  if (journey === null) return undefined;
  return (pendingDecisions?.() ?? []).find((one) => one.mediaId === null && one.journeyId === journey)?.folder;
}

/**
 * The decision a filed medium is named by, if it is by one.
 *
 * @param subject The medium.
 * @returns Its id; undefined for a medium its sheet or its folder names.
 */
function decisionNamed(subject: Exclude<Subject, string | null>): string | undefined {
  const named = "identity" in subject ? subject.identity : subject;
  return "decisionId" in named ? named.decisionId : undefined;
}

/**
 * The decision an act of the arbitration answers, waiting or settled.
 *
 * @param subject The staged medium's id, or a filed one's decision.
 * @returns It; undefined where none is held.
 */
export function decisionOf(subject: Subject | undefined): PendingDecision | SettledDecision | undefined {
  if (subject == null) return undefined;
  return [...(pendingDecisions?.() ?? []), ...(settledDecisions?.() ?? [])].find((one) =>
    typeof subject === "string" ? one.mediaId === subject : one.id === decisionNamed(subject));
}

/**
 * The settled decisions held, read outside React.
 *
 * @returns Them; none before they are read.
 */
export const settledNow = (): SettledDecision[] => settledDecisions?.() ?? [];

/** The pending decisions, read synchronously by the dying engine — filled at install. */
export let pendingDecisions: (() => PendingDecision[]) | undefined;

/** The settled decisions, read the same way. */
let settledDecisions: (() => SettledDecision[]) | undefined;
