// « Récents » asks its rows by date of addition, whatever « Médias » is sorted by (preprod reading, 2026-12-27).
//
// WHAT MAKES THIS NON-VACUOUS. The cache answers under one key only, the last-added-first listing: an A to Z chosen
// on « Médias » had the lens ask, and count, another one.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { producerFor, type PanelDescriptor } from "../../ui/panel/contract";

const state = vi.hoisted(() => ({ libLens: "rec", libCat: "all", q: "", sortKey: "az", sortReversed: true }));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state }) } }));

await import("./panel-filter");
const { libraryCategoriesQuery } = await import("./queries");

const asked: unknown[][] = [];
const cache = {
  held: (key: unknown[]) => {
    asked.push(key);
    return key[0] === libraryCategoriesQuery.queryKey[0] ? [] : undefined;
  },
};

/** The listing's key the panel read, its order alone: the sort and the direction. */
function orderAsked(): unknown[] {
  asked.length = 0;
  void (producerFor("library-filter")!("", cache as never) as PanelDescriptor);
  return asked.find((key) => key[0] === "/api/v1/library/items")!.slice(3);
}

describe("the « Récents » lens' order", () => {
  it("is the last added first, whatever « Médias » is sorted by", () => {
    state.libLens = "rec";
    expect(orderAsked()).toEqual(["recent", false]);
  });

  it("leaves « Médias » the order chosen there", () => {
    state.libLens = "cat";
    expect(orderAsked()).toEqual(["az", true]);
  });

  it("is what the sort panel says of it", async () => {
    await i18next.changeLanguage("fr");
    expect(i18next.t("panels.sort.note")).toContain("reste toujours rangé par date d'ajout"); // french-ok: the note, as rendered
  });
});
