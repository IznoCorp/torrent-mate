// A dead download whose replacement the reswitch holds back (row 954): the words, said once.
//
// THE SERVER DERIVES THE FACT ONCE (`acquire/_reswitch.py` records it, `ReplacementWithheld` in the contract
// carries it) and the screens only draw it: the downloads tab's card and sheet, and the journey's « téléchargement »
// rung, read their words from here, so a cause is never spelled twice. Each screen passes the date format its sheet
// already uses.
import i18next from "i18next";
import type { Schemas } from "./contract-schemas";

/** What the server serves of a held-back replacement. */
export type ReplacementWithheld = Schemas["ReplacementWithheld"];

/** The cause the sheets fall back on for a code this build does not spell. */
const UNKNOWN_CAUSE = "unknown";

/**
 * A date that does not break across two lines: « 22 décembre, 14 h 46 » left « 46 » alone on the next line of a
 * phone's sheet.
 *
 * @param text The date, as its sheet says it.
 * @returns The same date, its spaces unbreakable.
 */
function unbroken(text: string): string {
  return text.replace(/ /g, "\u00a0");
}

/**
 * The chip a card wears while its replacement is held back.
 *
 * @returns The chip's word, also the legend's.
 */
export function withheldChip(): string {
  return i18next.t("surfaces.withheld.chip");
}

/**
 * The sentence a card says: since when its replacement is held back (the cause is its sheet's).
 *
 * @param withheld The record the server served.
 * @param date How the card says a date (epoch seconds).
 * @param onOneLine Whether it must hold on one line of a card.
 * @returns The sentence.
 */
export function withheldSince(
  withheld: ReplacementWithheld, date: (epochSeconds: number) => string, onOneLine = false,
): string {
  return i18next.t(onOneLine ? "surfaces.withheld.sinceCard" : "surfaces.withheld.since", { since: unbroken(date(withheld.since)) });
}

/**
 * The two sentences a sheet says about a held-back replacement: since when, then the cause last read and when.
 *
 * AN UNKNOWN CAUSE IS SAID UNKNOWN, never dropped nor shown as its code: a server newer than this build may
 * name a cause the build has no sentence for.
 *
 * @param withheld The record the server served.
 * @param date How the sheet says a date (epoch seconds).
 * @returns The sentences, the start first.
 */
export function withheldSentences(withheld: ReplacementWithheld, date: (epochSeconds: number) => string): string[] {
  const key = `surfaces.withheld.causes.${withheld.reason}`;
  const cause = i18next.exists(key) ? i18next.t(key) : i18next.t(`surfaces.withheld.causes.${UNKNOWN_CAUSE}`);
  return [
    withheldSince(withheld, date),
    i18next.t("surfaces.withheld.cause", { readAt: unbroken(date(withheld.readAt)), cause }),
  ];
}
