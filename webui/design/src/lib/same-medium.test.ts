// The one rule of which records are of one medium: identifiers, failing that title, year and kind, else nobody knows.
//
// WHAT MAKES THIS NON-VACUOUS. Every pair bears ONE title: two years, two providers, a film and a show, a remake. A
// reading by the title answers « the same » to each of them.
import { describe, expect, it } from "vitest";
import { compareMedia, isOneMedium, ofTheSameMedium } from "./same-medium";

const medium = (year: number | string | null, ids: Record<string, number | string>, kind: string | null = "show") =>
  ({ title: "Invented Twin", year, ids, kind });

describe("two records of one title", () => {
  it.each([
    ["two providers and two years are not known to be one", medium(2026, { tmdb: 1 }), medium(2019, { tvdb: 7 }), false],
    ["two providers, one year and one kind are one", medium(2026, { tmdb: 1 }), medium(2026, { tvdb: 7 }), true],
    ["a year apart is not known: two catalogues or two media", medium(2026, { tmdb: 1 }), medium(2025, { tvdb: 7 }), false],
    ["a year nobody says is not known", medium(2026, { tmdb: 1 }), medium(null, { tvdb: 7 }), false],
    ["a kind nobody says is not known", medium(2026, { tmdb: 1 }), medium(2026, { tvdb: 7 }, null), false],
    ["a film and a show of one number are two", medium(2026, { tmdb: 1 }, "movie"), medium(2026, { tmdb: 1 }), false],
    ["a remake numbered apart by one provider is another", medium(2026, { tmdb: 1 }), medium(2026, { tmdb: 2 }), false],
    ["one number at a common provider is one whatever the years", medium(2026, { tmdb: 1 }), medium(2019, { tmdb: "1" }), true],
    ["the year a folder appends is read where none is said",
      { title: "Invented Twin (2019)", ids: { tmdb: 1 }, kind: "movie" }, medium(2019, { tvdb: 7 }, "movie"), true],
  ])("%s", (_case, one, other, same) => {
    expect(isOneMedium(one, other)).toBe(same);
  });

  it("says nothing of two records that share no provider, never « different »", () => {
    expect(compareMedia(medium(2026, { tmdb: 1 }), medium(2019, { tvdb: 7 }))).toBe("unknown");
  });
});

describe("the medium among several", () => {
  const followed = medium(2026, { tvdb: 7 });
  const remake = medium(2026, { tvdb: 8 });

  it("is the one numbered alike, beside a namesake of its year", () => {
    expect(ofTheSameMedium(medium(2026, { tvdb: 8 }), [followed, remake])).toEqual([remake]);
  });

  it("is none where two candidates agree on title, year and kind", () => {
    expect(ofTheSameMedium(medium(2026, { tmdb: 1 }), [followed, remake])).toEqual([]);
  });

  it("is none where another record beside the medium agrees too", () => {
    const asked = medium(2026, { tmdb: 1 });
    expect(ofTheSameMedium(asked, [followed], [asked, medium(2026, { tmdb: 2 })])).toEqual([]);
  });
});
