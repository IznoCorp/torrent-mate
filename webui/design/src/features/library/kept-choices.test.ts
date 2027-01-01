// The category enters the address and the sort stays on the device, as the screen says (preprod reading).
//
// WHAT MAKES THIS NON-VACUOUS. The verbs are RUN as a tap runs them. The category wrote the store and never
// the address, so a reload brought another category back; the sort panel's note said « il reste sur cet
// appareil » over a choice held in memory only, and a reload returned to « Ajout récent ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";

const verbs = new Map<string, (value: string, element: { dataset: Record<string, string> }, reach?: boolean) => void>();
const state: Record<string, unknown> = { libCat: "movies", sortKey: "recent", sortReversed: false };
let addressWrites = 0;
const toasts: { message: string; passing?: boolean }[] = [];

vi.mock("../../lib/shell-doors", () => ({
  toast: { show: (said: { message: string; passing?: boolean }) => void toasts.push(said) },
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
vi.mock("./delete-dialog", () => ({ openDeleteDialog: () => undefined }));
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
const { publishListing } = await import("./listing-order");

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

describe("the sort and the address", () => {
  it("writes the address from the panel and from a column alike", () => {
    verbs.get("setsort")?.("missing", { dataset: {} });
    verbs.get("sort-column")?.("year", { dataset: {} });
    expect(addressWrites).toBe(2);
  });

  it("orders by a column pressed, turns it round at the next press, and starts another from its own side", () => {
    const pressed = (column: string) => {
      verbs.get("sort-column")?.(column, { dataset: {} });
      return [state.sortKey, state.sortReversed];
    };
    expect(pressed("year")).toEqual(["year", false]);
    expect(pressed("year")).toEqual(["year", true]);
    expect(pressed("az")).toEqual(["az", false]);
    expect(rememberedSort()).toEqual({ sortKey: "az", sortReversed: false });
  });
});

describe("a row's tick in the table", () => {
  const box = (ref: string) => {
    const said: Record<string, string> = {};
    return { said, dataset: { selectedRef: ref, kind: "movie" }, setAttribute: (name: string, value: string) => void (said[name] = value) };
  };

  it("opens the selection with the first and closes it with the last, the kind handed to the deletion", () => {
    const selected = new Map<string, unknown>();
    Object.assign(state, { selected, selMode: false });
    const [one, other] = [box("tmdb:5548"), box("tmdb:97020")];
    verbs.get("tick")?.("RoboCop", one);
    verbs.get("tick")?.("RoboCop", other);
    expect([state.selMode, state.selectedMedia, one.said["aria-checked"]]).toEqual([true, 2, "true"]);
    expect(selected.get("tmdb:5548")).toEqual({ title: "RoboCop", ref: { provider: "tmdb", providerId: "5548" }, kind: "movie" });
    verbs.get("tick")?.("RoboCop", one);
    expect(state.selMode).toBe(true);
    verbs.get("tick")?.("RoboCop", other);
    expect([state.selMode, state.selectedMedia, other.said["aria-checked"]]).toEqual([false, 0, "false"]);
  });
});

describe("a range of ticks", () => {
  const row = (id: number) => ({ title: `Title ${id}`, kind: "movie", ids: { tmdb: id } });
  const press = (id: number, reach: boolean) => verbs.get("tick")?.(`Title ${id}`, {
    dataset: { selectedRef: `tmdb:${id}`, kind: "movie" }, setAttribute: () => undefined,
  } as never, reach);

  it("ticks every medium from the last one touched, one hidden by the window included", () => {
    const selected = new Map<string, unknown>();
    Object.assign(state, { selected, selMode: false });
    publishListing({ count: 5, rowAt: (rank) => row(rank + 1) as never });
    press(2, false);
    press(5, true);
    expect([...selected.keys()]).toEqual(["tmdb:2", "tmdb:3", "tmdb:4", "tmdb:5"]);
    expect(state.selectedMedia).toBe(4);
  });

  it("ticks nothing more across a row not read yet, and one medium alone with no start", () => {
    const selected = new Map<string, unknown>();
    Object.assign(state, { selected, selMode: false });
    publishListing({ count: 5, rowAt: (rank) => (rank === 2 ? undefined : row(rank + 1) as never) });
    press(5, true);
    expect([...selected.keys()]).toEqual(["tmdb:5"]);
    press(1, true);
    expect([...selected.keys()]).toEqual(["tmdb:5"]);
  });
});

describe("the sentence a sort chosen is confirmed with", () => {
  // french-ok: the sentences as rendered, written out so the test cannot agree with the catalogue
  const SAID = { az: "Trié par A → Z.", reversed: "Trié par Z → A.", missing: "Trié par les plus incomplets." };

  it("writes the way as its pill does, and lower-cases only a way that is a phrase", () => {
    toasts.length = 0;
    verbs.get("setsort")?.("az", { dataset: {} });
    verbs.get("setsort")?.("az", { dataset: { reversed: "1" } });
    verbs.get("setsort")?.("missing", { dataset: {} });
    expect(toasts.map((said) => said.message)).toEqual([SAID.az, SAID.reversed, SAID.missing]);
  });

  it("is about the list it was said on: it leaves when a sheet opens over it", () => {
    toasts.length = 0;
    verbs.get("setsort")?.("az", { dataset: {} });
    expect(toasts[0].passing).toBe(true);
  });
});
