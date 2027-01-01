// The library's table on a desktop: its rows name their medium, its header says the order in force.
//
// WHAT MAKES THIS NON-VACUOUS. The rows are drawn from the seed, where two films share one title, and the header from
// the real component over each state of the sort: a tick keyed by the title, or an arrow read off the column alone,
// fails here.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../i18n";
import LIBRARY from "../../mocks/seeds/library-items.json";
import type { LibraryRow } from "./types";

const state = vi.hoisted(() => ({ selected: new Map<string, unknown>(), sortKey: "recent", sortReversed: false as unknown }));
const may = vi.hoisted(() => ({ remove: true }));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state }) }, useUiState: () => state }));
vi.mock("../../lib/account", () => ({
  heldRights: () => ({ holds: () => may.remove }), useRights: () => ({ holds: () => may.remove }),
}));
vi.mock("../../lib/engine-drawing", async (original) => ({
  ...(await original<object>()), useEngineDrawing: () => ({ icons: { down: "" } }),
}));

const { LibraryTable, libraryTableRowMarkup } = await import("./library-table");
const REFERENCE = { icons: {} };
const rowsNamed = (title: string) => (LIBRARY as LibraryRow[]).filter((row) => row.title === title);
const attribute = (markup: string, name: string) => new RegExp(` ${name}="([^"]*)"`).exec(markup)?.[1] ?? null;
const header = (ordered = true) => renderToStaticMarkup(createElement(LibraryTable, { total: 1861, ordered, children: null }));

beforeEach(() => {
  Object.assign(state, { selected: new Map(), sortKey: "recent", sortReversed: false });
  may.remove = true;
});

describe("a row of the table", () => {
  it("ticks one of two films sharing a title, and links each to its own sheet", () => {
    state.selected = new Map([["tmdb:97020", null]]);
    const drawn = rowsNamed("RoboCop").map((row) => libraryTableRowMarkup(REFERENCE, row, 0))
      .map((markup) => [attribute(markup, "data-selected-ref"), attribute(markup, "aria-checked"), attribute(markup, "data-kind")]);
    expect(drawn.sort()).toEqual([["tmdb:5548", "false", "movie"], ["tmdb:97020", "true", "movie"]]);
    const links = rowsNamed("RoboCop").map((row) => attribute(libraryTableRowMarkup(REFERENCE, row, 0), "href"));
    expect(new Set(links).size).toBe(2);
    expect(links.every((href) => /^\/media\/(tvdb|tmdb)\/\d+\?kind=movie$/.test(href ?? ""))).toBe(true);
  });

  it("has no tick for an account that may not delete, nor for a folder nothing identifies", () => {
    const [film] = rowsNamed("RoboCop");
    const nameless = { ...film, ids: {} } as unknown as LibraryRow;
    expect(libraryTableRowMarkup(REFERENCE, nameless, 0)).not.toContain('role="checkbox"');
    expect(attribute(libraryTableRowMarkup(REFERENCE, nameless, 0), "href")).toBeNull();
    may.remove = false;
    expect(libraryTableRowMarkup(REFERENCE, film, 0)).not.toContain('role="checkbox"');
    expect(header()).not.toContain("44px");
  });
});

describe("the table's header", () => {
  const sortOf = (markup: string, column: string) =>
    new RegExp(`aria-sort="(\\w+)"><button[^>]*data-sort-column="${column}"`).exec(markup)?.[1];

  it.each([
    ["az", false, "ascending"], ["az", true, "descending"],
    ["year", false, "descending"], ["year", "true", "ascending"], ["kind", false, "ascending"],
  ])("says %s, reversed %s, is %s, and no other column is in force", (key, reversed, said) => {
    Object.assign(state, { sortKey: key, sortReversed: reversed });
    const markup = header();
    expect(sortOf(markup, key)).toBe(said);
    expect(markup.match(/aria-sort="none"/g)).toHaveLength(2);
  });

  it("orders nothing on « Récents », which is always the last added first", () => {
    expect(header(false)).not.toContain("data-sort-column");
  });

  it("counts its header among the rows a screen reader is told of", () => {
    expect(header()).toContain('aria-rowcount="1862"');
  });
});
