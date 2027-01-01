// NO TAKE IS OFFERED WHILE THE TWO READS DISAGREE. A new follow's verification ended: the follow's completeness landed
// with its episodes asked while the seasons read still said nothing asked nor searched, and « Récupérer la saison 1 »
// flashed for a few tenths of a second.
import { describe, expect, it } from "vitest";
import { askedOf, asksOf, comingBySeason, type FollowCompleteness, type SeasonsAnswer } from "./season-rows";
import { seasonStanding } from "./season-standing";

const completeness = (asked: number) => ({
  seasons: [{ season: 1, total: 8, owned: 0, onItsWay: asked, onlyAsked: asked }],
}) as unknown as FollowCompleteness;

const seasons = (asked: number, searching: number[] = []) => ({
  seasons: [], aired: { 1: 8 }, missing: { 1: [1, 2, 3, 4, 5, 6, 7, 8] }, searching, asked: asked > 0 ? [1] : [],
  onlyAsked: asked > 0 ? { 1: Array.from({ length: asked }, (_, index) => index + 1) } : {},
  onItsWay: asked > 0 ? { 1: Array.from({ length: asked }, (_, index) => index + 1) } : {},
}) as unknown as SeasonsAnswer;

/** Season 1 as the two surfaces stand it, from the two reads. */
function standingOf(counted: FollowCompleteness | undefined, held: SeasonsAnswer | undefined, failed = false) {
  return seasonStanding({
    aired: 8, held: 0, onItsWay: comingBySeason(counted, held)[1], ...askedOf(asksOf(counted, held, failed), 1),
  });
}

describe("a season's take while its two reads land", () => {
  it("is withheld, its room kept, while the completeness says asked and the seasons read does not yet", () => {
    const standing = standingOf(completeness(8), seasons(0));
    expect(standing.takeable).toBe(false);
    expect(standing.searchedOnly).toBe(true);
  });

  it("is withheld while the seasons read says it searched", () => {
    expect(standingOf(completeness(8), seasons(8, [1])).takeable).toBe(false);
  });

  it("is offered once both agree and no search runs", () => {
    expect(standingOf(completeness(8), seasons(8)).takeable).toBe(true);
  });

  it("is offered after a verification that asked for nothing", () => {
    expect(standingOf(completeness(0), seasons(0)).takeable).toBe(true);
  });

  it("is never hidden by a read that failed", () => {
    expect(standingOf(completeness(8), undefined).takeable).toBe(true);
    expect(standingOf(undefined, seasons(0)).takeable).toBe(true);
    // A REFETCH REFUSED keeps the answer of before: it will not catch up, and is waited for no longer.
    expect(standingOf(completeness(8), seasons(0), true).takeable).toBe(true);
  });

  it("is never hidden by a provider that lists no episode", () => {
    expect(standingOf(completeness(8), { ...seasons(0), missing: {} } as SeasonsAnswer).takeable).toBe(true);
  });
});
