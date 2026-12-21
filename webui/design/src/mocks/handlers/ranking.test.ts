// The ranking preview's layer, over the size thresholds `ranking.json5` allows to be written as literals.
//
// WHAT THIS HOLDS: the layer reads `"1GB"` as bytes, as the server (the engine's `ByteSize`) does. It used to compare a
// sample's size to the text, which is never met, so the preview scored every size at the floor (dev audit D22).
import { describe, expect, it } from "vitest";
import { previewOf } from "./ranking";
import type { components } from "../../contract/types";

/** A ranking of one size criterion, its thresholds as written. */
function sizeRanking(thresholds: { at: number | string; score: number }[]): components["schemas"]["RankingConfig"] {
  return {
    criteria: [{ field: "sizeBytes", weight: 1, prefer: "higher", thresholds }],
    minSeeders: 0,
    bonuses: { freeleech: 0, silverleech: 0 },
  };
}

/** The score each sample earns, by its title. */
function scoresOf(ranking: components["schemas"]["RankingConfig"]): Record<string, number> {
  return Object.fromEntries(previewOf(ranking).ranked.map((row) => [row.title, row.score]));
}

describe("the preview over a size written as a literal", () => {
  it("scores « 1GB » and « 5GB » exactly as the same sizes written in bytes", () => {
    const literals = scoresOf(sizeRanking([{ at: 0, score: 0 }, { at: "1GB", score: 5 }, { at: "5GB", score: 10 }]));
    const bytes = scoresOf(sizeRanking([{ at: 0, score: 0 }, { at: 1_000_000_000, score: 5 }, { at: 5_000_000_000, score: 10 }]));
    expect(literals).toEqual(bytes);
    expect(Object.values(literals)).toContain(10);
  });

  it("reads the binary units as the engine does", () => {
    const literals = scoresOf(sizeRanking([{ at: "1GiB", score: 5 }]));
    const bytes = scoresOf(sizeRanking([{ at: 1_073_741_824, score: 5 }]));
    expect(literals).toEqual(bytes);
  });
});
