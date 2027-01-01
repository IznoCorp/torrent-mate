// HOW A TITLE IS FILED, and which letter it is filed under.
//
// ONE RULE FOR EVERY LIST SORTED BY TITLE. The server orders the library with it
// (`personalscraper/indexer/library_view.py`, `french_key`) and the lists the
// interface orders itself read it here: accents and case say nothing, nor does
// one French article opening the title — « Le Kid » stands under K. An English
// « The » is kept: it is a word of the title like another.
//
// THE LETTER IS READ OFF THE SAME KEY THE ORDER COMPARES, so the scroll index
// never names a letter its rows are not under.

/** A French article opening a title, once folded. What follows must be a word: « Un + une » keeps its first one. */
const LEADING_ARTICLE = /^(?:(?:les?|la|une?|des)\s+|l\s*['\u2019]\s*)(?=[\p{L}\p{N}])/iu;

/** The letters written as two, which no accent stripping takes apart. */
const LIGATURES: Readonly<Record<string, string>> = { "œ": "oe", "æ": "ae", "Œ": "OE", "Æ": "AE" };

/** What a title no Latin letter opens is filed under: a digit, a sign, another alphabet. */
export const NO_LETTER = "#";

/**
 * A title without the French article that opens it.
 *
 * @param title The title.
 * @returns What it is filed under.
 */
export function filedTitle(title: string): string {
  return title.normalize("NFC").replace(LEADING_ARTICLE, "");
}

/**
 * Compares two titles as a French shelf files them.
 *
 * @param left One title.
 * @param right The other.
 * @returns The comparison; the whole titles decide between two filed the same.
 */
export function compareTitles(left: string, right: string): number {
  return filedTitle(left).localeCompare(filedTitle(right), "fr") || left.localeCompare(right, "fr"); // title-ok: the order two titles are listed in
}

/**
 * The letter a title is filed under.
 *
 * @param title The title.
 * @returns `A` to `Z`, or `#`.
 */
export function titleLetter(title: string): string {
  const first = filedTitle(title).normalize("NFD").replace(/\p{M}/gu, "").charAt(0);
  const letter = (LIGATURES[first] ?? first).charAt(0).toUpperCase();
  return letter >= "A" && letter <= "Z" ? letter : NO_LETTER;
}
