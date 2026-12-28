// A title is filed without the French article that opens it: in the order, and in the letter it stands under.
//
// WHAT MAKES THIS NON-VACUOUS. Before this the order kept the article, so « Les Affranchis » stood among the L:
// the two titles the first case orders were the other way round.
import { describe, expect, it } from "vitest";
import { compareTitles, filedTitle, titleLetter } from "./title-order";

describe("a title's place on the shelf", () => {
  it("is its first word's, never its article's", () => {
    const odyssey = "L'Odyss\u00e9e";
    const prophet = "Un prophète"; // french-ok: a media title
    expect(["Les Affranchis", "Dune", odyssey, prophet, "Batman"].sort(compareTitles))
      .toEqual(["Les Affranchis", "Batman", "Dune", odyssey, prophet]);
  });

  it.each([
    ["Les Affranchis", "A"], ["L\u2019Été meurtrier", "E"], ["Œdipe", "O"], ["La La Land", "L"], ["The Bear", "T"], // french-ok: media titles, whose articles and accents are the subject
    ["Léon", "L"], ["Unforgiven", "U"], ["22.11.63", "#"], ["Un + une", "U"], ["千と千尋", "#"], // french-ok: media titles, whose articles and accents are the subject
  ])("files %s under %s", (title, letter) => {
    expect(titleLetter(title)).toBe(letter);
  });

  it("keeps a title that is nothing but an article", () => {
    expect(filedTitle("Des")).toBe("Des");
  });
});
