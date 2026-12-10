// A season's card names its season (Q19): « S03 · auto » for an automatic recovery, from the season
// the v1 queue serves — the server sends facts, never the maquette's pre-formatted `secondaryLine`
// (D-L08-5), so a card that carries none still reads its season (row 396).
//
// WHAT MAKES THIS NON-VACUOUS. The card is drawn from a v1 card body with no `secondaryLine`, as
// tm-design served The Rookie's eight seasons: before the fix its subtitle read « · auto ».
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({ icons: new Proxy({}, { get: (_, name) => String(name) }) }));
vi.mock("../../lib/engine-drawing", () => ({
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));

const ROOKIE = { title: "The Rookie", kind: "show" as const, ids: { tvdb: 350665 }, poster: null, withoutPoster: true };

describe("a season card without a served line", () => {
  it("reads « S03 · auto » for an automatic recovery", async () => {
    await i18next.changeLanguage("fr");

    const markup = mediumCardMarkup({ ...ROOKIE, season: 3, episode: null, trigger: "automatic" });

    expect(markup).toContain("S03 · auto");
  });

  it("reads « auto » alone, no leading separator, for an automatic film", async () => {
    await i18next.changeLanguage("fr");

    const markup = mediumCardMarkup({ ...ROOKIE, title: "Kyma", kind: "movie", season: null, episode: null,
      trigger: "automatic" });

    expect(markup).not.toContain("· auto");
    expect(markup).toMatch(/>auto</);
  });
});
