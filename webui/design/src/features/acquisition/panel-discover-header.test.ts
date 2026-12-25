// Découvrir's header counts what there is to discover, not the page loaded (row 939).
//
// The header read « 0 série et 20 films à découvrir » over a deck of hundreds of each: it counted the first page.
// The server serves the deck's totals by kind with its first page; the header says them, less what this reading
// rejected, and says no number when no totals came.
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { headerSentence } from "./panel-discover-header";

/**
 * A card of that kind.
 *
 * @param kind The card's kind.
 * @returns The card.
 */
function card(kind: Schemas["Suggestion"]["kind"]): Schemas["Suggestion"] {
  return { kind } as Schemas["Suggestion"];
}

/**
 * The sentence the header should say.
 *
 * @param series How many series.
 * @param films How many films.
 * @returns The sentence.
 */
function said(series: number, films: number): string {
  const say = (key: string, values: Record<string, unknown>) => i18next.t(`screens.acquisition.${key}`, values);
  return say("headerCount", { series: say("headerSeries", { count: series }), films: say("headerFilms", { count: films }) });
}

describe("the discover header", () => {
  it("counts the deck's totals, not the page loaded", async () => {
    await i18next.changeLanguage("fr");
    const page = { suggestions: [card("movie"), card("movie")], nextCursor: "c", source: "tmdb", totals: { movies: 272, shows: 241 } };

    expect(headerSentence(page, new Set())).toBe(said(241, 272));
  });

  it("takes off what this reading rejected, each from its own kind", async () => {
    await i18next.changeLanguage("fr");
    const page = { suggestions: [card("movie"), card("show"), card("movie")], nextCursor: "c", source: "tmdb", totals: { movies: 10, shows: 5 } };

    expect(headerSentence(page, new Set([0, 1]))).toBe(said(4, 9));
  });

  it("never says a negative figure when a reading rejected more than the totals count", async () => {
    await i18next.changeLanguage("fr");
    const page = { suggestions: [card("movie"), card("show")], nextCursor: null, source: "tmdb", totals: { movies: 0, shows: 0 } };

    expect(headerSentence(page, new Set([0, 1]))).toBe(said(0, 0));
  });

  it("says no number when no totals came", async () => {
    await i18next.changeLanguage("fr");
    const page = { suggestions: [card("movie")], nextCursor: null, source: "tmdb" };

    expect(headerSentence(page, new Set())).toBe(i18next.t("screens.acquisition.headerTitle"));
  });

  it("says nothing while no page landed", () => {
    expect(headerSentence(undefined, new Set())).toBeUndefined();
  });
});
