// A marked poster: a real link to its sheet, one mark in its corner, « + » only where one may ask.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { plainClick } from "../lib/plain-click";
import { MarkedPoster, type PosterMark } from "./marked-poster";

const drawn = (over: Record<string, unknown> = {}) => renderToStaticMarkup(createElement(MarkedPoster, {
  title: "L'Heure des marées", artwork: { source: undefined, icon: "", label: "HM" }, href: "/media/tmdb/7?kind=movie",
  mark: "missing" as PosterMark, word: "", year: "2026", ...over,
}));

describe("a marked poster", () => {
  it("links to its sheet with a real address", () => {
    expect(drawn()).toContain('href="/media/tmdb/7?kind=movie"');
  });

  it("leaves a middle or a modified click to the browser", () => {
    const click = { button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false };
    expect(plainClick(click)).toBe(true);
    expect(plainClick({ ...click, button: 1 })).toBe(false);
    expect(plainClick({ ...click, metaKey: true })).toBe(false);
    expect(plainClick({ ...click, ctrlKey: true })).toBe(false);
  });

  it("offers « + » only when it is given the act", () => {
    expect(drawn()).not.toContain("marked-poster/add");
    expect(drawn({ add: { label: "Suivre", run: () => {} } })).toContain('aria-label="Suivre"');
  });

  it("draws one mark, and its word under the poster", () => {
    const html = drawn({ mark: "held", word: "chez vous" });
    expect(html.match(/data-part="marked-poster\/mark"/g)).toHaveLength(1);
    expect(html).toContain("chez vous");
    expect(drawn({ mark: "unknown" })).not.toContain("marked-poster/mark");
  });

  it("stops taking titles once the selection is full, never giving one back", () => {
    const pick = { picked: false, full: true, label: "Choisir", toggle: () => {} };
    expect(drawn({ pick })).toContain('disabled=""');
    expect(drawn({ pick: { ...pick, picked: true } })).not.toContain('disabled=""');
  });
});
