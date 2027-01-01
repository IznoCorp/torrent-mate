// HOW THE MÉDIATHÈQUE MAY BE SORTED — the ways, and what each is called.
//
// The engine carried this as `TRIS`, a table of three keys each with its two
// directions, and the register classes it `interface`: the ORDER is the
// library's own vocabulary and the NAMES are the operator's words. Neither is
// an answer a server sends.
//
// SPLIT ON THE LINE THE LANGUAGE RULE DRAWS, as the maintenance risks were: the
// keys are code — they are what the store holds and what `data-setsort`
// carries — and the six names are interface text, in `fr.json`.
//
// The feature owns the answer; its panel and verbs import it.
import i18next from "i18next";
import { LIBRARY_SORTS } from "../../lib/addresses";
import { isDesktop } from "../../lib/desk";
import { tabMemory } from "../../lib/tab-memory";

/**
 * The sort keys, in the order the panel offers them.
 *
 * THE ORDER IS THE DECLARATION'S, and it is drawn: the panel lists recent
 * first, then alphabetical, and what is missing last. A `Object.keys` over the
 * resource bundle would make the drawing depend on how a translator's file
 * happens to be written.
 */
export const SORT_KEYS = LIBRARY_SORTS;

/** The orders a phone's panel does not offer: they are the table's columns, and a phone draws no table. */
const COLUMN_SORTS: ReadonlySet<string> = new Set(["year", "kind"]);

/**
 * The orders the sort panel offers here.
 *
 * @param inForce The order the list is in: always offered, or the panel would check none.
 * @returns Every order on a desktop; on a phone, those of its list.
 */
export function offeredSorts(inForce: string): readonly (typeof SORT_KEYS)[number][] {
  return SORT_KEYS.filter((key) => !COLUMN_SORTS.has(key) || key === inForce || isDesktop());
}

/**
 * What a press on a column's header asks: its own order, and the other way round once the list is in it.
 *
 * @param column The column's order.
 * @param state The store's two sort fields.
 * @returns Whether the order is then reversed.
 */
export function columnReversed(column: string, state: Record<string, unknown>): boolean {
  return state.sortKey === column && !state.sortReversed;
}

/** The orders a landmark serves: letters for a title, months for the date added. How much is missing has none. */
export const INDEXED_SORTS: ReadonlySet<string> = new Set([SORT_KEYS[0], SORT_KEYS[1]]);

/** The two directions every sort key offers. */
export const SORT_DIRECTIONS = ["normal", "inverse"] as const;

export type SortWay = { normal: string; inverse: string };

/** What marks a kept sort as reversed: the key, then this. */
const REVERSED = ":inverse";

/**
 * THE SORT STAYS ON THIS DEVICE, as its panel's note says: the way chosen last, its direction with it, is kept in
 * the browser's storage and read back when the document opens. It was held in memory only, so a reload returned
 * to the first way under a note saying it stayed (preprod reading, 2026-12-26).
 */
const SORT_MEMORY = tabMemory(
  "library-sort",
  SORT_KEYS[0],
  new Set(SORT_KEYS.flatMap((key) => [key, key + REVERSED])),
);

/**
 * Keeps the sort just chosen for the next opening on this device.
 *
 * @param key The way chosen; one the library does not offer is not kept.
 * @param reversed Whether its inverse direction was chosen.
 */
export function rememberSort(key: string, reversed: boolean): void {
  SORT_MEMORY.remember(reversed ? key + REVERSED : key);
}

/**
 * The sort the library opens on: the one chosen last on this device, or the first way.
 *
 * @returns The store's two sort fields.
 */
export function rememberedSort(): { sortKey: string; sortReversed: boolean } {
  const kept = SORT_MEMORY.remembered();
  const sortReversed = kept.endsWith(REVERSED);
  return { sortKey: sortReversed ? kept.slice(0, -REVERSED.length) : kept, sortReversed };
}

/**
 * The order the lens in force asks its listing in.
 *
 * « RÉCENTS » IS ALWAYS THE LAST ADDED FIRST, whatever « Médias » is sorted by: the lens draws no sort control, so
 * the A to Z chosen beside it reordered it without a word and it no longer showed what is recent (preprod reading,
 * 2026-12-27). The list, its pill's count and its panel read the order here, so they ask one same listing.
 *
 * @param state The store's lens and its two sort fields.
 * @returns The sort key and whether it is reversed.
 */
export function listingOrder(state: Record<string, unknown>): {
  sort: string;
  reversed: boolean;
} {
  if (state.libLens === "rec") return { sort: SORT_KEYS[0], reversed: false };
  return { sort: String(state.sortKey ?? ""), reversed: Boolean(state.sortReversed) };
}

/**
 * What each way of sorting is CALLED, both directions.
 *
 * Returns:
 *     One entry per key, in the declared order.
 */
export function sortWays(): Record<string, SortWay> {
  const named: Record<string, SortWay> = {};
  for (const key of SORT_KEYS) {
    named[key] = {
      normal: i18next.t(`panels.sort.ways.${key}.normal`),
      inverse: i18next.t(`panels.sort.ways.${key}.inverse`),
    };
  }
  return named;
}

declare global {
  interface Window {
    /** What each way of sorting is called — read by the dying engine and by a rule. */
    __sortWays?: () => Record<string, SortWay>;
  }
}
