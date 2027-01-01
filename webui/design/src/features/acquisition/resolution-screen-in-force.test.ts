// The resolution screen, opened on a medium of the library, marks « Retenu » the candidate its folder is filed as.
//
// WHAT MAKES THIS NON-VACUOUS. The screen is rendered over what the server answers: the mark is right in `Candidates`
// alone while the screen hands it nothing, and no candidate is then marked where a person reads.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeAll, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { identityQuery, type FolderIdentity } from "../../lib/library-identity";

const FOLDER = "/disk/films/Autumn Quarry (2018)";
const TARGET = { folder: FOLDER };

vi.mock("../../lib/shell-doors", () => ({
  icons: {}, bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", resolveCorrection: { folder: FOLDER, target: TARGET } }),
}));
vi.mock("../../lib/queue", () => ({
  useStaging: () => ({ data: { stuck: [], moving: [], settled: [] } }),
  useAcquisitionQueue: () => ({ data: { takeable: [], inFlight: [], blocked: [], arrivals: [] } }),
}));
vi.mock("./decision-queries", () => ({ useDecisions: () => ({ data: { pending: [], settled: [] } }) }));
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ folder: FOLDER }), useSearch: () => ({}) }));

const { ResolutionScreen } = await import("./resolution-screen");

const candidate = (id: number, title: string) => ({ provider: "tmdb", id, title, year: 2018, score: id / 10, poster: null });

/** The titles the screen marks « Retenu », the folder's own sheet naming `current`. */
function marked(current: { provider: string; id: number }[]): string[] {
  const client = new QueryClient();
  client.setQueryData(identityQuery(TARGET).queryKey, {
    title: "Autumn Quarry", kind: "movie", shown: "s", current, providersAnswered: true,
    folders: [{ path: FOLDER, disk: "Disk", standing: null, files: [] }],
    candidates: [candidate(1, "Autumn Quarry"), candidate(2, "Winter Harbour")],
  } as unknown as FolderIdentity);
  const drawn = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(ResolutionScreen)));
  const cards = drawn.split('data-part="card"').slice(1);
  expect(cards.length).toBe(2);
  return cards.filter((card) => card.includes(i18next.t("screens.resolution.kept")))
    .map((card) => (card.includes("Winter Harbour") ? "Winter Harbour" : "Autumn Quarry"));
}

beforeAll(async () => { await i18next.changeLanguage("fr"); });

it("marks the candidate the folder's own sheet names, and no other", () => {
  expect(marked([{ provider: "tmdb", id: 1 }])).toEqual(["Autumn Quarry"]);
  expect(marked([{ provider: "tmdb", id: 2 }])).toEqual(["Winter Harbour"]);
});

it("marks none where the sheet names none", () => {
  expect(marked([])).toEqual([]);
});
