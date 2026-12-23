// Row 754 (auditor [c753c4], preprod screen reading): ONE MEDIUM, ONE FIGURE (§ 13).
//
// « Les Histoires du Père Castor » read 1/2 in Incomplets, « 129 épisodes » on its panel and « Possédés 129 ·
// Complétude 6450 % » on its sheet; « Club Dorothée » read 0/26, « 1 épisode » and 4 %. The server's count
// (held ∩ aired, `catalogue.py`) is the right one; the client summed every held number of a season whose aired
// count is null (no dated episode, or a season the catalogue does not list) into « Possédés ».
//
// THE RULE: a percentage's numerator counts only what its denominator counts. What is held outside that count is
// said apart, and counted, never added to « Possédés ».
import { describe, expect, it } from "vitest";
import { apartOf, completenessHeld, seasonTally, seasonsHeld, type SeasonsAnswer } from "./season-rows";

/** 1..n. */
const upTo = (count: number): number[] => Array.from({ length: count }, (_, index) => index + 1);

/**
 * « Les Histoires du Père Castor » as the seasons read serves it: seasons 1 to 10 are catalogued, and only S01E01 and
 * S10E17 carry an air date, so the aired counts are 1, null × 8, 1. The library holds S01 1-50, 128 numbers in all of
 * the undated S02 to S09, and S10 E02.
 */
function pereCastor(): SeasonsAnswer {
  const held: Record<string, number[]> = { "1": upTo(50), "10": [2] };
  const sizes = [53, 53, 3, 3, 3, 3, 3, 7]; // S02..S09: 128 held in all
  sizes.forEach((size, index) => { held[String(index + 2)] = upTo(size); });
  return {
    seasons: upTo(10).map((number) => ({ number, episodes: number === 10 ? 17 : 50, airDate: null, offCatalogue: [] })),
    owned: held,
    aired: { "1": 1, "2": null, "3": null, "4": null, "5": null, "6": null, "7": null, "8": null, "9": null, "10": 1 },
  } as SeasonsAnswer;
}

/** « Club Dorothée »: 26 episodes aired in S01, and the only file held is S1988E01, a season the catalogue lists with none. */
function clubDorothee(): SeasonsAnswer {
  return {
    seasons: [
      { number: 1, episodes: 26, airDate: null, offCatalogue: [] },
      { number: 1988, episodes: 0, airDate: null, offCatalogue: [1] },
    ],
    owned: { "1988": [1] },
    aired: { "1": 26, "1988": null },
  } as SeasonsAnswer;
}

describe("the sheet's figures of a show whose seasons are mostly undated (Père Castor)", () => {
  it("holds 1 of the 2 aired episodes, as Incomplets does, not 129", () => {
    const tally = seasonTally(seasonsHeld(pereCastor()));
    expect(tally.owned).toBe(1);
    expect(tally.aired).toBe(2);
    expect(tally.percent).toBe(50);
  });

  it("says apart, and counts, every held episode its figure does not", () => {
    const apart = apartOf(pereCastor());
    // 49 of S01 beyond its one dated episode, 128 of S02-S09 (undated), 1 of S10 (catalogued, undated).
    expect(apart.total).toBe(49 + 128 + 1);
    // The season rows say theirs: « sans date de diffusion (n) », none of them past the catalogue.
    expect(apart.beyondAired).toEqual({ "1": 49, "2": 53, "3": 53, "4": 3, "5": 3, "6": 3, "7": 3, "8": 3, "9": 7, "10": 1 });
  });

  it("keeps the held episode of S10 out of its fraction: 0/1, with the held one apart", () => {
    const season10 = seasonsHeld(pereCastor()).find(([number]) => number === 10);
    expect(season10).toEqual([10, 1, 0]);
  });
});

describe("the sheet's figures of a show whose only file is in a season the catalogue does not list (Club Dorothée)", () => {
  it("holds 0 of the 26 aired episodes, not 1 (4 %)", () => {
    const tally = seasonTally(seasonsHeld(clubDorothee()));
    expect(tally.owned).toBe(0);
    expect(tally.aired).toBe(26);
    expect(tally.percent).toBe(0);
  });

  it("says its one file apart, as « hors catalogue », which the seasons read already counts, not as « sans date »", () => {
    expect(apartOf(clubDorothee())).toEqual({ total: 1, beyondAired: {} });
  });
});

describe("a percentage never exceeds 100 %", () => {
  // Every season the grid can draw: its aired count (unknown, none, some) against what is held of it, duplicates and
  // numbers past the catalogue included. Two seasons, so a null season beside a dated one is covered.
  const AIRED = [null, 0, 1, 2, 4];
  const HELD = [[], [1], [2, 2], [3, 7], upTo(5), upTo(30)];

  it("by construction, whatever the seasons read serves", () => {
    for (const first of AIRED) for (const second of AIRED) for (const one of HELD) for (const other of HELD) {
      const answer = {
        seasons: [
          { number: 1, episodes: first, airDate: null, offCatalogue: [] },
          { number: 2, episodes: second, airDate: null, offCatalogue: [] },
        ],
        owned: { "1": one, "2": other },
        aired: { "1": first, "2": second },
      } as SeasonsAnswer;
      const tally = seasonTally(seasonsHeld(answer));
      expect(tally.percent === null || tally.percent <= 100, JSON.stringify(answer)).toBe(true);
      expect(tally.owned <= tally.aired || tally.aired === 0, JSON.stringify(answer)).toBe(true);
    }
  });

  it("whatever the follow's completeness serves", () => {
    for (const total of [0, 1, 4]) for (const owned of [0, 1, 4, 9]) {
      const tally = seasonTally(completenessHeld({ seasons: [{ season: 1, total, owned }] } as never));
      expect(tally.percent === null || tally.percent <= 100).toBe(true);
    }
  });
});
