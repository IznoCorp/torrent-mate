// What a mutation changes, and what a reset puts back.
//
// A MUTATION MUST CHANGE WHAT THE NEXT READ RETURNS, or it proves nothing:
// L09's optimistic paths and their rollbacks are written against a layer where
// following a mutation with a read shows the change. So the seeds are copied
// once into a mutable state, and the copies are what the handlers read.
//
// AND A TEST STARTS FROM THE SEEDS, whatever the one before it did:
// `resetMockState()` returns the layer to its seeded state on demand.
//
// EVERY VALUE HERE COMES FROM A SEED. Nothing in this file invents one; the
// only literals are the identifiers of the seeds themselves.
import BLOCKED from "./seeds/blocked.json" with { type: "json" };
import FOLLOWS from "./seeds/follows.json" with { type: "json" };
import FOLLOW_RULES from "./seeds/follow-rules.json" with { type: "json" };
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
import { studyFill } from "../lib/study.ts";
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
  /** The identifiers several folders hold (§ 8): none in the seed. */
  sameIdMedia: Schemas["SameIdMedium"][];
  /** The episodes the catalogue does not know (B-475): none in the seed, a dial gives them. */
  offCatalogue: {
    shows: Schemas["OffCatalogueShow"][];
    /** The episodes said right, each by its show's id and its numbers. */
    accepted: string[];
    /** The files corrected, with what the queue lists of it. */
    corrected: { file: number; view: Schemas["EpisodeCorrection"] }[];
    /** The videos of a show that no episode holds. */
    unplaced: Schemas["UnplacedShow"][];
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
  /** The follow rules of every account, and what each asked for (torrent-mate#193). */
  followRules: { account: string; rule: Omit<Schemas["FollowRule"], "counts" | "total" | "read" | "unread" | "possessionUnknown">; requested: string[] }[];
  /** The push tokens devices registered (K5), in arrival order. */
  pushDevices: Schemas["PushDevice"][];
  /**
   * THE QUEUE, IN BOTH SCENARIOS, and the pairing is the engine's own.
   *
   * The prototype has always carried two worlds — a DENSE one, which is what a
   * busy morning looks like, and the REAL one recorded off the operator's own
   * run. The engine held both and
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
  /** The closed journeys somebody marked seen, for every account. */
  closed: HeldCard[];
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
  /** When a medium's identification was settled by a choice, by the title it goes on under: its rung « identifié » carries it. */
  identifiedAt: Record<string, number>;
  /**
   * The pending decisions a resolve settled in this layer, by the settled decision's id: what the
   * resolve's inverse puts back (K4b-G5). A decision seeded settled was never resolved here.
   */
  undoableResolves: Record<string, HeldPendingDecision>;
  /** The releases already tried per title, which the release read no longer offers. */
  triedReleases: Record<string, string[]>;
  /** The shows whose episode list is not known, POSED by a test: a one-off season of one is refused. */
  uncataloguedShows: string[];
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

/** THE STUDY'S FILLS: thirty follows made of the seeds' own library, or the one follow of a new household. */
function studyFollows(): Schemas["Follow"][] {
  const held = copyOf<Schemas["Follow"][]>(FOLLOWS);
  if (studyFill() === "near") return held.filter((one) => one.title === "L'Odyssée");
  if (studyFill() !== "full") return held;
  const states = ["up_to_date", "pending", "up_to_date", "to_grab", "up_to_date", "acquiring", "announced", "up_to_date"];
  const shows = copyOf<Schemas["LibraryItem"][]>(LIBRARY_ITEMS)
    .filter((item) => item.poster != null && item.kind === "show" && !held.some((one) => one.title === item.title));
  const added = shows.slice(0, 16).map((item, index) => {
    const aired = 8 + ((index * 7) % 40);
    const status = states[index % states.length];
    return { ...held.find((one) => one.title === "Silo"), title: item.title, ids: item.ids, poster: item.poster, year: item.year, kind: "show",
      status, showStatus: index % 3 === 0 ? "Ended" : "Continuing", aired, owned: status === "up_to_date" ? aired : aired - 1 - (index % 3),
      searches: index * 3, addedAt: 1781000000 + index * 86400 * 4, nextAirDate: index % 2 === 0 ? "2026-09-1" + (index % 9) : null, fresh: false };
  });
  return [...held, ...added] as unknown as Schemas["Follow"][];
}

/** Empties a list in the near-empty fill. */
const unlessNear = <Value>(list: Value[], keep = 0): Value[] => (studyFill() === "near" ? list.slice(0, keep) : list);

const seeded = (): MockState => ({
  follows: studyFollows(),
  removedFollows: [],
  pendingDecisions: unlessNear(copyOf<HeldPendingDecision[]>(PENDING_DECISIONS)),
  settledDecisions: copyOf<HeldSettledDecision[]>(SETTLED_DECISIONS),
  pipeline: copyOf<Schemas["Pipeline"]>(PIPELINE),
  library: unlessNear(copyOf<Schemas["LibraryItem"][]>(LIBRARY_ITEMS), 6),
  deletedTitles: [],
  sameIdMedia: [],
  offCatalogue: { shows: [], accepted: [], corrected: [], unplaced: [] },
  deletionKept: {},
  notificationsOff: {},
  rejectedSuggestions: {},
  followRules: copyOf<MockState["followRules"]>(FOLLOW_RULES),
  pushDevices: [],
  stuck: unlessNear(copyOf<HeldCard[]>(STUCK)),
  stuckLoaded: copyOf<HeldCard[]>(STUCK_LOADED),
  moving: unlessNear(copyOf<HeldCard[]>(MOVING)),
  movingReel: [],
  settled: copyOf<HeldCard[]>(SETTLED),
  settledLoaded: copyOf<HeldCard[]>(SETTLED_LOADED),
  closed: [],
  takeable: unlessNear(copyOf<HeldCard[]>(TAKEABLE)),
  blocked: unlessNear(copyOf<HeldCard[]>(BLOCKED), 1),
  inFlight: unlessNear(copyOf<HeldCard[]>(IN_FLIGHT)),
  inFlightReel: [],
  // THE CROSS-SEED SWITCHES ON: the default scenario shows the live states (L17, round 9 Q9).
  settings: liveCrossSeedSettings(copyOf<Schemas["SettingsTopic"][]>(SETTINGS)),
  secrets: copyOf<Schemas["Secret"][]>(SECRETS),
  pipelineState: IDLE,
  pipelineRuns: copyOf<Schemas["RunDetail"][]>(PIPELINE_RUNS),
  searchRuns: {},
  watcherEnabled: true,
  pipelineSince: null,
  maintenanceCommand: null,
  pausedSince: null,
  watcherPausedSince: null,
  runEndingsSeen: 0,
  lockStale: false,
  maintenanceLeavesNoRun: false,
  tmpOrphans: copyOf<Schemas["TmpOrphan"][]>(TMP_ORPHANS),
  journeyStages: {},
  identifiedAt: {},
  undoableResolves: {},
  triedReleases: {},
  uncataloguedShows: [],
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
 * The dials a test turns to reach a state no verb of this layer produces.
 *
 * A DIAL, NEVER A SCENARIO. A scenario says how an operation ANSWERS — its
 * status, its latency; these say what the machine IS: its lock outlived a dead
 * process, its sweep has not finished, a crash left entries behind. A named
 * state runs synchronously, so it cannot ask the layer through the network and
 * wait; it turns these instead.
 */
export type MockDials = {
  setPipelineState: (state: PipelineState) => void;
  setHistoryEmpty: (empty: boolean) => void;
  setMaintenanceLeavesNoRun: (leaves: boolean) => void;
  setRunPlexEndedAfter: (ended: "verified" | "failed" | "blocked" | null, subject: string) => void;
  setRunJourney: (cardHeld: boolean) => void;
  /** Gives the queue of the episodes the catalogue does not know its shows. */
  setOffCatalogue: (shows: Schemas["OffCatalogueShow"][], unplaced?: Schemas["UnplacedShow"][]) => void;
  setDeletionKept: (
    ref: { provider: string; providerId: string },
    reason: NonNullable<Schemas["LibraryDeletion"]["reason"]>,
    owedUntil?: number | null,
  ) => void;
  setFollowYearless: (title: string) => void;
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
  setMaintenanceLeavesNoRun: (leaves: boolean) => {
    mockState().maintenanceLeavesNoRun = leaves;
  },
  setOffCatalogue: (shows, unplaced = []) => {
    mockState().offCatalogue = { shows, accepted: [], corrected: [], unplaced };
  },
  setDeletionKept: (ref, reason, owedUntil = null) => {
    mockState().deletionKept[`${ref.provider}:${ref.providerId}`] = { reason, owedUntil };
  },
  setFollowYearless: (title: string) => {
    // A FOLLOW WHOSE YEAR NOTHING STATES is served `year: null` (the contract's `Follow.year` admits it).
    const follow = mockState().follows.find((one) => one.title === title);
    if (follow !== undefined) follow.year = null;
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
