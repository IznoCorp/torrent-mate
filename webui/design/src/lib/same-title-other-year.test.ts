// Two media of one title, each known by one catalogue alone: their years tell them apart.
//
// WHAT MAKES THIS NON-VACUOUS. The follow is of TMDB, the other show of TVDB: no number compares them, and the title
// alone said « already followed » of a show nobody follows, on its search result and on its sheet.
import { describe, expect, it } from "vitest";
import { isSameMedium } from "./adds-out";
import { followKeyOf } from "./follow-key";
import { differentMedia } from "./held-identity";

const FOLLOWED = { title: "Invented Twin!", kind: "show", year: 2026, ids: { tmdb: 1001 } };
const offered = (year: number | string | null, ids: Record<string, number> = { tvdb: 7 }) =>
  ({ title: "Invented Twin !", kind: "tv", year, ids });

describe("a show of the same title, known by another catalogue", () => {
  it.each([
    ["of another year, is another one", offered(2019), false],
    ["of the same year, is the one followed", offered(2026), true],
    ["dated a year apart, is the one followed: the catalogues may date it so", offered(2025), true],
    ["of no year said, is taken for the one followed", offered(null), true],
    ["numbered alike, is the one followed whatever its year", offered(2019, { tmdb: 1001 }), true],
  ])("%s", (_case, other, same) => {
    expect(isSameMedium({ ...FOLLOWED, title: "Invented Twin !" }, other)).toBe(same);
    expect(differentMedia(FOLLOWED, other)).toBe(!same);
  });

  it("keeps a key of its own", () => {
    expect(followKeyOf(offered(2019))).not.toBe(followKeyOf(FOLLOWED));
  });
});
