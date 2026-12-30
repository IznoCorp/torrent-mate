// What a server event refreshes on acquisition.
//
// THE FEATURE THE BACKEND TALKS TO MOST, and the one where « no polling
// remains » has to be thought about rather than applied. Most of its events are
// state changes; one of them is a TICK.
import { FIGURES_EVERY_MS, type LiveExemptions, type LiveRule } from "../../lib/live-rule";

/** What is proposed. */
const SUGGESTIONS_KEY = ["/api/v1/acquisition/suggestions"];
/** The follow rules and what they propose: a rule's titles follow in the key. */
const RULES_KEY = ["/api/v1/acquisition/rules"];
/** What is followed. */
const FOLLOWED_KEY = ["/api/v1/acquisition/followed"];
/** What is waiting to be handled. Its scenario follows in the key. */
const QUEUE_KEY = ["/api/v1/acquisition/to-handle"];
/** One acquisition's journey. The medium follows in the key. */
const JOURNEY_KEY = ["/api/v1/acquisition/journeys"];
/** The address of what is sitting in staging. Its scenario is the second
    element, so THE PREFIX IS DELIBERATELY THE ADDRESS ALONE: an item moving
    changes the staging of whichever dataset is being read, and a key naming one
    scenario would leave the other stale until the process ended. */
const STAGING_KEY = ["/api/v1/staging/media"];
/** The search's cadence and its next pass. */
const STATUS_KEY = ["/api/v1/acquisition/status"];
/** The address of the decisions the scrape could not make alone. */
const DECISIONS_KEY = ["/api/v1/decisions/"];

/** What a server event refreshes on acquisition. */
export const acquisitionLiveRules: readonly LiveRule[] = [
  {
    types: ["AccountRightsChanged"],
    keys: [QUEUE_KEY, STAGING_KEY, DECISIONS_KEY, JOURNEY_KEY, FOLLOWED_KEY, SUGGESTIONS_KEY, RULES_KEY],
    forgets: true,
    because:
      "each of these answers what the reader's rights let it see: given « see everyone's », the others' cards were "
      + "missing until the page was loaded again, and withdrawn, they stayed on screen with their askers' names",
  },
  {
    types: ["ConfigurationChanged"],
    keys: [STATUS_KEY],
    because: "the search's hours are a setting: « Suivis » says the next one, and kept the former hour after a save",
  },
  {
    types: ["RunSettled"],
    keys: [STATUS_KEY],
    when: (data) => data.kind === "acquisition",
    sample: { kind: "acquisition" },
    because: "the pass that ended was the next one: the hour said is the one after it",
  },
  {
    // THE JOURNEY IS THE TUNNEL (§20), and a tunnel that stops moving while the
    // pipeline moves is the thing the sheet exists to disprove. The engine's
    // producer carried its five stages as a literal, so the question of
    // freshness could not arise; reading them from the layer is what
    // raises it. Every event below advances a stage the sheet DRAWS — taken,
    // downloaded, ingested, scraped, shelved — and the key is prefixed, so one
    // rule refreshes whichever journey is open.
    // THE NAMES ARE THE BACKEND'S, and two of them were invented on the first
    // attempt — `ItemIngested` and `ItemScraped` do not exist, and the guard
    // said so: « a rule names it and the backend emits nothing by that name —
    // the rule is dead, and its surface will never refresh ». The middle stages
    // are `ItemProgressed`, which is the one event the pipeline emits per item
    // per step.
    types: ["GrabSucceeded", "DownloadCompleted", "ItemProgressed",
            "ItemDispatched"],
    keys: [JOURNEY_KEY],
    because:
      "each is a stage of the journey the sheet draws, in the order it draws "
      + "them. A tunnel that stands still while the pipeline moves is what §20 "
      + "asks the operator to be able to watch, and `staleTime: Infinity` makes "
      + "silence permanent rather than momentary",
  },
  {
    // WHAT A FOLLOW COUNTS: held, on its way, missing (`lib/season-standing.ts`). Not `ItemDispatched`, which comes
    // 0.3 to 0.6 s BEFORE the index holds the episodes: the list was read then, and kept the former count (preprod,
    // 2026-12-30). Nor `ItemProgressed`, one per item and step, which asked the same list ten times in one second.
    types: ["GrabSucceeded", "GrabFailed", "GrabReswitched", "TorrentRemoved", "TunnelQueued", "TunnelProgressed",
            "TunnelClosed", "TunnelDone", "LibraryScanCompleted"],
    keys: [FOLLOWED_KEY],
    everyMs: FIGURES_EVERY_MS,
    because:
      "a release taken or a journey opened puts episodes on their way, its sort says which, its end or a torrent "
      + "removed takes them off, and the scan that "
      + "follows a filing is the moment the library counts them: the follows' list and the sheet's completeness, "
      + "which stands under the same key, say the three figures",
  },
  {
    types: ["WantedEnqueued", "WantedAbandoned", "GrabSucceeded", "GrabFailed",
            "GrabReswitched"],
    keys: [QUEUE_KEY],
    because:
      "each is a change of what is waiting: something joined the queue, left "
      + "it, was taken, failed to be taken, or was swapped for another release",
  },
  {
    types: ["SeedObligationBreached", "LostSeedMoved", "SeedObligationReleased"],
    keys: [QUEUE_KEY],
    because:
      "a torrent whose files left the disk while it was owed is a card of the "
      + "blocked list, until the client seeds them again or lets the torrent go",
  },
  {
    types: ["SeriesFollowed", "SeriesUnfollowed"],
    keys: [FOLLOWED_KEY, SUGGESTIONS_KEY, QUEUE_KEY, RULES_KEY],
    because:
      "following a series removes it from what is proposed and adds it to what "
      + "is followed — one event, two lists, and a rule naming only the first "
      + "would leave a followed series still being suggested. The queue moves "
      + "too: a removed follow's waiting cards leave it, a restored one's come back. "
      + "And a followed title is no longer one a rule proposes",
  },
  {
    types: ["LibraryEpisodesCorrected"],
    keys: [FOLLOWED_KEY],
    because: "a follow counts the episodes the library holds, « n sur m »: a file renamed as another episode moves it",
  },
  {
    types: ["RunSettled"],
    keys: [FOLLOWED_KEY, QUEUE_KEY],
    // A FOLLOW'S FIRST DETECTION IS ASKED AT ITS CREATION AND ENDS LATER: the follow is read again when the write
    // answers, while that run is still queued, and it reads « verifying ». A detection that finds nothing to want
    // emits no other event, so its settlement is the only moment the status is known to have moved.
    when: (data) => data.kind === "acquisition",
    sample: { kind: "acquisition" },
    because:
      "a detection, a search or a grab that ended changes what a follow reads (« verifying » gives way to its "
      + "verdict, a search's outcome lands) and what waits in the queue; the run that found nothing emits no other "
      + "event, and the card kept « Vérification en cours » until the page was loaded again",
  },
  {
    types: ["RunQueued", "RunAdmitted"],
    keys: [QUEUE_KEY],
    when: (data) => data.kind === "acquisition",
    sample: { kind: "acquisition" },
    because:
      "a pass asked for a follow waits in the supervisor's queue, then starts: the card of the season it "
      + "was asked for says « in the queue » while it waits (`searchQueued`), and stops saying it the moment "
      + "the pass is admitted — a mark kept until the pass ended would say a search under way is waiting",
  },
  {
    types: ["AcquisitionChanged"],
    keys: [FOLLOWED_KEY, QUEUE_KEY],
    because:
      "a pause, a floor or a requester moved: the follow says it, and so does "
      + "the card of the queue that names who asked",
  },
  {
    types: ["SuggestionsChanged"],
    keys: [SUGGESTIONS_KEY, RULES_KEY],
    because:
      "the account rejected a card or took the rejection back, or its follow rules "
      + "moved (matched again, answered, changed), here or on another "
      + "screen of its own: the server delivers it to that account alone",
  },
  {
    // A TITLE OF THE READER'S PLEX WATCHLIST STAYS AND SAYS WHAT STANDS OF IT: a film asked for, a medium filed or
    // removed. `SuggestionsChanged` above says the watchlist itself was read anew.
    types: ["AcquisitionChanged", "WantedEnqueued", "WantedAbandoned", "FilmAcquired", "LibraryScanCompleted",
            "LibraryItemsDeleted"],
    keys: [SUGGESTIONS_KEY],
    because: "a card of the watchlist says « in the library » or « requested » as it becomes so",
  },
  {
    types: ["DecisionsChanged"],
    keys: [DECISIONS_KEY],
    because:
      "a decision resolved, undone, reopened or dismissed leaves one list and "
      + "joins the other",
  },
  {
    types: ["TunnelProgressed", "TunnelBlocked", "TunnelResumed", "TunnelClosed", "TunnelDone"],
    keys: [DECISIONS_KEY],
    because:
      "a filed medium's correction is applied by its tunnel after the choice was settled: the decision says it is on "
      + "its way, then what the folder is, or that it was refused. The sheet « Corriger » gives back stood on the first "
      + "answer until the page was loaded again",
  },
  {
    types: ["StagingChanged"],
    keys: [STAGING_KEY],
    because:
      "a folder reclassified, put back, discarded or deleted by hand, which no "
      + "tunnel carries and no run reports",
  },
  {
    types: ["DownloadStarted", "DownloadProgressed", "DownloadCompleted"],
    keys: [QUEUE_KEY],
    because:
      "the three boundaries of a download, and they are BOUNDED — which is the "
      + "opposite of what this file first claimed. `DownloadStarted` fires « at "
      + "most once per info-hash » (the mark is persisted before the emit); "
      + "`DownloadProgressed` fires only on 25/50/75 and « only the HIGHEST "
      + "threshold crossed per reconcile pass », never regressing. That is four "
      + "invalidations for a whole download, against the ~540 `ItemProgressed` "
      + "already sends per pipeline pass. The card draws « Téléchargement 68 % » "
      + "and a stage strip; refusing these froze that number for the life of the "
      + "tab",
  },
  {
    types: ["TunnelQueued", "TunnelAdmitted", "TunnelProgressed", "TunnelBlocked",
            "TunnelResumed", "TunnelClosed", "TunnelClosureSeen", "TunnelDone"],
    keys: [QUEUE_KEY, STAGING_KEY, JOURNEY_KEY],
    because:
      "each is a move of one tunnel: its card changes list or rung, wherever the "
      + "queue or the staging read holds it, and its journey gains the line. A "
      + "cause the engine sees lifted (Q7, maquette-blocked § 1.4) takes the card "
      + "from « À traiter » to « En cours » with no gesture, and a closure one "
      + "account marked seen leaves everybody's list",
  },
  {
    types: ["DownloadsMoved"],
    keys: [QUEUE_KEY, JOURNEY_KEY],
    because:
      "a download gained a percent, was paused, stands still or was removed from the torrent client: the card and "
      + "the journey say it on « téléchargement ». The supervisor sends it at most every ten seconds",
  },
  {
    types: ["FilingProgressed"],
    keys: [QUEUE_KEY, STAGING_KEY, JOURNEY_KEY],
    because:
      "a copy onto a disk moved on, stalled or ended: the card and the journey "
      + "say its bytes and its time left on « rangé ». The engine sends it at most "
      + "every ten seconds for a copy that only moves on (every two while it has just begun)",
  },
  {
    types: ["FilmAcquired"],
    keys: [FOLLOWED_KEY, QUEUE_KEY],
    because:
      "acquiring a film DELETES its follow row and closes its wanted row — "
      + "`detect.py` and `dispatch_reconcile.py` both do exactly that before "
      + "emitting. The event's own docstring calls itself the operator-visible "
      + "trace of a film leaving the follows, and it was claimed only by the "
      + "library and the media sheet — so the two lists it really changes went "
      + "on showing a film that had left both",
  },
  {
    types: ["SeasonEscalatedAfterEpisodeFailures", "SeasonFellBackToEpisodes",
            "SeasonAbsorbedEpisodes"],
    keys: [QUEUE_KEY],
    because:
      "all three are wanted-queue routing: a season pack replaces starved "
      + "episode rows, a season falls back to individual episodes, or episode "
      + "rows are absorbed into a season. Each rewrites what this list holds AND "
      + "the reason each card states — and the first two exist, by their own "
      + "docstrings, so that reason can be right",
  },
  {
    types: ["LibraryItemsDeleted"],
    keys: [FOLLOWED_KEY],
    because:
      "a follow's « n sur m » and its status are read from what the library "
      + "owns, which a deletion has just taken from it",
  },
  {
    types: ["PipelineStateChanged"],
    keys: [QUEUE_KEY, STAGING_KEY, JOURNEY_KEY],
    because:
      "a pause holds every tunnel waiting for its turn, and a resume lets it go: no tunnel moves at that moment, so "
      + "no tunnel event says it, and an open journey went on reading « en attente » under a pause",
  },
  {
    types: ["ItemProgressed"],
    keys: [STAGING_KEY],
    // THE STATUSES THAT MOVE AN ITEM BETWEEN THE THREE LISTS, and not the ones
    // that merely report it is still going. `started` fires in all nine steps
    // and changes which list nothing.
    when: (data) => data.status !== "started",
    sample: { status: "moved" },
    because:
      "an item advancing moves it between stuck, moving and settled, which is "
      + "the whole of what this read answers — but only when it really moves: "
      + "the vocabulary also carries a per-step « started » that changes no "
      + "list, and firing on it turned this rule into a refetch per round trip "
      + "for the length of a run",
  },
  {
    types: ["ItemProgressed"],
    keys: [DECISIONS_KEY],
    // ONE STATUS OUT OF THE VOCABULARY. `ItemProgressed` carries a
    // `StepItemStatus`, and exactly one of its values queues a decision. The
    // rule was written without this and fired on all of them — for a
    // sixty-item run, some five hundred and forty invalidations of a list that
    // changes at the scrape step alone.
    when: (data) => data.status === "queued_for_decision",
    sample: { status: "queued_for_decision" },
    because:
      "a decision is QUEUED at the scrape step, fourth of nine, and dispatch is "
      + "~50 minutes of a 57-minute run. Refreshed only at `PipelineEnded`, the "
      + "screen showed zero decisions for the whole time acting on them would "
      + "have helped — silent on the one surface this lot opens with",
  },
  {
    types: ["PipelineEnded"],
    keys: [STAGING_KEY, DECISIONS_KEY],
    because:
      "a run that ended has settled everything it was going to settle, and may "
      + "have queued decisions it could not make alone. It is a SECOND rule on "
      + "the same event rather than a longer type list on the first: what it "
      + "refreshes is different, and the reason it refreshes them is different",
  },
  {
    types: ["ItemDispatched"],
    keys: [STAGING_KEY],
    because:
      "a dispatched item has LEFT staging, so the list it was in is one shorter",
  },
];

/**
 * The events that reach acquisition and deliberately refresh nothing.
 *
 * `DownloadProgressed` WAS REFUSED HERE, AND THE REFUSAL WAS WRONG. It read
 * « it fires per torrent per tick », which its own docstring contradicts: only
 * the HIGHEST threshold crossed per reconcile pass fires, the persisted mark
 * only moves forward, and the thresholds are 25/50/75 — three emissions for a
 * whole download. `DownloadStarted` fires once per info-hash, exactly once. The
 * volume argument was applied to the two bounded events and not to
 * `ItemProgressed`, which fires per item per step across nine steps and IS
 * mapped. Both are rules above now.
 *
 * A progress BAR is still a different mechanism — a value pushed into the
 * component that draws it — and that remains a demand. What is not a demand is
 * a card stuck on « Téléchargement 68 % » for the life of the tab.
 *
 * `RatioMeasured`, the seed-obligation events and the cross-seed events are
 * claimed by the « Trackers » page, whose reads they move
 * (`features/trackers/live.ts`).
 */
export const acquisitionLiveExemptions: LiveExemptions = {
  types: [
    "TrackerAuthFailed",
  ],
  keys: ["/api/v1/acquisition/search"],
  /* a search is a QUESTION the reader just asked, not a resource that ages: refreshing it behind them would replace the results they are reading with different ones, which is the one thing a search must not do */
  because:
    "`TrackerAuthFailed` is a FAILURE, claimed by the system feature's errors "
    + "read, and the refused identifier it causes reaches the Trackers page on "
    + "the tracker's own summary — named here so that « acquisition does not "
    + "refresh on it » is a decision rather than an omission",
};
