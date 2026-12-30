// What a server event refreshes on the library.
//
// The map is domain knowledge and lives with the domain (invariant 10,
// D-L10-1). `app/live-updates.ts` names this feature and nothing more.
import type { LiveRule } from "../../lib/live-rule";

/** The listing. Its query, category, sort and reversal follow in the key. */
const ITEMS_KEY = ["/api/v1/library/items"];
/** Where each letter or month starts in that listing: the listing's own question, so its own refreshes. */
const INDEX_KEY = ["/api/v1/library/index"];
/** The categories, with their counts. */
const CATEGORIES_KEY = ["/api/v1/library/categories"];
/** What is owned but incomplete. */
const INCOMPLETE_KEY = ["/api/v1/library/incomplete"];
/** Whether one title is held — every title asked about, under one prefix. */
const MEMBERSHIP_KEY = ["/api/v1/library/membership"];

/** The identifiers several folders hold. */
const SAME_ID_KEY = ["/api/v1/library/duplicates"];

/*
 * THE LEAST TIME BETWEEN TWO READS OF THE SAME PAGE. A filing tells the index in three steps, each with its event, and
 * a scrolled listing reads every page it holds again: twenty media filed in a row asked for it at each one.
 */
const LIBRARY_EVERY_MS = 10_000;

/** What a server event refreshes on the library. */
export const libraryLiveRules: readonly LiveRule[] = [
  {
    types: ["LibraryScanCompleted", "LibraryEpisodesCorrected"],
    keys: [ITEMS_KEY, INDEX_KEY, CATEGORIES_KEY, INCOMPLETE_KEY, MEMBERSHIP_KEY, SAME_ID_KEY],
    everyMs: LIBRARY_EVERY_MS,
    because:
      "the index holds something new: a scan ended, a medium was filed, corrected into another, given its images or "
      + "its catalogue. `ItemDispatched` is not here: it comes before the index is told, and a page that reads it "
      + "then draws the former state",
  },
  {
    types: ["LibraryItemsDeleted"],
    keys: [ITEMS_KEY, INDEX_KEY, CATEGORIES_KEY, INCOMPLETE_KEY, MEMBERSHIP_KEY, SAME_ID_KEY],
    because:
      "a deleted medium leaves the listing, its category's count and what is "
      + "owned, with no scan to say so",
  },
  {
    types: ["RunSettled"],
    keys: [ITEMS_KEY, INDEX_KEY, CATEGORIES_KEY, INCOMPLETE_KEY, MEMBERSHIP_KEY, SAME_ID_KEY],
    when: (data) => data.kind === "rescrape" || data.kind === "maintenance",
    sample: { kind: "rescrape" },
    because:
      "a rescrape rewrites a title, its poster and its text; a maintenance command merges, retires or cleans rows. "
      + "Neither says anything else, and the index holds what each wrote once it ends",
  },
  {
    types: ["FilmAcquired"],
    keys: [INCOMPLETE_KEY, MEMBERSHIP_KEY],
    because:
      "completeness changed and nothing else did — the item was already in the "
      + "listing and already in its category. A rule that also refreshed those "
      + "two would be a wider invalidation for no reason, which is precisely "
      + "what this lot's « and nothing else » refuses. `SeasonAbsorbedEpisodes` "
      + "was here too and does not belong: it absorbs WANTED rows into a season "
      + "and downloads nothing, so no ownership changes — acquisition claims it",
  },
];
