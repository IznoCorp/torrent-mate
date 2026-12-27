// A destructive command's trial, recorded in the history as the server records one: it is
// what opens « Lancer pour de vrai » (O-3 = A).
//
// ON THE WALL CLOCK, not the layer's frozen day: the interface closes its button thirty
// minutes after the trial ended, read against the instant it is looked at.
import MAINTENANCE_RESULTS from "../seeds/maintenance-results.json";
import { mockState } from "../state";
import { emit } from "../stream";
import type { components } from "../../contract/types";

type RunDetail = components["schemas"]["RunDetail"];

type Result = { outcome: RunDetail["outcome"]; facts: object; lines?: string[] };

/** What a command writes, as the server's do: one line of facts, then what a trial would delete; all invented. */
const RESULTS = MAINTENANCE_RESULTS as Record<string, Result>;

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
  const result = RESULTS[command] ?? RESULTS[dryRun ? "trial" : "run"];
  const run: RunDetail = {
    runUid, trigger: "web", dryRun, startedAt: ended, endedAt: ended, outcome: result.outcome, durationS: 0,
    kind: "maintenance", command, steps: [], error: null, optionsJson: "{}",
    outputTail: [JSON.stringify(result.facts), ...(result.lines ?? [])].join("\n"),
  };
  state.pipelineRuns = [run, ...state.pipelineRuns];
  // A TRIAL HOLDS NO LOCK, so it is settled for good. A REAL RUN keeps the lock the ask took until the layer
  // resets: announcing it settled would move the levers with no pipeline event (rule levers_stay_live).
  if (dryRun) emit("RunSettled", { uid: runUid, kind: "job", settlement: "success" });
  return runUid;
}
