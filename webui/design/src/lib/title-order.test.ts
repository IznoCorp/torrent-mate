// A title is filed without the French article that opens it: in the order, and in the letter it stands under.
//
// WHAT MAKES THIS NON-VACUOUS. Before this the order kept the article, so « Les Affranchis » stood among the L:
// the two titles the first case orders were the other way round.
import { describe, expect, it } from "vitest";
import { compareTitles, filedTitle, titleLetter } from "./title-order";

describe("a title's place on the shelf", () => {
  it("is its first word's, never its article's", () => {
    expect(["Les Affranchis", "Dune", "L'Odyssée", "Un prophète", "Batman"].sort(compareTitles))
      .toEqual(["Les Affranchis", "Batman", "Dune", "L'Odyssée", "Un prophète"]);
  });

  it.each([
    ["Les Affranchis", "A"], ["L\u2019Été meurtrier", "E"], ["Œdipe", "O"], ["La La Land", "L"], ["The Bear", "T"],
    ["Léon", "L"], ["Unforgiven", "U"], ["22.11.63", "#"], ["Un + une", "U"], ["千と千尋", "#"],
  ])("files %s under %s", (title, letter) => {
    expect(titleLetter(title)).toBe(letter);
  });

  it("keeps a title that is nothing but an article", () => {
    expect(filedTitle("Des")).toBe("Des");
  });
});
