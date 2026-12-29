// A read that FAILED and has answered nothing since, for every surface that depends on it.
//
// THE ONE RULE: such a read is never told as « none », and an act that depends on it is not offered as if it were known.
// IT HOLDS WHILE THE READ IS ASKED AGAIN: the query library then drops the error and says « pending », as for a read never
// made, and a surface that looked at the error alone answered « none » from the tap on « Réessayer » to the answer.
//
// NOT ONE WHOSE DATA THE CACHE STILL HOLDS: a refused re-reading keeps what was drawn, and that stays drawn.
import type { QueryClient } from "@tanstack/react-query";

/** Why nothing was read, whether it is being read again, and how to read it again. */
export type Unread = {
  /** The refusal, undefined while the read is asked again. */
  failure: unknown;
  again: boolean;
  retry: () => void;
};

/** What a read's hook answers that says it. */
type Read = {
  data: unknown; isError: boolean; error: unknown; errorUpdateCount: number; refetch: () => unknown;
};

/**
 * What a surface says of reads it cannot do without, once one has failed.
 *
 * @param queries The reads, as their hooks answer them.
 * @returns What is unread of them, as one; null while none has failed, and once those that had have answered.
 */
export function unreadOf(...queries: Read[]): Unread | null {
  return unreadAmong(...queries.map((query) => query.data === undefined && (query.isError || query.errorUpdateCount > 0)
    ? { failure: query.error ?? undefined, again: !query.isError, retry: () => void query.refetch() } : null));
}

/**
 * Several unread reads as one: one surface says them, and its retry asks each again.
 *
 * @param unread What is unread of each, null for one that is not.
 * @returns The one; null when all were read.
 */
export function unreadAmong(...unread: (Unread | null)[]): Unread | null {
  const left = unread.filter((one) => one !== null);
  // A REFUSAL IS SAID BEFORE A READ STILL OUT.
  const [first] = [...left.filter((one) => !one.again), ...left];
  return first === undefined ? null
    : { failure: first.failure, again: first.again, retry: () => left.forEach((one) => one.retry()) };
}

/**
 * The same rule for what reads the cache with no hook: a panel, a card's markup.
 *
 * @param client The cache.
 * @param queryKey The read's key.
 * @returns True when it failed and has answered nothing since.
 */
export function unreadIn(client: QueryClient | undefined, queryKey: readonly unknown[]): boolean {
  const state = client?.getQueryState(queryKey);
  return state !== undefined && state.data === undefined && (state.status === "error" || state.errorUpdateCount > 0);
}
