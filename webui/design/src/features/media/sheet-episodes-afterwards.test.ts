// The sheet of a show nobody holds is read again once its episodes, late, have been.
import { describe, expect, it } from "vitest";
import { sheetLacksItsEpisodes } from "./queries";

const SHEET = { data: { owned: false, title: "One Long Show" }, dataUpdatedAt: 10 };
const SEASONS = { data: { seasons: [{ number: 1, episodes: 2, airDate: "1961-10-03" }], owned: {}, aired: { "1": 2 } }, dataUpdatedAt: 20 };

describe("a sheet that opened without its episodes", () => {
  it("is read again once the seasons read has them", () => {
    expect(sheetLacksItsEpisodes(SHEET, SEASONS)).toBe(true);
  });

  it.each([
    ["its episodes are there", { ...SHEET, data: { ...SHEET.data, episodes: {} } }, SEASONS],
    ["it was read since", { ...SHEET, dataUpdatedAt: 30 }, SEASONS],
    ["the provider listed nothing", SHEET, { ...SEASONS, data: { ...SEASONS.data, seasons: [] } }],
    ["the seasons are not read yet", SHEET, { data: undefined, dataUpdatedAt: 0 }],
    ["the library holds the show", { ...SHEET, data: { ...SHEET.data, owned: true } }, SEASONS],
  ])("is left as it is where %s", (_case, sheet, seasons) => {
    expect(sheetLacksItsEpisodes(sheet, seasons)).toBe(false);
  });
});
