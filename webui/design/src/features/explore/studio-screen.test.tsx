// A studio's page and a network's: what each offers, what an account sees by its rights, and how a saga's list is ordered.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
import { followRulesQuery } from "../../lib/follow-rules";
import { studioQuery, studioTitlesQuery, type StudioOf } from "./queries";
import { sagaTitles } from "./saga-screen";
import { StudioScreen } from "./studio-screen";
import { aTitle } from "./title-sample";

const ui = vi.hoisted(() => ({ rights: [] as string[] }));

vi.mock("../../lib/account", () => ({
  useRights: () => ({
    known: true, id: "me", forbidden: [], holds: (right: string) => ui.rights.includes(right),
    holdsAny: (rights: string[]) => rights.some((right) => ui.rights.includes(right)),
  }),
}));

/** The page drawn over what the server answered. */
function drawn(of: StudioOf): string {
  const client = new QueryClient();
  client.setQueryData(studioQuery("4", of).queryKey,
    { id: 4, of, name: "Grand Large", logo: null, country: "FR", headquarters: "", parent: null, movies: 3, shows: 2 } as never);
  client.setQueryData(followRulesQuery.queryKey, []);
  const kind = of === "network" ? "show" : "movie";
  const released = studioTitlesQuery({ id: "4", of, kind, section: "released", all: false, year: null });
  client.setQueryData(released.queryKey, {
    pageParams: [1],
    pages: [{ kind, section: "released", all: false, year: null, items: [aTitle({ kind, tmdbId: 1, state: "held" }),
      aTitle({ kind, tmdbId: 2 })], page: 1, pageCount: 2, total: 40, complete: true, possessionUnknown: false }],
  } as never);
  const ports = { follow: () => Promise.resolve("added" as const), unfollow: () => Promise.resolve(), mayUnfollow: true };
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(StudioScreen, { id: "4", of, view: {}, onView: () => {}, follows: [], ports })));
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  ui.rights = ["library.read", "acquisition.request", "acquisition.follow"];
});

describe("a studio and a network", () => {
  it("a studio offers its tabs and its rule, and says there is more to read", () => {
    const html = drawn("studio");
    expect(html).toContain('data-explore-tab="show"');
    expect(html).toContain('data-part="explore/rule-follow"');
    expect(html).toContain('data-part="explore/more"');
  });

  it("a network is called a channel, with neither tabs nor rule", () => {
    const html = drawn("network");
    expect(html).toContain("Chaîne · FR");
    expect(html).not.toContain('data-part="view/tabs"');
    expect(html).not.toContain("explore/rule-follow");
  });

  it("shows held titles only to an account that may not ask", () => {
    ui.rights = ["library.read"];
    const html = drawn("studio");
    expect(html).toContain("Les Marées 1");
    expect(html).not.toContain("Les Marées 2");
    expect(html).not.toContain("explore/filters");
  });
});

describe("a saga's list", () => {
  const match = (tmdb: number, releaseDate: string | null, state = "available") => ({
    kind: "movie", ids: { tmdb }, title: `T${tmdb}`, year: null, releaseDate, poster: null, state, estimatedBytes: null,
  });

  it("reads newest first, what is to come apart and nearest first, the undated last", () => {
    const list = sagaTitles([match(1, "2001-01-01"), match(2, "2019-01-01"), match(3, null), match(4, "2031-01-01"),
      match(5, "2028-01-01")] as never, "2027-01-01");
    expect(list.released.map((title) => title.tmdbId)).toEqual([2, 1]);
    expect(list.ahead.map((title) => title.tmdbId)).toEqual([5, 4, 3]);
  });
});
