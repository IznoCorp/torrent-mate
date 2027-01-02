// A removed download's card offers « search now », and so does its follow: one search, offered once.
import { describe, expect, it } from "vitest";
import { icons } from "../../lib/shell-doors";
import { cardActsFirst } from "./card-acts";

const WORDS = "Search now";
const asked = [{ label: WORDS, attributes: { "data-search-again": "The Quiet Tin Orchard" } }];
const own = (text: string) => ({ text, icone: icons.play, target: { sheetprim: "The Quiet Tin Orchard|pending" } });

describe("a panel that leads with its card's acts", () => {
  it("offers a search once, in the card's act", () => {
    const { first, others } = cardActsFirst(asked, [own(WORDS)], []);
    expect([...first, ...others].map((act) => act.text)).toEqual([WORDS]);
    expect(first[0]?.target).toHaveProperty("search-again");
  });

  it("keeps an act that says something else", () => {
    const { first } = cardActsFirst(asked, [own("Grab now")], []);
    expect(first.map((act) => act.text)).toEqual([WORDS, "Grab now"]);
  });
});
