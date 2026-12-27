// A card's title that is a release name breaks at its separators (. - _), never inside a word, so
// an En cours card at 390 px wraps « 1080p.WEB-FW » between its parts instead of mid-token (row 421).
//
// WHAT MAKES THIS NON-VACUOUS. The title's span carries no break opportunity of its own before the
// fix: `overflow-wrap: anywhere` breaks inside the token, and a browser breaks after a hyphen only.
// Each assertion reads the `<wbr>` the title is written with, so the test fails on the markup the
// card draws, for the three places that draw a card title: the string card, the row and the element.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import base from "../styles/base.css?raw";
import { breakableMarkup } from "./breakable";
import { CardTitle } from "./card";
import { cardMarkup } from "./card-markup";
import { selectionRowMarkup } from "./rows";
import { optionKind } from "./variants";

const RELEASE = "Show.Name.S01E01.1080p.WEB-FW";
const BROKEN = "Show.<wbr>Name.<wbr>S01E01.<wbr>1080p.<wbr>WEB-<wbr>FW";

// The release a cross-seed copy came from ran off a phone's edge, its last letters out of reach (preprod reading,
// 2026-12-27).
describe("the line that names a release on a sheet", () => {
  it("breaks inside a name that holds no space", () => expect(optionKind()).toContain("[overflow-wrap:anywhere]"));

  it("and so does any other line, by the page's own rule", () => {
    expect(base).toMatch(/\n  body \{\n    overflow-wrap: break-word;/);
  });
});

describe("a release-name card title", () => {
  it("breaks after each separator in the string card", () => {
    const markup = cardMarkup({ title: RELEASE, side: { picture: "" }, body: {} });

    expect(markup).toContain(`data-part="card/title" title="${RELEASE}">${BROKEN}</span>`);
  });

  it("breaks after each separator in the selection row", () => {
    const markup = selectionRowMarkup({
      title: RELEASE,
      subtitle: "",
      artwork: { source: undefined, icon: "", label: "?" } as never,
      check: "",
      attributes: {},
    });

    expect(markup).toContain(`data-part="card/title" title="${RELEASE}">${BROKEN}</span>`);
  });

  it("breaks after each separator in the element card title", () => {
    const markup = renderToStaticMarkup(createElement(CardTitle, null, RELEASE));

    // React serialises a void element as `<wbr/>`: the same break opportunities, spelt as React writes them.
    expect(markup).toContain(BROKEN.replaceAll("<wbr>", "<wbr/>"));
  });

  it("escapes markup and keeps the text the page reads", () => {
    expect(breakableMarkup("A&B.c")).toBe("A&amp;B.<wbr>c");
  });
});
