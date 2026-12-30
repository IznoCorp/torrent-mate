// The filter panel counts no lens it has not read: « 0 » stood beside every category while the list was on its way, and
// for good once the read was refused.
import { expect, it, vi } from "vitest";
import "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";

const ui = vi.hoisted(() => ({ lens: "inc", q: "" }));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: { libLens: ui.lens, libCat: "all", q: ui.q, sortKey: "recent", sortReversed: false } }) },
}));

await import("./panel-filter");
const { producerFor } = await import("../../ui/panel/contract");

/** What the panel says beside its categories, over a cache that holds the categories and, once read, the lens' rows. */
function hints(isRead: boolean): (string | undefined)[] {
  const answers: Record<string, unknown> = {
    "/api/v1/library/categories": [{ id: "tv_shows", label: "Series", count: 4 }],
    ...(isRead ? { "/api/v1/library/incomplete": [], "/api/v1/library/items": { pages: [{ items: [] }] } } : {}),
  };
  const cache = { held: (key: readonly unknown[]) => answers[String(key[0])] } as unknown as PanelCache;
  return (producerFor("library-filter")?.("", cache)?.blocs ?? [])
    .flatMap((bloc) => (bloc && bloc.type === "choices" ? bloc.options.map((option) => option.hint) : []));
}

it.each(["inc", "rec"])("says no count before the lens is read, and its count once it is (%s)", (lens) => {
  ui.lens = lens;
  expect(hints(false).length).toBeGreaterThan(0);
  expect(hints(false).every((hint) => hint === undefined)).toBe(true);
  expect(hints(true).every((hint) => hint !== undefined)).toBe(true);
});

it("says no count beside a category of « Médias » under a search: its own count ignores what is searched", () => {
  Object.assign(ui, { lens: "cat", q: "silo" });
  expect(hints(true).every((hint) => hint === undefined)).toBe(true);
  ui.q = "";
  expect(hints(true).every((hint) => hint !== undefined)).toBe(true);
});
