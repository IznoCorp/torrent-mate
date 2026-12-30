// A season taken whole for the few episodes the library lacks says it, with its size, on its card.
//
// American Dad! S15 (20 of 22 held) had an episode no tracker offered alone: its pack brings twenty episodes again,
// and nothing said why a whole season was downloading.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({ icons: new Proxy({}, { get: (_, name) => String(name) }) }));
vi.mock("../../lib/engine-drawing", () => ({
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));

const CARD: MediumCard = { title: "American Dad!", kind: "show", ids: { tvdb: 73141 }, withoutPoster: true, season: 15 };
const GIB = 1024 ** 3;

describe("a season held for the most part", () => {
  it("says what it is taken whole for, and its size once a pack is found", async () => {
    await i18next.changeLanguage("en");
    const wholeSeason = { missing: [21, 22], aired: 22 };

    expect(mediumCardMarkup({ ...CARD, wholeSeason }))
      .toContain("Whole season asked for S15E21, S15E22, as no other release has it: 20 of the 22 episodes are already here.");
    expect(mediumCardMarkup({ ...CARD, wholeSeason: { ...wholeSeason, sizeBytes: 45 * GIB } }))
      .toMatch(/Whole season taken for S15E21, S15E22, as no other release has it: 45[^,]*GiB, with 20 of the 22/);
    expect(mediumCardMarkup(CARD)).not.toContain("Whole season");
  });
});
