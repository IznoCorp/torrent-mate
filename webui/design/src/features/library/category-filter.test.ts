// « Incomplets » draws what the search asks for, like the listing (B-688).
//
// WHAT MAKES THIS NON-VACUOUS. The lens drew the field and never read it: typing
// « Friends » left all twelve incomplete series on screen, and the filter pill
// went on counting them. The rows the lens shows and the figure its pill prints
// are one derivation; it is asked here with a query, a category and both.
import { describe, expect, it } from "vitest";
import { categoryCount, incompleteListed, incompleteShown } from "./category-filter";
import type { LibraryCategory } from "./types";

const ROWS = [
  { title: "Friends", category: "tv_shows" },
  { title: "Les Animaniacs", category: "tv_shows_animation" },
  { title: "Regular Show", category: "tv_shows_animation" },
];
const CATEGORY_PILL = { id: "anim", label: "Animation", count: 2, includes: ["tv_shows_animation"] } as unknown as LibraryCategory;

describe("the rows « Incomplets » shows", () => {
  it("keeps the titles the search names, the listing's way: at the start of a word, whatever the case", () => {
    expect(incompleteShown(ROWS, undefined, "FRI").map((row) => row.title)).toEqual(["Friends"]);
    expect(incompleteShown(ROWS, undefined, "show").map((row) => row.title)).toEqual(["Regular Show"]);
  });

  it("keeps every row when nothing is searched", () => {
    expect(incompleteShown(ROWS, undefined, "")).toHaveLength(3);
  });

  it("combines the search with the category", () => {
    expect(incompleteShown(ROWS, CATEGORY_PILL, "ani").map((row) => row.title)).toEqual(["Les Animaniacs"]);
    expect(incompleteShown(ROWS, CATEGORY_PILL, "show").map((row) => row.title)).toEqual(["Regular Show"]);
    expect(incompleteShown(ROWS, CATEGORY_PILL, "friends")).toEqual([]);
  });
});

// The line over the list counts the list (row 786, item j).
//
// WHAT MAKES THIS NON-VACUOUS. A search that kept nothing left « Séries incomplètes 120 » over the pill's « Tout 0 »
// and an empty list: the line printed the lens' whole count whatever the list drew.
describe("the count over « Incomplets »' list", () => {
  const WHOLE = 120;

  it("is the rows a search keeps, down to none", () => {
    expect(incompleteListed(ROWS, undefined, "no such title", WHOLE)).toBe(0);
    expect(incompleteListed(ROWS, undefined, "fri", WHOLE)).toBe(1);
  });

  it("is the rows the category pill keeps", () => {
    expect(incompleteListed(ROWS, CATEGORY_PILL, "", WHOLE)).toBe(2);
  });

  it("is the lens' own count while every row is drawn", () => {
    expect(incompleteListed(ROWS, undefined, "", WHOLE)).toBe(WHOLE);
  });
});

// « Récents » and « Médias » are the same library: 24 under one and 26 under the other was the first page counted.
describe("the category count on « Récents »", () => {
  const PAGE = [{ category: "tv_shows_animation" }];

  it("is the library's own, as on « Médias », whatever is read of it so far", () => {
    expect(categoryCount(CATEGORY_PILL, "rec", [], PAGE, "")).toBe(CATEGORY_PILL.count);
  });

  it("is the rows held under a search", () => {
    expect(categoryCount(CATEGORY_PILL, "rec", [], PAGE, "ani")).toBe(1);
  });
});
