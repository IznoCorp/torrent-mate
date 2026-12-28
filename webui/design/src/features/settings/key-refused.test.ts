// A key the source refuses is named so where Réglages shows it: the secret and the source's place among the recommendations' (row 916).
//
// Trakt refused the key at every call while Réglages said it « définie ». The server serves each source's last
// outcome; these pick the source a row names, and only a refusing one: an answer, an outage or a source never asked
// leaves the row as it was.
import { describe, expect, it } from "vitest";
import type { RecommendationSource } from "../../lib/recommendation-sources";
import { refusingProvider, refusingSecret } from "./provider-keys";
import type { Setting } from "./types";

const trakt = (outcome: RecommendationSource["outcome"]): RecommendationSource[] => [
  { provider: "trakt", outcome, httpStatus: outcome === "refused" ? 403 : null, at: 1_786_347_600 },
];
const LISTED = { file: "providers", key: "providers.RecommendationProvider.trakt", type: "number", raw: 1 } as Setting;
const RATINGS = { file: "providers", key: "providers.RatingProvider.trakt", type: "number", raw: 1 } as Setting;

describe("refusingSecret", () => {
  it("names the source on the secret it refuses", () => {
    expect(refusingSecret("TRAKT_CLIENT_ID", trakt("refused"))?.provider).toBe("trakt");
  });

  it("names nothing on another secret", () => {
    expect(refusingSecret("TMDB_API_KEY", trakt("refused"))).toBeUndefined();
  });

  it.each(["answered", "unreachable", "never_asked"] as const)("names nothing when the source %s", (outcome) => {
    expect(refusingSecret("TRAKT_CLIENT_ID", trakt(outcome))).toBeUndefined();
  });
});

describe("refusingProvider", () => {
  it("names the source on its place among the recommendations'", () => {
    expect(refusingProvider(LISTED, trakt("refused"))?.httpStatus).toBe(403);
  });

  it("names nothing on another order's row", () => {
    expect(refusingProvider(RATINGS, trakt("refused"))).toBeUndefined();
  });

  it("names nothing once the source answers", () => {
    expect(refusingProvider(LISTED, trakt("answered"))).toBeUndefined();
  });
});
