// How a passage ended: ONE word and ONE tone per outcome, for the list of
// passages and for a passage's own screen — the same run read « arrêté » on one
// and « interrompu » on the other while each drew its own.
import i18next from "i18next";
import { momentOf } from "../../lib/clock";
import type { components } from "../../contract/types";

type RunOutcome = components["schemas"]["RunOutcome"];

/** The operator's tone word per outcome, as a fact row carries it: a failure is loud. */
export const OUTCOME_TONE: Record<RunOutcome, "success" | "alert" | "info" | "warning" | "neutral"> = {
  success: "success",
  error: "alert",
  killed: "alert",
  // IT DID NOT FAIL: part of the work was deferred, which asks for a look and is no alarm.
  incomplete: "warning",
  // A CHECK THAT FOUND SOMETHING ran to its end: its result says what.
  warned: "warning",
  running: "info",
  paused: "warning",
  queued: "neutral",
};

/**
 * The key of the word an outcome is said in.
 *
 * @param outcome The outcome, or none for a run still going.
 * @returns The `fr.json` key.
 */
export function outcomeWord(outcome: RunOutcome | null | undefined): string {
  return `screens.run.outcome.${outcome ?? "running"}`;
}

/** One step of a passage, as far as saying how and when it ended needs it. */
export type PassageStep = {
  name: string; status?: string | null; endedAt?: string | null; endedAfterRun?: boolean; errorCount?: number | null;
};

/** A medium's passage, as far as saying whether it stayed blocked, or failed after it ended, needs it. */
type Passage = { outcome?: RunOutcome | null; endedAt?: string | null; steps?: PassageStep[] };

/**
 * Whether a step ended after its passage was recorded as ended (row 882): one medium's Plex check that settled
 * from its tunnel stay, the server's `endedAfterRun`.
 *
 * @param step The step, as the history or the run answers it.
 * @returns True only when the server says so; absent reads as false.
 */
export function endedAfterRun(step: { endedAfterRun?: boolean }): boolean {
  return step.endedAfterRun === true;
}

/**
 * The words of a passage that succeeded, then whose step ended badly after it, by that step's status: failed, or
 * blocked (row 904, the auditor's ruling). A late success says nothing more than the passage's own word.
 */
const LATE_WORDS: Record<string, string> = { error: "lateFailure", blocked: "lateBlocked" };

/**
 * The step that failed, or stayed blocked, after a passage ended, when one did.
 *
 * @param run The passage.
 * @returns The step, or null.
 */
export function lateFailure(run: Passage): PassageStep | null {
  return run.steps?.find((step) => Object.hasOwn(LATE_WORDS, step.status ?? "") && endedAfterRun(step)) ?? null;
}

/**
 * The moment a step ended after its passage, said against the passage's own end: its time alone on the same day.
 *
 * @param step The step, its end served.
 * @param run The passage, its end served.
 * @returns The moment, or null when either end is missing.
 */
export function lateMoment(step: PassageStep, run: Passage): string | null {
  if (!step.endedAt || !run.endedAt) return null;
  return momentOf(Date.parse(step.endedAt) / 1000, new Date(run.endedAt));
}

/**
 * A step, as a sentence names it after « puis »: « la vérification Plex ».
 *
 * @param name The step's code.
 * @returns The phrase, the step's name in quotes where no phrase of its own is written.
 */
function stepSubject(name: string): string {
  const step = i18next.t(`screens.run.step.${name}`, { defaultValue: name });
  return i18next.t(`screens.run.stepSubject.${name}`, {
    defaultValue: i18next.t("screens.run.stepSubjectOther", { step }),
  });
}

/** The status of the step one medium's passage stayed blocked at. */
const BLOCKED = "blocked";

/**
 * The step one medium's passage stayed blocked at.
 *
 * @param run The passage.
 * @returns The step's code, or null when it stayed blocked at none.
 */
export function blockedStep(run: Passage): string | null {
  return run.steps?.find((step) => step.status === BLOCKED)?.name ?? null;
}

/** The word of a passage, or of a step, that went to its end with items in error, how many it was. */
const WITH_ERRORS = "withErrors";

/** What the server serves for a passage, or a step, that went to its end without doing all it was asked. */
const INCOMPLETE = "incomplete";

/**
 * How a step ended, in words: one that went to its end says how many of its items were in error.
 *
 * @param step The step, its status served.
 * @returns The `fr.json` key and its values.
 */
export function stepOutcome(step: PassageStep): { word: string; params?: { count: number } } {
  const count = step.errorCount ?? 0;
  return step.status === INCOMPLETE && count > 0
    ? { word: `screens.run.stepStatus.${WITH_ERRORS}`, params: { count } }
    : { word: `screens.run.stepStatus.${step.status}` };
}

/**
 * How many items a passage that went to its end counted in error.
 *
 * @param run The passage.
 * @returns The count; zero for a passage that ended any other way.
 */
export function itemsInError(run: Passage): number {
  if (run.outcome !== INCOMPLETE) return 0;
  return (run.steps ?? []).reduce((count, step) => count + (step.errorCount ?? 0), 0);
}

/**
 * The word and the tone a passage is said in.
 *
 * A PASSAGE THAT STAYED BLOCKED SAYS SO: its run ended well, and « réussi » over a
 * medium still waiting would be the history saying it was filed.
 *
 * @param run The passage.
 * @returns The `fr.json` key, the tone and the key's values when it takes some; undefined while it says no outcome.
 */
export function passageOutcome(run: Passage):
    { word: string; tone: (typeof OUTCOME_TONE)[RunOutcome]; params?: Record<string, string | number> } | undefined {
  if (!run.outcome) return undefined;
  // THE OUTCOME IS NOT REWRITTEN BY WHAT CAME AFTER IT (row 904, the auditor's ruling), and it is not said bare
  // either: a passage that succeeded and whose step failed, or stayed blocked, later reads both, with that end's hour where it is served.
  const late = run.outcome === "success" ? lateFailure(run) : null;
  if (late !== null) {
    const time = lateMoment(late, run);
    const step = stepSubject(late.name);
    const word = `screens.run.outcome.${LATE_WORDS[late.status as string]}`;
    return time === null
      ? { word, tone: "warning", params: { step } }
      : { word: `${word}At`, tone: "warning", params: { step, time } };
  }
  if (run.outcome === "success" && blockedStep(run) !== null) {
    return { word: `screens.run.outcome.${BLOCKED}`, tone: "warning" };
  }
  const count = itemsInError(run);
  if (count > 0) return { word: `screens.run.outcome.${WITH_ERRORS}`, tone: OUTCOME_TONE[INCOMPLETE], params: { count } };
  return { word: outcomeWord(run.outcome), tone: OUTCOME_TONE[run.outcome] };
}
