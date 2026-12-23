// The sheet's catalogue, counted and worded once for the two surfaces that say it (row 786).
//
// WHAT MAKES THIS NON-VACUOUS. The media screen printed « Catalogue connu 2 saisons · 9 épisodes » over a sheet
// serving the specials and one season, and summed a season with no count as zero; the follow panel of the same
// series said its catalogue had not been retrieved. Each case below is one of those sheets, as the server serves it.
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../i18n";
import { catalogueSeasons, catalogueWords, knownCatalogue, mediaSheetQuery } from "./media-sheet";

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("what a sheet's catalogue is known to hold", () => {
  it("leaves the specials out of the seasons and of the episodes", () => {
    const served = [{ number: 0, episodes: 1 }, { number: 1, episodes: 8 }];
    expect(catalogueSeasons(served)).toEqual([{ number: 1, episodes: 8 }]);
    expect(knownCatalogue(served)).toEqual({ seasons: 1, episodes: 8 });
  });

  it("gives no episode total when one season gives no count", () => {
    expect(knownCatalogue([{ number: 1, episodes: 6 }, { number: 2, episodes: null }])).toEqual({ seasons: 2, episodes: null });
  });

  it("is not known where the sheet lists no season, or the specials alone", () => {
    expect(knownCatalogue(undefined)).toBeNull();
    expect(knownCatalogue([])).toBeNull();
    expect(knownCatalogue([{ number: 0, episodes: 3 }])).toBeNull();
  });
});

describe("a known catalogue in words", () => {
  it("counts its seasons and its episodes, each in its number", () => {
    expect(catalogueWords({ seasons: 2, episodes: 16 })).toBe("2 saisons · 16 épisodes"); // french-ok: the rendered words
    expect(catalogueWords({ seasons: 1, episodes: 1 })).toBe("1 saison · 1 épisode"); // french-ok: the rendered words
  });

  it("says the seasons alone where no episode total is known", () => {
    expect(catalogueWords({ seasons: 3, episodes: null })).toBe("3 saisons"); // french-ok: the rendered words
  });
});

describe("the sheet's read", () => {
  it("is held under the address, its kind included: a film and a show can share one number", () => {
    expect(mediaSheetQuery("tvdb", "4242", "show").queryKey).toEqual(["/api/v1/media", "tvdb", "4242", "show"]);
    expect(mediaSheetQuery("tvdb", "4242").queryKey).toEqual(["/api/v1/media", "tvdb", "4242", null]);
  });
});
