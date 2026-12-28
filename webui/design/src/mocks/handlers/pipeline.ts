// The pipeline: its levers, its runs, and the locks that hold it.
//
// A SUBJECT OF ITS OWN, and staging is not it. What has arrived and not yet
// settled is one question; what the machine is doing about all of it at once —
// running, paused, triggered automatically or not, holding its lock — is
// another, and these routes lived under the first one's name.
//
// ONE FIELD PER FACT, AND EVERY READ A PROJECTION OF IT (§13). The automatic
// trigger is answered by the pipeline's status as `watcherEnabled` AND by the
// locks as `sentinels.watcherPaused`; the pause is answered by the pipeline's
// state AND by the locks' `pause` sentinel. The layer holds one field for each
// and both reads derive from it, so the two can never disagree — two fields
// that could is the defect, not something an interface should reconcile.
import PIPELINE_RUNS from "../seeds/pipeline-runs.json";
import { GET, POST, field, route } from "./shared";
import { mockState } from "../state";
import { DETECTION_MILLISECONDS, scenario } from "../scenario";
import { emit } from "../stream";
import { log } from "../stream-server";
import { refused, type MockRequest, type MockRoute } from "../router";
import type { components } from "../../contract/types";

type Schemas = components["schemas"];
type PipelineState = Schemas["PipelineState"];
type RunDetail = Schemas["RunDetail"];
type RunSummary = Schemas["RunSummary"];
type StepCounts = Schemas["StepCounts"];
type StepTiming = Schemas["StepTiming"];

// The contract's own vocabulary for what the pipeline is doing.
const RUNNING: PipelineState = "running";
const QUEUED: PipelineState = "queued";
const PAUSED: PipelineState = "paused";
const IDLE: PipelineState = "idle";

// How a run ended, or that it has not.
const SUCCEEDED: Schemas["RunOutcome"] = "success";
const STILL_RUNNING: Schemas["RunOutcome"] = "running";

// The two states of the bounded sweep.
const SWEEP_PENDING: Schemas["TmpOrphanSweep"]["status"] = "pending";
const SWEEP_READY: Schemas["TmpOrphanSweep"]["status"] = "ready";

// The history's defaults, which are the backend's own: every kind, newest
// first, fifty at a time.
const EVERY_KIND = "all";
const OLDEST_FIRST = "started_at";
const DEFAULT_PAGE_SIZE = 50;

// A step that failed, and the count of the media a step blocked.
const FAILED = "error";
const BLOCKED = "blocked";

// THE RUN « Vérifier maintenant » LAUNCHES, as the backend records it:
// a maintenance run of the detection command, triggered from the interface.
const DETECTION_TRIGGER = "web";
const DETECTION_KIND = "maintenance";
const DETECTION_COMMAND = "follow-detect";
const DETECTION_RUN_PREFIX = "detection-";

// WHAT ENDS A DETECTION RUN: the event the backend sends when a run ends. The
// layer sends it itself once the run has lasted its time, and a named state
// that wants the figures at once sends it sooner. A read never ends a run —
// reading a run is not a reason for it to be over.
const RUN_ENDED = "PipelineEnded";
// WHAT SAYS A CHECK'S FIGURES MOVED while it still goes, and the kind of the run that says it.
const RUN_PROGRESSED = "RunProgressed";
const CHECK_KIND = "acquisition";

const MILLISECONDS_PER_SECOND = 1000;

// Why a run nobody holds is refused, in the problem body's own words.
const UNKNOWN_RUN = "no run carries that identifier";

// Why a second pass is refused, in the problem body's own words.
const RUN_ALREADY_GOING = "a pipeline pass is already going";

/**
 * How long ago something happened, on the layer's frozen clock.
 *
 * @param since When it happened, or null when it has not.
 * @returns The age in seconds, or null.
 */
function ageSince(since: string | null): number | null {
  if (since === null) return null;
  // A RUN STARTED BY HAND IS DATED AFTER THE HISTORY (see `afterTheLastRun`),
  // which is after the frozen clock: on a clock that does not move it has just
  // begun, never a negative age.
  return Math.max(0, (Date.parse(scenario().now) - Date.parse(since)) / MILLISECONDS_PER_SECOND);
}

/**
 * The instant a run started by hand is dated: when the last run ended.
 *
 * The layer's clock is frozen before the seeded history, so a run dated by it
 * would be drawn before, and sorted under, passages it followed. The seed
 * carries no period, but every run carries its own end: the new run begins
 * where the last one stopped — its `endedAt`, or its start plus a detection's
 * length while it is still going — and so lands at the top of the list.
 *
 * @param state The layer's state.
 * @returns The instant, as the history writes one.
 */
function afterTheLastRun(state: ReturnType<typeof mockState>): string {
  const finished = state.pipelineRuns.map((run) =>
    run.endedAt !== null && run.endedAt !== undefined
      ? Date.parse(run.endedAt)
      : Date.parse(run.startedAt) + DETECTION_MILLISECONDS);
  if (finished.length === 0) return scenario().now;
  return new Date(Math.max(...finished)).toISOString();
}

/**
 * The instant a run started by hand that is STILL GOING is dated: now, on the
 * real clock, and never before the history it follows.
 *
 * ITS ROW SAYS HOW LONG IT HAS BEEN GOING (B-538), counted on the reader's
 * clock — a run dated by the layer's clock, months behind, would read as going
 * for months the moment it was asked.
 *
 * @param state The layer's state, whose history it must follow.
 * @returns The instant, ISO.
 */
function startedNow(state: ReturnType<typeof mockState>): string {
  return new Date(Math.max(Date.now(), Date.parse(afterTheLastRun(state)))).toISOString();
}

/**
 * One step reduced to what a list row needs: its name, its status, its counts, and when it ended.
 *
 * ITS END IS LISTED (row 906): the list line says the hour of a step that ended after its passage, as the server
 * serves it on `StepCounts`.
 *
 * @param step The step in full.
 * @returns The step without its start, its length and its reasons.
 */
function countsOf(step: StepTiming): StepCounts {
  const { startedAt: _started, elapsedS: _elapsed, reasons: _reasons, ...counts } = step;
  return { ...counts, endedAt: step.endedAt ?? null };
}

/**
 * One run as the history lists it: its facts, the failing step and the blocked
 * media read off its steps.
 *
 * @param run The run in full.
 * @returns Its summary.
 */
function summaryOf(run: RunDetail): RunSummary {
  const { error: _error, optionsJson: _options, outputTail: _output, journeyId: _journey, steps, ...summary } = run;
  return {
    ...summary,
    steps: steps.map(countsOf),
    failedStep: steps.find((step) => step.status === FAILED)?.name ?? null,
    blockedCount: steps.reduce((count, step) => count + (step.counts?.[BLOCKED] ?? 0), 0),
    // NO PASSAGE OF ONE MEDIUM IS SEEDED: a state that draws one sets it (O-4).
    subject: run.subject ?? null,
  };
}

/**
 * Ends every detection run in flight once a run-ending event nobody answered has been sent.
 *
 * COUNTED, NOT POSITIONED. A named state asks for a veille and sends the event
 * in the same breath, and the launch may reach the layer after the event does;
 * an event is therefore answered by whatever runs are in flight when it is
 * first noticed, and never twice.
 *
 * @param state The layer's state.
 */
function advanceEveryDetection(state: ReturnType<typeof mockState>): void {
  const endedCount = log.entries.filter((entry) => entry.type === RUN_ENDED).length;
  if (endedCount <= state.runEndingsSeen) return;
  state.runEndingsSeen = endedCount;
  state.pipelineRuns
    .filter((run) => run.outcome === STILL_RUNNING && run.runUid.startsWith(DETECTION_RUN_PREFIX))
    .forEach((run) => endDetection(state, run));
}

/**
 * Ends one detection run.
 *
 * The figures are the acquisition queue's, which is where the three numbers
 * DOIT-6 requires have always been derived from in this layer.
 *
 * @param state The layer's state.
 * @param run The run to end.
 */
function endDetection(state: ReturnType<typeof mockState>, run: RunDetail): void {
  run.outcome = SUCCEEDED;
  run.endedAt = run.startedAt;
  run.durationS = ageSince(run.startedAt);
  const found = state.takeable.length + state.inFlight.length;
  // WHAT IS TAKEN WAS AVAILABLE FIRST: the server counts it in both.
  run.steps = [detectionStep(found, { available: found, grabbed: state.inFlight.length, unsearched: 0 })];
}

/**
 * A detection's step, as the server serves it.
 *
 * @param found How many media it found new.
 * @param done What the search and the grab have done with them.
 * @returns The step.
 */
function detectionStep(found: number, done: { available: number; grabbed: number; unsearched: number }): RunDetail["steps"][number] {
  return {
    name: DETECTION_COMMAND,
    status: SUCCEEDED,
    // THE SERVER'S `detected` IS EVERYTHING CONSIDERED; what was found new is what it enqueued (row 536 D17).
    counts: { detected: found, enqueued: found, skipped_owned: 0, ...done },
  };
}

/**
 * Moves a check on: what it detected is known, and its search has begun.
 *
 * @param state The layer's state.
 * @param runUid The check.
 */
function searchBegins(state: ReturnType<typeof mockState>, runUid: string): void {
  const run = state.pipelineRuns.find((one) => one.runUid === runUid && one.outcome === STILL_RUNNING);
  const found = state.takeable.length + state.inFlight.length;
  if (run === undefined || found === 0) return;
  run.steps = [detectionStep(found, { available: 1, grabbed: 0, unsearched: found - 1 })];
  emit(RUN_PROGRESSED, { uid: runUid, kind: CHECK_KIND });
}

/**
 * The maintenance run holding the pipeline's lock, when one is in flight.
 *
 * @param state The layer's state.
 * @returns The run, or undefined.
 */
function maintenanceInFlight(state: ReturnType<typeof mockState>): RunDetail | undefined {
  advanceEveryDetection(state);
  return state.pipelineRuns.find(
    (run) => run.kind === DETECTION_KIND && run.outcome === STILL_RUNNING,
  );
}

/**
 * Launches the veille: appends a detection run to the history, still running.
 *
 * The run lasts its time on a real clock and then the layer sends the event
 * that ends it — unless the layer was reset meanwhile, in which case the timer
 * belongs to a state nobody is looking at any more and does nothing.
 *
 * @returns The run's identifier, which is what the 202 names.
 */
export function launchDetection(): { runUid: string } {
  const state = mockState();
  advanceEveryDetection(state);
  const runUid = DETECTION_RUN_PREFIX + String(state.pipelineRuns.length);
  state.pipelineRuns = [
    {
      runUid,
      trigger: DETECTION_TRIGGER,
      dryRun: false,
      startedAt: startedNow(state),
      endedAt: null,
      outcome: STILL_RUNNING,
      durationS: null,
      kind: DETECTION_KIND,
      command: DETECTION_COMMAND,
      steps: [],
      error: null,
      optionsJson: null,
      outputTail: null,
    },
    ...state.pipelineRuns,
  ];
  setTimeout(() => {
    if (mockState() === state) searchBegins(state, runUid);
  }, DETECTION_MILLISECONDS / 2);
  setTimeout(() => {
    if (mockState() === state) emit(RUN_ENDED, {});
  }, DETECTION_MILLISECONDS);
  return { runUid };
}

/**
 * Who holds the pipeline's lock, as the locks read names it.
 *
 * @param state The layer's state.
 * @param held Whether the lock is there.
 * @param maintenance The maintenance run in flight, when one holds it.
 * @returns The holder, its command and its run; all null for a free lock.
 */
function holderOf(
  state: ReturnType<typeof mockState>,
  held: boolean,
  maintenance: RunDetail | undefined,
): Pick<Schemas["LockState"], "holder" | "command" | "runUid"> {
  if (!held) return { holder: null, command: null, runUid: null };
  // A STALE LOCK'S PROCESS IS GONE: nothing says what it was.
  if (state.lockStale) return { holder: "unknown", command: null, runUid: null };
  if (state.maintenanceCommand !== null) {
    return { holder: "maintenance", command: state.maintenanceCommand, runUid: null };
  }
  if (state.pipelineState === IDLE && maintenance !== undefined) {
    return { holder: "maintenance", command: maintenance.command ?? null, runUid: maintenance.runUid };
  }
  return { holder: "pipeline", command: null, runUid: null };
}

/** Every route this subject answers. */
export function pipelineRoutes(): MockRoute[] {
  return [
    route("readPipeline", GET, "/pipeline/status", () => {
      const state = mockState();
      return {
        ...state.pipeline,
        state: state.pipelineState,
        // THE CONFIGURATION'S OFF WINS over the lever, as the supervisor reads them.
        watcherEnabled: state.watcherConfigured && state.watcherEnabled,
        watcherConfigured: state.watcherConfigured,
        watcherDown: state.watcherDown,
      };
    }),
    // THE BACKEND'S OWN ANSWER. A second pipeline pass asked while one is
    // going is the same action on the same target already under way — the
    // strict duplicate the interface may refuse — so it is answered 409. A pass
    // WAITS only behind a maintenance run holding the lock, and says so. Each
    // verb states the transition it makes rather than flipping between values.
    route("runPipeline", POST, "/pipeline/run", () => {
      const state = mockState();
      if (state.pipelineState !== IDLE) return refused(409, RUN_ALREADY_GOING);
      state.pipelineState = maintenanceInFlight(state) === undefined ? RUNNING : QUEUED;
      state.maintenanceCommand = null;
      state.pipelineSince = scenario().now;
      return { state: state.pipelineState, uid: null };
    }),
    route("pausePipeline", POST, "/pipeline/pause", () => {
      const state = mockState();
      // AT REST TOO: the pause is a sentinel, whatever runs (`app/tunnels/levers.py`).
      if (state.pipelineState !== PAUSED) {
        state.pipelineState = PAUSED;
        state.pausedSince = scenario().now;
      }
      return { state: state.pipelineState };
    }),
    route("resumePipeline", POST, "/pipeline/resume", () => {
      const state = mockState();
      if (state.pipelineState === PAUSED) {
        // BACK TO WHAT IT HELD: a run where one was going, nothing where it was asked at rest.
        state.pipelineState = state.pipelineSince === null ? IDLE : RUNNING;
        state.pausedSince = null;
      }
      return { state: state.pipelineState };
    }),
    route("killPipeline", POST, "/pipeline/kill", () => {
      const state = mockState();
      state.pipelineState = IDLE;
      state.maintenanceCommand = null;
      state.pipelineSince = null;
      state.pausedSince = null;
      return { state: state.pipelineState };
    }),
    route("setWatcher", POST, "/pipeline/watcher", (request) => {
      const state = mockState();
      const enabled = field(request.body, "enabled") === true;
      if (enabled !== state.watcherEnabled) {
        state.watcherPausedSince = enabled ? null : scenario().now;
      }
      state.watcherEnabled = enabled;
      return { watcherEnabled: state.watcherConfigured && state.watcherEnabled };
    }),
    route("readPipelineHistory", GET, "/pipeline/history", (request: MockRequest) => {
      const state = mockState();
      const kind = request.query.get("kind") ?? EVERY_KIND;
      const limit = Number(request.query.get("limit") ?? DEFAULT_PAGE_SIZE);
      const offset = Number(request.query.get("offset") ?? 0);
      advanceEveryDetection(state);
      const matching = state.pipelineRuns.filter(
        (run) => kind === EVERY_KIND || run.kind === kind,
      );
      const ordered = [...matching].sort(
        (left, right) => Date.parse(right.startedAt) - Date.parse(left.startedAt),
      );
      if (request.query.get("sort") === OLDEST_FIRST) ordered.reverse();
      return {
        runs: ordered.slice(offset, offset + limit).map(summaryOf),
        total: matching.length,
        degraded: state.historyDegraded,
      };
    }),
    // AN UNKNOWN RUN IS REFUSED, as the backend refuses it: a 404 is the
    // answer « nobody holds that passage » has, and the run's own screen draws
    // it with a way back rather than an empty passage. The code is the run's own, never the route's.
    route("readRun", GET, "/pipeline/history/{runUid}", (request) => {
      const state = mockState();
      const run = state.pipelineRuns.find((one) => one.runUid === request.parameters.runUid);
      if (run === undefined) return refused(404, UNKNOWN_RUN, "run.not_found");
      advanceEveryDetection(state);
      return run;
    }),
    route("readLocks", GET, "/maintenance/locks", () => {
      const state = mockState();
      // A STALE WRITER IS NOT A HELD ONE, as the server answers it: the lease
      // still names a process that is gone, so nothing is blocked and the
      // supervisor settles it at its next pass. Its age is still given.
      // A MAINTENANCE RUN HOLDS IT TOO: a maintenance command is the writer
      // for its whole run.
      const maintenance = maintenanceInFlight(state);
      const held = !state.lockStale && (state.pipelineState !== IDLE || maintenance !== undefined);
      return {
        pipelineLock: {
          held,
          ageS: held || state.lockStale ? ageSince(state.pipelineSince ?? maintenance?.startedAt ?? null) : null,
          stale: state.lockStale,
          pid: null,
          ...holderOf(state, held, maintenance),
        },
        sentinels: {
          pause: state.pipelineState === PAUSED,
          pauseAgeS: ageSince(state.pausedSince),
          watcherPaused: !state.watcherEnabled,
          watcherPausedAgeS: ageSince(state.watcherPausedSince),
        },
        // THE ENTRIES ARE NOT AN ANSWER UNTIL THE SWEEP HAS FINISHED (§13):
        // an unfinished sweep answers `pending` and NO list, because « none
        // found so far » and « none » are different facts.
        sweep: state.sweepFinished
          ? { status: SWEEP_READY, ageS: ageSince(scenario().now), orphans: state.tmpOrphans }
          : { status: SWEEP_PENDING, ageS: null, orphans: [] },
      };
    }),
  ];
}
