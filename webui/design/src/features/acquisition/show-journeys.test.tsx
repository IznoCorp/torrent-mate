// A show's sheet leads to its journeys under way: the one there is, or the list of them, one a season.
//
// WHAT MAKES THIS NON-VACUOUS. The sheet of a show whose five seasons were downloading offered no way to any of them
// (operator, 2026-12-30). The hook reads the queue the tabs read, and the button drawn is the sheet's own.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const held = vi.hoisted(() => ({ inFlight: [] as unknown[] }));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  useAcquisitionQueue: () => ({ data: { arrivals: [], blocked: [], takeable: [], inFlight: held.inFlight } }),
}));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => "" }));

const { useShowJourneys } = await import("./show-journeys");

const TITLE = "The Invented Kitchen";
const card = (season: number, more: Record<string, unknown> = {}) => ({
  title: TITLE, kind: "show", ids: { tvdb: 9001 }, season, episode: null, journeyId: `tunnel-${season}`,
  acquisitionId: `wanted-${season}`, mediaId: null, ladder: [{ rung: "downloading", state: "now" }], ...more,
});

/** What the sheet of the show is offered. */
function offered(): string {
  const Shown = () => createElement("i", null, JSON.stringify(useShowJourneys({ title: TITLE, ids: { tvdb: 9001, tmdb: 7 } })));
  return renderToStaticMarkup(createElement(Shown)).replaceAll("&quot;", '"');
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

it("leads to the list of the five, to the one there is, and to nothing where none runs", () => {
  held.inFlight = [1, 2, 3, 4, 5].map((season) => card(season));
  expect(offered()).toContain('"text":"Voir les parcours (5)"');
  expect(offered()).toContain('"target":{"panel":"journeys:show:tvdb:9001"}');
  held.inFlight = [card(3)];
  expect(offered()).toContain('"target":{"journey":"wanted-3"}');
  // A FILM OF THE SAME NUMBER is no journey of the show.
  held.inFlight = [card(3, { kind: "movie", season: null })];
  expect(offered()).toContain("null");
});
