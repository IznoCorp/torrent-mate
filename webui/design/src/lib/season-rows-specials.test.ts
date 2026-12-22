// Row 599 (preprod D-03): season 0 is the specials, not a season — it is not counted among a
// show's seasons and is never a row to « Récupérer la saison 0 ».
import { describe, expect, it } from "vitest";
import { completenessHeld, seasonsHeld } from "./season-rows";

describe("season 0 is no season", () => {
  it("is left out of the rows the seasons read gives", () => {
    const rows = seasonsHeld({
      seasons: [{ number: 0, episodes: 3 }, { number: 1, episodes: 16 }, { number: 2, episodes: 26 }],
      owned: { "1": [1, 2] },
      aired: { "0": 3, "1": 16, "2": 26 },
    } as never);
    expect(rows.map(([number]) => number)).toEqual([1, 2]);
  });

  it("is left out of the rows built from the owned numbers alone", () => {
    const rows = seasonsHeld({ seasons: [], owned: { "0": [1], "1": [1, 2] }, aired: {} } as never);
    expect(rows.map(([number]) => number)).toEqual([1]);
  });

  it("is left out of the rows the follow's completeness gives", () => {
    const rows = completenessHeld({
      seasons: [{ season: 0, total: 0, owned: 0 }, { season: 1, total: 16, owned: 2 }],
    } as never);
    expect(rows.map(([number]) => number)).toEqual([1]);
  });
});
