// Row 533 (D14): TMDB numbers a film and a TV show apart, so `tmdb/53565` names both.
// The address the interface builds must carry the kind its card already holds; without it
// the server answered the TV show for a film it did not hold.
import { describe, expect, it } from "vitest";
import { asMediaKind, identityAttributes, kindSearch, mediaReadPath, mediaSearch, providerAddress } from "./held-identity";

describe("the kind an address carries", () => {
  it("pairs the identity with the kind the card knows", () => {
    expect(providerAddress({ tmdb: 53565 }, "movie")).toEqual({ provider: "tmdb", id: "53565", kind: "movie" });
    expect(providerAddress({ tmdb: 53565 }, "show")).toEqual({ provider: "tmdb", id: "53565", kind: "show" });
  });

  it("gives no address where nothing says the kind: the number may be another title's", () => {
    expect(providerAddress({ tmdb: 53565 }, null)).toBeNull();
    expect(providerAddress({ tmdb: 53565 }, "Film")).toBeNull();
    expect(identityAttributes({ tmdb: 53565 }, undefined)).toEqual({});
    // @ts-expect-error the kind is asked of every caller: a link that leaves it out is not written
    expect(providerAddress({ tmdb: 53565 })).toBeNull();
    expect(providerAddress(null, "movie")).toBeNull();
  });

  it("reads a download's episode and season as a show's", () => {
    expect(asMediaKind("episode")).toBe("show");
    expect(asMediaKind("season")).toBe("show");
    expect(asMediaKind("movie")).toBe("movie");
    expect(asMediaKind("anything")).toBeNull();
  });

  it("puts the kind in the query of the browser address and of every read, never in the path", () => {
    expect(kindSearch({ kind: "movie" })).toEqual({ kind: "movie" });
    expect(kindSearch({})).toBeUndefined();
    const film = { provider: "tmdb", id: "53565", kind: "movie" as const };
    expect(mediaReadPath(film)).toBe("/api/v1/media/tmdb/53565?kind=movie");
    expect(mediaReadPath(film, "seasons")).toBe("/api/v1/media/tmdb/53565/seasons?kind=movie");
    expect(mediaReadPath(film, "cross-seed")).toBe("/api/v1/media/tmdb/53565/cross-seed?kind=movie");
    expect(mediaReadPath({ provider: "tmdb", id: "53565" })).toBe("/api/v1/media/tmdb/53565");
  });

  it("accepts only the two kinds in the media route's search", () => {
    expect(mediaSearch({ kind: "movie" })).toEqual({ kind: "movie" });
    expect(mediaSearch({ kind: "show" })).toEqual({ kind: "show" });
    expect(mediaSearch({})).toEqual({});
    expect(mediaSearch({ kind: "episode" })).toEqual({});
    expect(mediaSearch({ kind: ["movie"] })).toEqual({});
  });
});
