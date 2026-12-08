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

/**
 * Records a command's trial in the history, succeeded and ended now, and says it settled.
 *
 * @param command The command tried.
 * @returns The run's identifier.
 */
export function recordTrial(command: string): string {
  const state = mockState();
  const runUid = `maintenance-trial-${state.pipelineRuns.length}`;
  const ended = new Date().toISOString();
  const run: RunDetail = {
    runUid, trigger: "web", dryRun: true, startedAt: ended, endedAt: ended, outcome: "success", durationS: 0,
    kind: "maintenance", command, steps: [], error: null, optionsJson: "{}", outputTail: TRIAL_OUTPUT,
  };
  state.pipelineRuns = [run, ...state.pipelineRuns];
  emit("RunSettled", { uid: runUid, kind: "job", settlement: "success" });
  return runUid;
}
