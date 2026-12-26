// The deck card's poster address comes from the server and lands in an `src`
// attribute: it is escaped like every other value the card prints, so a quote
// or an angle bracket in it never closes the attribute nor opens a tag.
import { describe, expect, it } from "vitest";
import type { Schemas } from "../../lib/contract-schemas";
import { escapeHtml } from "../../lib/markup-text";
import i18next from "../../i18n";
import { cardRating } from "../../ui/variants/card";
import { deckCard, suggestionRow, suggestionTile } from "./discover-cards";

const HOSTILE = 'https://img.example.invalid/p.jpg" onerror="alert(1)"><script>x</script>';

/**
 * A suggestion carrying the given high-definition poster address.
 *
 * @param posterHighDefinition The address.
 * @returns The suggestion.
 */
function suggestionWith(posterHighDefinition: string): Schemas["Suggestion"] {
  return {
    title: "Silo",
    year: 2023,
    kind: "show",
    why: { code: "similar_to_owned", titles: [], count: null },
    rating: 8,
    poster: "",
    posterHighDefinition,
  } as unknown as Schemas["Suggestion"];
}

describe("deckCard's poster", () => {
  it("escapes a quote and an angle bracket in the address", () => {
    const markup = deckCard(suggestionWith(HOSTILE), 0, 0);
    expect(markup).toContain(`<img src="${escapeHtml(HOSTILE)}" alt="" loading="lazy">`);
    expect(markup).not.toContain("<script>");
    expect(markup).not.toContain('p.jpg" onerror');
  });
});

/**
 * A suggestion of that rating.
 *
 * @param rating The provider's rating, or null when none came.
 * @returns The suggestion.
 */
function rated(rating: number | null): Schemas["Suggestion"] {
  return { ...suggestionWith(""), rating } as Schemas["Suggestion"];
}

describe("a suggestion with no rating (row 940)", () => {
  it("draws no rating on the row, no badge on the tile, and no « sur TMDB » on the slide", async () => {
    await i18next.changeLanguage("fr");
    const onTmdb = i18next.t("discover.onTmdb");

    expect(suggestionRow(rated(null), 0)).not.toContain(`class="${cardRating()}"`);
    expect(suggestionTile(rated(null), 0)).not.toContain('data-part="tile/badge"');
    expect(deckCard(rated(null), 0, 0)).not.toContain(onTmdb);
    expect(deckCard(rated(null), 0, 0)).not.toContain("null");
  });

  it("draws a rating that came, on each of the three", async () => {
    await i18next.changeLanguage("fr");

    expect(suggestionRow(rated(7.5), 0)).toContain(`class="${cardRating()}">7,5<`);
    expect(suggestionTile(rated(7.5), 0)).toContain('data-part="tile/badge"');
    expect(deckCard(rated(7.5), 0, 0)).toContain(`7,5${i18next.t("discover.onTmdb")}`);
  });

  // THE PROVIDER'S AVERAGE IS A RAW FLOAT (preprod reading of 2026-12-26: « 7,788 sur TMDB »): one decimal, everywhere.
  it("rounds the provider's raw average to one decimal, on each of the three", async () => {
    await i18next.changeLanguage("fr");

    expect(suggestionRow(rated(7.788), 0)).toContain(`class="${cardRating()}">7,8<`);
    expect(suggestionTile(rated(7.788), 0)).toContain(">7,8<");
    expect(deckCard(rated(7.788), 0, 0)).toContain(`7,8${i18next.t("discover.onTmdb")}`);
    expect(deckCard(rated(7.788), 0, 0)).not.toContain("788");
  });

  // THE CARDS BEHIND SAY « THERE IS MORE » AND NOTHING ELSE (same reading): the reason line of the card behind showed
  // in the strip under the top card. The caption is the top card's alone.
  it("hides the caption of every card behind the top one", () => {
    const frame = deckCard(rated(7.5), 1, 1).match(/<article class="([^"]*)"/)?.[1] ?? "";
    expect(frame).toContain("[&:not([data-depth='0'])_.cap]:opacity-0");
    expect(deckCard(rated(7.5), 1, 1)).toContain('class="cap ');
  });
});

describe("a suggestion with a real zero rating (row 940)", () => {
  it("draws the zero on the slide: only a missing rating is hidden", async () => {
    await i18next.changeLanguage("fr");

    expect(deckCard(rated(0), 0, 0)).toContain(`0,0${i18next.t("discover.onTmdb")}`);
  });
});
