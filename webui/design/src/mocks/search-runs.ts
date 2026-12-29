// The searches asked of the layer, each named by its run.
import { mockState } from "./state";

const SEARCH_RUN_PREFIX = "search-run-";

/**
 * Opens the run of a search asked for.
 *
 * @returns Its uid, which `readAcquisitionStatus` is asked about.
 */
export function openSearchRun(): string {
  const runs = mockState().searchRuns;
  const runUid = SEARCH_RUN_PREFIX + String(Object.keys(runs).length + 1);
  runs[runUid] = 0;
  return runUid;
}
