// The key a medium is addressed by in a follow's operations (K3-G1).
//
// WHAT MAKES THIS NON-VACUOUS. One follow is a film whose TVDB id comes before its TMDB id in the record: a rule that
// took the first provider it met would answer the wrong key.
import { describe, expect, it } from "vitest";

const { followKeyOf, followSegment } = await import("./follow-key");

describe("the key of a medium", () => {
  it("is TVDB first for a show and TMDB first for a film", () => {
    expect(followKeyOf({ ids: { tmdb: 1, tvdb: 2 }, kind: "show" })).toBe("tvdb:2");
    expect(followKeyOf({ ids: { tmdb: 1, tvdb: 2 }, kind: "movie" })).toBe("tmdb:1");
  });

  it("is none for a medium that names no provider", () => {
    expect(followKeyOf({ ids: {}, kind: "show" })).toBeNull();
    expect(followKeyOf({ ids: null, kind: "show" })).toBeNull();
  });

  it("travels with its colon encoded", () => {
    expect(followSegment("tvdb:403245")).toBe("tvdb%3A403245");
  });
});
