// How a passage ended: ONE word and ONE tone per outcome, for the list of
// passages and for a passage's own screen — the same run read « arrêté » on one
// and « interrompu » on the other while each drew its own.
import type { components } from "../../contract/types";

type RunOutcome = components["schemas"]["RunOutcome"];

/** The operator's tone word per outcome, as a fact row carries it: a failure is loud. */
export const OUTCOME_TONE: Record<RunOutcome, "success" | "alert" | "info" | "warning" | "neutral"> = {
  success: "success",
  error: "alert",
  killed: "alert",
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

/** A medium's passage, as far as saying whether it stayed blocked needs it. */
type Passage = { outcome?: RunOutcome | null; steps?: { name: string; status?: string | null }[] };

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

/**
 * The word and the tone a passage is said in.
 *
 * A PASSAGE THAT STAYED BLOCKED SAYS SO: its run ended well, and « réussi » over a
 * medium still waiting would be the history saying it was filed.
 *
 * @param run The passage.
 * @returns The `fr.json` key and the tone; undefined while it says no outcome.
 */
export function passageOutcome(run: Passage):
    { word: string; tone: (typeof OUTCOME_TONE)[RunOutcome] } | undefined {
  if (!run.outcome) return undefined;
  if (run.outcome === "success" && blockedStep(run) !== null) {
    return { word: `screens.run.outcome.${BLOCKED}`, tone: "warning" };
  }
  return { word: outcomeWord(run.outcome), tone: OUTCOME_TONE[run.outcome] };
}
