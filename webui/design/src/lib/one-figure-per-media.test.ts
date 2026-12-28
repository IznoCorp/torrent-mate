// Row 754 (auditor [c753c4], preprod screen reading): ONE MEDIUM, ONE FIGURE (§ 13).
//
// A show with undated seasons read 1/2 in Incomplets, « 129 épisodes » on its panel and « Possédés 129 ·
// Complétude 6450 % » on its sheet; a show with an unlisted season read 0/26, « 1 épisode » and 4 %. The server's count
// (held ∩ aired, `catalogue.py`) is the right one; the client summed every held number of a season whose aired
// count is null (no dated episode, or a season the catalogue does not list) into « Possédés ».
//
// THE RULE: a percentage's numerator counts only what its denominator counts. What is held outside that count is
// said apart, and counted, never added to « Possédés ».
import { describe, expect, it } from "vitest";
import { apartOf, offCatalogueBySeason, completenessHeld, seasonTally, seasonsHeld, type SeasonsAnswer } from "./season-rows";

/** 1..n. */
const upTo = (count: number): number[] => Array.from({ length: count }, (_, index) => index + 1);

/** What the server serves as held of a season whose aired episodes are 1..aired: the distinct held numbers among them. */
const servedHeld = (held: number[], aired: number | null): number | null =>
  aired === null ? null : new Set(held.filter((one) => one >= 1 && one <= aired)).size;

/**
 * a show with undated seasons as the seasons read serves it: seasons 1 to 10 are catalogued, and only S01E01 and
 * S10E17 carry an air date, so the aired counts are 1, null × 8, 1. The library holds S01 1-50, 128 numbers in all of
 * the undated S02 to S09, and S10 E02.
 */
function showUndatedSeasons(): SeasonsAnswer {
  const held: Record<string, number[]> = { "1": upTo(50), "10": [2] };
  const sizes = [53, 53, 3, 3, 3, 3, 3, 7]; // S02..S09: 128 held in all
  sizes.forEach((size, index) => { held[String(index + 2)] = upTo(size); });
  return {
    seasons: upTo(10).map((number) => ({ number, episodes: number === 10 ? 17 : 50, airDate: null, offCatalogue: [], confirmed: [] })),
    owned: held,
    aired: { "1": 1, "2": null, "3": null, "4": null, "5": null, "6": null, "7": null, "8": null, "9": null, "10": 1 },
    // As the server serves them: S01E01 aired and held, S10E17 aired and not held.
    tally: { aired: 2, owned: 1 },
    heldAired: { "1": 1, "2": null, "3": null, "4": null, "5": null, "6": null, "7": null, "8": null, "9": null, "10": 0 },
    missing: { "1": [], "10": [17] },
  } as SeasonsAnswer;
}

/** a show with an unlisted season: 26 episodes aired in S01, and the only file held is S1988E01, a season the catalogue lists with none. */
function showUnlistedSeason(): SeasonsAnswer {
  return {
    seasons: [
      { number: 1, episodes: 26, airDate: null, offCatalogue: [], confirmed: [] },
      { number: 1988, episodes: 0, airDate: null, offCatalogue: [1], confirmed: [] },
    ],
    owned: { "1988": [1] },
    aired: { "1": 26, "1988": null },
    tally: { aired: 26, owned: 0 },
    heldAired: { "1": 0, "1988": null },
    missing: { "1": upTo(26), "1988": [] },
  } as SeasonsAnswer;
}

describe("the sheet's figures of a show whose seasons are mostly undated (Show Undated Seasons)", () => {
  it("holds 1 of the 2 aired episodes, as Incomplets does, not 129", () => {
    const tally = seasonTally(seasonsHeld(showUndatedSeasons()));
    expect(tally.owned).toBe(1);
    expect(tally.aired).toBe(2);
    expect(tally.percent).toBe(50);
  });

  it("says apart, and counts, every held episode its figure does not", () => {
    const apart = apartOf(showUndatedSeasons());
    // 49 of S01 beyond its one dated episode, 128 of S02-S09 (undated), 1 of S10 (catalogued, undated).
    expect(apart.total).toBe(49 + 128 + 1);
    // A season row says only the cause it knows: S02-S09 have no aired count, so « sans date de diffusion » is certain;
    // S01 and S10 have one, so their held episodes beyond it are « non comptés », their cause unknown.
    expect(apart.undated).toEqual({ "2": 53, "3": 53, "4": 3, "5": 3, "6": 3, "7": 3, "8": 3, "9": 7 });
    expect(apart.uncounted).toEqual({ "1": 49, "10": 1 });
  });

  it("keeps the held episode of S10 out of its fraction: 0/1, with the held one apart", () => {
    const season10 = seasonsHeld(showUndatedSeasons()).find(([number]) => number === 10);
    expect(season10).toEqual([10, 1, 0]);
  });
});

describe("the sheet's figures of a show whose only file is in a season the catalogue does not list (Show Unlisted Season)", () => {
  it("holds 0 of the 26 aired episodes, not 1 (4 %)", () => {
    const tally = seasonTally(seasonsHeld(showUnlistedSeason()));
    expect(tally.owned).toBe(0);
    expect(tally.aired).toBe(26);
    expect(tally.percent).toBe(0);
  });

  it("says its one file apart, as « hors catalogue », which the seasons read already counts, not as « sans date »", () => {
    expect(apartOf(showUnlistedSeason())).toEqual({ total: 1, undated: {}, uncounted: {} });
  });
});

describe("a season row never claims a cause it cannot know", () => {
  it("says « hors catalogue » for the held numbers past what the catalogue lists, and « non comptés » only for the rest", () => {
    // Six episodes catalogued, five aired, E01-E08 held: E07 and E08 are past the catalogue (served), E06 is beyond the
    // aired count and catalogued — its cause (undated, announced, aired late) is not known.
    const answer = {
      seasons: [{ number: 1, episodes: 6, airDate: null, offCatalogue: [7, 8], confirmed: [] }],
      owned: { "1": upTo(8) },
      aired: { "1": 5 },
      tally: { aired: 5, owned: 5 },
      heldAired: { "1": 5 },
      missing: { "1": [] },
    } as SeasonsAnswer;
    expect(apartOf(answer)).toEqual({ total: 3, undated: {}, uncounted: { "1": 1 } });
  });

  it("says nothing of an episode somebody said is right: it is answered, and no other cause is given to it", () => {
    const answer = {
      seasons: [
        { number: 1, episodes: 6, airDate: null, offCatalogue: [8], confirmed: [7] },
        { number: 2, episodes: 0, airDate: null, offCatalogue: [], confirmed: [1, 2] },
      ],
      owned: { "1": upTo(8), "2": [1, 2] },
      aired: { "1": 6, "2": null },
      tally: { aired: 6, owned: 6 },
      heldAired: { "1": 6, "2": null },
      missing: { "1": [], "2": [] },
    } as SeasonsAnswer;
    expect(apartOf(answer)).toEqual({ total: 1, undated: {}, uncounted: {} });
    expect(offCatalogueBySeason(answer)).toEqual({ "1": 1 });
  });

  it("says « sans date de diffusion » for a season with no aired count, apart from what is past the catalogue", () => {
    const answer = {
      seasons: [
        { number: 1, episodes: 4, airDate: null, offCatalogue: [], confirmed: [] },
        { number: 2, episodes: 6, airDate: null, offCatalogue: [7], confirmed: [] },
      ],
      owned: { "1": [1], "2": upTo(7) },
      aired: { "1": 4, "2": null },
      tally: { aired: 4, owned: 1 },
      heldAired: { "1": 1, "2": null },
      missing: { "1": [2, 3, 4], "2": [] },
    } as SeasonsAnswer;
    expect(apartOf(answer)).toEqual({ total: 7, undated: { "2": 6 }, uncounted: {} });
  });

  // THE KNOWN LIMIT THE SERVED TALLY REMOVES (row 801). S10 of a show with undated seasons has only E17 dated (aired
  // 1) and E17 is held: the server counts it held (Incomplets 1/1), and the seasons read now serves that count. Read
  // against 1..aired, the client drew 0/1 and said the held episode « non compté ».
  it("a dated episode that is not among the first reads held, as the server counts it, and nothing is apart", () => {
    const answer = {
      seasons: [{ number: 10, episodes: 17, airDate: null, offCatalogue: [], confirmed: [] }],
      owned: { "10": [17] },
      aired: { "10": 1 },
      tally: { aired: 1, owned: 1 },
      heldAired: { "10": 1 },
      missing: { "10": [] },
    } as SeasonsAnswer;
    expect(seasonsHeld(answer)).toEqual([[10, 1, 1]]);
    expect(apartOf(answer)).toEqual({ total: 0, undated: {}, uncounted: {} });
  });
});

describe("a medium with no season dated anywhere has no count to be outside of", () => {
  // Without the early return of `apartOf`, every held file would be said apart from a count that does not exist, while
  // the figure beside it already says them in words: the same files twice.
  it("says nothing apart", () => {
    const answer = {
      seasons: [{ number: 1, episodes: null, airDate: null, offCatalogue: [], confirmed: [] }, { number: 2, episodes: null, airDate: null, offCatalogue: [], confirmed: [] }],
      owned: { "1": upTo(5), "2": upTo(3) },
      aired: { "1": null, "2": null },
      tally: { aired: 0, owned: 0 },
      heldAired: { "1": null, "2": null },
      missing: { "1": [], "2": [] },
    } as SeasonsAnswer;
    expect(apartOf(answer)).toEqual({ total: 0, undated: {}, uncounted: {} });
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
          { number: 1, episodes: first, airDate: null, offCatalogue: [], confirmed: [] },
          { number: 2, episodes: second, airDate: null, offCatalogue: [], confirmed: [] },
        ],
        owned: { "1": one, "2": other },
        aired: { "1": first, "2": second },
        // As the server counts them for aired episodes numbered 1..aired: the held numbers among them.
        heldAired: { "1": servedHeld(one, first), "2": servedHeld(other, second) },
        tally: null,
        missing: {},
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
