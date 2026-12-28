// What a server event refreshes on maintenance.
import type { LiveExemptions, LiveRule } from "../../lib/live-rule";

/** The actions, and whether each can run now. */
const ACTIONS_KEY = ["/api/v1/maintenance/actions"];
/** The append-only record of what was destroyed, by whom and when. */
const DESTRUCTIVE_LOG_KEY = ["/api/v1/maintenance/destructive-log"];

/** The episodes the catalogue does not know, and the corrections made lately. */
const OFF_CATALOGUE_KEY = ["/api/v1/library/off-catalogue"];

/** A destructive command's last trial, read from the history. */
const TRIAL_KEY = ["/api/v1/pipeline/history", "trial"];

/** What a server event refreshes on maintenance. */
export const maintenanceLiveRules: readonly LiveRule[] = [
  {
    types: ["RunQueued", "RunAdmitted", "RunSettled"],
    keys: [ACTIONS_KEY],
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
    types: ["LibraryEpisodesCorrected", "LibraryItemsDeleted", "ItemDispatched", "LibraryScanCompleted"],
    keys: [OFF_CATALOGUE_KEY],
    because:
      "an episode answered, deleted, filed or read by a scan enters or leaves the queue of those the catalogue does "
      + "not know, on every screen that shows it",
  },
  {
    types: ["StagingChanged", "LibraryItemsDeleted", "LibraryEpisodesCorrected"],
    keys: [DESTRUCTIVE_LOG_KEY],
    because:
      "a staged folder discarded or deleted a library deletion and an episode renamed are "
      + "each journaled; a folder moved by hand reads the journal again and finds it as it was",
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

/** The events that reach maintenance and deliberately refresh nothing. */
export const maintenanceLiveExemptions: LiveExemptions = {
  types: ["PipelineStarted", "PipelineEnded", "PipelinePaused", "PipelineResumed"],
  keys: [],
  because:
    "an action's availability is a duplicate of ITSELF, never the pipeline's "
    + "boundaries: a run waiting behind the pipeline is queued, and the queue's "
    + "own events say so (the rule above)",
};
