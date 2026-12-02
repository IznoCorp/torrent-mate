// What a tracker's ACCOUNT FIGURES say, read once (K5-G6).
//
// A tracker the engine cannot read is UNKNOWN — `figures: null` — and is never a zero and never
// a sum of its torrents' ratios (NE-DOIT-PAS-1). A tracker that says its ratio is infinite is
// not unknown: `ratioInfinite`, with `ratio` null. The pages read both through this one door,
// so none of them can mistake the one for the other.
import type { Schemas } from "./contract-schemas";

/** The part of a tracker's answer these readers need. */
export type TrackerFigured = Pick<Schemas["Tracker"], "figures">;

/**
 * The account's ratio on one tracker, as a number.
 *
 * @param tracker The tracker, as its read answers it.
 * @returns Null when UNKNOWN (no figures) or when the tracker published volumes and no ratio;
 *   `Infinity` when the tracker says it is infinite; else the ratio.
 */
export function ratioOf(tracker: TrackerFigured): number | null {
  const figures = tracker.figures;
  if (figures === null) return null;
  return figures.ratioInfinite ? Number.POSITIVE_INFINITY : figures.ratio;
}
