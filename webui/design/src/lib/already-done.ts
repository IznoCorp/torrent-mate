// WHAT ANOTHER PERSON DID FIRST IS SAID AS DONE. An act on a staged folder or a quarantine entry that is gone answers
// `media.not_found`, whose own words speak of the library and a provider: the second reader was told « Ce média est
// inconnu » of a folder someone had just set aside.
import i18next from "i18next";

import { refusalCode } from "./refusal";

/** What was asked for, and the words for its being done already. */
const WORDS = {
  setAside: "acts.alreadyDone.setAside",
  restored: "acts.alreadyDone.restored",
  sorted: "acts.alreadyDone.sorted",
  quarantine: "acts.alreadyDone.quarantine",
} as const;

/** What an act was asked of. */
export type AlreadyDonePlace = keyof typeof WORDS;

/**
 * The words for an act refused because it was done already.
 *
 * @param failure The refused answer, or a queued act's reason as `{ code }`.
 * @param place What was asked.
 * @returns The sentence, or undefined for any other refusal.
 */
export function alreadyDoneWords(failure: unknown, place: AlreadyDonePlace): string | undefined {
  return refusalCode(failure) === "media.not_found" ? i18next.t(WORDS[place]) : undefined;
}

/** A send refused because it was done already, carrying its words. */
export class AlreadyDone extends Error {}
