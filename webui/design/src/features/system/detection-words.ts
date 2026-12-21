// What a detection found, in the operator's words (row 536 D17).
//
// THE SERVER'S `detected` IS EVERYTHING THE PASS CONSIDERED — what it enqueued, what the library already owned,
// the duplicates, the covered — so « 196 détectés » was said of a check that found nothing and met 196 episodes
// it already had. What was FOUND is what the pass enqueued or re-opened; what was MET is owned.
//
// A ROW THAT RECORDED NO SUCH FIGURES (an older build, a mock) keeps `detected` as the found count: that is all
// it knew how to say, and a sentence invented for it would be the claim this file exists to stop.
import type { components } from "../../contract/types";

/** What a detection step carries when it counted something. */
export type DetectionCounts = Partial<Record<
  "detected" | "enqueued" | "resurrected" | "skipped_owned", number
>>;

type Say = (key: string, options?: { count: number }) => string;

/**
 * What a detection step found and what it only met.
 *
 * @param counts The step's counts.
 * @returns How many were found new, and how many were already owned.
 */
export function detectionFigures(counts: DetectionCounts | null | undefined): { found: number; owned: number } {
  const held = counts ?? {};
  if (held.enqueued === undefined && held.skipped_owned === undefined) {
    return { found: held.detected ?? 0, owned: 0 };
  }
  return { found: (held.enqueued ?? 0) + (held.resurrected ?? 0), owned: held.skipped_owned ?? 0 };
}

/**
 * The sentence for a detection's counts.
 *
 * @param counts The step's counts.
 * @param say The translator.
 * @param keys The keys of the three sentences: what was found, nothing but owned, nothing at all.
 * @returns The sentence.
 */
export function detectionWords(
  counts: DetectionCounts | null | undefined,
  say: Say,
  keys: { found: string; owned: string; nothing: string },
): string {
  const { found, owned } = detectionFigures(counts);
  if (found > 0) return say(keys.found, { count: found });
  return owned > 0 ? say(keys.owned, { count: owned }) : say(keys.nothing, { count: 0 });
}

/** The detection step of a run, as the history answers it. */
export type DetectionStep = components["schemas"]["StepCounts"] | undefined;
