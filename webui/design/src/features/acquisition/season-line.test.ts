// A season's card names its season (Q19), from the season the v1 queue serves — the server sends facts,
// never the maquette's pre-formatted `secondaryLine` (D-L08-5), so a card that carries none still reads
// its season (row 396). Who launched it is not drawn (operator, 2026-12-23, answer A of row 867: « plus de
// « auto » sur les cartes »): an automatic recovery reads « S03 », a film nothing.
//
// WHAT MAKES THIS NON-VACUOUS. The card is drawn from a v1 card body with no `secondaryLine` and an
// automatic trigger: before the change its subtitle read « S03 · auto », and a film's « auto » alone.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({ icons: new Proxy({}, { get: (_, name) => String(name) }) }));
vi.mock("../../lib/engine-drawing", () => ({
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));

const ROOKIE = { title: "The Rookie", kind: "show" as const, ids: { tvdb: 350665 }, poster: null, withoutPoster: true };

describe("a season card without a served line", () => {
  it("reads « S03 » for an automatic recovery, never « auto »", async () => {
    await i18next.changeLanguage("fr");

    const markup = mediumCardMarkup({ ...ROOKIE, season: 3, episode: null, trigger: "automatic" });

    expect(markup).toMatch(/>S03</);
    expect(markup).not.toMatch(/\bauto\b/);
  });

  it("draws no « auto » for an automatic film", async () => {
    await i18next.changeLanguage("fr");

    const markup = mediumCardMarkup({ ...ROOKIE, title: "Kyma", season: null, episode: null,
      trigger: "automatic" });

    expect(markup).not.toMatch(/\bauto\b/);
  });
});
