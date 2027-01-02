// A kind is written the same way on every card, and a right is said in a word one reads at once.
//
// « 2026 · film » on a follow's card and on a playback stood beside « 2026 · Film » in their own panels, in the library
// and in « Découvrir » (read as each account, 2027-01-02). // french-ok: rendered copy quoted
import { describe, expect, it } from "vitest";
import i18next from "../i18n";

describe.each(["fr", "en"])("the words of a card, in %s", (lng) => {
  const said = (key: string, values: object = {}) => i18next.t(key, { lng, ...values });

  it("writes a film and a series with their capital, whichever page draws them", () => {
    for (const key of ["screens.acquisition.movie", "screens.acquisition.series", "screens.playback.film"]) {
      expect(said(key), key).toMatch(/^\p{Lu}/u);
    }
    expect(said("screens.playback.filmYear", { year: 2024 })).toBe(`2024 · ${said("screens.playback.film")}`);
  });

  it("says a film the same on a follow's card as in its panel", () => {
    expect(said("screens.acquisition.movie")).toBe(said("panels.follow.film"));
    expect(said("screens.acquisition.series")).toBe(said("panels.follow.series"));
  });
});
