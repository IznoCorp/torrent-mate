// A read that FAILED and left nothing to draw, for the surface that says it.
//
// NOT ONE WHOSE DATA THE CACHE STILL HOLDS: a refused re-reading keeps what was drawn, and that stays drawn.

import { isRequestFailure } from "./query-client";

/** The status a read the account has no right to is refused with. */
const FORBIDDEN = 403;

/** Why nothing was read, and how to read it again. */
export type Unread = { failure: unknown; retry: () => void };

/**
 * What a surface says of a read that failed.
 *
 * @param query The read, as its hook answers it.
 * @returns Why it failed and how to ask it again; null while it is out, and once it has answered.
 */
export function unreadOf(query: { data: unknown; isError: boolean; error: unknown; refetch: () => unknown }): Unread | null {
  return query.isError && query.data === undefined
    ? { failure: query.error ?? undefined, retry: () => void query.refetch() } : null;
}

/**
 * Whether a read was refused by the account's rights: what it holds is not this reader's to be told of.
 *
 * @param failure Why the read failed.
 * @returns True for that refusal.
 */
export function isForbidden(failure: unknown): boolean {
  return isRequestFailure(failure) && failure.status === FORBIDDEN;
}
