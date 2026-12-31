// A destructive command's TRIAL, and whether « Lancer pour de vrai » is open on it (O-3 = A).
//
// THE SERVER IS THE AUTHORITY: it refuses a real run with no successful dry run of the same
// action, ended under 30 minutes before the ask (`maintenance.dry_run_first`), and the right
// `library.delete` it lacks. What is derived here is the same reading, so the button offers
// what the server would accept and says why when it would not.
import { read } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";
import type { Rights } from "../../lib/rights";
import { HISTORY_KEY } from "../../lib/query-keys";

/** How long a successful trial opens the real run, from its end — the server's own figure. */
export const TRIAL_VALID_MS = 30 * 60 * 1000;

/** How many of the newest maintenance runs are searched for the trial. */
const RUNS_SEARCHED = "100";

/** The options a run asked from here records: none. A trial narrowed by one opens nothing. */
const NO_OPTIONS = "{}";

/** A successful trial: its run, when it ended (epoch ms), and what it wrote. */
export type Trial = { runUid: string; endedAt: number; output: string | null };

/** What the history answers of one command's trial; `degraded` when it could not be read. */
export type TrialRead = { degraded: boolean; trial: Trial | null };

/**
 * The newest successful trial of one command, as a query DEFINITION.
 *
 * UNDER THE HISTORY'S KEY, so what refreshes the history — a run settling — refreshes it.
 * NEVER TRUSTED FROM THE CACHE ALONE (`staleTime: 0`): a trial run while no event arrived
 * must still be read when the panel opens.
 *
 * @param action The command's id.
 * @returns The query.
 */
export function trialQuery(action: string) {
  return {
    queryKey: [...HISTORY_KEY, "trial", action],
    staleTime: 0,
    queryFn: async (): Promise<TrialRead> => {
      const page = await read<Schemas["RunHistory"]>(
        "/api/v1/pipeline/history",
        new URLSearchParams({ kind: "maintenance", limit: RUNS_SEARCHED }),
      );
      if (page.degraded) return { degraded: true, trial: null };
      const succeeded = page.runs
        .filter((run) => run.command === action && run.dryRun && run.outcome === "success" && run.endedAt)
        .map((run) => ({ runUid: run.runUid, endedAt: Date.parse(run.endedAt as string) }))
        .sort((left, right) => right.endedAt - left.endedAt);
      for (const { runUid, endedAt } of succeeded) {
        const run = await read<Schemas["RunDetail"]>(`/api/v1/pipeline/history/${runUid}`);
        if (run.optionsJson !== NO_OPTIONS) continue;
        return { degraded: false, trial: { runUid, endedAt, output: run.outputTail ?? null } };
      }
      return { degraded: false, trial: null };
    },
  };
}

/** Whether the real run is offered, and if not, why. */
export type RealRun =
  | { kind: "instance" | "right" | "unavailable" | "reading" | "unreadable" | "noTrial" }
  | { kind: "expired"; trial: Trial }
  | { kind: "open"; trial: Trial; closesAt: number };

/**
 * Reads whether « Lancer pour de vrai » is open.
 *
 * THE REASONS IN THE ORDER THAT CANNOT BE UNDONE BY THE NEXT: an instance that forbids
 * deleting refuses every account, a role that may not delete refuses every trial, and only
 * then is the trial itself read.
 *
 * @param facts The account's rights; whether the catalogue says the command cannot run now;
 *     the trial read, undefined until it lands; whether that read failed; the instant (epoch ms).
 * @returns The state.
 */
export function realRunOf(facts: {
  rights: Rights;
  unavailable: boolean;
  read: TrialRead | undefined;
  failed: boolean;
  now: number;
}): RealRun {
  if (facts.rights.forbidden.includes("library.delete")) return { kind: "instance" };
  if (!facts.rights.holds("library.delete")) return { kind: "right" };
  if (facts.unavailable) return { kind: "unavailable" };
  if (facts.read?.degraded || (facts.read === undefined && facts.failed)) return { kind: "unreadable" };
  if (facts.read === undefined) return { kind: "reading" };
  const { trial } = facts.read;
  if (trial === null) return { kind: "noTrial" };
  const closesAt = trial.endedAt + TRIAL_VALID_MS;
  return facts.now < closesAt ? { kind: "open", trial, closesAt } : { kind: "expired", trial };
}

/**
 * Whether the block « Lancer pour de vrai » is drawing a run's output above the outcome block.
 *
 * @param read The trial read the panel holds, undefined before it lands.
 * @param uid The run the outcome block is about.
 * @param now The instant (epoch ms).
 * @returns True when that run is the open trial, whose output the real-run block prints.
 */
export function trialDrawnAbove(read: TrialRead | undefined, uid: string | null, now: number): boolean {
  const trial = read?.trial;
  return trial != null && uid !== null && trial.runUid === uid && now < trial.endedAt + TRIAL_VALID_MS;
}
