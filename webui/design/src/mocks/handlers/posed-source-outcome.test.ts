// The posed source outcome: Trakt answered by default, a state poses a refusal or an outage, a reset restores it
// (row 916).
import { describe, expect, it } from "vitest";
import { resetMockState } from "../state";
import { deckPosedEmpty, poseSourceOutcome, sourceOutcomes } from "./posed-source-outcome";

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
});
