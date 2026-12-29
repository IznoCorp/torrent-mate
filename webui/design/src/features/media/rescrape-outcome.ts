// What a rescrape came to, read from its run once it has ended (row 987).
//
// THE ASK IS ANSWERED BEFORE THE RESCRAPE RUNS: the server queues it, and the toast said « re-demandées aux
// fournisseurs » of an ask accepted. Inside the run, the rescraper's guard may leave the medium as it is (nothing
// to do, a match it does not trust, an identity that answers another title): the run ends « success », nothing
// was written, and the sheet said nothing more. The run the 202 named is therefore read until it has ended —
// BOUNDED, with a wait that grows, and only for an ask this interface made — and what its step counted is said.
import i18next from "i18next";
import { askedOutcomes, keepAsked, neverRead, sayAsked, takeAsked } from "../../lib/asked-outcomes";
import type { Schemas } from "../../lib/contract-schemas";
import { isRequestFailure, read } from "../../lib/query-client";
import { knownReasonInWords, runErrorInWords, shortReasonInWords } from "../../lib/reasons";

const FIRST_WAIT_MILLISECONDS = 1_000;
const LONGEST_WAIT_MILLISECONDS = 10_000;
/** How long a rescrape is followed; past it, the next arrival of the page takes it up. */
const FOLLOWED_FOR_MILLISECONDS = 5 * 60_000;

/** What a rescrape came to: metadata written, the medium left as it was, gone from the library, or a failure. */
type RescrapeOutcome = "refreshed" | "unchanged" | "gone" | "failed";

/** The reason of a rescrape whose medium was deleted from the library while it waited: nothing failed. */
const MEDIUM_GONE = "step.scrape.medium_gone";

/** The sentence of each outcome that is no failure. */
const SAID = { refreshed: "rescrapeRefreshed", unchanged: "rescrapeUnchanged", gone: "rescrapeGone" } as const;

const NO_SESSION = 401;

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
 *     `gone` when the medium had left the library, `unchanged` when it left every item as it was.
 */
function outcomeOf(run: Schemas["RunDetail"]): RescrapeOutcome {
  if (run.outcome === "error" || run.outcome === "killed" || counted(run, "errors") > 0) return "failed";
  // NEVER « LEFT AS IT IS »: there was no medium left to leave.
  if (run.steps.some((step) => step.reasons?.some((why) => why.code === MEDIUM_GONE))) return "gone";
  return counted(run, "fixed") > 0 ? "refreshed" : "unchanged";
}

/**
 * What an ended rescrape is said to have come to, a failure with its cause.
 *
 * @param run The run, ended.
 * @param title The medium, as the surfaces know it.
 * @returns The sentence.
 */
function outcomeWords(run: Schemas["RunDetail"], title: string): string {
  const say = (key: string, facts?: Record<string, string>) => i18next.t(`verbs.media.${key}`, { title, ...facts });
  const came = outcomeOf(run);
  if (came !== "failed") return say(SAID[came]);
  // WHY ITS FIRST PART FAILED, in the few words a card says it with; else its whole sentence, else the run's own error.
  const [why] = run.steps.flatMap((step) => step.reasons ?? []);
  const short = why === undefined ? null : shortReasonInWords(why);
  if (short !== null) return say("rescrapeFailedFor", { reason: short });
  const whole = (why === undefined ? null : knownReasonInWords(why)) ?? runErrorInWords(run);
  return whole === null ? say("rescrapeFailed") : say("rescrapeFailedSaid", { reason: whole });
}

/**
 * Follows a rescrape just asked for, and says what it came to: now, or on the next arrival of the page.
 *
 * @param runUid The run the ask was answered with.
 * @param title The medium, as the surfaces know it.
 */
export function watchRescrape(runUid: string, title: string): void {
  keepAsked(runUid, { kind: "rescrape", title });
  void follow(runUid, title);
}

/** Takes up again, on arrival, every rescrape asked for on this device whose outcome was not said. */
export function resumeAskedRescrapes(): void {
  for (const [runUid, asked] of Object.entries(askedOutcomes()))
    if (asked.kind === "rescrape") void follow(runUid, asked.title);
}

/**
 * Says what a rescrape came to, once its run has ended. Nothing is ever said of one the reader may not read.
 *
 * @param runUid The run.
 * @param title The medium.
 */
async function follow(runUid: string, title: string): Promise<void> {
  const run = await endedRun(runUid);
  if (run === "refused") takeAsked(runUid);
  else if (run !== "unknown") sayAsked(runUid, () => outcomeWords(run, title));
}

/**
 * Waits for a rescrape's run to end.
 *
 * @param runUid The run the ask was answered with.
 * @returns The run, ended; « refused » when it will never be read (no right to read runs, a run no row answers for);
 *     « unknown » when its session is gone, or it was still going after it had been followed long enough.
 */
async function endedRun(runUid: string): Promise<Schemas["RunDetail"] | "refused" | "unknown"> {
  let wait = FIRST_WAIT_MILLISECONDS;
  for (let waited = 0; waited < FOLLOWED_FOR_MILLISECONDS; waited += wait, wait = Math.min(wait * 2, LONGEST_WAIT_MILLISECONDS)) {
    await new Promise((resume) => setTimeout(resume, wait));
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
