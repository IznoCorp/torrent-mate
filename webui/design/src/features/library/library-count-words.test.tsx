// The library's count line and empty state say what is true of a real library (journeys 2026-12-25).
//
// WHAT MAKES THIS NON-VACUOUS. The two surfaces are rendered over a listing of none, of one and of
// several, and their markup is read: the count joined its figure to a fixed plural (« 0 affichés »,
// « 1 affichés »), and the empty state said « Aucun média chargé dans … », the wording of the mocks'
// 260-title sample, over a server where nothing is « loaded ».
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const held = vi.hoisted(() => ({ items: 0, total: 12, libCat: "all", unread: false }));
const PILLS = [
  { id: "all", label: "Tout", count: 12, includes: null },
  { id: "anim", label: "Animation", count: 0, includes: ["movies_animation"] },
];

vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ q: "", libCat: held.libCat, sortKey: "", sortReversed: false }),
}));
vi.mock("./queries", () => ({
  useLibraryCategories: () => ({ data: PILLS }),
  useLibraryListing: () => held.unread ? { data: undefined } : ({
    data: { pages: [{ total: held.total, items: Array.from({ length: held.items }, (_, index) => ({ index })) }] },
  }),
}));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true }) }));
// A REAL SERVER, never the maquette's sample: the sentence about the sample is not drawn.
vi.mock("../../lib/mock-sample", () => ({ readsTheMocksSample: () => false }));

const { CountLine } = await import("./library-count");
const { EmptyLibrary } = await import("./library-empty");

// THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
const SHOWN_ONE = " affiché sur "; // french-ok: the count line's singular, as rendered
const SHOWN_MANY = " affichés sur "; // french-ok: the count line's plural, as rendered
const LOADED = "chargé"; // french-ok: the word of the mocks' sample a real library must not read
const EMPTY = "Aucun média dans « Animation »."; // french-ok: the empty state's rendered sentence, the category as its pill writes it
const COUNT_IN_CATEGORY = "0 affiché sur 0 · Animation"; // french-ok: the count line under a category, as rendered

/** The count line's text, its markup dropped. */
function countLine(): string {
  return renderToStaticMarkup(createElement(CountLine)).replace(/<[^>]+>/g, "");
}

describe("the library's count line", () => {
  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    Object.assign(held, { items: 0, total: 12, libCat: "all", unread: false });
  });

  // Empty, the line was 14 px lower, and the list went down when its figure came (dev, 2026-12-31).
  it("keeps its room before the first read, with no figure", () => {
    held.unread = true;
    expect(countLine()).toBe("\u00a0");
  });

  it.each([0, 1])("says %i in the singular", (items) => {
    held.items = items;
    expect(countLine()).toBe(`${items}${SHOWN_ONE}12`);
  });

  it("says several in the plural", () => {
    held.items = 5;
    expect(countLine()).toBe(`5${SHOWN_MANY}12`);
  });

  it("names the category as its pill writes it, never lower-cased (preprod reading)", () => {
    Object.assign(held, { items: 0, total: 0, libCat: "anim" });
    expect(countLine()).toBe(COUNT_IN_CATEGORY);
  });
});

describe("the library's empty category", () => {
  it("says no medium is in it, never that none is « loaded »", async () => {
    await i18next.changeLanguage("fr");
    Object.assign(held, { items: 0, total: 0, libCat: "anim" });

    const said = renderToStaticMarkup(createElement(EmptyLibrary)).replace(/<[^>]+>/g, "");

    expect(said).toBe(EMPTY);
    expect(said).not.toContain(LOADED);
  });
});
