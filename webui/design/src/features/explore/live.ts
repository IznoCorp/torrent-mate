// What a server event refreshes on the exploration pages: where each title stands. « Followed » moves with the follows
// themselves, read beside the list.
import { LIBRARY_EVERY_MS, type LiveRule } from "../../lib/live-rule";
import { PEOPLE_KEY, SAGAS_KEY, STUDIOS_KEY } from "../../lib/query-keys";

/** What a server event refreshes on a person's, a studio's and a saga's pages. */
export const exploreLiveRules: readonly LiveRule[] = [
  {
    types: ["ItemDispatched", "FilmAcquired", "LibraryItemsDeleted", "LibraryScanCompleted", "BackfillCompleted"],
    keys: [PEOPLE_KEY, STUDIOS_KEY, SAGAS_KEY],
    everyMs: LIBRARY_EVERY_MS,
    because: "each changes what is held, which every listed title and the head's count say",
  },
  {
    types: ["SeriesFollowed", "SeriesUnfollowed", "AcquisitionChanged"],
    keys: [PEOPLE_KEY, STUDIOS_KEY, SAGAS_KEY],
    everyMs: LIBRARY_EVERY_MS,
    because: "a follow made or left, here or by another account, moves a listed title's mark",
  },
];
