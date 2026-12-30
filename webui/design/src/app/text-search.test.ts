// A title made of digits is looked for, shown and OPENED like any other.
//
// WHAT MAKES THIS NON-VACUOUS. The router's own writing puts quotes round a text that reads as a number: the screen,
// which reads the router, listed the results of « 121212 », and the tap, which reads the address, found none of them.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../lib/store-access", () => ({ store: { read: () => ({ state: { addKind: "Tout" } }) } }));

import { installSearchLookup, searchKey } from "../features/acquisition/search-queries";
import { resultAt } from "../features/acquisition/result-at";
import { parseTextSearch, writeTextSearch } from "./text-search";
import tree from "./router-tree.tsx?raw";

const TITLES = ["Scrubs", "121212", "1917", "24", "007", "1e3", "true", "null", "[REC]", "\"24\"", "L'été & l'hiver", "a+b = 100 %"];

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("a title in the address", () => {
  it.each(TITLES)("« %s » is read as it was typed, by the router and by whoever reads the address", (title) => {
    const written = writeTextSearch({ q: title, mode: undefined });
    expect(parseTextSearch(written)).toEqual({ q: title });
    expect(new URLSearchParams(written).get("q")).toBe(title);
  });

  it("is text when it was typed in the address bar", () => {
    expect(parseTextSearch("?q=1917")).toEqual({ q: "1917" });
  });

  it("writes nothing for no parameter", () => {
    expect(writeTextSearch({ q: undefined })).toBe("");
  });

  it.each(TITLES)("the results of « %s » are found again by the tap", (title) => {
    const client = new QueryClient();
    client.setQueryData(searchKey(title, undefined), {
      pages: [{ results: [{ title }], total: 1, shown: 1 }], pageParams: [0],
    });
    installSearchLookup(client);
    vi.stubGlobal("window", { location: { search: writeTextSearch({ q: title }) } });
    expect(resultAt("0")?.title).toBe(title);
  });
});

describe("the router", () => {
  it("writes and reads its addresses so", () => {
    expect(tree).toContain("parseSearch: parseTextSearch");
    expect(tree).toContain("stringifySearch: writeTextSearch");
  });
});
