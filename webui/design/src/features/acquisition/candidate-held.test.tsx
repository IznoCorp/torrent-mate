// Of two shows of one title, the one the library holds says so on its card, and the other says nothing of it.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PendingDecision } from "./types";
import { Candidates } from "./resolution-cards";

vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));

const candidate = { provider: "tvdb", score: 1, poster: null, withoutPoster: true };
const decision = {
  id: "1", folder: "Shameless", mediaId: null, journeyId: null, kind: "show", title: "Shameless", reason: "ambiguous", at: 0,
  candidates: [
    { ...candidate, id: 161511, title: "Shameless (US)", year: 2011 },
    { ...candidate, id: 78846, title: "Shameless", year: 2004, held: true },
  ],
} as unknown as PendingDecision;

describe("a candidate the library holds", () => {
  it("says so on its own card alone", async () => {
    await i18next.changeLanguage("fr");
    const markup = renderToStaticMarkup(<Candidates decision={decision} />);
    const cards = markup.split("data-nonmedia=").slice(1);
    const said = i18next.t("screens.add.alreadyInLibrary");
    expect(cards.map((card) => card.includes(said))).toEqual([false, true]);
  });
});
