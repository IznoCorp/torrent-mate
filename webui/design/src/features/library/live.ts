// What a server event refreshes on the library.
//
// The map is domain knowledge and lives with the domain (invariant 10,
// D-L10-1). `app/live-updates.ts` names this feature and nothing more.
import { LIBRARY_EVERY_MS, showFiguresRules, type LiveRule } from "../../lib/live-rule";
import { CATEGORIES_KEY, INCOMPLETE_KEY, LIBRARY_INDEX_KEY, LIBRARY_ITEMS_KEY, MEMBERSHIP_KEY, SAME_ID_KEY } from "../../lib/query-keys";

/** What a server event refreshes on the library. */
export const libraryLiveRules: readonly LiveRule[] = [
  ...showFiguresRules(INCOMPLETE_KEY),
  {
    types: ["LibraryScanCompleted", "LibraryEpisodesCorrected", "BackfillCompleted"],
    keys: [LIBRARY_ITEMS_KEY, LIBRARY_INDEX_KEY, CATEGORIES_KEY, MEMBERSHIP_KEY, SAME_ID_KEY],
    everyMs: LIBRARY_EVERY_MS,
    because:
      "the index holds something new: a scan ended, a medium was filed, corrected into another, given its images, "
      + "its catalogue or its ids. `ItemDispatched` is not here: it comes before the index is told, and a page that reads it "
      + "then draws the former state",
  },
  {
    types: ["LibraryItemsDeleted"],
    keys: [LIBRARY_ITEMS_KEY, LIBRARY_INDEX_KEY, CATEGORIES_KEY, MEMBERSHIP_KEY, SAME_ID_KEY],
    because:
      "a deleted medium leaves the listing, its category's count and what is "
      + "owned, with no scan to say so",
  },
  {
    types: ["RunSettled"],
    keys: [LIBRARY_ITEMS_KEY, LIBRARY_INDEX_KEY, CATEGORIES_KEY, MEMBERSHIP_KEY, SAME_ID_KEY],
    when: (data) => data.kind === "rescrape" || data.kind === "maintenance",
    sample: { kind: "rescrape" },
    because:
      "a rescrape rewrites a title, its poster and its text; a maintenance command merges, retires or cleans rows. "
      + "Neither says anything else, and the index holds what each wrote once it ends",
  },
  {
    types: ["FilmAcquired"],
    keys: [MEMBERSHIP_KEY],
    because:
      "what is held changed and nothing else did — the item was already in the listing and already in its category",
  },
];
