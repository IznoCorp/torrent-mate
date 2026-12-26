// WHICH SEARCH RESULTS THE « + » SCREEN DOES NOT ADD: a film the library already holds.
//
// Read by the result's panel (which offers « Remplacer… » in place of the add), by the add verb
// (which refuses) and by the replacement (which confirms first): one test, so they cannot disagree.
import type { SearchResult } from "./types";

/**
 * Whether adding a result would have to replace what the library holds.
 *
 * A film the library holds is one file: a second acquisition of it is a replacement, asked by
 * its own confirmed act (`replace-film.ts`), never by the add. A show the library holds is
 * followed all the same: its follow brings the episodes that are missing and replaces none.
 *
 * @param result A search result.
 * @returns True for a film the library already holds.
 */
export function replacesHeld(result: SearchResult): boolean {
  return result.owned && result.kind === "movie";
}
