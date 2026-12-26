// The category enters the address and the sort stays on the device, as the screen says (preprod reading).
//
// WHAT MAKES THIS NON-VACUOUS. The verbs are RUN as a tap runs them. The category wrote the store and never
// the address, so a reload brought another category back; the sort panel's note said « il reste sur cet
// appareil » over a choice held in memory only, and a reload returned to « Ajout récent ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";

const verbs = new Map<string, (value: string, element: { dataset: Record<string, string> }) => void>();
const state: Record<string, unknown> = { libCat: "movies", sortKey: "recent", sortReversed: false };
let addressWrites = 0;

vi.mock("../../lib/shell-doors", () => ({
  toast: { show: () => undefined },
  panel: { close: () => undefined, produce: () => undefined },
  replaceAddress: () => {
    addressWrites += 1;
    return true;
  },
  redraw: () => undefined,
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element: { dataset: Record<string, string> }) => void) =>
    void verbs.set(name, run),
}));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state }), write: (patch: Record<string, unknown>) => void Object.assign(state, patch) },
}));
vi.mock("./delete-dialog", () => ({ mediaNamedBy: () => 1, openDeleteDialog: () => undefined }));
vi.mock("../../ui/pill-select", () => ({ closeThenApply: (apply: () => void) => apply() }));

// THE DEVICE'S STORAGE AND THE PORT, as a browser holds them: the tests run without a document.
const kept = new Map<string, string>();
vi.stubGlobal("localStorage", {
  getItem: (key: string) => kept.get(key) ?? null,
  setItem: (key: string, value: string) => void kept.set(key, value),
  clear: () => kept.clear(),
});
vi.stubGlobal("document", { getElementById: () => null });

await import("./verbs");
const { rememberedSort } = await import("./sorting");

beforeEach(() => {
  addressWrites = 0;
  localStorage.clear();
  Object.assign(state, { libCat: "movies", sortKey: "recent", sortReversed: false });
});

describe("a category chosen", () => {
  it("writes the address, so a reload opens the same category", () => {
    verbs.get("cat")?.("tv", { dataset: {} });
    expect(state.libCat).toBe("tv");
    expect(addressWrites).toBe(1);
  });
});

describe("the categories an address may name", () => {
  it("are the pills' own, in their order", async () => {
    const { LENS_IDS } = await import("./lenses");
    const { LIBRARY_CATEGORIES } = await import("../../lib/addresses");
    expect(LIBRARY_CATEGORIES).toEqual(LENS_IDS);
  });
});

describe("a sort chosen", () => {
  it("is kept on this device, direction included", () => {
    verbs.get("setsort")?.("az", { dataset: { reversed: "1" } });
    expect(rememberedSort()).toEqual({ sortKey: "az", sortReversed: true });
    verbs.get("setsort")?.("missing", { dataset: {} });
    expect(rememberedSort()).toEqual({ sortKey: "missing", sortReversed: false });
  });

  it("opens on « Ajout récent » when the device keeps nothing, or a way the library no longer offers", () => {
    expect(rememberedSort()).toEqual({ sortKey: "recent", sortReversed: false });
    localStorage.setItem("library-sort", "by-colour");
    expect(rememberedSort()).toEqual({ sortKey: "recent", sortReversed: false });
  });
});
