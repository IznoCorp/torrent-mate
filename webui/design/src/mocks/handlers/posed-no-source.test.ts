// The posed deck with no source: seeded decks have one, a posed one says why, a reset restores the seeded layer.
import { describe, expect, it } from "vitest";
import { resetMockState } from "../state";
import { noSuggestionSource, poseNoSuggestionSource } from "./posed-no-source";

describe("a deck posed without a recommendation source", () => {
  it("is said only once posed, and only until the layer is reset", () => {
    resetMockState();
    expect(noSuggestionSource()).toBeUndefined();

    poseNoSuggestionSource();
    expect(noSuggestionSource()?.sources.map((source) => [source.provider, source.cause])).toEqual([
      ["trakt", "not_configured"],
      ["tmdb", "not_configured"],
    ]);

    resetMockState();
    expect(noSuggestionSource()).toBeUndefined();
  });
});
