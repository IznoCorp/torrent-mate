// Following an asked acquisition run until it has settled.
//
// WHY THIS READS ON A CLOCK, where the cache otherwise never does. A search is queued (operator ruling
// O-6 B): its result is on the follow and in the release picker only once its run has ended, and no
// event says so. The run the 202 named is therefore read until it settles — BOUNDED, with a wait that
// grows, and only for an ask this interface made.
import type { components } from "../contract/types";
import { isRequestFailure, read } from "./query-client";

/** Where an asked run stands, as the scheduler answers it, and what its search counted once settled. */
export type AskedRun = {
  runState: "queued" | "running" | "settled" | null;
  searchCounts?: components["schemas"]["SearchCounts"] | null;
};

const FIRST_WAIT_MILLISECONDS = 1_000;
const LONGEST_WAIT_MILLISECONDS = 10_000;
/** How long a run is followed; past it, what the reads hold is shown as it stands. */
const FOLLOWED_FOR_MILLISECONDS = 5 * 60_000;
const NO_SESSION = 401;

/**
 * Waits until an acquisition run has settled, or until it has been followed long enough.
 *
 * @param runUid The run the ask was answered with.
 * @returns The last answer once nothing is left to wait for; null when it was still going, or its session gone.
 */
export async function runSettled(runUid: string): Promise<AskedRun | null> {
  const question = new URLSearchParams({ runUid });
  let wait = FIRST_WAIT_MILLISECONDS;
  for (let waited = 0; waited < FOLLOWED_FOR_MILLISECONDS; waited += wait, wait = Math.min(wait * 2, LONGEST_WAIT_MILLISECONDS)) {
    await new Promise((resume) => setTimeout(resume, wait));
    try {
      const answered = await read<AskedRun>("/api/v1/acquisition/status", question);
      // NULL: no run of this account answers to that uid, so there is nothing left to wait for.
      if (answered.runState === "settled" || answered.runState === null) return answered;
    } catch (failure) {
      // THE SESSION IS GONE: every further read would be refused, and each refusal calls the sign-in gate.
      if (isRequestFailure(failure) && failure.status === NO_SESSION) return null;
      // ANY OTHER FAILED READ SAYS NOTHING OF THE RUN: it is asked again, inside the same bound.
    }
  }
  return null;
}
