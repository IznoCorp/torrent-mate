// A person's page: the one list of films and shows, what an account sees by its rights, what is folded, and what is said of what could not be checked.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
import { filterPanel } from "./list-verbs";
import { publishList } from "./list-page";
import { PersonScreen } from "./person-screen";
import { personQuery, personTitlesQuery } from "./queries";
import { aTitle } from "./title-sample";
import type { ExploreView } from "./view";

const ui = vi.hoisted(() => ({ rights: [] as string[] }));

vi.mock("../../lib/account", () => ({
  useRights: () => ({
    known: true, id: "me", forbidden: [], holds: (right: string) => ui.rights.includes(right),
    holdsAny: (rights: string[]) => rights.some((right) => ui.rights.includes(right)),
  }),
}));

const EVERY = ["library.read", "acquisition.request", "acquisition.follow"];
const PERSON = {
  id: 9, name: "Solène Marchetti", gender: "female", portrait: null, birthDate: "1971-03-02", deathDate: null,
  defaultJob: "acting", jobs: [{ job: "acting", movies: 3, shows: 1 }],
};
const TITLES = [aTitle({ tmdbId: 1, state: "held" }), aTitle({ tmdbId: 2, releaseDate: "2019-05-01" }),
  aTitle({ tmdbId: 3, state: "unknown", releaseDate: "2018-05-01" })];
const SHOWS = [aTitle({ kind: "show", tmdbId: 7, releaseDate: "2019-09-01" })];

/** The page drawn over what the server answered. */
function drawn(view: ExploreView = {}, page: Record<string, unknown> = {}): string {
  const client = new QueryClient();
  client.setQueryData(personQuery("9").queryKey, PERSON as never);
  for (const kind of ["movie", "show"] as const) {
    const items = kind === "movie" ? TITLES : SHOWS;
    client.setQueryData(personTitlesQuery({ id: "9", kind, job: "acting", section: "released" }).queryKey, {
      pageParams: [1],
      pages: [{
        kind, job: "acting", section: "released", items, page: 1, pageCount: 1, total: items.length,
        sections: { released: items.length, upcoming: 1, undated: 0, self: kind === "movie" ? 31 : 0, minor: 1 },
        kinds: { movies: 3, shows: 1 }, possessionUnknown: false, ...page,
      }],
    } as never);
    client.setQueryData(personTitlesQuery({ id: "9", kind, job: "acting", section: "upcoming" }).queryKey, {
      pageParams: [1],
      pages: [{ kind, items: [aTitle({ kind, tmdbId: kind === "movie" ? 31 : 32, upcoming: true, releaseDate: kind === "movie" ? "2031-02-01" : "2031-01-01" })], page: 1, pageCount: 1, total: 1 }],
    } as never);
    client.setQueryData(personTitlesQuery({ id: "9", kind, job: "acting", section: "undated" }).queryKey,
      { pageParams: [1], pages: [{ kind, items: [], page: 1, pageCount: 0, total: 0 }] } as never);
    const small = [aTitle({ kind, tmdbId: kind === "movie" ? 21 : 22, title: kind === "movie" ? "Petit 1" : "Petit 2",
      releaseDate: kind === "movie" ? "2020-01-01" : "2019-01-01", group: "minor" })];
    client.setQueryData(personTitlesQuery({ id: "9", kind, job: "acting", section: "minor" }).queryKey, {
      pageParams: [1],
      pages: [{
        kind, job: "acting", section: "minor", items: small, page: 1, pageCount: 1, total: 1,
        sections: { released: items.length, upcoming: 0, undated: 0, self: 0, minor: 1 }, kinds: { movies: 3, shows: 1 }, possessionUnknown: false,
      }],
    } as never);
  }
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(PersonScreen, { id: "9", view, onView: () => {}, onOpen: () => {}, follows: [] })));
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  ui.rights = EVERY;
});

describe("an account that may ask for a title", () => {
  it("sees every title, each with its panel, and the figures; nothing on the page follows anything", () => {
    const html = drawn();
    expect(html.match(/data-panel="media:movie:tmdb:\d+"/g)).toHaveLength(3);
    expect(html.match(/data-panel="media:show:tmdb:\d+"/g)).toHaveLength(1);
    // « SUIVRE » IS A TITLE'S OWN, on its sheet and its panel (operator, 2027-01-01). // french-ok: the act's own word
    expect(html).not.toContain(i18next.t("panels.follow.offerFollow"));
    expect(html).not.toMatch(/data-follow|aria-pressed="false" data-part="explore\/select/);
    expect(html).toContain("à découvrir");
    expect(html).toContain("Actrice · née en 1971");
  });

  it("sets the small parts and the appearances aside, each behind a row that says how many it holds", () => {
    const html = drawn();
    expect(html).toMatch(/data-part="explore\/aside\/own".*?>31</);
    expect(html).toMatch(/data-part="explore\/aside\/small".*?>2</);
    expect(html).not.toContain("Petit 1");
  });

  it("draws no row for what the person has none of", () => {
    expect(drawn({}, { sections: { released: 1, upcoming: 0, undated: 0, self: 0, minor: 0 } })).not.toContain("explore/aside");
  });

  it("lists the small parts alone at their own address, with the same zone, and no row under them", () => {
    const html = drawn({ part: "small" });
    expect([...html.matchAll(/data-mediasheet="(Petit \d)"/g)].map((found) => found[1])).toEqual(["Petit 1", "Petit 2"]);
    expect(html).toContain("data-explore-filter-pill");
    expect(html).toContain(i18next.t("screens.explore.aside.small.label"));
    expect(html).not.toContain("explore/aside");
  });

  it("opens what is to come from one line over the list, its count left out of the list's", () => {
    const html = drawn();
    expect(html).toMatch(/data-part="explore\/aside\/upcoming".*?À venir · 2</); // french-ok: the row's words
    expect(html.indexOf("explore/aside/upcoming")).toBeLessThan(html.indexOf("poster-window"));
    expect(html).not.toContain("aria-expanded");
    expect(html).not.toContain("media:movie:tmdb:31");
    expect(drawn({ kind: "show" })).toContain("À venir · 1<"); // french-ok: the row's words
    expect(drawn({ part: "small" })).not.toContain("explore/aside/upcoming");
  });

  it("lists what is to come alone, the soonest first, its date under each title", () => {
    const html = drawn({ part: "upcoming" });
    expect([...html.matchAll(/data-panel="media:\w+:tmdb:(\d+)"/g)].map((found) => found[1])).toEqual(["32", "31"]);
    expect(html).toContain("2031 · ");
    expect(html).toContain(i18next.t("screens.explore.sort.soonest"));
    expect(html).not.toContain("explore/aside");
  });

  it.each([{}, { kind: "show" as const }, { part: "small" as const }, { part: "upcoming" as const }])("counts nowhere a title the list does not hold: %o", (view) => {
    const posters = drawn(view).match(/data-part="tile"/g)?.length;
    expect(drawn(view)).toMatch(new RegExp(`data-explore-filter-pill=""[^>]*>[^<]*<span[^>]*>${posters}<`));
    const said = [...drawn(view).matchAll(/(\d+) (?:disponibles?|suivis?|à découvrir|non vérifiés?)(?: · |<)/g)].map((one) => Number(one[1])); // french-ok: the figures' own words
    expect(said.reduce((sum, one) => sum + one)).toBe(posters);
    for (const [only, words] of [["held", ["disponibles?"]], ["missing", ["suivis?", "à découvrir"]]] as const) { // french-ok: the figures' own words
      const figures = words.map((word) => Number(new RegExp(`(\\d+) ${word}`).exec(drawn(view))?.[1] ?? 0));
      expect(figures.reduce((sum, one) => sum + one)).toBe(drawn({ ...view, only }).match(/data-part="tile"/g)?.length ?? 0);
    }
  });

  it("draws films and shows in one list, newest first, with no tab nor row of filters", () => {
    const html = drawn();
    expect([...html.matchAll(/data-mediasheet="Les Marées (\d)"/g)].map((found) => found[1])).toEqual(["1", "7", "2", "3"]); // french-ok: the invented titles' own name
    expect(html).not.toContain('data-part="view/tabs"');
    expect(html.match(/data-part="pill\/select"/g)).toHaveLength(2);
  });

  it("counts on the filter pill what it shows, and says the filter in force", () => {
    expect(drawn()).toMatch(/aria-pressed="false"[^>]*data-explore-filter-pill=""[^>]*>Tout<span[^>]*>4</); // french-ok: the pill's words
    expect(drawn({ kind: "show" })).toMatch(/aria-pressed="true"[^>]*data-explore-filter-pill=""[^>]*>Séries<span[^>]*>1</); // french-ok: the pill's words
  });

  it("finds a title by its words, and says when none answers", () => {
    expect(drawn({ q: "marees 7" })).not.toContain("Les Marées 2");
    expect(drawn({ q: "nothing" })).toContain(i18next.t("screens.explore.notFound"));
  });

  it("draws the list as cards when asked, the poster a sheet and the rest its panel", () => {
    const html = drawn({ mode: "list" });
    expect(html).toContain('data-part="card"');
    expect(html).not.toContain('data-part="tile"');
    expect(html).toContain('data-panel="media:show:tmdb:7"');
  });
});

describe("an account that may not ask for a title", () => {
  it("sees held titles only, and no count of what is missing", () => {
    ui.rights = ["library.read"];
    publishList({ view: {}, onView: () => {}, kinds: ["movie", "show"], possession: false, whole: true });
    const html = drawn();
    expect(html).toContain("Les Marées 1");
    expect(html).not.toContain("Les Marées 2");
    expect(html).not.toContain("à découvrir");
    expect(filterPanel()?.blocs).toHaveLength(1);
  });
});

describe("what could not be read", () => {
  it("dates the list kept while the catalogue is silent", () => {
    expect(drawn({}, { keptFrom: "2026-07-28" })).toContain('data-part="explore/kept"');
    expect(drawn()).not.toContain('data-part="explore/kept"');
  });

  it("says that the library could not be read whole", () => {
    expect(drawn({}, { possessionUnknown: true })).toContain('data-part="explore/unknown"');
  });
});
