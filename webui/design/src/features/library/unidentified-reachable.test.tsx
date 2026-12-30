// The folders no identity names are drawn where a reader reaches them: above the listing, folded.
//
// WHAT MAKES THIS NON-VACUOUS. The section sat under `#libload`, the sentinel that asks for the next page:
// on a library of some 1 900 titles every approach of the footer loaded 24 rows more and pushed the section
// further down, so it was reached after about 78 pages — in practice on no screen. Under a search it showed
// early, beneath results it had nothing to do with.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const ui = vi.hoisted(() => ({ q: "", libCat: "all", libLens: "cat", libMode: "list", phase: "ready" }));
const PAGE = {
  total: 1900, matching: 1900, loaded: 1900,
  items: [{ title: "Silo", category: "tv_shows" }],
  unidentified: [{ title: "Home.Video.2020.1080p", kind: "movie", path: "/disk1/films/Home.Video.2020.1080p" }],
};

vi.mock("../../lib/queued-acts", async (original) => ({
  ...(await original<object>()), useQueuedActs: () => ({ data: undefined }),
}));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ui, useStoreContent: () => 0 }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true }) }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({}) }));
vi.mock("../../lib/mock-sample", () => ({ readsTheMocksSample: () => false }));
vi.mock("./queries", () => ({
  useLibraryCategories: () => ({ data: [] }),
  useLibraryListing: () => ({ data: { pages: [PAGE] }, hasNextPage: true, isFetchingNextPage: false, isError: false }),
}));
// THE WINDOWED ROWS are not under test: their place in the page is.
vi.mock("./listing-reach", () => ({
  useLibraryIndex: () => ({ index: { by: null, marks: [] }, total: 0, awaited: false }),
  useReached: () => false,
  useFarRows: () => ({ rowAt: () => undefined, failed: false, retry: () => undefined }),
}));
vi.mock("../../ui/virtual-rows", () => ({ VirtualRows: () => createElement("div", { id: "libitems" }) }));

/** The list's markup, French. */
async function listMarkup(): Promise<string> {
  void i18next.changeLanguage("fr");
  const { LibraryList } = await import("./library-list");
  return renderToStaticMarkup(createElement(LibraryList));
}

const SECTION = 'data-part="library/unidentified"';

describe("the folders with no identity, in the library", () => {
  it("are drawn above the listing and its paging sentinel, never under them", async () => {
    Object.assign(ui, { q: "", libCat: "all", libLens: "cat" });
    const html = await listMarkup();
    expect(html).toContain(SECTION);
    expect(html.indexOf(SECTION)).toBeLessThan(html.indexOf('id="libitems"'));
    expect(html.indexOf(SECTION)).toBeLessThan(html.indexOf('id="libload"'));
  });

  it("are folded until asked: one line with their count, whatever their number", async () => {
    Object.assign(ui, { q: "", libCat: "all", libLens: "cat" });
    const html = await listMarkup();
    const fold = /<[^<>]*data-part="library\/unidentified"[^<>]*>/.exec(html)?.[0] ?? "";
    expect(fold).not.toBe("");
    expect(fold).not.toContain(' open=""');
    expect(html).toContain(i18next.t("screens.library.unidentifiedHeading", { count: 1 }));
  });

  it("are not drawn over a search, a category or « Récents »: none of them is about these folders", async () => {
    Object.assign(ui, { q: "silo", libCat: "all", libLens: "cat" });
    expect(await listMarkup()).not.toContain(SECTION);
    Object.assign(ui, { q: "", libCat: "anim", libLens: "cat" });
    expect(await listMarkup()).not.toContain(SECTION);
    Object.assign(ui, { q: "", libCat: "all", libLens: "rec" });
    expect(await listMarkup()).not.toContain(SECTION);
  });
});
