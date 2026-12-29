// What the sheet's header says, and which reads a sheet asks for (row 532, D9 and D10).
//
// WHAT MAKES THIS NON-VACUOUS. A film's sheet printed its raw address (`/media/tmdb/14337`)
// where the medium's name belongs, and asked the seasons of a film — a read the server
// answers 404 `media.not_found`, three times on one opening. The header's words are read
// from the rendered bar, and the seasons read's arguments from the call the screen makes.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

let address = { provider: "tmdb", id: "14337" };
let sheet: Record<string, unknown> | undefined;
const seasonsAsked: unknown[][] = [];

/** A read that has landed, as the query hooks report it. */
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

/** A read that is out. */
const out = () =>
  ({ isError: false, isPending: true, isFetching: true, isPlaceholderData: false, data: undefined, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

vi.mock("@tanstack/react-router", () => ({ useParams: () => address }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => 0 }));
vi.mock("./media-hero", () => ({ MediaHero: () => null }));
vi.mock("./media-cast", () => ({ MediaCast: () => null }));
vi.mock("./media-details", () => ({ MediaDetails: () => null }));
vi.mock("./media-library-facts", () => ({ MediaLibraryFacts: () => null }));
vi.mock("../acquisition/decision-block", () => ({ DecisionBlock: () => null }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => (sheet === undefined ? out() : landed(sheet)),
  useMediaSeasons: (...asked: unknown[]) => {
    seasonsAsked.push(asked);
    return landed({ seasons: [], owned: {}, aired: {} });
  },
  useMediaFiles: () => landed({ videos: [], trailerFiles: 0, trailerBytes: 0, sideFiles: 0, sideBytes: 0, unread: 0 }),
  useFollowCompleteness: () => landed(undefined),
}));

/**
 * Renders the sheet screen and returns its text.
 *
 * @returns The header's text and the whole screen's.
 */
async function rendered(kind?: "movie" | "show"): Promise<{ bar: string; screen: string }> {
  const { MediaScreen } = await import("./media-screen");
  void i18next.changeLanguage("fr");
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(MediaScreen, { readFollows: () => [], followPauses: () => [], crossSeed: () => null, kind }),
    ),
  );
  const text = (markup: string) => markup.replace(/<[^>]*>/g, "|").replace(/\|+/g, "|");
  const bar = /data-part="screen\/bar"[^>]*>(.*?)<div[^>]*data-part="viewport"/s.exec(html);
  return { bar: text(bar?.[1] ?? ""), screen: text(html) };
}

const FILM = { kind: "movie", title: "Primer", year: 2004, owned: true, ids: { tmdb: 14337 } };
const SHOW = { kind: "show", title: "Catastrophe", year: 2015, owned: true, ids: { tvdb: 289771, tmdb: 14337 } };

describe("the media sheet's header", () => {
  beforeEach(() => {
    sheet = undefined;
    seasonsAsked.length = 0;
  });

  it("names the medium, not its address", async () => {
    sheet = FILM;
    const { bar } = await rendered();
    expect(bar).toContain("Primer");
    expect(bar).not.toContain("/media/");
  });
});

describe("the seasons read of a sheet", () => {
  beforeEach(() => {
    address = { provider: "tmdb", id: "14337" };
    sheet = undefined;
    seasonsAsked.length = 0;
  });

  /** Whether each render asked for the read to be made (the hook's fourth argument). */
  const made = () => seasonsAsked.map((asked) => asked[3]);

  it("is not made for a film its sheet says is one", async () => {
    sheet = FILM;
    await rendered();
    expect(made().length).toBeGreaterThan(0);
    expect(made()).toEqual(made().map(() => false));
  });

  it("is not made for a film its address says is one, before the sheet lands", async () => {
    await rendered("movie");
    expect(made().length).toBeGreaterThan(0);
    expect(made()).toEqual(made().map(() => false));
  });

  it("is made for a series", async () => {
    sheet = SHOW;
    await rendered();
    expect(made()).toEqual(made().map(() => true));
  });

  it("is made for a series its address says is one, before the sheet lands", async () => {
    await rendered("show");
    expect(made()).toEqual(made().map(() => true));
  });

  it("is made for a TVDB address, which names a series, before the sheet lands", async () => {
    address = { provider: "tvdb", id: "72306" };
    await rendered();
    expect(made().length).toBeGreaterThan(0);
    expect(made()).toEqual(made().map(() => true));
  });

  it("waits while nothing says what the medium is: a film opened by its address was asked for its seasons", async () => {
    await rendered();
    expect(made().length).toBeGreaterThan(0);
    expect(made()).toEqual(made().map(() => false));
  });
});
