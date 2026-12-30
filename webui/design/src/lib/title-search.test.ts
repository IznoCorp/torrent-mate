// The one search of every list, held to the cases the server's library search is held to.
//
// WHAT MAKES THIS NON-VACUOUS. The cases are a file neither side owns: each names what is typed, the titles, and
// which are found in which order. A rule changed on one side alone fails there.
import { describe, expect, it } from "vitest";
import table from "../../../../contract/title-search-cases.json";
import { searched } from "./title-search";

describe("what is typed in a list's search field", () => {
  it.each(table.cases)("« $typed » finds the titles meant, the best first", ({ typed, titles, finds }) => {
    expect(searched(titles, (title) => [title], typed)).toEqual(finds);
    const decomposed = titles.map((title) => title.normalize("NFD"));
    expect(searched(decomposed, (title) => [title], typed)).toEqual(finds.map((title) => title.normalize("NFD")));
  });

  it("puts the item shown under those words before one another of its texts gives", () => {
    const shown = { title: "The Wire", other: null };
    const other = { title: "Sur écoute", other: "The Wire" }; // french-ok: a media title
    expect(searched([other, shown], (one) => [one.title, one.other], "the wire")).toEqual([shown, other]);
  });
});
