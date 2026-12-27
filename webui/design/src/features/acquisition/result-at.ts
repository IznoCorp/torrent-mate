// THE SEARCH RESULT AN ACT NAMES, whichever list of the « + » screen drew it.
//
// THE SCREEN DRAWS TWO LISTS: what the typed title found, and what the typed identifier names. A row of either opens
// the same panel and carries the same acts, so the position they carry says which list it is in: a bare number for
// the title's, `id-<number>` for the identifier's.
import { searchResults } from "./search-queries";
import { foundById } from "./by-id-search";
import type { SearchResult } from "./types";

/** What the position of a result named by its identifier starts with. */
const BY_ID = "id-";

/**
 * The position an act carries for a result the identifier named.
 *
 * @param index Its index in that list.
 * @returns The position.
 */
export function positionById(index: number): string {
  return `${BY_ID}${index}`;
}

/**
 * The result a position names.
 *
 * @param position The position, as a panel or an act carries it.
 * @returns The result, or undefined when its list no longer holds it.
 */
export function resultAt(position: string): SearchResult | undefined {
  return position.startsWith(BY_ID)
    ? foundById()[Number(position.slice(BY_ID.length))]
    : searchResults?.()?.results?.[Number(position)];
}
