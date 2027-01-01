// Découvrir reads films and series together, or one kind alone (2027-01-01).
//
// A household member saw series alone and no way to ask for films. The SERVER filters, since the deck is paged: the
// read carries the kind, the header says what is shown, the pill counts it, and a filter with nothing left says so
// and how to come back.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const asked: (string | null)[] = [];
const sent: unknown[][] = [];
vi.mock("./verb-outcome", () => ({
  sendVerb: async (method: string, path: string, body: unknown) => {
    sent.push([method, path, body]);
    return { kind: "done", answer: { restarted: true } };
  },
}));
vi.mock("../../lib/shell-doors", async (original) => ({
  ...(await original<typeof import("../../lib/shell-doors")>()),
  redraw: () => undefined,
}));
const state: Record<string, unknown> = { phase: "ready", sugMode: "list", sugGone: new Set<number>(), tmdb: true };

vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
  read: async (path: string, parameters?: URLSearchParams) => {
    if (!path.endsWith("/suggestions")) return [];
    asked.push(parameters?.get("kind") ?? null);
    return { suggestions: [], nextCursor: null, source: "tmdb", totals: { movies: 3, shows: 5 } };
  },
}));
vi.mock("../../lib/store-access", () => ({
  store: {
    read: () => ({ state }), touch: () => undefined,
    write: (patch: Record<string, unknown>) => Object.assign(state, patch),
  },
  useUiState: () => state,
  useStoreContent: () => 0,
}));
// THE DISCOVER FEED WIRES A `resize` LISTENER when it is loaded, and this environment has no window.
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});

const { installSuggestionsLookup, restartReserve, suggestionsQuery } = await import("./queries");
const { headerSentence } = await import("./panel-discover-header");
const { nothingLeftHTML } = await import("./discover-feed");
const { DiscoverTab } = await import("./discover-tab");
const { turnDeck, turnShownDeck } = await import("./discover-others");

const page = { suggestions: [], nextCursor: null, source: "tmdb", totals: { movies: 3, shows: 5 } };
const say = (key: string, values: Record<string, unknown> = {}) => i18next.t(`screens.acquisition.${key}`, values);

let client: QueryClient;

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  state.sugKind = "all";
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(["/api/v1/auth/me"], { id: "a", forbiddenWrites: [], role: { kind: "admin", rights: [] } });
  installSuggestionsLookup(client);
  client.setQueryData(suggestionsQuery.queryKey, page as never);
  asked.length = 0;
  sent.length = 0;
});

describe("the read", () => {
  it.each([["all", null], ["movie", "movie"], ["show", "show"]])("asks the server for %s", async (kind, sent) => {
    state.sugKind = kind;

    await restartReserve();
    await client.fetchQuery(suggestionsQuery);

    expect(asked.at(-1)).toBe(sent);
  });
});

describe("what is said of a filtered deck", () => {
  it("counts the one kind shown", () => {
    expect(headerSentence(page as never, new Set(), "movie")).toBe(say("headerOnly", { figure: say("headerFilms", { count: 3 }) }));
    expect(headerSentence(page as never, new Set(), "show")).toBe(say("headerOnly", { figure: say("headerSeries", { count: 5 }) }));
  });

  it("says a kind with nothing left, and gives the way back to both", () => {
    state.sugKind = "movie";

    const html = nothingLeftHTML();

    expect(html).toContain(i18next.t("discover.noneOf.movie"));
    expect(html).toContain('data-discover-kind="all"');
  });

  it("offers no way back where nothing is filtered", () => {
    expect(nothingLeftHTML()).not.toContain("data-discover-kind");
  });
});

describe("the filter pill", () => {
  it.each([["all", "pillAll", 8], ["movie", "pillMovies", 3]])("says %s and how many it shows", (kind, word, count) => {
    state.sugKind = kind;

    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(DiscoverTab)));

    const pill = /<button[^>]*data-discover-filter-pill.*?<\/button>/.exec(html)![0];
    expect(pill).toContain(say(word));
    expect(pill).toContain(`>${count}</span>`);
    expect(pill).toContain(`aria-pressed="${kind !== "all"}"`);
  });
});

describe("« D'autres suggestions »", () => {
  it("stands over a deck with cards, in the three modes", () => {
    client.setQueryData(suggestionsQuery.queryKey, { ...page, suggestions: [{ id: "a" }] } as never);
    for (const mode of ["list", "poster", "deck"]) {
      state.sugMode = mode;
      const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(DiscoverTab)));
      expect(html, mode).toContain("data-discover-others");
    }
    state.sugMode = "list";
  });

  it("stands nowhere over a deck with no card: there is nothing to put behind", () => {
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(DiscoverTab)));
    expect(html).not.toContain("data-discover-others");
  });

  it("sends the cards in front of the reader, the kind read alone with them, then reads from the head", async () => {
    state.sugKind = "show";
    state.sugCount = 2;
    client.setQueryData(suggestionsQuery.queryKey, {
      ...page, suggestions: ["a", "b", "c"].map((id) => ({ id })),
    } as never);

    vi.stubGlobal("document", { getElementById: () => null });

    const said = await turnDeck();

    expect(sent).toEqual([["POST", "/api/v1/acquisition/suggestions/others", { shown: ["a", "b"], kind: "show" }]]);
    expect(said).toBe(i18next.t("discover.restarted"));
    expect(state.sugTurning).toBe(false);
  });

  it("is what a pull does over Découvrir, and nowhere else", () => {
    vi.stubGlobal("document", { querySelector: () => null });
    expect(turnShownDeck()).toBeNull();
  });
});
