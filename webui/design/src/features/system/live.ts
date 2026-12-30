// What a server event refreshes on the system page.
//
// SEVEN READS, ONE SURFACE, and the map keeps them apart for the reason the
// page keeps them apart: one « everything about the system » invalidation would
// make every event refetch seven resources, which is a reload under another
// name.
import { LIBRARY_EVERY_MS, type LiveRule } from "../../lib/live-rule";

/** The schedulers, and when each next runs. */
const SCHEDULERS_KEY = ["/api/v1/maintenance/schedulers"];
/** The disks, and what is left on them. */
const DISKS_KEY = ["/api/v1/maintenance/disks"];
/** The index's health. */
const INDEX_HEALTH_KEY = ["/api/v1/maintenance/index-health"];
/** Whether each external provider answers. */
const DEPENDENCIES_KEY = ["/api/v1/system/dependencies"];
/** The services, and whether each answers. */
const SERVICES_KEY = ["/api/v1/system/services"];
/** What the code has been complaining about. */
const ERRORS_KEY = ["/api/v1/system/errors"];
/** The runs, and how each ended. */
const HISTORY_KEY = ["/api/v1/pipeline/history"];
/** What holds the pipeline, and what a crash left behind. */
const LOCKS_KEY = ["/api/v1/maintenance/locks"];
/** The acts asked by hand that wait their turn, and what became of them. */
const ACTS_KEY = ["/api/v1/acts"];
/** The pipeline's own state, which the levers draw. */
const PIPELINE_KEY = ["/api/v1/pipeline/status"];

/** How the last suggestions refresh's ask of each source ended. */
const SOURCES_KEY = ["/api/v1/acquisition/recommendation-sources"];

/** What a server event refreshes on the system page. */
export const systemLiveRules: readonly LiveRule[] = [
  {
    types: ["AccountRightsChanged"],
    keys: [ACTS_KEY],
    forgets: true,
    because: "an account reads its own acts, and everyone's with « see the system »: the right moved, so did the answer",
  },
  {
    types: ["RunSettled"],
    keys: [SOURCES_KEY],
    because:
      "a suggestions refresh that ends asked the sources, or had nothing to ask them: its row says which by comparing "
      + "its last pass with theirs, so the two are read again together",
  },
  {
    types: ["ConfigurationChanged"],
    keys: [SCHEDULERS_KEY],
    because:
      "a schedule is a setting: saved, here or elsewhere, the job's row says its new cadence and its next pass. It said "
      + "the former ones for up to a minute (dev, 2026-12-29)",
  },
  {
    types: ["ServiceStateChanged"],
    keys: [SERVICES_KEY, DEPENDENCIES_KEY, SCHEDULERS_KEY],
    because:
      "a service or a dependency changed state (E3, K8-G12): one event per "
      + "transition, never per look. The engine down also turns every job "
      + "`offline`, so the schedulers are read again with them",
  },
  {
    types: ["RunQueued", "RunAdmitted", "RunSettled"],
    keys: [LOCKS_KEY, SCHEDULERS_KEY, HISTORY_KEY],
    because:
      "a maintenance run and a scheduled job go through the engine's queue "
      + "(K8 § 2.9): admitted, it takes the lock; settled, it frees it, is the "
      + "job's last pass and a new row of the history",
  },
  {
    types: ["RunQueued", "RunAdmitted", "RunSettled"],
    keys: [ACTS_KEY],
    because:
      "an act that waits its turn is a request of the same queue: queued it appears, admitted it can no longer be "
      + "taken back, settled its outcome is said; and what it waits behind is another request's own end",
  },
  {
    types: ["RunProgressed"],
    keys: [ACTS_KEY],
    when: (data) => data.kind === "act",
    sample: { kind: "act" },
    because:
      "an act says its end as soon as it is done, while its run still tells Plex, whose scan may outlast a large copy",
  },
  {
    types: ["RunProgressed"],
    keys: [HISTORY_KEY],
    because:
      "« Vérifier maintenant » searches and takes what it detects in one run: between its admission and its end, "
      + "what it detected, found and took moves with each item, and the block reads those figures off its run",
  },
  {
    types: [
      "PipelineStarted",
      "PipelineEnded",
      "PipelinePaused",
      "PipelineResumed",
      "PipelineStateChanged",
      "RunQueued",
      "RunAdmitted",
      "RunSettled",
      "StepStarted",
      "StepCompleted",
      "StepErrored",
    ],
    keys: [PIPELINE_KEY],
    because:
      "the run's lifecycle and every step boundary are what the status IS, and "
      + "the levers draw it: a pause offered over a run that has ended, or a "
      + "resume offered over one already going, is a lever offering the wrong "
      + "act. The rule sat in the arrivals page's table, and the levers moved "
      + "only because that page carried it for them. A worker admitted or settled "
      + "moves it too: after a kill the status reads « running » until the worker "
      + "has exited, which only the settlement says",
  },
  {
    types: ["PipelineStateChanged"],
    keys: [LOCKS_KEY],
    because:
      "a pause or a resume made elsewhere moves the pause sentinel, which the "
      + "lock read says and the levers draw with the status: left stale, "
      + "« Reprendre » stays offered over an idle pipeline",
  },
  {
    types: ["TunnelProgressed"],
    keys: [HISTORY_KEY],
    because:
      "a tunnel climbing is a running line of the history that says the rung "
      + "it is on (row 414 D22): admitted it appears, settled it is replaced by "
      + "its passage, and between the two only its rung moves",
  },
  {
    types: ["FilingProgressed"],
    keys: [HISTORY_KEY],
    because:
      "a copy onto a disk moved on, stalled or ended: the running line of the "
      + "history and the run's page say its bytes and its time left. The engine "
      + "sends it at most every ten seconds for a copy that only moves on (every two while it has just begun)",
  },
  {
    types: ["TunnelResumed"],
    keys: [DEPENDENCIES_KEY],
    because:
      "a block lifted because a dependency answers again (maquette-blocked "
      + "§ 1.4, demand BK2): the row « Voir les dépendances » lands on stops "
      + "saying « ne répond pas »",
  },
  {
    types: ["DiskFullWarning", "ItemDispatched", "LibraryItemsDeleted"],
    keys: [DISKS_KEY],
    because:
      "a warning is the disks read arriving as news, a dispatched item is the "
      + "one routine act that consumes the space it reports, and a library "
      + "deletion gives space back",
  },
  {
    types: ["DownloadStarted", "DownloadProgressed", "DownloadCompleted", "TorrentRemoved", "StagingChanged"],
    keys: [DISKS_KEY],
    everyMs: LIBRARY_EVERY_MS,
    because: "a download takes its room as it comes, and a torrent, a staged folder or a quarantined one removed gives it back",
  },
  {
    types: ["LibraryEpisodesCorrected", "LibraryItemsDeleted"],
    keys: [INDEX_HEALTH_KEY],
    everyMs: LIBRARY_EVERY_MS,
    because:
      "a medium filed, identified, given its sheet or deleted moves the index's counts with no scan to say so: the badge "
      + "went on counting « Sans identité » a folder just identified",
  },
  {
    types: ["RunSettled"],
    keys: [INDEX_HEALTH_KEY, DISKS_KEY],
    everyMs: LIBRARY_EVERY_MS,
    when: (data) => data.kind === "rescrape" || data.kind === "maintenance",
    sample: { kind: "maintenance" },
    because: "a rescrape or a maintenance command writes the index, and may free room, and its end is all it says",
  },
  {
    types: ["WatcherRunTriggered", "PipelineStarted", "PipelineEnded",
            "BackfillStarted"],
    keys: [SCHEDULERS_KEY, HISTORY_KEY, LOCKS_KEY],
    because:
      "a run beginning or ending moves the next scheduled time AND appends to "
      + "the history — the two reads that are about runs rather than about "
      + "state — AND takes or frees the pipeline's lock, which is the one fact "
      + "a screen showing « libre » over a running pipeline would get wrong",
  },
  {
    types: ["RunSettled"],
    keys: [ERRORS_KEY],
    because:
      "a maintenance run or a scheduled job that settles failed is one more "
      + "failed run in the tally, and no step of the pipeline errored to say so",
  },
  {
    types: ["StepErrored", "TrackerAuthFailed", "LockedCapabilityUnresolved"],
    keys: [ERRORS_KEY],
    because:
      "an error is exactly what this read answers, and a screen that has to be "
      + "reloaded to show one is §8's own example of a lie by omission. "
      + "`LockedCapabilityUnresolved` is a capability that cannot be resolved — "
      + "a configuration failure, not progress — and it was exempted under a "
      + "sentence about per-step progress that does not describe it",
  },
  {
    types: ["CircuitBreakerOpened", "CircuitBreakerClosed",
            "CircuitBreakerHalfOpened", "ProviderCallCompleted",
            "ProviderExhaustedEvent"],
    keys: [DEPENDENCIES_KEY],
    because:
      "a breaker trips when a provider stops answering, and this read's own "
      + "second line IS the breaker state (« aucun disjoncteur ouvert »). They "
      + "fire ON TRANSITION and never per probe, which is exactly the shape a "
      + "demand was filed asking the backend to build — it already had it. "
      + "`ProviderCallCompleted` joins them and it was EXEMPTED as « per-item "
      + "progress », which its own docstring contradicts: it is throttled to "
      + "roughly one sample per ten seconds per transport and exists so the web "
      + "process can track per-provider latency and recency — the derivation "
      + "this read is built on. A provider failing UNDER the breaker's "
      + "threshold moves it and moved nothing here, so the page said "
      + "« disponibles » over a provider that was degrading. That is the same "
      + "error as the download refusal, at the other end: an event accepted "
      + "into an exemption on a reason its docstring refutes",
  },
  {
    types: ["LibraryScanCompleted", "BackfillCompleted", "RegistryBootValidated"],
    keys: [INDEX_HEALTH_KEY, SERVICES_KEY],
    because:
      "the index's health is what a scan and a backfill exist to change. "
      + "`RegistryBootValidated` fires ONCE when the boot completes, carrying "
      + "the registered providers and the capability map — it is not per-item "
      + "progress, and it is the one event that says the services have just "
      + "been established. It was exempted under a sentence about per-step "
      + "progress that is false of it",
  },
];
