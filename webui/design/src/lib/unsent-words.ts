// What a gesture says when its write got no answer and is never kept.
//
// A write the table (`write-holding.ts`) says is never held leaves now or not at all: with no answer
// from the network nothing was sent and nothing will be sent later, and the screen rolls back. The
// words are an EXISTING string, the interface's own for a write whose network did not answer; a refusal
// the server DID answer keeps its own, in its code's words.
import i18next from "i18next";
import { refusalWords } from "./refusal";

/** The words for a never-held write the network did not answer: nothing was done, and nothing will be later. */
const UNSENT = "verbs.acquisition.failed";

/**
 * Says why a never-held write did not happen.
 *
 * @param failure What `send()` threw: the server's refusal, or what the network threw.
 * @param refused The surface's own words for a refusal that carries no code the interface knows.
 * @returns The refusal's words when the server answered, else the words for a write that was not sent.
 */
export function neverHeldWords(failure: unknown, refused: string): string {
  // ANSWERED = a status came back, whatever else the body carried: what `send()` throws for a network
  // that gave none (a `TypeError`) has none.
  const answered = typeof (failure as { status?: unknown } | null)?.status === "number";
  return answered ? refusalWords(failure, refused) : i18next.t(UNSENT);
}
