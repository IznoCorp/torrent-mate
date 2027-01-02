// What a server event refreshes on maintenance.
import type { LiveRule } from "../../lib/live-rule";
import { DESTRUCTIVE_LOG_KEY, HISTORY_KEY, MAINTENANCE_ACTIONS_KEY, OWED_KEY, QUARANTINE_KEY } from "../../lib/query-keys";

/** The episodes the catalogue does not know, and the corrections made lately. */
const OFF_CATALOGUE_KEY = ["/api/v1/library/off-catalogue"];

/** A destructive command's last trial, read from the history. */
const TRIAL_KEY = [...HISTORY_KEY, "trial"];

/** The library's checks, and under their key each one's findings. */
const CHECKS_KEY = ["/api/v1/maintenance/checks"];

/** What a server event refreshes on maintenance. */
export const maintenanceLiveRules: readonly LiveRule[] = [
  {
    types: ["RunQueued", "RunAdmitted", "RunSettled"],
    keys: [CHECKS_KEY],
    because:
      "a check says whether a run of it waits or runs, and its settlement leaves the result and the media it found",
  },
  {
    types: ["RunQueued", "RunAdmitted", "RunSettled"],
    keys: [MAINTENANCE_ACTIONS_KEY],
    because:
      "an action says whether it can run NOW (`unavailable`, K8-G4): an "
      + "identical one waiting or running makes it a duplicate, and its "
      + "settlement frees it",
  },
  {
    types: ["RunSettled"],
    keys: [DESTRUCTIVE_LOG_KEY],
    because:
      "a maintenance run that deletes or moves writes the journal and "
      + "dispatches nothing; its settlement does not say which it was",
  },
  {
    types: ["RunSettled"],
    keys: [TRIAL_KEY],
    because:
      "a trial that settles opens « Lancer pour de vrai » (O-3), with the "
      + "panel it was asked from still open",
  },
  {
    types: ["RunSettled", "TrailerDownloaded", "OwedTried", "LibraryItemsDeleted"],
    keys: [OWED_KEY],
    because:
      "the hourly retry settles with what it obtained and what it dates anew, and a medium deleted misses nothing any more",
  },
  {
    types: ["OffCatalogueAnswered", "LibraryEpisodesCorrected", "LibraryItemsDeleted", "ItemDispatched", "LibraryScanCompleted"],
    keys: [OFF_CATALOGUE_KEY],
    because:
      "an episode answered, corrected, deleted, filed or read by a scan enters or leaves the queue of those the catalogue does "
      + "not know, on every screen that shows it",
  },
  {
    types: ["StagingChanged", "LibraryItemsDeleted", "LibraryEpisodesCorrected"],
    keys: [DESTRUCTIVE_LOG_KEY],
    because:
      "a staged folder discarded or deleted, a library deletion and an episode renamed are "
      + "each journaled; a folder moved by hand reads the journal again and finds it as it was",
  },
  {
    types: ["StagingChanged"],
    keys: [QUARANTINE_KEY],
    because: "a medium set aside enters the quarantine, and an entry deleted leaves it",
  },
  {
    types: ["RunQueued", "RunAdmitted", "RunProgressed", "RunSettled"],
    keys: [QUARANTINE_KEY],
    when: (data) => data.kind === "act",
    sample: { kind: "act" },
    because:
      "an entry whose deletion or return waits its turn says so and offers neither again; done or taken back, the act's "
      + "end is what gives it back, on every screen",
  },
  {
    types: ["ItemDispatched"],
    keys: [DESTRUCTIVE_LOG_KEY],
    // A `moved` DESTROYS NOTHING and journals nothing; the event carries which
    // it was.
    when: (data) => data.action === "replaced" || data.action === "merged",
    sample: { action: "replaced" },
    because:
      "a dispatch that REPLACED an existing folder is a destruction, and §7 "
      + "requires it leave a trace in the append-only journal — a journal that "
      + "only fills on reload is a journal nobody watches",
  },
];
