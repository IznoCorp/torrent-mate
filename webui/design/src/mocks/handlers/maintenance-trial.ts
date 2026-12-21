// A destructive command's trial, recorded in the history as the server records one: it is
// what opens « Lancer pour de vrai » (O-3 = A).
//
// ON THE WALL CLOCK, not the layer's frozen day: the interface closes its button thirty
// minutes after the trial ended, read against the instant it is looked at.
import { mockState } from "../state";
import { emit } from "../stream";
import type { components } from "../../contract/types";

type RunDetail = components["schemas"]["RunDetail"];

// What a trial writes: the files it would touch, all invented.
const TRIAL_OUTPUT = [
  "DRY RUN — nothing is modified",
  "would remove 001-MOVIES/Harbor Lights (2011)/Harbor Lights.sample.mkv",
  "would remove 001-MOVIES/The Long Winter (2016)/.actors",
  "would remove 002-TVSHOWS/Paper Kingdom (2019)/Season 02/@eaDir",
  "3 entries would be removed",
].join("\n");

// What a real run of a non-deleting command writes, as text: no escape, no object repr (row 536 D19).
const RUN_OUTPUT = ["scanning 001-MOVIES", "scanning 002-TVSHOWS", "14 entries read, nothing to repair"].join("\n");

/**
 * Records a command's run in the history, succeeded and ended now, and says a trial settled.
 *
 * A TRIAL names what a deleting command would touch and opens its real run; any other run writes its own log.
 *
 * @param command The command run.
 * @param dryRun Whether it is the blank run.
 * @returns The run's identifier, which is what the ask answers.
 */
export function recordMaintenanceRun(command: string, dryRun: boolean): string {
  const state = mockState();
  const runUid = `maintenance-${dryRun ? "trial" : "run"}-${state.pipelineRuns.length}`;
  const ended = new Date().toISOString();
  const run: RunDetail = {
    runUid, trigger: "web", dryRun, startedAt: ended, endedAt: ended, outcome: "success", durationS: 0,
    kind: "maintenance", command, steps: [], error: null, optionsJson: "{}", outputTail: dryRun ? TRIAL_OUTPUT : RUN_OUTPUT,
  };
  state.pipelineRuns = [run, ...state.pipelineRuns];
  // A TRIAL HOLDS NO LOCK, so it is settled for good. A REAL RUN keeps the lock the ask took until the layer
  // resets: announcing it settled would move the levers with no pipeline event (rule levers_stay_live).
  if (dryRun) emit("RunSettled", { uid: runUid, kind: "job", settlement: "success" });
  return runUid;
}
