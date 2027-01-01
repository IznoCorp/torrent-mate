// What Découvrir's column takes from the medium's sheet: its synopsis, its people and its trailer, drawn with the
// sheet's own components, in the sheet's order — and nothing at all of what is not known.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../i18n";
import type { Schemas } from "../lib/contract-schemas";
import { DeckSheet } from "./deck-sheet";

/**
 * The parts drawn of one sheet.
 *
 * @param sheet What the sheet carries beside its title.
 * @returns The markup.
 */
const drawn = (sheet: Record<string, unknown>) => renderToStaticMarkup(createElement(DeckSheet, {
  sheet: { title: "Silo", kind: "show", ...sheet } as unknown as Schemas["MediaSheet"],
  retry: () => undefined,
}));

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("the sheet's parts on a deck card", () => {
  it("draws the synopsis, the people, then the trailer", () => {
    const markup = drawn({
      overview: "A long story.",
      creators: ["Ann One"],
      cast: [{ name: "Bea Two", role: "Juliette" }],
      trailerVideo: { key: "abc", name: "Bande-annonce VF", language: "fr" },
    });
    const places = ["A long story.", "Ann One", "Bea Two", 'data-yt="abc"'].map((words) => markup.indexOf(words));
    expect(places).not.toContain(-1);
    expect(places).toEqual([...places].sort((left, right) => left - right));
  });

  it("marks the synopsis, whose heading a phone's card does not draw", () => {
    expect(drawn({ overview: "A long story." })).toMatch(/data-deck-synopsis[^>]*><h2/);
  });

  it("draws nothing of a sheet that says nothing more", () => {
    expect(drawn({ overview: null, creators: [], directors: [], cast: [] })).toBe("");
  });
});
