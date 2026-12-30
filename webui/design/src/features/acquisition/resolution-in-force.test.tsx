// « Retenu » marks the identity a folder is filed as, whoever chose it.
//
// WHAT MAKES THIS NON-VACUOUS. The mark came from the choice a person had made: a film the search identified alone, and
// one corrected since, showed no candidate marked, or the former one.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PendingDecision } from "./types";

vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: {} }), posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));

const { Candidates } = await import("./resolution-cards");

const candidate = (id: number, title: string) =>
  ({ provider: "tmdb", id, title, year: 2018, score: id / 10, poster: null });
const decision = (kept?: number) => ({
  id: "", folder: "/disk/films/Autumn Quarry (2018)", mediaId: null, journeyId: null, kind: "movie", title: "Autumn Quarry",
  reason: "", at: 0, candidates: [candidate(1, "Autumn Quarry"), candidate(2, "Winter Harbour")],
  ...(kept === undefined ? {} : { kept: { provider: "tmdb", id: kept } }),
}) as unknown as PendingDecision;

/** The titles marked « Retenu ». */
function marked(current: { provider: string; id: number }[] | undefined, kept?: number): string[] {
  const drawn = renderToStaticMarkup(createElement(Candidates, { decision: decision(kept), current }));
  return drawn.split('data-part="card"').slice(1)
    .filter((card) => card.includes(i18next.t("screens.resolution.kept")))
    .map((card) => (card.includes("Winter Harbour") ? "Winter Harbour" : "Autumn Quarry"));
}

beforeAll(async () => { await i18next.changeLanguage("fr"); });

it("marks the one the search identified alone, with no choice made by hand", () => {
  expect(marked([{ provider: "tmdb", id: 1 }, { provider: "tvdb", id: 2 }])).toEqual(["Autumn Quarry"]);
});

it("marks what the folder is filed as now, before an older choice", () => {
  expect(marked([{ provider: "tmdb", id: 2 }], 1)).toEqual(["Winter Harbour"]);
});

it("keeps the choice made where no sheet names the medium", () => {
  expect(marked([], 1)).toEqual(["Autumn Quarry"]);
  expect(marked(undefined)).toEqual([]);
});
