// What a rescrape came to, read from its run once it has ended (row 987).
//
// THE ASK IS ANSWERED BEFORE THE RESCRAPE RUNS: the server queues it, and the toast said « re-demandées aux
// fournisseurs » of an ask accepted. Inside the run, the rescraper's guard may leave the medium as it is (nothing
// to do, a match it does not trust, an identity that answers another title): the run ends « success », nothing
// was written, and the sheet said nothing more. The run the 202 named is therefore read until it has ended —
// BOUNDED, with a wait that grows, and only for an ask this interface made — and what its step counted is said.
import { isRequestFailure, read } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";

const FIRST_WAIT_MILLISECONDS = 1_000;
const LONGEST_WAIT_MILLISECONDS = 10_000;
/** How long a rescrape is followed; past it nothing more is said of it. */
const FOLLOWED_FOR_MILLISECONDS = 5 * 60_000;

/** What a rescrape came to: metadata written, the medium left as it was, or a failure. */
export type RescrapeOutcome = "refreshed" | "unchanged" | "failed";

/** The outcomes of a run that has not ended. */
const GOING = new Set(["queued", "running", "paused"]);

/**
 * Reads one figure a run's steps counted.
 *
 * @param run The run.
 * @param figure The figure's name.
 * @returns Its total over the steps, zero when none counted it.
 */
function counted(run: Schemas["RunDetail"], figure: string): number {
  return run.steps.reduce((total, step) => total + ((step.counts as Record<string, number> | null | undefined)?.[figure] ?? 0), 0);
}

/**
 * What an ended rescrape run says it did.
 *
 * @param run The run, ended.
 * @returns `failed` for a run that failed or counted an error, `refreshed` when it wrote for an item,
 *     `unchanged` when it left every item as it was.
 */
export function outcomeOf(run: Schemas["RunDetail"]): RescrapeOutcome {
  if (run.outcome === "error" || run.outcome === "killed" || counted(run, "errors") > 0) return "failed";
  return counted(run, "fixed") > 0 ? "refreshed" : "unchanged";
}

/**
 * Waits for a rescrape's run to end and answers what it came to.
 *
 * @param runUid The run the ask was answered with.
 * @param pause Waits the given milliseconds; the clock, replaced in a test.
 * @returns What the run came to; null when it could not be read (no right to read runs, a session gone, a run
 *     no row answers for) or was still going after it had been followed long enough.
 */
export async function rescrapeOutcome(
  runUid: string,
  pause: (milliseconds: number) => Promise<void> = (milliseconds) => new Promise((resume) => setTimeout(resume, milliseconds)),
): Promise<RescrapeOutcome | null> {
  let wait = FIRST_WAIT_MILLISECONDS;
  for (let waited = 0; waited < FOLLOWED_FOR_MILLISECONDS; waited += wait, wait = Math.min(wait * 2, LONGEST_WAIT_MILLISECONDS)) {
    await pause(wait);
    try {
      const run = await read<Schemas["RunDetail"]>(`/api/v1/pipeline/history/${encodeURIComponent(runUid)}`);
      if (run === undefined) return null;
      if (run.outcome != null && !GOING.has(run.outcome)) return outcomeOf(run);
    } catch (failure) {
      // AN ANSWER THAT REFUSES (no right, no session, no such run) ends the following: asking again changes nothing.
      if (isRequestFailure(failure) && failure.status < 500) return null;
      // NO ANSWER AT ALL says nothing of the run: it is asked again, inside the same bound.
    }
  }
  return null;
}
