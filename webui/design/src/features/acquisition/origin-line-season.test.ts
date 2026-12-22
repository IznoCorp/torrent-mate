// The origin line of a request names the season it was made for (row 611).
//
// The Dick Van Dyke Show's panel said « demandé par …, pour cette saison » over a header that named no season, so
// the reader could not say which one. The row serves its season; the line says it.
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { originLine } from "./card-markup";

describe("originLine of a request", () => {
  it("names the season the row is of", () => {
    const line = originLine({ requester: { name: "Lena", via: "request" }, requesters: [{ id: "a", name: "Lena", via: "request" }], season: 2 });
    expect(line).toBe(i18next.t("surfaces.card.requester.requestOfSeason", { name: "Lena", season: 2 }));
    expect(line).toContain("2");
  });

  it("names it too where the answer carries no via per requester", () => {
    const line = originLine({ requester: { name: "Lena", via: "request" }, requesters: [{ id: "a", name: "Lena" }], season: 3 });
    expect(line).toBe(i18next.t("surfaces.card.requester.requestOfSeason", { name: "Lena", season: 3 }));
  });

  it("names the season of the request alone, never of a follow beside it", () => {
    const line = originLine({
      requesters: [{ id: "a", name: "Lena", via: "request" }, { id: "b", name: "Noah", via: "follow" }],
      season: 4,
    });
    expect(line).toBe(`${i18next.t("surfaces.card.requester.requestOfSeason", { name: "Lena", season: 4 })} · ${i18next.t("surfaces.card.requester.follow", { name: "Noah" })}`);
  });
});
