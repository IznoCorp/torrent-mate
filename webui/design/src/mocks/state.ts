// What a mutation changes, and what a reset puts back.
//
// A MUTATION MUST CHANGE WHAT THE NEXT READ RETURNS, or it proves nothing:
// L09's optimistic paths and their rollbacks are written against a layer where
// following a mutation with a read shows the change. So the seeds are copied
// once into a mutable state, and the copies are what the handlers read.
//
// AND THE RESET IS WHAT KEEPS THE ORACLE POSSIBLE. A named state that mutates
// and is then measured must measure the same thing every time it is driven, so
// the layer returns to its seeded state on demand — `window.__mocks.reset()`,
// the same door the harness already goes through for the scenario.
//
// EVERY VALUE HERE COMES FROM A SEED. Nothing in this file invents one; the
// only literals are the identifiers of the seeds themselves.
import BLOCKED from "./seeds/blocked.json" with { type: "json" };
import FOLLOWS from "./seeds/follows.json" with { type: "json" };
import IN_FLIGHT from "./seeds/in-flight.json" with { type: "json" };
import STUCK_LOADED from "./seeds/stuck-loaded.json" with { type: "json" };
import SETTLED_LOADED from "./seeds/settled-loaded.json" with { type: "json" };
import TAKEABLE from "./seeds/takeable.json" with { type: "json" };
import PENDING_DECISIONS from "./seeds/pending-decisions.json" with { type: "json" };
import SETTLED_DECISIONS from "./seeds/settled-decisions.json" with { type: "json" };
import PIPELINE from "./seeds/pipeline.json" with { type: "json" };
import PIPELINE_RUNS from "./seeds/pipeline-runs.json" with { type: "json" };
import TMP_ORPHANS from "./seeds/tmp-orphans.json" with { type: "json" };
import LIBRARY_ITEMS from "./seeds/library-items.json" with { type: "json" };
import STUCK from "./seeds/stuck.json" with { type: "json" };
import MOVING from "./seeds/moving.json" with { type: "json" };
import SETTLED from "./seeds/settled.json" with { type: "json" };
import SETTINGS from "./seeds/settings.json" with { type: "json" };
import SECRETS from "./seeds/secrets.json" with { type: "json" };

/**
 * The configuration file that has MOVED on disk since it was read.
 *
 * A notifications file rather than a storage one on purpose: the paths are
 * what one edits first when trying the editor out, and having THAT save answer
 * « le fichier a bougé » would make the ordinary case the surprising one.
 */
const CHANGED_ON_DISK = "notify";
import { scenario } from "./scenario.ts";
import { liveCrossSeedSettings } from "./cross-seed-state.ts";
import type { components } from "../contract/types";
import type { HeldCard, HeldPendingDecision, HeldSettledDecision } from "./held-card";
import { journeyIdOf, onTheWire } from "./held-card.ts";
import { isSetAside } from "../lib/set-aside.ts";

/** The contract's own vocabulary for what the pipeline is doing. */
export type PipelineState = components["schemas"]["PipelineState"];

// The state a pipeline is in when nothing is running. It is a token of the
// contract's enum, and the type above is what refuses a misspelling of it.
const IDLE: PipelineState = "idle";

// How many steps the run caught in flight had finished.
const STEPS_FINISHED = 5;

// The state a paused pipeline is in, for the dial that puts it there.
const PAUSED: PipelineState = "paused";

type Schemas = components["schemas"];

/**
 * What the layer holds and a mutation may change.
 *
 * TYPED BY THE CONTRACT, never by `typeof <seed>`. TypeScript infers a literal
 * type from a JSON import — `showStatus: null` for the four films — so a state
 * typed off the seeds refuses the eight shows the same field carries a string
 * on. Typing it by the contract turns that around: the compiler now checks
 * every handler against the shape the contract declares, which is what D2
 * adopted typed variants for in the first place.
 */
export type MockState = {
  follows: Schemas["Follow"][];
  /**
   * THE FOLLOWS A REMOVAL TOOK AWAY, whole, so that an undo can put one back.
   *
   * A removal used to DROP the record, which left the interface only one road
   * back — a create — and a create carries a title and a kind and nothing
   * else. So « Retirer », then « Annuler », returned a medium with no year, no
   * « suivi depuis » and no search count: a stranger wearing the same name
   * (B-353). The removal is soft here for that reason, and the record waits
   * intact until something restores it.
   *
   * IT IS HELD ASIDE RATHER THAN FLAGGED IN PLACE, so that `follows` keeps the
   * exact shape the contract declares. A tombstone field on a follow would be
   * a field every reader of the listing has to know to ignore, and one of them
   * eventually would not.
   */
  removedFollows: Schemas["Follow"][];
  pendingDecisions: HeldPendingDecision[];
  settledDecisions: HeldSettledDecision[];
  pipeline: Schemas["Pipeline"];
  library: Schemas["LibraryItem"][];
  /**
   * THE TITLES A DELETE REMOVED, which the listing alone could not say.
   *
   * A media sheet's ownership comes from a static seed keyed by title, so a
   * delete that filtered `library` changed the LIST and nothing else: the sheet
   * of a deleted medium went on answering « Possédés 24 » and offering
   * « Supprimer » to whoever reopened it. A layer that cannot show a mutation's
   * effect on the surface the reader is looking at cannot be used to prove that
   * surface right, which is what a repair for it was measured against.
   */
  deletedTitles: string[];
  /** The identifiers several folders hold (§ 8): none in the seed, a named state gives one. */
  sameIdMedia: Schemas["SameIdMedium"][];
  /** The episodes the catalogue does not know (B-475): none in the seed, a dial gives them. */
  offCatalogue: {
    shows: Schemas["OffCatalogueShow"][];
    /** The episodes said right, each by its show's id and its numbers. */
    accepted: string[];
    /** The files corrected, with what the queue lists of it. */
    corrected: { file: number; view: Schemas["EpisodeCorrection"] }[];
  };
  /**
   * THE MEDIA A DELETION KEEPS, by `provider:providerId`, and why (operator
   * ruling R2, 2026-10-05). A kept medium is not a refusal: the request goes
   * on, the others go, and this one answers `kept` with its reason. Nothing
   * the layer does keeps a medium on its own — a tracker owed, a disk
   * unplugged, a folder that would not go are what the machine IS — so a named
   * state turns this dial.
   */
  deletionKept: Record<string, { reason: Schemas["LibraryDeletion"]["reason"]; owedUntil: number | null }>;
  /** The incomplete shows whose year nothing states, by title: the year-less case is a dial, the seed states every year. */
  yearlessIncomplete: string[];
  /**
   * THE NOTIFICATION TYPES EACH ACCOUNT TURNED OFF, by account id — the
   * account's own choice, on all its devices (ruling Q1 A, 2026-10-03). A type
   * absent here is on: the seeded layer has every type on.
   */
  notificationsOff: Record<string, Schemas["NotificationType"][]>;
  /**
   * THE SUGGESTION IDS EACH ACCOUNT REJECTED, by account id (O-9 A): a
   * rejection hides nothing from the other accounts.
   */
  rejectedSuggestions: Record<string, string[]>;
  /** The push tokens devices registered (K5), in arrival order. */
  pushDevices: Schemas["PushDevice"][];
  /**
   * Whether the library database answers at all.
   *
   * The contract makes a media sheet's `ownership` nullable and says why: null
   * « when the library database is unavailable ». That is a state a backend
   * reaches on its own, so the layer answers it on demand — without it, the
   * screen's « ownership unknown » branch is unreachable and no rule can drive
   * it, which is how a null answer came to be drawn as « non ».
   */
  libraryDatabaseAvailable: boolean;
  /**
   * THE QUEUE, IN BOTH SCENARIOS, and the pairing is the engine's own.
   *
   * The prototype has always carried two worlds — a DENSE one, which is what a
   * busy morning looks like, and the REAL one recorded off the operator's own
   * run — and the harness switches between them. The engine held both and
   * derived which to answer with; the layer holds both now, because a mutation
   * has to change what the next read returns in whichever one it happened in.
   *
   * WHAT THE `Reel` LISTS ARE, and they are not a mirror of the others: under
   * the real scenario the engine starts them EMPTY and an action fills them.
   * « Nothing has moved yet » is the true state of a run that has just been
   * read off the disk, and seeding them from the dense world would have the
   * layer answer with cards no run ever produced.
   */
  stuck: HeldCard[];
  stuckLoaded: HeldCard[];
  moving: HeldCard[];
  movingReel: HeldCard[];
  settled: HeldCard[];
  settledLoaded: HeldCard[];
  takeable: HeldCard[];
  blocked: HeldCard[];
  inFlight: HeldCard[];
  inFlightReel: HeldCard[];
  settings: Schemas["SettingsTopic"][];
  secrets: Schemas["Secret"][];
  /**
   * What the pipeline is doing. A run asked for while one is running is
   * QUEUED and visibly so — never refused (DOIT-4, NE-DOIT-PAS-3).
   *
   * NOT SEEDED, AND IT COULD NOT BE. The engine holds its `pipe` field in the
   * STORE, so it is not a fixture family at all; the tokens are the contract's
   * own `PipelineState` enum, and every operation answering with one carries
   * `x-unseeded` saying so.
   */
  pipelineState: PipelineState;
  /**
   * EVERY RUN THE HISTORY HOLDS, in full — the list and a run's detail read
   * this one array, so they cannot disagree. Seeded from a snapshot of real
   * `pipeline_run` rows; a launched veille appends to it.
   */
  pipelineRuns: Schemas["RunDetail"][];
  /** How many times each asked search's run was read by `readAcquisitionStatus`, by the uid its 202 named. */
  searchRuns: Record<string, number>;
  /**
   * Whether the automatic trigger opens runs on its own. ONE field: the
   * pipeline's status projects it and the locks project it inverted (§13).
   * Store state, not a fixture, as `pipelineState` is.
   */
  watcherEnabled: boolean;
  /** The automatic trigger is ON but its process does not answer: a fault nobody chose, a dial. */
  watcherDown: boolean;
  /** The server's configuration lets the trigger run at all; false, it is off whatever its lever says, a dial. */
  watcherConfigured: boolean;
  /** When the pipeline took its lock, or null while it is idle. */
  pipelineSince: string | null;
  /** The maintenance command asked and holding the lock, when one is. */
  maintenanceCommand: string | null;
  /** When the pipeline was paused, or null while it is not. */
  pausedSince: string | null;
  /** When the automatic trigger was turned off, or null while it is on. */
  watcherPausedSince: string | null;
  /** How many run-ending events the running veilles have already answered. */
  runEndingsSeen: number;
  /**
   * Whether the writer's process is gone and the supervisor has not settled it yet.
   *
   * A PROPERTY OF THE PROCESS, not of the request, so it is a dial and never a
   * scenario: no verb of this layer produces a stale writer, and the state that
   * stands for « the machine crashed holding it » has to be able to say so.
   */
  lockStale: boolean;
  /** Whether the bounded sweep for temporary entries has finished. */
  sweepFinished: boolean;
  /**
   * Whether the history read came back SHORT. The backend says so when its own
   * read failed: the list may be missing rows, and drawing it as complete is
   * the clause NE-DOIT-PAS-5 names.
   */
  historyDegraded: boolean;
  /**
   * Whether a maintenance command's ask is answered with a run the history will never hold.
   *
   * The server does this for a request given up or killed before a worker opened its run: the ask named a
   * uid, and the history read of it is 404 `run.not_found` (row 536 D19).
   */
  maintenanceLeavesNoRun: boolean;
  /** The temporary entries a crash left behind, as the sweep found them. */
  tmpOrphans: Schemas["TmpOrphan"][];
  /**
   * A HEALTHY MACHINE, POSED: every disk with room and an index with no
   * anomaly. The seed at rest is the operator's real machine — a disk nearly
   * full, anomalies to clean — and a state about a machine with nothing to say
   * has to pose that, openly, rather than the seed being moved to look calm.
   */
  machineHealthy: boolean;
  /**
   * A SANDBOX WHOSE LIBRARY IS ANOTHER'S (row 718): every rescrape is refused `media.outside_sandbox`, as the
   * preprod refuses a medium of prod's library copied into its index. What the machine IS, so a named state
   * turns this dial; nothing the layer does refuses on its own.
   */
  rescrapeOutsideSandbox: boolean;
  /**
   * MEDIA A RULE INVENTED (row 718), by title: their sheet as the media read answers it. A rule that shows a medium
   * on screen seeds one of its own (`seedInventedFilm`) rather than show a seed's real title, poster and cast.
   */
  inventedSheets: Record<string, Record<string, unknown>>;
  /**
   * The stages of each journey the operator has opened, PER MEDIUM.
   *
   * WHY PER MEDIUM AND WHY MUTABLE. The layer answered ONE seeded list to every
   * journey ever asked for, which was enough while the sheet only displayed
   * them. It is not enough once the tunnel has verbs: « Remettre en file » and
   * « Re-scraper » are proved by the stages MOVING — a `now` pip where a `todo`
   * was — and a static answer moves for nobody. A rule reading a literal
   * instead would pass over a build that called the operation and ignored what
   * it answered, which is the shape this wave exists to refuse.
   *
   * FILLED ON FIRST READ, never at seeding: a journey is read per medium and
   * nothing knows in advance which media will be asked for.
   */
  journeyStages: Record<string, Schemas["JourneyStage"][]>;
  /**
   * The titles whose tunnel recorded no stage, POSED by the harness (row 758): their journey answers an empty list while
   * the card keeps its ladder. No seeded medium has one; it is the server's answer for a tunnel that recorded nothing.
   */
  noStageTitles: string[];
  /** When a medium's identification was settled by a choice, by the title it goes on under: its rung « identifié » carries it. */
  identifiedAt: Record<string, number>;
  /**
   * The pending decisions a resolve settled in this layer, by the settled decision's id: what the
   * resolve's inverse puts back (K4b-G5). A decision seeded settled was never resolved here.
   */
  undoableResolves: Record<string, HeldPendingDecision>;
  /** A staged folder's case, POSED by the harness (RULINGS 22) — no fixture records one. */
  stagedCopies: Record<string, string>;
  /** The releases already tried per title, which the release read no longer offers. */
  triedReleases: Record<string, string[]>;
  /** The shows whose episode list is not known, POSED by the harness: a one-off season of one is refused. */
  uncataloguedShows: string[];
  /**
   * The shows whose seasons read is POSED with held files outside its count, by the harness (row 754): every season
   * after the first has no dated episode, and one held file sits in a season the catalogue does not list.
   */
  heldBeyondCountShows: string[];
  /**
   * When each medium's metadata was last re-read, keyed by TITLE.
   *
   * WHAT THE RE-SCRAPE MOVES (B-383). The verb « Re-scraper les métadonnées »
   * said a sentence and sent nothing; a verb is proved by the state it changes
   * and never by the message it answers, so the operation writes here and the
   * sheet's own « Métadonnées rafraîchies » row reads it back.
   *
   * EMPTY AT SEEDING, and that is the honest starting point: no medium has been
   * re-read in a session that has just begun. The sheet then shows what it
   * always showed, which is why the row keeps a fallback.
   */
  metadataRefreshedAt: Record<string, string>;
  /** Whether a configuration change is waiting for a restart. */
  restartRequired: boolean;
  /**
   * Which configuration files carry a pending edit. A write must change what
   * the next read returns, or the interface contradicts itself: save a file,
   * list the files, and nothing had changed.
   */
  changedFiles: string[];
  /**
   * Whether a file moved under an edit. NOT SEEDED and it could not be — the
   * engine holds it in its store, and the contract's operation says so in
   * `x-unseeded`.
   */
  conflict: boolean;
  /**
   * Which configuration files have MOVED on disk since they were read.
   *
   * THE DIAL ABOVE IS A PROPERTY OF THE REQUEST; this is a property of the
   * FILE, and B-345's settings half is the difference. A rule can raise the
   * dial and reach B-299's banner; a HAND has no dial, so at rest one file
   * answers `conflict: true` on its own write and the banner is reachable by
   * saving a setting that lives in it — which is what « the seeds hold at
   * least one subject in every state every surface can draw » means here.
   */
  movedFiles: string[];
  /** Whether the configuration refuses writes. Layer state, as above. */
};

/**
 * Copies a seed so a mutation cannot reach the imported module.
 *
 * A JSON import is one object shared by every reader in the bundle: mutating it
 * would change what a later reset restores, which is the reset failing to be
 * one.
 *
 * @param value The seed.
 * @returns A copy nothing else holds.
 */
function copyOf<Value>(value: unknown): Value {
  return structuredClone(value) as Value;
}

// THE CAST_PORTRAITS ABOVE IS A CLAIM, AND IT IS PROVED ELSEWHERE. Each seed is asserted
// to answer the contract shape it is copied into — that is exactly what
// `scripts/check-mock-seeds.py --arm schema` validates, over all 47 of them,
// with every declared object closed to unknown properties. A cast whose proof
// runs in a gate is a different thing from a cast that asks to be believed.

const seeded = (): MockState => ({
  follows: copyOf<Schemas["Follow"][]>(FOLLOWS),
  removedFollows: [],
  pendingDecisions: copyOf<HeldPendingDecision[]>(PENDING_DECISIONS),
  settledDecisions: copyOf<HeldSettledDecision[]>(SETTLED_DECISIONS),
  pipeline: copyOf<Schemas["Pipeline"]>(PIPELINE),
  library: copyOf<Schemas["LibraryItem"][]>(LIBRARY_ITEMS),
  deletedTitles: [],
  sameIdMedia: [],
  offCatalogue: { shows: [], accepted: [], corrected: [] },
  deletionKept: {},
  yearlessIncomplete: [],
  notificationsOff: {},
  rejectedSuggestions: {},
  pushDevices: [],
  libraryDatabaseAvailable: true,
  stuck: copyOf<HeldCard[]>(STUCK),
  stuckLoaded: copyOf<HeldCard[]>(STUCK_LOADED),
  moving: copyOf<HeldCard[]>(MOVING),
  movingReel: [],
  settled: copyOf<HeldCard[]>(SETTLED),
  settledLoaded: copyOf<HeldCard[]>(SETTLED_LOADED),
  takeable: copyOf<HeldCard[]>(TAKEABLE),
  blocked: copyOf<HeldCard[]>(BLOCKED),
  inFlight: copyOf<HeldCard[]>(IN_FLIGHT),
  inFlightReel: [],
  // THE CROSS-SEED SWITCHES ON: the default scenario shows the live states (L17, round 9 Q9).
  settings: liveCrossSeedSettings(copyOf<Schemas["SettingsTopic"][]>(SETTINGS)),
  secrets: copyOf<Schemas["Secret"][]>(SECRETS),
  pipelineState: IDLE,
  pipelineRuns: copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS),
  searchRuns: {},
  watcherEnabled: true,
  watcherDown: false,
  watcherConfigured: true,
  pipelineSince: null,
  maintenanceCommand: null,
  pausedSince: null,
  watcherPausedSince: null,
  runEndingsSeen: 0,
  lockStale: false,
  sweepFinished: true,
  historyDegraded: false,
  maintenanceLeavesNoRun: false,
  tmpOrphans: copyOf<Schemas["TmpOrphan"][]>(TMP_ORPHANS),
  machineHealthy: false,
  rescrapeOutsideSandbox: false,
  inventedSheets: {},
  journeyStages: {},
  noStageTitles: [],
  identifiedAt: {},
  undoableResolves: {},
  stagedCopies: {},
  triedReleases: {},
  uncataloguedShows: [],
  heldBeyondCountShows: [],
  metadataRefreshedAt: {},
  restartRequired: false,
  changedFiles: [],
  conflict: false,
  // THE FILE A HAND CAN REACH THE CONFLICT BANNER THROUGH (B-345). One file,
  // and a notifications one rather than a storage one on purpose: the paths
  // are what an operator edits first when trying the editor out, and having
  // THAT save answer « le fichier a bougé » would make the ordinary case the
  // surprising one. Saving anything in `notify` reaches the banner; saving
  // anything else does not.
  movedFiles: [CHANGED_ON_DISK],
});

// BUILT ON FIRST USE, never at module evaluation. A top-level `seeded()` call
// is a side effect, and a module with one cannot be dropped by the bundler even
// when nothing reads it — which left 69 kB of unreferenced seed data in the
// build that had the layer switched OFF.
let current: MockState | null = null;

/** Returns the state the handlers read and write. */
export function mockState(): MockState {
  if (current === null) current = seeded();
  return current;
}

/** Puts every seed back exactly as it was committed. */
export function resetMockState(): void {
  current = seeded();
}

/**
 * The dials a named state turns to reach a state no verb of this layer produces.
 *
 * A DIAL, NEVER A SCENARIO. A scenario says how an operation ANSWERS — its
 * status, its latency; these say what the machine IS: its lock outlived a dead
 * process, its sweep has not finished, a crash left entries behind. A named
 * state runs synchronously, so it cannot ask the layer through the network and
 * wait; it turns these instead.
 */
export type MockDials = {
  setPipelineState: (state: PipelineState) => void;
  setLockStale: (stale: boolean) => void;
  setWatcherEnabled: (enabled: boolean) => void;
  setWatcherDown: (down: boolean) => void;
  setWatcherConfigured: (configured: boolean) => void;
  setAcquisitionQueueEmpty: (empty: boolean) => void;
  setHistoryEmpty: (empty: boolean) => void;
  setHistoryDegraded: (degraded: boolean) => void;
  setMaintenanceLeavesNoRun: (leaves: boolean) => void;
  setSweepFinished: (finished: boolean) => void;
  setTmpOrphans: (present: boolean) => void;
  setMachineHealthy: (healthy: boolean) => void;
  setRescrapeOutsideSandbox: (outside: boolean) => void;
  seedInventedFilm: (title: string, tmdb: number) => void;
  setRunInProgress: (going: boolean) => void;
  setRunTimedOut: (timedOut: boolean) => void;
  setRunRefusedForNfo: (folder: string | null) => void;
  setRunRefusedOutsideSandbox: (refused: boolean) => void;
  setRunRefusedAtIngest: (subject: string, name: string) => void;
  setRunDispatchUnverified: (title: string, cause: string | null) => void;
  setRunPlexEndedAfter: (ended: "verified" | "failed" | "blocked" | null, subject: string) => void;
  setRunJourney: (cardHeld: boolean) => void;
  /**
   * Poses the identifiers several folders hold.
   *
   * @param media The media, as the read serves them.
   */
  setSameIdMedia: (media: Schemas["SameIdMedium"][]) => void;
  /** Gives the queue of the episodes the catalogue does not know its shows. */
  setOffCatalogue: (shows: Schemas["OffCatalogueShow"][]) => void;
  setDeletionKept: (
    ref: { provider: string; providerId: string },
    reason: NonNullable<Schemas["LibraryDeletion"]["reason"]>,
    owedUntil?: number | null,
  ) => void;
  setIncompleteYearless: (title: string) => void;
  setFollowYearless: (title: string) => void;
  setFollowAnnounced: (title: string, firstAirDate: string) => void;
};

/** Those dials, over the layer's own state. */
export const mockDials: MockDials = {
  setPipelineState: (state: PipelineState) => {
    const held = mockState();
    held.pipelineState = state;
    held.maintenanceCommand = null;
    held.pipelineSince = state === IDLE ? null : scenario().now;
    held.pausedSince = state === PAUSED ? scenario().now : null;
  },
  setLockStale: (stale: boolean) => {
    const held = mockState();
    held.lockStale = stale;
    if (stale) held.pipelineSince = scenario().now;
  },
  setWatcherEnabled: (enabled: boolean) => {
    const held = mockState();
    held.watcherEnabled = enabled;
    held.watcherPausedSince = enabled ? null : scenario().now;
  },
  setWatcherDown: (down: boolean) => { mockState().watcherDown = down; },
  setWatcherConfigured: (configured: boolean) => { mockState().watcherConfigured = configured; },
  setAcquisitionQueueEmpty: (empty: boolean) => {
    // WHAT A VEILLE THAT FINDS NOTHING LOOKS LIKE. The three figures are
    // derived from the acquisition queue, so an empty queue is the zero case —
    // and the zero case is a real answer, not an absent one.
    const held = mockState();
    held.takeable = empty ? [] : copyOf<HeldCard[]>(TAKEABLE);
    held.inFlight = empty ? [] : copyOf<HeldCard[]>(IN_FLIGHT);
  },
  setHistoryEmpty: (empty: boolean) => {
    // A FRESH INSTALL, which is a real state and not an error: nothing has run
    // yet, and the list says so rather than drawing a heading over nothing.
    // ONE FACT, TWO READERS (§13): the pipeline's last run is the history's
    // newest, so with no run it is null there too (row 106), never a run the
    // history does not hold.
    const held = mockState();
    held.pipelineRuns = empty ? [] : copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS);
    held.pipeline = { ...held.pipeline, last: empty ? null : copyOf<Schemas["Pipeline"]>(PIPELINE).last };
  },
  setHistoryDegraded: (degraded: boolean) => {
    mockState().historyDegraded = degraded;
  },
  setMaintenanceLeavesNoRun: (leaves: boolean) => {
    mockState().maintenanceLeavesNoRun = leaves;
  },
  setSweepFinished: (finished: boolean) => {
    mockState().sweepFinished = finished;
  },
  setTmpOrphans: (present: boolean) => {
    mockState().tmpOrphans = present ? copyOf<Schemas["TmpOrphan"][]>(TMP_ORPHANS) : [];
  },
  setMachineHealthy: (healthy: boolean) => {
    mockState().machineHealthy = healthy;
  },
  setRescrapeOutsideSandbox: (outside: boolean) => {
    mockState().rescrapeOutsideSandbox = outside;
  },
  // A FILM THE LIBRARY HOLDS ONCE, INVENTED BY THE RULE (row 718): its row, and a filled-in sheet (audit R1) with no
  // poster and a placeholder synopsis and cast — nothing on screen is a real medium's. Seeded once per state; a second
  // call changes nothing.
  seedInventedFilm: (title: string, tmdb: number) => {
    const state = mockState();
    if (state.inventedSheets[title] !== undefined) return;
    const ids = { tmdb: String(tmdb) };
    state.library.unshift({ title, year: 2031, kind: "movie", category: "movies", ids, poster: null } as Schemas["LibraryItem"]);
    state.inventedSheets[title] = {
      title, kind: "movie", year: "2031", rating: null, genres: ["drama"], runtime: null, overview: "Lorem ipsum dolor sit amet.", director: null,
      creator: null, cast: [{ name: "Invented Actor", role: "Invented Role" }], trailer: null, ids, status: "released",
      owned: true,
    };
  },
  setSameIdMedia: (media) => {
    mockState().sameIdMedia = media;
  },
  setOffCatalogue: (shows) => {
    mockState().offCatalogue = { shows, accepted: [], corrected: [] };
  },
  setDeletionKept: (ref, reason, owedUntil = null) => {
    mockState().deletionKept[`${ref.provider}:${ref.providerId}`] = { reason, owedUntil };
  },
  setIncompleteYearless: (title: string) => {
    mockState().yearlessIncomplete.push(title);
  },
  setFollowYearless: (title: string) => {
    // A FOLLOW WHOSE YEAR NOTHING STATES is served `year: null` (the contract's `Follow.year` admits it).
    const follow = mockState().follows.find((one) => one.title === title);
    if (follow !== undefined) follow.year = null;
  },
  setFollowAnnounced: (title: string, firstAirDate: string) => {
    // A SHOW NONE OF WHOSE EPISODES HAS AIRED is served `announced` with its first episode's date, and no
    // count of aired or held episodes — it has none (the contract's `Follow.status`, `nextAirDate`).
    const follow = mockState().follows.find((one) => one.title === title);
    if (follow === undefined) return;
    follow.status = "announced";
    follow.nextAirDate = firstAirDate;
    delete follow.owned;
    delete follow.aired;
  },
  setRunInProgress: (going: boolean) => {
    // THE SNAPSHOT HOLDS NO RUN STILL GOING: this is its first real pipeline
    // row caught after its fifth step — those five verbatim, the sixth live and
    // knowing nothing yet, the rest not in the answer, as a run in flight is.
    const runs = copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS);
    const run = runs.find((one) => one.kind === "pipeline");
    if (going && run) {
      const live = run.steps[STEPS_FINISHED];
      // AND IT IS GOING NOW: its row says how long it has been going (B-538),
      // on the reader's clock, so the run is moved to have begun as long ago as
      // its five finished steps took — every instant shifted by one delta, so
      // the steps keep their order and their lengths.
      const delta = Date.now() - Date.parse(live.startedAt ?? run.startedAt);
      const moved = (instant: string | null | undefined) =>
        instant ? new Date(Date.parse(instant) + delta).toISOString() : instant;
      for (const step of run.steps) Object.assign(step, { startedAt: moved(step.startedAt), endedAt: moved(step.endedAt) });
      run.startedAt = moved(run.startedAt) as string;
      run.steps = [...run.steps.slice(0, STEPS_FINISHED), { name: live.name, status: "running" }];
      Object.assign(run, { outcome: "running", endedAt: null, durationS: null, outputTail: null });
    }
    mockState().pipelineRuns = runs;
  },
  setRunTimedOut: (timedOut: boolean) => {
    // THE SNAPSHOT HOLDS NO RUN THE ENGINE ENDED ITSELF: the first maintenance row is the one
    // that waited for `pipeline.lock` past its deadline and was abandoned — a code and its
    // facts beside the English line of the log, which the screen never shows.
    const runs = copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS);
    const run = runs.find((one) => one.kind === "maintenance");
    if (timedOut && run) {
      Object.assign(run, {
        outcome: "error",
        error: "Timed out: pipeline.lock still held after 1800s; run abandoned, relaunch it.",
        errorCode: "queue_timeout",
        errorParams: { seconds: 1800 },
        steps: [],
      });
    }
    mockState().pipelineRuns = runs;
  },
  setRunRefusedForNfo: (folder: string | null) => {
    // THE SNAPSHOT HOLDS NO RUN THE PLEX CHECK REFUSED: the first maintenance row is the one whose
    // filed folder carries an NFO naming no id — a code and the folder beside the English line of
    // the log, which the screen never shows (row 607).
    const runs = copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS);
    const run = runs.find((one) => one.kind === "maintenance");
    if (folder !== null && run) {
      Object.assign(run, {
        outcome: "error",
        error: `the NFO of ${folder} names no id to compare with Plex's match`,
        errorCode: "nfo_no_id",
        errorParams: { folder },
        steps: [],
      });
    }
    mockState().pipelineRuns = runs;
  },
  setRunRefusedAtIngest: (subject: string, name: string) => {
    // AN INGEST REFUSED ON ITS OWN REASON (row 864): the first pipeline row carries `ingest_refused` with the step's own
    // reason typed beside it (a symbolic link refused) and the engine's English line, which the screen never shows.
    const runs = copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS);
    const run = runs.find((one) => one.kind === "pipeline");
    if (run) {
      Object.assign(run, {
        subject,
        outcome: "error",
        error: `ingest refused: ${name}`,
        errorCode: "ingest_refused",
        errorParams: { kind: "failed", reason: "symlink refused" },
        failedReason: {
          code: "step.ingest.symlink_refused",
          params: { name, path: `/downloads/${name}/sample.mkv`, kind: "file" },
        },
        outputTail: null,
        steps: [],
      });
    }
    mockState().pipelineRuns = runs;
  },
  setRunRefusedOutsideSandbox: (refused: boolean) => {
    // A FILING THE SANDBOX'S GUARD REFUSED (row 718): the first maintenance row carries the dispatch refusal with its
    // `refusal` fact beside the guard's raw English reason, which the screen never shows.
    const runs = copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS);
    const run = runs.find((one) => one.kind === "maintenance");
    if (refused && run) {
      const reason = "Sandbox guard refused the destination: outside every sandbox root";
      Object.assign(run, {
        outcome: "error",
        error: `dispatch error: ${reason}`,
        errorCode: "dispatch_refused",
        errorParams: { action: "error", reason, refusal: "outside_sandbox" },
        steps: [],
      });
    }
    mockState().pipelineRuns = runs;
  },
  setRunDispatchUnverified: (title: string, cause: string | null) => {
    // A FILING REFUSED FOR WANT OF PROOF OF THE FOLDER IN PLACE'S IDENTITY (row 949): the first maintenance row carries
    // the dispatch refusal with the step's own reason typed beside the guard's raw English line, which the screen
    // never shows.
    const runs = copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS);
    const run = runs.find((one) => one.kind === "maintenance");
    if (cause !== null && run) {
      const reason = "Replace blocked: identity of the folder in place could not be verified";
      Object.assign(run, {
        outcome: "error",
        error: `dispatch skipped: ${reason}`,
        errorCode: "dispatch_refused",
        errorParams: { action: "skipped", reason },
        failedReason: { code: "step.dispatch.identity_unverified", params: { name: title, cause } },
        steps: [],
      });
    }
    mockState().pipelineRuns = runs;
  },
  setRunPlexEndedAfter: (ended, subject) => {
    // ONE MEDIUM'S PASSAGE WHOSE PLEX CHECK SETTLED AFTER IT (rows 882, 904): the newest pipeline row becomes the
    // passage of an invented medium, its last step the Plex check entered before the passage ended and left 25
    // minutes after it, as the server reads it from the tunnel stay (`endedAfterRun`, torrent-mate#1456).
    const runs = copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS);
    const run = runs.find((one) => one.kind === "pipeline");
    if (ended !== null && run?.endedAt) {
      const end = Date.parse(run.endedAt);
      const at = (offset: number) => new Date(end + offset * 1000).toISOString();
      const verified = ended === "verified";
      run.subject = subject;
      // ITS MEDIUM WAS FILED: no earlier step held it back, so only the Plex check says what the passage left.
      for (const step of run.steps) if (step.counts) delete step.counts.blocked;
      const status = { verified: "success", failed: "error", blocked: "blocked" }[ended];
      const plex: Schemas["RunDetail"]["steps"][number] = {
        name: "plex", status, startedAt: at(-5), endedAt: at(LATE_PLEX_S), endedAfterRun: true,
        elapsedS: LATE_PLEX_S + 5, successCount: verified ? 1 : 0, skipCount: 0, errorCount: 0, unmatchedCount: 0,
        counts: verified ? {} : { blocked: 1 }, reasons: [],
      };
      run.steps = [...run.steps, plex];
    }
    mockState().pipelineRuns = runs;
  },
  setRunJourney: (cardHeld) => {
    // THE JOURNEY ONE MEDIUM'S PASSAGE CLIMBED (row 906), as the server names it in `RunDetail.journeyId`: the newest
    // pipeline row, a passage, names the journey of the first card « À traiter » holds at rest that a tunnel carries,
    // that card titled as the passage's medium; with no card held, a journey no card carries any more.
    const state = mockState();
    const run = state.pipelineRuns.find((one) => one.kind === "pipeline");
    if (run === undefined) return;
    const card = cardHeld
      ? state.blocked.find((one) => !isSetAside(one) && onTheWire(one).journeyId !== null)
      : undefined;
    if (card !== undefined) card.title = run.subject ?? card.title;
    run.journeyId = card === undefined ? journeyIdOf(GONE_JOURNEY) : onTheWire(card).journeyId;
  },
};

/** The key of a journey no card carries any more, for `setRunJourney`. */
const GONE_JOURNEY = "a journey handled since";

/** How long after its passage the Plex check of `setRunPlexEndedAfter` settled, in seconds. */
const LATE_PLEX_S = 25 * 60;
