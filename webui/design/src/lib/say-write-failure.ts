// What a write that did not happen is said with, for a verb that draws no line of its own.
//
// A REFUSAL NOBODY HANDLES IS A CONTROL THAT DOES NOTHING (row 666): a lever tapped and refused left the
// screen as it was, with no word. The sentence is the refusal's own, by its code, else a server failure's;
// a write no server answered and that could not be kept says the network did not answer.
import i18next from "i18next";

import { failureWords } from "./refusal";
import { toast } from "./shell-doors";

/** What is said of a write no server answered: nothing was done. */
const UNANSWERED = "verbs.acquisition.failed";

/** What is said of a write the outbox keeps: it has not left yet. */
const KEPT = "verbs.acquisition.held";

/**
 * Says, in a toast, that a write is kept for the network's return (row 850): a held act is not a done one.
 */
export function sayWriteHeld(): void {
  toast?.show({ message: i18next.t(KEPT) });
}

/**
 * Says, in a toast, why a write did not happen.
 *
 * @param failure What the write was refused with, or what it threw.
 */
export function sayWriteFailure(failure: unknown): void {
  toast?.show({ message: failureWords(failure) ?? i18next.t(UNANSWERED) });
}
