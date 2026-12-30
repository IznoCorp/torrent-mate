// The failed passages of the last seven days, each one a door to its own page.
//
// SYSTÈME COUNTED THEM AND LED NOWHERE (dev, 2026-12-26): « 7 en échec » named the latest in one line, and its reader
// had to find the others by eye in fifty rows. The row opens this panel; a single failure opens its page at once.
import i18next from "i18next";

import type { Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { panel } from "../../lib/shell-doors";
import { registerVerb } from "../../lib/verbs";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { runLabel } from "./run-list";

type RunHistory = Schemas["RunHistory"];

/** The history's address: the panel's read lives under it, so what refreshes the list refreshes the panel. */
const HISTORY = "/api/v1/pipeline/history";

/** How many passages the panel searches: well over a week of them. */
const SEARCHED = 1000;

/** The days Système counts its failures over, in milliseconds. */
const WINDOW_MS = 7 * 24 * 3600 * 1000;

/** The panel's kind, and the verb of the row that opens it. */
const FAILED_RUNS = "failed-runs";

/** The passages the panel looks for the failed ones in. */
const searchedRuns = {
  queryKey: [HISTORY, FAILED_RUNS],
  queryFn: async () => (await read(`${HISTORY}?limit=${SEARCHED}`)) as RunHistory,
};

/**
 * The failed passages of the last seven days, newest first.
 *
 * @param runs The history's passages.
 * @param now The instant, epoch milliseconds.
 * @returns Those that ended in error and started within the window.
 */
export function failedRuns(runs: RunHistory["runs"], now: number): RunHistory["runs"] {
  return runs.filter((run) => run.outcome === "error" && now - Date.parse(run.startedAt) <= WINDOW_MS);
}

/**
 * The panel: one line per failed passage, then how many the history no longer lists.
 *
 * @param counted How many failures Système counted.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while the history has not landed.
 */
export function failedRunsPanel(counted: string, cache: PanelCache): PanelDescriptor | null {
  const history = cache.held<RunHistory>(searchedRuns.queryKey);
  if (history === undefined) return null;
  const say = i18next.t.bind(i18next);
  const failed = failedRuns(history.runs, Date.now());
  const missing = Number(counted) - failed.length;
  return {
    title: say("panels.failedRuns.title"),
    meta: say("panels.failedRuns.meta"),
    blocs: [
      history.degraded ? { type: "note", text: say("screens.system.runsDegraded") } : null,
      {
        type: "actions",
        actions: failed.map((run) => ({
          text: runLabel(run, say),
          target: { run: run.runUid },
        })),
      },
      missing > 0 ? { type: "note", text: say("panels.failedRuns.more", { count: missing }) } : null,
    ],
  };
}

registerProducer(FAILED_RUNS, { produce: failedRunsPanel, needs: () => [searchedRuns], followsEvents: true });
registerVerb(FAILED_RUNS, (counted) => panel.produce(FAILED_RUNS, counted));
