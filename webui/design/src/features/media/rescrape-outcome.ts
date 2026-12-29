// What a rescrape came to, read from its run once it has ended (row 987).
//
// THE ASK IS ANSWERED BEFORE THE RESCRAPE RUNS: the server queues it, and the toast said « re-demandées aux
// fournisseurs » of an ask accepted. Inside the run, the rescraper's guard may leave the medium as it is (nothing
// to do, a match it does not trust, an identity that answers another title): the run ends « success », nothing
// was written, and the sheet said nothing more. The run the 202 named is therefore read until it has ended —
// BOUNDED, with a wait that grows, and only for an ask this interface made — and what its step counted is said.
import i18next from "i18next";
import { askedOutcomes, keepAsked, sayAsked, takeAsked } from "../../lib/asked-outcomes";
import type { Schemas } from "../../lib/contract-schemas";
import { endedRun } from "../../lib/ended-run";
import { knownReasonInWords, runErrorInWords, shortReasonInWords } from "../../lib/reasons";

/** What a rescrape came to: metadata written, the medium left as it was, gone from the library, or a failure. */
type RescrapeOutcome = "refreshed" | "unchanged" | "gone" | "failed";

/** The reason of a rescrape whose medium was deleted from the library while it waited: nothing failed. */
const MEDIUM_GONE = "step.scrape.medium_gone";

/** The sentence of each outcome that is no failure. */
const SAID = { refreshed: "rescrapeRefreshed", unchanged: "rescrapeUnchanged", gone: "rescrapeGone" } as const;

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
 * What an ended rescrape is said to have come to, a failure or a medium left as it was with its cause.
 *
 * @param run The run, ended.
 * @param title The medium, as the surfaces know it.
 * @returns The sentence.
 */
function outcomeWords(run: Schemas["RunDetail"], title: string): string {
  const say = (key: string, facts?: Record<string, string>) => i18next.t(`verbs.media.${key}`, { title, ...facts });
  const came = outcomeOf(run);
  // WHY ITS FIRST PART FAILED, or why the medium was left, in the few words a card says it with; else, for a failure,
  // its whole sentence, else the run's own error.
  const [why] = run.steps.flatMap((step) => step.reasons ?? []);
  const short = why === undefined ? null : shortReasonInWords(why);
  if (came === "unchanged" && short !== null) return say("rescrapeUnchangedFor", { reason: short });
  if (came !== "failed") return say(SAID[came]);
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
