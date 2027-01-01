// A person's page: what an account sees by its rights, what is folded, and what is said of what could not be checked.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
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
  defaultJob: "acting", jobs: [{ job: "acting", movies: 3, shows: 0 }],
};
const TITLES = [aTitle({ tmdbId: 1, state: "held" }), aTitle({ tmdbId: 2 }), aTitle({ tmdbId: 3, state: "unknown" })];

/** The page drawn over what the server answered. */
function drawn(view: ExploreView = {}, page: Record<string, unknown> = {}): string {
  const client = new QueryClient();
  client.setQueryData(personQuery("9").queryKey, PERSON as never);
  const released = personTitlesQuery({ id: "9", kind: "movie", job: "acting", section: "released" });
  client.setQueryData(released.queryKey, {
    pageParams: [1],
    pages: [{
      kind: "movie", job: "acting", section: "released", items: TITLES, page: 1, pageCount: 1, total: TITLES.length,
      sections: { released: 3, upcoming: 0, undated: 0, self: 31, minor: 9 }, kinds: { movies: 3, shows: 0 },
      tally: { held: 1, followed: 0, missing: 1 }, possessionUnknown: false, ...page,
    }],
  } as never);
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

  it("draws films and shows as tabs where there are both", () => {
    expect(drawn({}, { kinds: { movies: 3, shows: 2 } })).toContain('data-explore-tab="show"');
  });

  it("draws no tabs where one kind is empty", () => {
    expect(drawn()).not.toContain('data-part="view/tabs"');
  });
});

describe("an account that may not ask for a title", () => {
  it("sees held titles only, and no count of what is missing", () => {
    ui.rights = ["library.read"];
    const html = drawn();
    expect(html).toContain("Les Marées 1");
    expect(html).not.toContain("Les Marées 2");
    expect(html).not.toContain("à découvrir");
    expect(html).not.toContain("explore/filters");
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
