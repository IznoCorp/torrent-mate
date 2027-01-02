// Découvrir's header counts what there is to discover, not the page loaded (row 939).
//
// The header read « 0 série et 20 films à découvrir » over a deck of hundreds of each: it counted the first page.
// The server serves the deck's totals by kind with its first page; the header says them, less what this reading
// rejected, and says no number when no totals came.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { producerFor } from "../../ui/panel/contract";
import { headerSentence } from "./panel-discover-header";

/**
 * A card of that kind.
 *
 * @param kind The card's kind.
 * @returns The card.
 */
function card(kind: Schemas["Suggestion"]["kind"]): Schemas["Suggestion"] {
  return { kind, why: { code: "similar_to_owned", titles: [], count: null } } as unknown as Schemas["Suggestion"];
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

vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  store: { read: () => ({ state: { sugGone: new Set<number>() } }), touch: () => undefined, write: () => undefined },
}));

describe("the discover header's panel", () => {
  it("says where the titles come from and how one leaves, not the tapped sentence alone", async () => {
    await i18next.changeLanguage("fr");
    const page = { suggestions: [card("movie")], nextCursor: null, source: "tmdb", totals: { movies: 1, shows: 0, plex: 0, seasons: 0 } };

    const drawn = producerFor("discover-header")!("", { held: () => page as never });

    expect(drawn?.blocs?.map((bloc: unknown) => (bloc as { text?: string }).text)).toEqual([
      said(0, 1),
      i18next.t("discover.about.fromSource", { provider: i18next.t("settings.labels.tmdb") }),
      i18next.t("discover.about.leaves"),
    ]);
  });
});

describe("how often the deck is rebuilt", () => {
  /**
   * The line that says where the titles come from, for a deck rebuilt so.
   *
   * @param refresh What the first page says of its schedule, if anything.
   * @returns The line, past the sentence that names the source.
   */
  async function rebuilt(refresh?: { cron: string | null }): Promise<string | undefined> {
    await i18next.changeLanguage("fr");
    const page = { suggestions: [card("movie")], nextCursor: null, source: "tmdb", ...(refresh ? { refresh } : {}) };
    const drawn = producerFor("discover-header")!("", { held: () => page as never });
    const line = (drawn?.blocs?.[1] as { text?: string } | undefined)?.text;
    return line?.replace(i18next.t("discover.about.fromSource", { provider: i18next.t("settings.labels.tmdb") }), "").replace(/\s/g, " ").trim();
  }

  it("says the schedule's own frequency, never a fixed one", async () => {
    expect(await rebuilt({ cron: "0 6 * * *" })).toBe("La liste est refaite chaque jour à 06 h 00."); // french-ok: the rendered line
    expect(await rebuilt({ cron: "30 4 * * 1" })).toMatch(/^La liste est refaite le lundi à 04 h 30\.$/); // french-ok: the rendered line
  });

  it("says nothing rebuilds it where its job is off, and nothing at all where the server does not tell", async () => {
    expect(await rebuilt({ cron: null })).toBe(i18next.t("discover.about.notRebuilt").replace(/\s/g, " "));
    expect(await rebuilt()).toBe("");
  });
});

describe("the discover header", () => {
  it("counts the deck's totals, not the page loaded", async () => {
    await i18next.changeLanguage("fr");
    const page = { suggestions: [card("movie"), card("movie")], nextCursor: "c", source: "tmdb", totals: { movies: 272, shows: 241, plex: 0, seasons: 0 } };

    expect(headerSentence(page, new Set())).toBe(said(241, 272));
  });

  it("takes off what this reading rejected, each from its own kind", async () => {
    await i18next.changeLanguage("fr");
    const page = { suggestions: [card("movie"), card("show"), card("movie")], nextCursor: "c", source: "tmdb", totals: { movies: 10, shows: 5, plex: 0, seasons: 0 } };

    expect(headerSentence(page, new Set([0, 1]))).toBe(said(4, 9));
  });

  it("never says a negative figure when a reading rejected more than the totals count", async () => {
    await i18next.changeLanguage("fr");
    const page = { suggestions: [card("movie"), card("show")], nextCursor: null, source: "tmdb", totals: { movies: 0, shows: 0, plex: 0, seasons: 0 } };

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
