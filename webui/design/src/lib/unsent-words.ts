// What a gesture says when its write got no answer and is never kept.
//
// A write the table (`write-holding.ts`) says is never held leaves now or not at all: with no answer
// from the network nothing was sent and nothing will be sent later, and the screen rolls back. The
// words are an EXISTING string, the interface's own for a write whose network did not answer; a refusal
// the server DID answer keeps its own, in its code's words.
import i18next from "i18next";
import { failureWords, refusalCode, refusalKey, refusalWords } from "./refusal";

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

/** The refusals whose own words already say that nothing was deleted. */
const SAYS_NOTHING_WENT: readonly string[] = [
  "library.obligations_unreadable", "library.folders_changed", "library.folder_unreadable",
  "library.kept_video_unsound", "media.ambiguous",
];

/**
 * Whether a failed deletion is known to have deleted nothing.
 *
 * THE SERVER REFUSES BEFORE IT TOUCHES A FILE, under a code it owns or with a status of the asking: a refusal means
 * that nothing went. A breakdown — `internal`, a proxy's status, no answer at all — may come after a folder has gone.
 *
 * @param failure What `send()` threw.
 * @returns True when the server refused; false when nothing is known.
 */
export function isDeletionRefused(failure: unknown): boolean {
  const status = (failure as { status?: unknown } | null | undefined)?.status;
  if (typeof status !== "number") return false;
  const code = refusalCode(failure);
  return status < SERVER_ERROR || (code !== undefined && code !== "internal" && i18next.exists(refusalKey(code)));
}

/**
 * Says what became of a deletion the server did not carry out, or did not confirm.
 *
 * @param failure What `send()` threw.
 * @param refused The surface's own words for a refusal without a code, which say that nothing was deleted.
 * @returns Why, and that nothing was deleted when that is known; else that it is not known, and to look again.
 */
export function deletionFailureWords(failure: unknown, refused: string): string {
  if (!isDeletionRefused(failure)) return i18next.t("verbs.library.deleteUnknown");
  const words = refusalWords(failure, refused);
  const code = refusalCode(failure);
  const isSaid = words === i18next.t(refused) || (code !== undefined && SAYS_NOTHING_WENT.includes(code));
  return isSaid ? words : `${words} ${i18next.t("verbs.library.deleteNothingWent")}`;
}
