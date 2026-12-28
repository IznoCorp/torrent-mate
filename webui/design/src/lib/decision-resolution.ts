// Which decision an identity answers, and the one request that applies it.
//
// ITS OWN MODULE because the queue's is at its size ceiling, and only its acts call this.
import type { QueryClient } from "@tanstack/react-query";
import type { Schemas } from "./contract-schemas";
import { read } from "./query-client";

/** How an identity was reached: one the decision offered, or one a search found (`resolveDecision`'s `via`). */
type IdentityRoute = Schemas["DecisionRoute"];

/**
 * The identity a folder is answered with: the provider's id of the chosen medium.
 *
 * It is what `resolveDecision` applies; a title alone applies nothing (`continueStagedMedia` logs it
 * `choice_not_applied`).
 */
export type Identity = { provider: string; providerId: number; via: IdentityRoute };

/** The key the decisions are cached under (the address, deliberately: `features/acquisition/decision-queries.ts`). */
export const DECISIONS_KEY = ["/api/v1/decisions/"];

/** The state of a decision whose folder a person left as it is, the contract's own token. */
const LEFT: Schemas["DecisionState"] = "dismissed";

/** The one send that applies a choice: the decision's resolve, and what it carries. */
export type Resolution = { address: string; body: Identity };

/** What the decisions read answers with, as the interface's own query shapes it. */
type DecisionsRead = { pending: Schemas["PendingDecision"][]; settled: Schemas["SettledDecision"][] };

/**
 * The decision a staged medium's identity answers: the one that waits on it, else the one left as it was.
 *
 * A FOLDER LEFT AS IT IS IS ANSWERED BY ITS OWN DECISION, which « Laisser tel quel » dismissed: the server takes
 * the folder up again with it. None was found there, and the identity was then dropped for a « continue ».
 *
 * THE CACHE IS ASKED FIRST, THEN THE SERVER: the decisions read is cached for good and refreshed by
 * events, so a cache that is empty, not loaded yet or behind holds no proof that none waits. Only the
 * server's answer says so; one that fails says nothing, and the folder is then only continued.
 *
 * @param queryClient The cache.
 * @param mediaId The staged medium.
 * @returns The decision, or undefined where none waits on the medium.
 */
async function decisionWaitingOn(
  queryClient: QueryClient,
  mediaId: string,
): Promise<{ id: string } | undefined> {
  const waiting = (answer: Partial<DecisionsRead> | undefined): { id: string } | undefined =>
    answer?.pending?.find((decision) => decision.mediaId === mediaId) ??
    answer?.settled?.find((decision) => decision.mediaId === mediaId && decision.state === LEFT);
  const known = waiting(queryClient.getQueryData<DecisionsRead>(DECISIONS_KEY));
  if (known !== undefined) return known;
  try {
    return waiting(
      await queryClient.fetchQuery({
        queryKey: DECISIONS_KEY,
        queryFn: () => read<DecisionsRead>("/api/v1/decisions/"),
        staleTime: 0,
      }),
    );
  } catch {
    return undefined;
  }
}

/**
 * Whether the decisions held say that one waits on a staged medium.
 *
 * @param queryClient The cache.
 * @param mediaId The staged medium, or null where nothing names it.
 * @returns True when one does; false too where the cache holds none.
 */
export function decisionHeldWaits(queryClient: QueryClient, mediaId: string | null): boolean {
  const held = queryClient.getQueryData<Partial<DecisionsRead>>(DECISIONS_KEY);
  return mediaId !== null && (held?.pending ?? []).some((decision) => decision.mediaId === mediaId);
}

/**
 * What applies the choice of a staged medium, when a decision waits on it and its identity is known.
 *
 * THE IDENTITY IS WHAT THE TAP CARRIED — a search result's ids, a candidate's provider and id — and
 * never a title looked up in the decision: two candidates can share a title.
 *
 * @param queryClient The cache.
 * @param mediaId The staged medium, or null where the card names none.
 * @param identity The identity the tap carried, if any.
 * @returns The resolve to send; undefined where no identity was carried or no decision waits, and the
 *   folder is then only continued.
 */
export async function resolutionOf(
  queryClient: QueryClient,
  mediaId: string | null,
  identity: Identity | undefined,
): Promise<Resolution | undefined> {
  if (mediaId === null || identity === undefined) return undefined;
  const waiting = await decisionWaitingOn(queryClient, mediaId);
  if (waiting === undefined) return undefined;
  return { address: `/api/v1/decisions/${encodeURIComponent(waiting.id)}/resolve`, body: identity };
}
