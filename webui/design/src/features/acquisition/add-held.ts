// WHICH SEARCH RESULTS THE « + » SCREEN DOES NOT ADD: a film the library already holds.
//
// Read by the result's panel (which then offers no act), by its verb (which refuses) and by the
// label (which promises no question): one test, so the three cannot disagree.
import type { SearchResult } from "./types";

/**
 * Whether adding a result would have to replace what the library holds.
 *
 * A film the library holds is one file: a second acquisition of it is a replacement, which no
 * server operation performs yet. A show the library holds is followed all the same: its follow
 * brings the episodes that are missing and replaces none.
 *
 * @param result A search result.
 * @returns True for a film the library already holds.
 */
export function replacesHeld(result: SearchResult): boolean {
  return result.owned && result.kind === "movie";
}
