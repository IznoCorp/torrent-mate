// A season the engine asked whole for an episode nothing gave alone says it, with its size, on its card.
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

describe("a season the engine asked whole", () => {
  it("says which episode it is asked for, its size once a pack is found", async () => {
    await i18next.changeLanguage("en");
    const wholeSeason = { episodes: [21], aired: 22, held: 20 };

    expect(mediumCardMarkup({ ...CARD, wholeSeason }))
      .toContain("Whole season requested to get S15E21, as no other release was found. Already here: 20 of the 22 episodes.");
    expect(mediumCardMarkup({ ...CARD, wholeSeason: { ...wholeSeason, sizeBytes: 45 * GIB } }))
      .toMatch(/Whole season taken for S15E21, as no other release was found: 45[^.]*GiB\. Already here: 20 of the 22/);
    expect(mediumCardMarkup({ ...CARD, wholeSeason: { ...wholeSeason, held: 0 } })).not.toContain("Already here");
    expect(mediumCardMarkup(CARD)).not.toContain("Whole season");
  });
});
