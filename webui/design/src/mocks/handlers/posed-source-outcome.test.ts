// The posed source outcome: Trakt answered by default, a state poses a refusal or an outage, a reset restores it
// (row 916).
import { describe, expect, it } from "vitest";
import { resetMockState } from "../state";
import { deckPosedEmpty, posedDeckSource, poseSourceOutcome, sourceOutcomes } from "./posed-source-outcome";

describe("a posed recommendation source outcome", () => {
  it("is answered until posed, and again once the layer is reset", () => {
    resetMockState();
    expect(sourceOutcomes().map((source) => source.outcome)).toEqual(["answered"]);
    expect(deckPosedEmpty()).toBe(false);

    poseSourceOutcome("refused");
    expect(sourceOutcomes()).toEqual([{ provider: "trakt", outcome: "refused", httpStatus: 403, at: 1786347600 }]);
    expect(deckPosedEmpty()).toBe(true);

    resetMockState();
    expect(sourceOutcomes().map((source) => source.outcome)).toEqual(["answered"]);
  });

  it("keeps an older deck when told to, and serves an outage with its status", () => {
    resetMockState();
    poseSourceOutcome("unreachable", false);

    expect(sourceOutcomes()[0]?.httpStatus).toBe(503);
    expect(deckPosedEmpty()).toBe(false);
  });

  it("says an older deck kept under a posed outcome was fed by that source, never by another (row 924)", () => {
    resetMockState();
    expect(posedDeckSource()).toBeUndefined();

    poseSourceOutcome("refused", false);
    expect(posedDeckSource()).toBe("trakt");

    poseSourceOutcome("refused");
    expect(posedDeckSource()).toBeUndefined();
  });

  it("serves TMDB after Trakt when a second source is posed, the older deck still Trakt's (row 924)", () => {
    resetMockState();
    poseSourceOutcome("refused", false, "answered");

    expect(sourceOutcomes()).toEqual([
      { provider: "trakt", outcome: "refused", httpStatus: 403, at: 1786347600 },
      { provider: "tmdb", outcome: "answered", httpStatus: null, at: 1786347600 },
    ]);
    expect(posedDeckSource()).toBe("trakt");
  });

  it("names the feeder of a kept deck when told to, the second source that failed since (row 924)", () => {
    resetMockState();
    poseSourceOutcome("refused", false, "unreachable", "tmdb");

    expect(sourceOutcomes().map((source) => [source.provider, source.outcome])).toEqual([
      ["trakt", "refused"],
      ["tmdb", "unreachable"],
    ]);
    expect(posedDeckSource()).toBe("tmdb");
  });
});
