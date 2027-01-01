// The filter pill of « Récents » and « Incomplets » counts rows that were read: « Tout 0 » stood there while they were
// still on their way, and said that the library holds nothing.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";

const ui = vi.hoisted(() => ({
  lens: "inc",
  incomplete: undefined as unknown[] | undefined,
  recent: undefined as unknown,
  q: "",
}));

vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ libLens: ui.lens, libCat: "all", libMode: "list", q: ui.q, sortKey: "title" }),
  writeUiState: () => undefined,
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../ui/icon", () => ({ Icon: () => null }));
vi.mock("./queries", () => ({
  useLibraryIncomplete: () => ({ data: ui.incomplete }),
  useLibraryCategories: () => ({ data: [{ id: "all", label: "All", count: 9, includes: null }] }),
  useLibraryListing: () => ({ data: ui.recent }),
}));

/** The figure the filter pill prints, or null when it prints none. */
async function counted(): Promise<string | null> {
  const { LibraryHead } = await import("./library-head");
  const html = renderToStaticMarkup(createElement(LibraryHead));
  return /data-part="pill\/select-count"[^>]*>([^<]*)</.exec(html)?.[1] ?? null;
}

describe("the count of the library's filter pill", () => {
  it("prints no figure on the tab « Incomplets » before the lens is read", async () => {
    const { LibraryHead } = await import("./library-head");
    const isCounted = () => renderToStaticMarkup(createElement(LibraryHead)).includes('data-part="segment/count"');
    Object.assign(ui, { lens: "cat", incomplete: undefined });
    expect(isCounted()).toBe(false);
    ui.incomplete = [{ title: "Silo", category: "tv_shows" }];
    expect(isCounted()).toBe(true);
  });

  it("waits for the lens « Incomplets »", async () => {
    Object.assign(ui, { lens: "inc", incomplete: undefined });
    expect(await counted()).toBeNull();
    ui.incomplete = [];
    expect(await counted()).toBe("0");
  });

  it("counts on « Médias » what a search finds, never the whole library over it", async () => {
    Object.assign(ui, { lens: "cat", q: "", recent: { pages: [{ total: 9, items: [] }] } });
    expect(await counted()).toBe("9");
    Object.assign(ui, { q: "silo", recent: undefined });
    expect(await counted()).toBeNull();
    ui.recent = { pages: [{ total: 2, items: [] }] };
    expect(await counted()).toBe("2");
    ui.q = "";
  });

  it("waits for the lens « Récents »", async () => {
    Object.assign(ui, { lens: "rec", recent: undefined });
    expect(await counted()).toBeNull();
    // THE LIBRARY'S OWN COUNT, AS « MÉDIAS » PRINTS IT, never the rows read so far; under a search, those.
    ui.recent = { pages: [{ items: [{ category: "movies" }] }] };
    expect(await counted()).toBe("9");
    ui.q = "silo";
    expect(await counted()).toBe("1");
    ui.q = "";
  });
});
