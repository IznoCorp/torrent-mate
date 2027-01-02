// A medium's sheet on a desktop: two columns under the banner, its poster shown, the acts above what is known.
//
// THE ORDER IN THE DOCUMENT IS THE ORDER SEEN (Tab, a screen reader): the right column draws the acts first, so the
// desktop's document holds them first. A phone keeps the order it had, and draws no poster box.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";

const desk = vi.hoisted(() => ({ on: false }));
// WHO READS ADVANCED INFORMATION: « Informations » is drawn for them.
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/desk", () => ({ useDesk: () => desk.on, isDesktop: () => desk.on }));

const TRAILER = { key: "abc", name: "Official" };
const SHEET = {
  kind: "show", title: "Harbour Lights", year: 2018, owned: true, ids: { tvdb: 1 }, seasons: [], episodes: {},
  poster: "/api/v1/media/tvdb/1/poster", trailerVideo: TRAILER,
};

/** A read that has landed, as the query hooks report it. */
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ provider: "tvdb", id: "1" }) }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => 0 }));
vi.mock("../../lib/engine-drawing", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/engine-drawing")>()),
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
}));
vi.mock("./media-library-facts", () => ({ MediaLibraryFacts: () => createElement("div", { "data-part": "test/library" }) }));
vi.mock("../acquisition/decision-block", () => ({ DecisionBlock: () => null }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => landed(SHEET),
  useMediaSeasons: () => landed({ seasons: [], owned: {}, aired: {} }),
  useFollowCompleteness: () => landed(undefined),
}));

/** The sheet's markup, at the desktop's width or the phone's. */
async function sheet(wide: boolean): Promise<string> {
  desk.on = wide;
  const { MediaScreen } = await import("./media-screen");
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() },
    createElement(MediaScreen, { readFollows: () => [], followPauses: () => [], crossSeed: () => null,
      seenBy: () => createElement("div", { "data-part": "test/seen-by" }) })));
}

/** How many times a piece stands in the markup. */
const count = (html: string, piece: string) => html.split(piece).length - 1;

const INFORMATION = `>${fr.screens.media.information}<`;
const ACTS = 'data-part="sheet/actions"';
const ONCE = [ACTS, INFORMATION, 'data-part="media/trailer"', 'data-part="test/library"', 'data-part="hero/title"'];

describe("a medium's sheet on a desktop", () => {
  beforeEach(async () => { await i18next.changeLanguage("fr"); });

  it("shows its poster, and holds each fact and act once", async () => {
    const html = await sheet(true);

    expect(count(html, 'data-part="hero/poster"')).toBe(1);
    for (const piece of ONCE) expect(count(html, piece), piece).toBe(1);
  });

  it("holds the story in the first column, and the acts then the information in the second", async () => {
    const html = await sheet(true);
    const at = (piece: string) => html.indexOf(piece);
    const order = ['data-part="hero"', 'data-part="media/main"', 'data-part="media/trailer"', 'data-part="test/library"',
      'data-part="media/aside"', ACTS, INFORMATION];

    expect(order.map(at)).toEqual(order.map(at).sort((a, b) => a - b));
    expect(order.map(at)).not.toContain(-1);
  });

  it("puts who watched it in the first column, under the library's block; a phone after the acts", async () => {
    const at = (html: string, pieces: string[]) => pieces.map((piece) => html.indexOf(piece));
    const wide = await sheet(true);
    const left = at(wide, ['data-part="test/library"', 'data-part="test/seen-by"', 'data-part="media/aside"']);
    const phone = await sheet(false);
    const under = at(phone, [INFORMATION, ACTS, 'data-part="test/seen-by"']);

    for (const order of [left, under]) {
      expect(order).toEqual([...order].sort((a, b) => a - b));
      expect(order).not.toContain(-1);
    }
    for (const html of [wide, phone]) expect(count(html, 'data-part="test/seen-by"')).toBe(1);
  });

  it("keeps the phone's order, with no poster box", async () => {
    const html = await sheet(false);
    const order = ['data-part="media/trailer"', 'data-part="test/library"', INFORMATION, ACTS].map((piece) => html.indexOf(piece));

    expect(order).toEqual([...order].sort((a, b) => a - b));
    expect(order).not.toContain(-1);
    expect(html).not.toContain('data-part="hero/poster"');
  });

  // A JOURNEY COMES AND GOES while a season is asked: drawn above the other acts it pushed each of them down.
  it("draws the way to a journey after every other act, at every width", async () => {
    const { MediaDetails } = await import("./media-details");
    const props = {
      title: "Harbour Lights", isFilm: false, owns: true, followed: true, standing: "active" as const,
      prov: { tvdb: 1 }, inFlight: false, identified: true, metadataRefreshedAt: null,
      journeys: { text: "JOURNEY", target: { panel: "x" } } as never,
      pauses: [{ text: "Pause", target: { pause: "x" } }] as never,
    };
    const acts = (wide: boolean): string[] => {
      desk.on = wide;
      const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() },
        createElement(MediaDetails, props)));
      return html.slice(html.indexOf(ACTS)).split("<button").slice(1).map((one) => (one.includes("JOURNEY") ? "journey" : "act"));
    };

    for (const wide of [true, false]) {
      expect(acts(wide).length, String(wide)).toBeGreaterThan(1);
      expect(acts(wide).indexOf("journey"), String(wide)).toBe(acts(wide).length - 1);
    }
  });
});
