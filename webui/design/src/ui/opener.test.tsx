// What opens a sheet is a link to it wherever the medium has an address, and stays a button where it has none.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { posterArtwork } from "../lib/engine-drawing";
import { sheetLinkAttributes } from "../lib/held-identity";
import { cardMarkup } from "./card-markup";
import { Opener } from "./opener";
import { tileMarkup } from "./tile";

const HELD = sheetLinkAttributes({ tmdb: 5548, tvdb: 12 }, "movie");
const NONE = sheetLinkAttributes({ tmdb: 5548 }, null);
const tile = (attributes: Record<string, string>) => tileMarkup({ title: "A", subtitle: "", artwork: posterArtwork({}, null, "A", "movie"), attributes });
const poster = (attributes: Record<string, string>) =>
  cardMarkup({ title: "A", side: { poster: "", attributes }, body: { "data-panel": "p" }, foot: { label: "B", attributes } });

describe("what opens a sheet", () => {
  it("links to the address of the medium, its kind said", () => {
    expect(HELD).toMatchObject({ href: "/media/tvdb/12?kind=movie", "data-provider": "tvdb", "data-provider-id": "12", draggable: "false" });
    expect(tile(HELD)).toMatch(/^<a [^]*href="\/media\/tvdb\/12\?kind=movie"[^]*<\/a>$/);
    expect(poster(HELD)).toMatch(/<a class="poster[^]*<\/a>[^]*<button[^>]*data-part="card\/body"[^]*<a [^>]*data-part="card\/foot"/);
    expect(renderToStaticMarkup(createElement(Opener, HELD, "B"))).toMatch(/^<a href=/);
  });

  it("is a button for a medium whose kind nothing says", () => {
    expect(NONE).toEqual({});
    expect(tile(NONE)).toMatch(/^<button /);
    expect(poster(NONE)).not.toContain("<a ");
    expect(renderToStaticMarkup(createElement(Opener, NONE, "B"))).toMatch(/^<button /);
  });
});
