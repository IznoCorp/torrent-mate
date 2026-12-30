// A library whose first read is out, or failed, is never drawn as an empty library (row 651).
//
// WHAT MAKES THIS NON-VACUOUS. The list chose its skeleton and its error surface from the store's
// phase, which a served build always holds at « ready »: a first read still out, or refused, fell to
// the empty state under « 0 affichés sur 0 ». The list is rendered with the phase ready, as every served
// build holds it, over a listing in each of the three states its own query can be in.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const ui = vi.hoisted(() => ({ q: "", libCat: "all", libLens: "cat", libMode: "list", phase: "ready" }));
const listing = vi.hoisted(() => ({
  current: {} as Record<string, unknown>,
}));

vi.mock("../../lib/queued-acts", async (original) => ({
  ...(await original<object>()), useQueuedActs: () => ({ data: undefined }),
}));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true }) }));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ui, useStoreContent: () => 0 }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({}) }));
vi.mock("../../lib/mock-sample", () => ({ readsTheMocksSample: () => false }));
vi.mock("./queries", () => ({
  useLibraryCategories: () => ({ data: [] }),
  useLibraryListing: () => listing.current,
}));
vi.mock("./listing-reach", () => ({
  useLibraryIndex: () => ({ index: { by: null, marks: [] }, total: 0, awaited: false }),
  useReached: () => false,
  useFarRows: () => ({ rowAt: () => undefined, failed: false, retry: () => undefined }),
}));
vi.mock("../../ui/virtual-rows", () => ({ VirtualRows: () => createElement("div", { id: "libitems" }) }));

/** The list's markup, French, over one state of its listing. */
async function listMarkup(state: Record<string, unknown>): Promise<string> {
  void i18next.changeLanguage("fr");
  listing.current = { hasNextPage: false, isFetchingNextPage: false, isError: false, isPending: false, error: null, ...state };
  const { LibraryList } = await import("./library-list");
  return renderToStaticMarkup(createElement(LibraryList));
}

const EMPTY = 'data-part="empty-state"';
const ERROR = 'data-part="surface-error"';
const ANSWERED_EMPTY = { data: { pages: [{ total: 0, matching: 0, loaded: 0, items: [], unidentified: [] }] } };

describe("the library list on a served build, its phase always ready", () => {
  it("draws the empty library only once the server answered an empty one", async () => {
    expect(await listMarkup(ANSWERED_EMPTY)).toContain(EMPTY);
  });

  it("draws no empty library while its first read is out", async () => {
    const html = await listMarkup({ data: undefined, isPending: true });

    expect(html).not.toContain(EMPTY);
    expect(html).not.toContain(ERROR);
  });

  it("draws the error surface, never an empty library, when its first read failed", async () => {
    const html = await listMarkup({ data: undefined, isError: true, error: new Error("refused") });

    expect(html).toContain(ERROR);
    expect(html).not.toContain(EMPTY);
  });

  it("keeps the rows it holds when a later page fails", async () => {
    const page = { total: 30, matching: 30, loaded: 24, items: [{ title: "Silo", category: "tv_shows" }], unidentified: [] };

    const html = await listMarkup({ data: { pages: [page] }, isError: true, error: new Error("refused"), hasNextPage: true });

    expect(html).not.toContain(ERROR);
    expect(html).toContain('id="libitems"');
  });
});

describe("the count line over the same read", () => {
  // french-ok: the count's words as rendered
  const SHOWN_OF = /affichés? sur/;

  /** The count line's markup over one state of the listing. */
  async function countMarkup(state: Record<string, unknown>): Promise<string> {
    void i18next.changeLanguage("fr");
    listing.current = { hasNextPage: false, isFetchingNextPage: false, isError: false, isPending: false, error: null, ...state };
    const { CountLine } = await import("./library-count");
    return renderToStaticMarkup(createElement(CountLine));
  }

  it("states no count of a library it has not read", async () => {
    expect(await countMarkup({ data: undefined, isPending: true })).not.toMatch(SHOWN_OF);
    expect(await countMarkup({ data: undefined, isError: true })).not.toMatch(SHOWN_OF);
  });

  it("counts an answered library, an empty one included", async () => {
    expect(await countMarkup(ANSWERED_EMPTY)).toMatch(SHOWN_OF);
  });
});
