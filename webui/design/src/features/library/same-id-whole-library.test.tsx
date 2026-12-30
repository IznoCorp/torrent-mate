// The folders one identifier names twice are counted over the whole library: under a search or a category, the section
// showed a figure of what was not asked for.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import "../../i18n";

const ui = vi.hoisted(() => ({ q: "", libCat: "all", libLens: "cat" }));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ui }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true }) }));
vi.mock("./queries", () => ({
  useLibraryIncomplete: () => ({ data: [] }), useLibraryCategories: () => ({ data: [] }),
}));
vi.mock("./library-head", () => ({ LibraryHead: () => null, incompleteCount: (answered: number) => answered }));
vi.mock("./incomplete-lens", () => ({ IncompleteLens: () => null }));
vi.mock("../../ui/queued-acts", () => ({ QueuedActs: () => null }));
vi.mock("./library-list", () => ({ LibraryList: () => null }));
vi.mock("./library-count", () => ({ CountLine: () => null, SelectAction: () => null }));
vi.mock("./same-id-folders", () => ({ SameIdFolders: () => createElement("i", { id: "same" }) }));

it.each([["", "all", true], ["silo", "all", false], ["", "anim", false]])(
  "is drawn over the whole library alone (« %s », %s)", async (q, libCat, isDrawn) => {
    Object.assign(ui, { q, libCat });
    const { LibraryPage } = await import("./page");
    expect(renderToStaticMarkup(createElement(LibraryPage)).includes('id="same"')).toBe(isDrawn);
  });
