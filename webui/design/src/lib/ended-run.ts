// A run asked for by hand, followed until it has ended.
//
// WHY THIS READS ON A CLOCK, where the cache otherwise never does: the run outlives the screen it was asked on, and
// whoever asked it is told its end wherever he is. BOUNDED, with a wait that grows, and only for an ask this interface
// made; past the bound it stays owed, and the next arrival of the page takes it up.
import { neverRead } from "./asked-outcomes";
import type { Schemas } from "./contract-schemas";
import { isRequestFailure, read } from "./query-client";

const FIRST_WAIT_MILLISECONDS = 1_000;
/** The longest wait between two reads of a run in its first minutes, then of one that lasts. */
const LONGEST_WAIT_MILLISECONDS = 10_000;
const LASTING_WAIT_MILLISECONDS = 60_000;
/** From when a run lasts: a rescrape has ended by then, a full index has not. */
const LASTS_FROM_MILLISECONDS = 5 * 60_000;
/** How long a run is followed. */
const FOLLOWED_FOR_MILLISECONDS = 6 * 3_600_000;

const NO_SESSION = 401;

/** The outcomes of a run that has not ended. */
const GOING = new Set(["queued", "running", "paused"]);

/**
 * Waits before each look at something that lasts, each time a little longer, then for good after six hours.
 *
 * @returns The looks: one is due each time it yields.
 */
export async function* looks(): AsyncGenerator<void> {
  let wait = FIRST_WAIT_MILLISECONDS;
  for (let waited = 0; waited < FOLLOWED_FOR_MILLISECONDS; waited += wait) {
    if (waited > 0) wait = Math.min(wait * 2, waited < LASTS_FROM_MILLISECONDS ? LONGEST_WAIT_MILLISECONDS : LASTING_WAIT_MILLISECONDS);
    await new Promise((resume) => setTimeout(resume, wait));
    yield;
  }
}

/**
 * Waits for a run to end.
 *
 * @param runUid The run the ask was answered with.
 * @returns The run, ended; « refused » when it will never be read (no right to read runs, a run no row answers for);
 *     « unknown » when its session is gone, or it was still going after it had been followed long enough.
 */
export async function endedRun(runUid: string): Promise<Schemas["RunDetail"] | "refused" | "unknown"> {
  for await (const _ of looks()) {
    try {
      const run = await read<Schemas["RunDetail"]>(`/api/v1/pipeline/history/${encodeURIComponent(runUid)}`);
      if (run === undefined) return "refused";
      if (run.outcome != null && !GOING.has(run.outcome)) return run;
    } catch (failure) {
      // AN ANSWER THAT REFUSES (no right, no session, no such run) ends the following: asking again changes nothing.
      if (neverRead(failure)) return "refused";
      if (isRequestFailure(failure) && failure.status === NO_SESSION) return "unknown";
      // NO ANSWER AT ALL says nothing of the run: it is asked again, inside the same bound.
    }
  }
  return "unknown";
}
