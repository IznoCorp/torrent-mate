// A title search asks the keyboard for its first capital, and nothing more (B-694, reported by a tester).
//
// WHAT MAKES THIS NON-VACUOUS. The field once asked for a capital on every word, then for none: both were
// reported. The assertion reads the attribute the field is drawn with, on the title search and on the one
// search whose words are not a title.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { SearchField } from "./search-field";

vi.mock("../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));

/** The markup of a search field, a title search unless said otherwise. */
function field(asWords: boolean): string {
  return renderToStaticMarkup(createElement(SearchField, {
    id: "q", value: "", label: "l", placeholder: "p", clearLabel: "c", clear: {}, onSearch: () => {}, asWords,
  }));
}

describe("the keyboard a search field asks for", () => {
  it("capitalizes the first letter of a title search, and nothing else", () => {
    expect(field(false)).toMatch(/autocapitalize="sentences"/i);
  });

  it("leaves a search of words that are not a title as typed", () => {
    expect(field(true)).toMatch(/autocapitalize="off"/i);
  });
});
