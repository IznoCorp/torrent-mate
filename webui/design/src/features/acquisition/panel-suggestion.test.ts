// A suggestion's panel says a rating only when one came (row 940).
//
// WHAT MAKES THIS NON-VACUOUS. The server serves `null` for a suggestion no provider rated, and the panel's meta used to
// print the unknown as a value. The meta is read through the descriptor the producer builds from a cache holding the
// reserve, so a branch that hands a null to the rating sentence fails here by the words the panel says.
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { producerFor } from "../../ui/panel/contract";
import { factsLine } from "./suggestion-words";
import "./panel-suggestion";

/**
 * The suggestion's panel meta, asked the way the panel engine asks for it.
 *
 * @param rating The provider's rating, or null when none came.
 * @returns The meta line, and the facts it opens with.
 */
function metaOf(rating: number | null): { meta: unknown; facts: string } {
  const suggestion = { id: "s1", title: "Silo", year: 2023, kind: "show",
    why: { code: "similar_to_owned", titles: [], count: null }, rating } as unknown as Schemas["Suggestion"];
  const cache = { held: () => ({ suggestions: [suggestion], nextCursor: null }) } as never;
  const descriptor = producerFor("suggestion")?.("s1", cache);
  if (!descriptor) throw new Error("the suggestion panel has no descriptor");
  return { meta: descriptor.meta, facts: factsLine(suggestion) };
}

describe("the suggestion panel's meta (row 940)", () => {
  it("says no rating for a suggestion with none, and says it when one came", async () => {
    await i18next.changeLanguage("fr");

    const unrated = metaOf(null);
    expect(unrated.meta).toBe(unrated.facts);
    expect(String(unrated.meta)).not.toContain("null");

    const rated = metaOf(7.5);
    expect(rated.meta).toBe(i18next.t("panels.suggestion.metaRating", { facts: rated.facts, rating: "7,5" }));
    // THE RAW AVERAGE IS ROUNDED (preprod reading of 2026-12-26: « 7,788 »): one decimal, as the sheet writes it.
    expect(String(metaOf(7.788).meta)).toContain("7,8");
    expect(String(metaOf(7.788).meta)).not.toContain("788");
  });

  it("draws a real zero as a rating, not as a missing one", async () => {
    await i18next.changeLanguage("fr");

    const zero = metaOf(0);
    expect(zero.meta).toBe(i18next.t("panels.suggestion.metaRating", { facts: zero.facts, rating: "0,0" }));
  });
});

describe("a suggested series' panel", () => {
  it("says that following it asks for every season already out", async () => {
    await i18next.changeLanguage("fr");
    const said = (kind: string): string => {
      const suggestion = { id: "s1", title: "Silo", year: 2023, kind, ids: { tvdb: 1 }, why: { code: "similar_to_owned", titles: [], count: null }, rating: null };
      return JSON.stringify(producerFor("suggestion")?.("s1", { held: () => ({ suggestions: [suggestion], nextCursor: null }) } as never)?.blocs);
    };
    expect(said("show")).toContain(i18next.t("panels.add.unownedShow"));
    expect(said("movie")).not.toContain(i18next.t("panels.add.unownedShow"));
  });
});

describe("the panel of a title of the Plex watchlist", () => {
  it("says what already stands of it, and offers to ask for it only when something is left to ask", async () => {
    await i18next.changeLanguage("fr");
    const said = (kind: string, standing: string | null): string => {
      const suggestion = { id: "s1", title: "Silo", year: 2023, kind, ids: { tvdb: 1 }, standing,
        why: { code: "on_plex_watchlist", titles: [], count: null }, rating: null };
      const descriptor = producerFor("suggestion")?.("s1", { held: () => ({ suggestions: [suggestion], nextCursor: null }) } as never);
      return JSON.stringify(descriptor);
    };
    const add = i18next.t("panels.suggestion.addFilm");
    const follow = i18next.t("panels.suggestion.followSeries");

    expect(said("movie", null)).toContain(add);
    expect(said("movie", "held")).not.toContain(add);
    expect(said("movie", "held")).toContain(i18next.t("discover.standing.held"));
    expect(said("movie", "requested")).not.toContain(add);
    expect(said("show", "followed")).not.toContain(follow);
    // A SERIES THE LIBRARY HOLDS IS STILL FOLLOWED: its follow brings what is missing.
    expect(said("show", "held")).toContain(follow);
  });
});

describe("the panel of a show whose new season is proposed", () => {
  it("offers to take its follow up again, or later, and every other show keeps its words", async () => {
    await i18next.changeLanguage("fr");
    const said = (code: string): string[] => {
      const suggestion = { id: "s1", title: "Silo", year: 2023, kind: "show", ids: { tvdb: 1 }, rating: null,
        why: { code, titles: [], count: null, season: 4, airsOn: "2027-07-09" } };
      const descriptor = producerFor("suggestion")?.("s1", { held: () => ({ suggestions: [suggestion], nextCursor: null }) } as never);
      const blocks = (descriptor?.blocs ?? []) as ({ actions?: ({ text: string } | null)[] } | null)[];
      return blocks.flatMap((block) => block?.actions ?? []).flatMap((act) => (act ? [act.text] : []));
    };
    expect(said("new_season")).toEqual(expect.arrayContaining(["Relancer le suivi", "Plus tard", "Pas intéressé"])); // french-ok: the operator's own words
    expect(said("new_season")).not.toContain(i18next.t("discover.skip"));
    expect(said("similar_to_owned")).toEqual(expect.arrayContaining([i18next.t("panels.suggestion.followSeries"), i18next.t("discover.skip")]));
  });
});

// READ AS EACH ACCOUNT, 2027-01-02: every panel that opens on a title wears its poster, and this one alone wore none.
describe("the suggestion panel's poster", () => {
  it("is the one its card draws", () => {
    const suggestion = { id: "s1", title: "Silo", year: 2023, kind: "show", poster: "/silo.webp", rating: null,
      why: { code: "similar_to_owned", titles: [], count: null } } as unknown as Schemas["Suggestion"];
    const cache = { held: () => ({ suggestions: [suggestion], nextCursor: null }) } as never;
    expect(producerFor("suggestion")?.("s1", cache)?.poster).toEqual({ t: "Silo", k: "show", source: "/silo.webp" });
  });
});
