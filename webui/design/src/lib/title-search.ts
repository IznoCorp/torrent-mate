// The search of every list the interface filters itself — ONE rule, the server's own for the library
// (`personalscraper/core/title_search.py`): what is typed in one field finds what it finds in another.
//
// `contract/title-search-cases.json` HOLDS THE TWO TOGETHER: both are tested on its cases, and it is where the rule is
// read. Accents, case, punctuation, apostrophes, hyphens and the order of the words do not count; each word typed is
// found at the start of a word, or over several words when punctuation alone parts them (« spiderman »); the whole
// typed without its spaces is found too; the best answers come first.

/** What Unicode's decomposition does not split, spelt as it is typed. */
const SPELT: Record<string, string> = {
  œ: "oe", æ: "ae", ø: "o", ß: "ss", ł: "l", đ: "d", ð: "d", þ: "th", ı: "i", ς: "σ",
};
const UNSPLIT = new RegExp(`[${Object.keys(SPELT).join("")}]`, "g");

/** What nobody sees, the direction marks a provider writes ahead of a title among them: as `core/visible_text.py`. */
const INVISIBLE = /[\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]/g;

const WORD = /[\p{L}\p{N}]+/gu;

/** The ranks of an answer, the best first. */
const WHOLE = 0;
const OPENS = 1;
const SIDE_BY_SIDE = 2;
const EACH_WORD = 3;
const WITHOUT_SPACES = 4;

/** A text cut into its words. */
type Cut = {
  /** The words, nothing between them. */
  joined: string;
  /** Where each word starts in `joined`, and where the last word that punctuation alone parts from it ends. */
  words: { start: number; block: number }[];
  /** Where each word ends. */
  ends: Set<number>;
};

/**
 * Drops accents, case and what nobody sees, and spells ligatures out.
 *
 * @param text Any text.
 * @returns The folded text, its punctuation kept.
 */
function folded(text: string): string {
  return text.replace(INVISIBLE, "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase()
    .replace(UNSPLIT, (letter) => SPELT[letter] ?? letter);
}

/**
 * Cuts a text into words.
 *
 * @param text The text.
 * @returns Its words.
 */
function cut(text: string): Cut {
  let joined = "";
  const words: Cut["words"] = [];
  const ends = new Set<number>();
  for (const block of folded(text).split(/\s+/)) {
    const starts: number[] = [];
    for (const word of block.match(WORD) ?? []) {
      starts.push(joined.length);
      joined += word;
      ends.add(joined.length);
    }
    for (const start of starts) words.push({ start, block: joined.length });
  }
  return { joined, words, ends };
}

/**
 * How well a text answers the words typed.
 *
 * @param text The text looked at.
 * @param typed The words typed, folded; at least one.
 * @returns The rank, the best the lowest; null when it does not answer.
 */
function rankOf(text: string, typed: readonly string[]): number | null {
  const { joined, words, ends } = cut(text);
  const whole = typed.join("");
  if (joined === whole) return WHOLE;
  const beside = words.filter(({ start }) => joined.startsWith(whole, start)).map(({ start }) => start);
  const each = typed.every((word) => words.some(({ start, block }) => joined.startsWith(word, start)
    && (start + word.length <= block || ends.has(start + word.length))));
  if (each) return beside.includes(0) ? OPENS : beside.length > 0 ? SIDE_BY_SIDE : EACH_WORD;
  return beside.some((start) => ends.has(start + whole.length)) ? WITHOUT_SPACES : null;
}

/**
 * Whether a text typed holds a word to look for: spaces and punctuation alone filter nothing.
 *
 * @param typed What was typed.
 * @returns True when it does.
 */
export function saysSomething(typed: string): boolean {
  return /[\p{L}\p{N}]/u.test(typed);
}

/**
 * The items a search keeps, the best answers first, and among equals in the order given.
 *
 * @param items The items, in the order the list has with no search.
 * @param textsOf What an item is found by, the text its reader sees first.
 * @param typed What was typed; with no word in it every item is kept, in its order.
 * @returns A new array: the items kept.
 */
export function searched<Item>(
  items: readonly Item[], textsOf: (item: Item) => readonly (string | null | undefined)[], typed: string,
): Item[] {
  const words = folded(typed).match(WORD) ?? [];
  if (words.length === 0) return [...items];
  const ranked: { item: Item; rank: number }[] = [];
  for (const item of items) {
    const ranks = textsOf(item).flatMap((text, index) => {
      const rank = text ? rankOf(text, words) : null;
      return rank === null ? [] : [2 * rank + (index > 0 ? 1 : 0)];
    });
    if (ranks.length > 0) ranked.push({ item, rank: Math.min(...ranks) });
  }
  return ranked.sort((left, right) => left.rank - right.rank).map(({ item }) => item);
}
