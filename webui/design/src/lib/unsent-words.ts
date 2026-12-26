// What a gesture says when its write got no answer and is never kept.
//
// A write the table (`write-holding.ts`) says is never held leaves now or not at all: with no answer
// from the network nothing was sent and nothing will be sent later, and the screen rolls back. The
// words are an EXISTING string, the interface's own for a write whose network did not answer; a refusal
// the server DID answer keeps its own, in its code's words.
import i18next from "i18next";
import { failureWords, refusalWords } from "./refusal";

/** The words for a never-held write the network did not answer: nothing was done, and nothing will be later. */
const UNSENT = "verbs.acquisition.failed";

/** The first status by which a server says IT failed, whatever was asked. */
const SERVER_ERROR = 500;

/**
 * Says why a never-held write did not happen.
 *
 * @param failure What `send()` threw: the server's refusal, or what the network threw.
 * @param refused The surface's own words for a refusal that carries no code the interface knows.
 * @returns The refusal's words when the server refused, a server failure's when it broke down without a
 *     code, else the words for a write that was not sent.
 */
export function neverHeldWords(failure: unknown, refused: string): string {
  // ANSWERED = a status came back, whatever else the body carried: what `send()` throws for a network
  // that gave none (a `TypeError`) has none.
  const status = (failure as { status?: unknown } | null | undefined)?.status;
  if (typeof status !== "number") return i18next.t(UNSENT);
  // A SERVER THAT BROKE DOWN REFUSED NOTHING: a proxy's 502 was said as a change beyond the reader's rights.
  if (status >= SERVER_ERROR) return failureWords(failure) ?? i18next.t(UNSENT);
  return refusalWords(failure, refused);
}
