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
import { breakableMarkup } from "./breakable";
import { CardTitle } from "./card";
import { cardMarkup } from "./card-markup";
import { selectionRowMarkup } from "./rows";
import { tileMarkup } from "./tile";
import { keyValueRow, optionKind } from "./variants";

const RELEASE = "Show.Name.S01E01.1080p.WEB-FW";
const BROKEN = "Show.<wbr>Name.<wbr>S01E01.<wbr>1080p.<wbr>WEB-<wbr>FW";

// The release a cross-seed copy came from ran off a phone's edge, its last letters out of reach (preprod reading,
// 2026-12-27).
describe("the line that names a release on a sheet", () => {
  it("breaks inside a name that holds no space", () => expect(optionKind()).toContain("[overflow-wrap:anywhere]"));
});

// « Sous-titres » and « Il manque » were cut in two on half of the shows' sheets, their value being long (2026-12-30).
describe("the caption of a fact", () => {
  it("keeps its width beside a long value", () => expect(keyValueRow()).toContain("[&>span:first-child:not(:last-child)]:shrink-0"));
});

describe("a release-name card title", () => {
  it("breaks after each separator in the string card", () => {
    const markup = cardMarkup({ title: RELEASE, side: { picture: "", attributes: {} }, body: {} });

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

  it("opens no line with the colon or the mark its title sets apart, in the four places", () => {
    const title = "La Bataille : J'écris « ton nom » !"; // french-ok: a title's own punctuation
    const bound = "La Bataille\u00a0: J'écris «\u00a0ton nom\u00a0»\u00a0!"; // french-ok: the same title, bound
    expect(breakableMarkup(title)).toContain(bound);
    expect(cardMarkup({ title, side: { picture: "", attributes: {} }, body: {} })).toContain(`title="${title}">${bound}`);
    expect(renderToStaticMarkup(createElement(CardTitle, null, title)).replaceAll("&#x27;", "'")).toContain(bound);
    expect(tileMarkup({ title, subtitle: "", artwork: { source: undefined, icon: "", label: "?" } as never, attributes: {} })).toContain(bound);
  });

  it("escapes markup and keeps the text the page reads", () => {
    expect(breakableMarkup("A&B.c")).toBe("A&amp;B.<wbr>c");
  });
});
