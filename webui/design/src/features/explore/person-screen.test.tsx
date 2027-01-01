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
  defaultJob: "acting", jobs: [{ job: "acting", movies: 3, shows: 1 }], totals: { held: 1, followed: 0, missing: 2 },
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
        sections: { released: items.length, upcoming: 0, undated: 0, self: kind === "movie" ? 31 : 0, minor: 9 },
        kinds: { movies: 3, shows: 1 }, possessionUnknown: false, ...page,
      }],
    } as never);
  }
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(PersonScreen, { id: "9", view, onView: () => {}, follows: [] })));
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

  it("keeps « Dans son propre rôle » and « Petits rôles et voix » folded", () => {
    const html = drawn();
    expect(html).toContain('data-part="explore/fold/own"');
    expect(html).toContain('data-part="explore/fold/small"');
    expect(html).not.toContain('aria-expanded="true"');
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
    publishList({ view: {}, onView: () => {}, kinds: ["movie", "show"], possession: false, catalogue: false, whole: true });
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
