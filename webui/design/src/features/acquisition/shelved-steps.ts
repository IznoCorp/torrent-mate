// The four lines under « rangé dans la médiathèque » on the journey sheet (operator, 2026-12-23, answer A of
// row 867): trié par catégorie · métadonnées écrites · bande-annonce récupérée · déplacé sur un disque.
//
// The journey read serves « rangé » with three steps — sorted, enriched, shelved — and « enriched » with
// three parts of its own — metadata, posters, trailer. The sheet draws four flat lines: the trailer stands
// on its own line, and the metadata line MERGES the metadata and the posters (the auditor's safeguard, row
// 867): it reads done only when both are done, in error while either failed — naming the one that failed,
// so a failed poster fetch is never hidden — and in progress while either runs.
import type { Schemas } from "../../lib/contract-schemas";

/** One rung or step of a medium's ladder, as the contract answers it. */
type Stage = Schemas["JourneyStage"];

/** One line under « rangé »: the stage it says, and the parts that failed when it merges several. */
export type ShelvedStep = {
  /** The stage the line says: a served step, or the metadata and the posters merged into one. */
  stage: Stage;
  /** The merged parts in error, in the served order; empty for a line that merges nothing or where none failed. */
  failed: Stage["rung"][];
};

// The parts the metadata line merges, in the order a failure names them.
const MERGED: readonly Stage["rung"][] = ["metadata", "posters"];

// Which state a merged line takes when none of its parts failed, the first present winning: one running
// makes it run, one waiting makes it wait, and it is done only when nothing else is left.
const MERGE_ORDER: readonly Stage["state"][] = ["now", "waiting", "aside", "pending", "skipped"];

/**
 * The metadata line, from the metadata and the posters the enrichment carries.
 *
 * @param parts The served parts among metadata and posters, at least one.
 * @returns The merged line.
 */
function mergedLine(parts: Stage[]): ShelvedStep {
  const failed = parts.filter((part) => part.state === "blocked");
  if (failed.length > 0) {
    return {
      stage: { ...failed[0], rung: "metadata" },
      failed: MERGED.filter((rung) => failed.some((part) => part.rung === rung)),
    };
  }
  const state = MERGE_ORDER.find((candidate) => parts.some((part) => part.state === candidate));
  if (state === undefined) {
    // EVERY PART DONE: passed when the last of them was, and untimed if any carries no time.
    const times = parts.map((part) => part.at);
    const at = times.some((time) => time == null) ? null : Math.max(...(times as number[]));
    return { stage: { rung: "metadata", state: "done", at }, failed: [] };
  }
  const inState = parts.filter((part) => part.state === state);
  // RUNNING SINCE the earliest of the parts that run; any other state keeps its first part's time.
  const at = state === "now" && inState.every((part) => part.at != null)
    ? Math.min(...inState.map((part) => part.at as number))
    : inState[0].at ?? null;
  return { stage: { rung: "metadata", state, at }, failed: [] };
}

/**
 * The lines under « rangé », in the operator's order, from the steps the journey read serves.
 *
 * A step the answer does not carry draws no line, never an invented one. An enrichment served without
 * its parts says the metadata line under its own state, and no trailer line.
 *
 * @param steps The steps of the « rangé » rung.
 * @returns The lines: sorted, metadata, trailer, shelved — those served.
 */
export function shelvedSteps(steps: readonly Stage[]): ShelvedStep[] {
  const step = (rung: Stage["rung"]) => steps.find((candidate) => candidate.rung === rung);
  const lines: ShelvedStep[] = [];
  const sorted = step("sorted");
  if (sorted !== undefined) lines.push({ stage: sorted, failed: [] });
  const enriched = step("enriched");
  if (enriched !== undefined) {
    const parts = enriched.steps ?? [];
    const merged = parts.filter((part) => MERGED.includes(part.rung));
    lines.push(merged.length > 0 ? mergedLine(merged) : { stage: { ...enriched, rung: "metadata" }, failed: [] });
    const trailer = parts.find((part) => part.rung === "trailer");
    if (trailer !== undefined) lines.push({ stage: trailer, failed: [] });
  }
  const shelved = step("shelved");
  if (shelved !== undefined) lines.push({ stage: shelved, failed: [] });
  return lines;
}
