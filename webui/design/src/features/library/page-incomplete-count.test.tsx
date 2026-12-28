// The line over « Incomplets » counts the list the page draws under it (row 786, item j).
//
// WHAT MAKES THIS NON-VACUOUS. The page is rendered over three incomplete shows and a search that keeps none, then one:
// the line printed « 3 » both times, the lens' whole count, above a list of none and of one.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";

const ui = vi.hoisted(() => ({ q: "", libCat: "all", read: true }));
const ROWS = [
  { title: "Les Veilleurs du phare", category: "tv_shows" },
  { title: "Atelier des ombres", category: "tv_shows_animation" },
  { title: "Le Dernier Quai", category: "tv_shows_animation" },
];
const PILLS = [
  { id: "all", label: "Tout", count: 3, includes: null },
  { id: "anim", label: "Animation", count: 2, includes: ["tv_shows_animation"] },
];

vi.mock("../../lib/store-access", () => ({ useUiState: () => ({ libLens: "inc", ...ui }) }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true }) }));
vi.mock("./queries", () => ({
  useLibraryIncomplete: () => (ui.read ? { data: ROWS } : { data: undefined, isPending: true }),
  useLibraryCategories: () => ({ data: PILLS }),
}));
// THE SURFACES AROUND THE COUNT LINE are not under test; the lens' count is the answer's, as on a server.
vi.mock("./library-head", () => ({ LibraryHead: () => null, incompleteCount: (answered: number) => answered }));
vi.mock("./incomplete-lens", () => ({ IncompleteLens: () => null }));
vi.mock("../../ui/queued-acts", () => ({ QueuedActs: () => null }));
vi.mock("./library-list", () => ({ LibraryList: () => null }));
vi.mock("./library-count", () => ({ CountLine: () => null, SelectAction: () => null }));

/** The figure the count line prints. */
async function counted(): Promise<string> {
  const { LibraryPage } = await import("./page");
  const html = renderToStaticMarkup(createElement(LibraryPage));
  return /data-part="count-line\/count"[^>]*>([^<]*)</.exec(html)?.[1] ?? "";
}

describe("the count line of « Incomplets »", () => {
  it("counts every row while nothing narrows the list", async () => {
    Object.assign(ui, { q: "", libCat: "all" });
    expect(await counted()).toBe("3");
  });

  it("counts what the search keeps, down to none", async () => {
    Object.assign(ui, { q: "no such title", libCat: "all" });
    expect(await counted()).toBe("0");
    Object.assign(ui, { q: "quai", libCat: "all" });
    expect(await counted()).toBe("1");
  });

  it("counts what the category pill keeps", async () => {
    Object.assign(ui, { q: "", libCat: "anim" });
    expect(await counted()).toBe("2");
  });

  it("prints no figure before the list is read", async () => {
    Object.assign(ui, { q: "", libCat: "all", read: false });
    expect(await counted()).toBe("");
    ui.read = true;
  });
});
