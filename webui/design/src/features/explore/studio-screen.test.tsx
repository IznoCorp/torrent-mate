// A studio's page and a network's: what each offers, what an account sees by its rights, and how a saga's list is ordered.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
import { studioQuery, studioTitlesQuery, type StudioOf } from "./queries";
import { sagaLists } from "./saga-screen";
import { StudioScreen } from "./studio-screen";
import { PageUnread } from "./title-list";
import { aTitle } from "./title-sample";
import type { ExploreView } from "./view";

const ui = vi.hoisted(() => ({ rights: [] as string[] }));

vi.mock("../../lib/account", () => ({
  useRights: () => ({
    known: true, id: "me", forbidden: [], holds: (right: string) => ui.rights.includes(right),
    holdsAny: (rights: string[]) => rights.some((right) => ui.rights.includes(right)),
  }),
}));

/** The page drawn over what the server answered. */
function drawn(of: StudioOf, view: ExploreView = {}, shows = 2, refused?: "undated", held = true): string {
  const client = new QueryClient();
  client.setQueryData(studioQuery("4", of).queryKey,
    { id: 4, of, name: "Grand Large", logo: null, country: "FR", headquarters: "", parent: null, movies: 3000, shows } as never);
  for (const kind of ["movie", "show"] as const) {
    client.setQueryData(studioTitlesQuery({ id: "4", of, kind, section: "released", all: false, year: null }).queryKey, {
      pageParams: [1],
      pages: [{
        kind, section: "released", all: false, year: null, page: 1, pageCount: kind === "movie" ? 2 : 1, total: kind === "movie" ? 40 : 2,
        items: kind === "movie" ? [aTitle({ tmdbId: 1, state: held ? "held" : "none" }), aTitle({ tmdbId: 2, releaseDate: "2015-01-01" })]
          : [aTitle({ kind, tmdbId: 3, releaseDate: "2018-01-01" }), aTitle({ kind, tmdbId: 4, releaseDate: "2009-01-01" })],
        complete: true, possessionUnknown: false,
      }],
    } as never);
  }
  for (const kind of ["movie", "show"] as const) {
    for (const section of ["upcoming", "undated"] as const) {
      const items = section === "undated" ? [] : [aTitle({ kind, tmdbId: kind === "movie" ? 8 : 9, upcoming: true, releaseDate: "2031-01-01" })];
      client.setQueryData(studioTitlesQuery({ id: "4", of, kind, section, all: false, year: null }).queryKey,
        { pageParams: [1], pages: [{ kind, section, items, page: 1, pageCount: items.length, total: items.length, complete: true }] } as never);
    }
  }
  if (refused) {
    const { queryKey } = studioTitlesQuery({ id: "4", of, kind: "movie", section: refused, all: false, year: null });
    // Its second page was refused: the query keeps the first beside its error.
    client.setQueryData(queryKey, { pageParams: [1], pages: [{ kind: "movie", section: refused, items: [], page: 1, pageCount: 2, total: 2 }] } as never);
    client.getQueryCache().find({ queryKey })?.setState({ status: "error", error: new Error("refused") });
  }
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(StudioScreen, { id: "4", of, view, onView: () => {}, onOpen: () => {}, follows: [] })));
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  ui.rights = ["library.read", "acquisition.request", "acquisition.follow"];
});

describe("a studio and a network", () => {
  it("a large studio draws films and shows as far as their order is known, and says there is more to read", () => {
    const html = drawn("studio");
    expect([...html.matchAll(/data-mediasheet="Les Marées (\d)"/g)].map((found) => found[1])).toEqual(["1", "3", "2"]); // french-ok: the invented titles' own name
    expect(html).toContain('data-part="explore/more"');
  });

  it("offers neither a search nor another order of what is not read whole", () => {
    expect(drawn("studio")).not.toContain("exploreq");
    expect(drawn("studio")).not.toContain("explore-sort-pill");
    expect(drawn("network", {}, 2)).not.toContain("exploreq");
  });

  it("reads on the kind filtered alone", () => {
    const html = drawn("studio", { kind: "show" });
    expect([...html.matchAll(/data-mediasheet="Les Marées (\d)"/g)].map((found) => found[1])).toEqual(["3", "4"]); // french-ok: the invented titles' own name
    expect(html).not.toContain('data-part="explore/more"');
  });

  it("sets what is to come aside: a row, its own list, and a total that leaves it out", () => {
    const html = drawn("studio");
    expect(html).toMatch(/data-part="explore\/aside\/upcoming".*?À venir · 2</); // french-ok: the row's words
    expect(html).toMatch(/data-explore-filter-pill=""[^>]*>[^<]*<span[^>]*>42</);
    const ahead = drawn("studio", { part: "upcoming" });
    expect([...ahead.matchAll(/data-panel="media:\w+:tmdb:(\d+)"/g)].map((found) => found[1])).toEqual(["8", "9"]);
    expect(ahead).toContain("exploreq");
    expect(ahead).not.toContain("explore/more");
  });

  it("says what is to come could not be read, where one part of it was refused", () => {
    const html = drawn("studio", {}, 2, "undated");
    expect(html).toContain(i18next.t("screens.explore.aheadSubject"));
    expect(html).toContain("Les Marées 1");
  });

  it("asks no year of what is to come: an undated title has none", () => {
    const ahead = drawn("studio", { part: "upcoming", year: 2019 });
    expect(ahead).not.toContain("2019");
    expect([...ahead.matchAll(/data-panel="media:\w+:tmdb:(\d+)"/g)].map((found) => found[1])).toEqual(["8", "9"]);
  });

  it("a network is called a channel, and holds shows alone", () => {
    const html = drawn("network");
    expect(html).toContain("Chaîne · FR");
    expect(html).not.toContain("media:movie:");
  });

  it("shows held titles only to an account that may not ask", () => {
    ui.rights = ["library.read"];
    const html = drawn("studio");
    expect(html).toContain("Les Marées 1");
    expect(html).not.toContain("Les Marées 2");
  });
});

describe("a saga's list", () => {
  const film = (tmdbId: number, releaseDate: string | null, upcoming = false) => ({ tmdbId, releaseDate, upcoming });

  it("reads newest first, what is to come apart and nearest first, the undated last", () => {
    const list = sagaLists([film(1, "2001-01-01"), film(2, "2019-01-01"), film(3, null), film(4, "2031-01-01", true),
      film(5, "2028-01-01", true)] as never);
    expect(list.released.map((title) => title.tmdbId)).toEqual([2, 1]);
    expect(list.ahead.map((title) => title.tmdbId)).toEqual([5, 4, 3]);
  });
});

describe("a filter that keeps nothing of what is read so far", () => {
  it("says so over the rest to read, and only then", () => {
    ui.rights = ["library.read", "acquisition.request"];
    expect(drawn("studio", { only: "held", kind: "movie" }, 2, undefined, false)).toContain("la suite peut en contenir"); // french-ok: the words drawn
    expect(drawn("studio", { only: "held", kind: "movie" })).not.toContain("la suite peut en contenir"); // french-ok: the words drawn
  });
});

describe("a page the catalogue does not know", () => {
  it("names the page, and offers no second try", () => {
    const page = (code: string) => renderToStaticMarkup(createElement(PageUnread,
      { page: "person", subject: "x", failure: { code }, onRetry: () => {} }));
    expect(page("media.not_found")).toContain("ne connaît pas cette personne"); // french-ok: the words drawn
    expect(page("media.not_found")).not.toContain("surface-error/retry");
    expect(page("provider.unavailable")).toContain("surface-error/retry");
  });
});
