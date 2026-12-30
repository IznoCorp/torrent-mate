// What a server event refreshes on the library.
//
// The map is domain knowledge and lives with the domain (invariant 10,
// D-L10-1). `app/live-updates.ts` names this feature and nothing more.
import { FIGURES_EVERY_MS, LIBRARY_EVERY_MS, type LiveRule } from "../../lib/live-rule";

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

/** What a server event refreshes on the library. */
export const libraryLiveRules: readonly LiveRule[] = [
  {
    types: ["GrabSucceeded", "GrabFailed", "GrabReswitched", "TorrentRemoved", "TunnelQueued", "TunnelProgressed",
            "TunnelClosed", "TunnelDone", "LibraryScanCompleted", "LibraryEpisodesCorrected", "BackfillCompleted"],
    keys: [INCOMPLETE_KEY],
    everyMs: FIGURES_EVERY_MS,
    because:
      "an incomplete show says what it holds, what is on its way and, by their absence, what it misses: the follows' "
      + "own figures, read at the same events so the two lists never say two counts",
  },
  {
    types: ["LibraryScanCompleted", "LibraryEpisodesCorrected", "BackfillCompleted"],
    keys: [ITEMS_KEY, INDEX_KEY, CATEGORIES_KEY, MEMBERSHIP_KEY, SAME_ID_KEY],
    everyMs: LIBRARY_EVERY_MS,
    because:
      "the index holds something new: a scan ended, a medium was filed, corrected into another, given its images, "
      + "its catalogue or its ids. `ItemDispatched` is not here: it comes before the index is told, and a page that reads it "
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
