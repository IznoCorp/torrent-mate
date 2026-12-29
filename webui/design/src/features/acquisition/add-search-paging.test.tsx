// The « + » screen's search: asked once per pause, paged and filtered by the server, and an empty answer said.
//
// WHAT MAKES THIS NON-VACUOUS. Before: every keystroke wrote the address and so asked the providers, under a
// note saying « La recherche part à la validation »; the read was asked with no `kind`, `limit` or `offset`, so
// « 20 résultats affichés sur 238 » had no way to the 218 others and the Tout/Séries/Films switch sorted the
// twenty in the browser; a search that found nothing drew « 0 résultat affiché sur 0 trouvé » over an empty list.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { gathered, kindAsked, nextOffset, searchKey, searchParameters, SEARCH_PAGE } from "./search-queries";
import { pausedSearch, SEARCH_PAUSE_MS } from "./typed-query";
import type { SearchResults } from "./types";

const asked = {
  q: "star" as string | undefined, addKind: "Tout", mode: undefined as string | undefined, resolveTarget: null as string | null,
};

vi.mock("@tanstack/react-router", () => ({ useSearch: () => ({ q: asked.q, mode: asked.mode }) }));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => 0,
  useUiState: () => ({ addKind: asked.addKind, recent: [], resolveTarget: asked.resolveTarget }),
}));
vi.mock("./add-footer", () => ({ AddFooter: () => null }));

/** One page of a search's answer. */
function page(count: number, total: number, from = 0): SearchResults {
  const results = Array.from({ length: count }, (ignored, at) => ({
    title: `Star ${from + at}`, kind: "movie", year: 2000, overview: "", owned: false, poster: null, ids: { tmdb: from + at + 1 },
  }));
  return { total, shown: count, results } as unknown as SearchResults;
}

/** The add screen's markup over these pages of the search asked. */
async function screenOver(pages: SearchResults[] | null, unread?: string[]): Promise<string> {
  await i18next.changeLanguage("fr");
  const { AddScreen } = await import("./add-screen");
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retryOnMount: false } } });
  if (unread !== undefined) {
    client.getQueryCache().build(client, { queryKey: unread }).setState({ status: "error", error: new Error("out"), fetchFailureCount: 1 });
  }
  if (pages !== null) {
    client.setQueryData(searchKey(asked.q ?? "", kindAsked(asked.addKind)), {
      pages, pageParams: pages.map((ignored, at) => at * SEARCH_PAGE),
    });
  }
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(AddScreen)));
}

/** The text of a markup, tags gone. */
const words = (html: string): string => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/[ \n]+/g, " ");

describe("the typed search", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("is asked once, when the typing pauses, never per keystroke", () => {
    const sent: string[] = [];
    const paused = pausedSearch();
    for (const typed of ["s", "st", "sta", "star"]) {
      paused.type(typed, (value) => sent.push(value));
      vi.advanceTimersByTime(SEARCH_PAUSE_MS / 4);
    }
    expect(sent).toEqual([]);
    vi.advanceTimersByTime(SEARCH_PAUSE_MS);
    expect(sent).toEqual(["star"]);
  });

  it("is asked at once on a validation, and nothing stays owed", () => {
    const sent: string[] = [];
    const paused = pausedSearch();
    paused.type("sta", (value) => sent.push(value));
    paused.submit("star", (value) => sent.push(value));
    vi.advanceTimersByTime(SEARCH_PAUSE_MS * 2);
    expect(sent).toEqual(["star"]);
  });

  it("is dropped with the screen", () => {
    const sent: string[] = [];
    const paused = pausedSearch();
    paused.type("sta", (value) => sent.push(value));
    paused.drop();
    vi.advanceTimersByTime(SEARCH_PAUSE_MS * 2);
    expect(sent).toEqual([]);
  });
});

describe("the search read", () => {
  it("asks the server for the kind and the page", () => {
    expect(searchParameters("star", "movie", 40).toString()).toBe(`query=star&kind=movie&limit=${SEARCH_PAGE}&offset=40`);
    expect(searchParameters("star", undefined, 0).get("kind")).toBeNull();
  });

  it("maps the switch's values to the server's kinds", () => {
    expect(kindAsked("Films")).toBe("movie");
    expect(kindAsked("Séries")).toBe("show"); // french-ok: the switch's stored state VALUE
    expect(kindAsked("Tout")).toBeUndefined();
  });

  it("knows where the next page starts, and when there is none", () => {
    expect(nextOffset([page(20, 238)])).toBe(20);
    expect(nextOffset([page(20, 238), page(20, 238, 20)])).toBe(40);
    expect(nextOffset([page(20, 20)])).toBeUndefined();
    expect(nextOffset([page(20, 238), page(0, 238)])).toBeUndefined();
  });

  it("gathers its pages into one list, positions kept", () => {
    const whole = gathered([page(20, 238), page(20, 238, 20)]);
    expect(whole.results).toHaveLength(40);
    expect(whole.results[25].title).toBe("Star 25");
    expect(whole.total).toBe(238);
  });
});

describe("the add screen over a search's answer", () => {
  beforeEach(() => {
    asked.q = "star";
    asked.addKind = "Tout";
  });

  // A decision's folder is a path on the real server: the notice named the disk's folder, not the film.
  it("names the medium to identify by its title, never by its path", async () => {
    asked.mode = "identify";
    asked.resolveTarget = "/medias/staging/001-MOVIES/Winter Harbour (2021)";
    const html = await screenOver([page(1, 1)]);
    asked.mode = undefined;
    asked.resolveTarget = null;
    expect(html).not.toContain("/medias");
    // french-ok: the interpolation placeholder the sentence names
    expect(words(html)).toContain(i18next.t("screens.add.identifyTitle", { titre: "Winter Harbour" }));
  });

  // The « ajouté à votre liste » message covered the search field and the type switch (film journey of 2026-12-26).
  it("marks its search form as what a message stays below", async () => {
    const html = await screenOver([page(20, 238)]);
    expect(html).toMatch(/data-message-below=""[^>]*>.*id="addq"/s);
  });

  it("offers the next page while the providers hold more", async () => {
    const html = await screenOver([page(20, 238)]);
    expect(html).toContain('data-part="result/more"');
    expect(words(html)).toContain(i18next.t("screens.add.showMore", { count: 20 }));
  });

  it("offers nothing more once every result is drawn", async () => {
    expect(await screenOver([page(7, 7)])).not.toContain('data-part="result/more"');
  });

  it("says nothing was found, never a count of zero over an empty list", async () => {
    const html = await screenOver([page(0, 0)]);
    expect(html).toContain('data-empty="search"');
    expect(words(html)).toContain(i18next.t("screens.add.noResultTitle", { query: "star" }));
    expect(html).not.toContain('data-part="result/count"');
  });

  it("reads the answer of the kind the switch asks for", async () => {
    asked.addKind = "Films";
    const html = await screenOver([page(3, 3)]);
    expect(words(html)).toContain("Star 2");
  });

  it("says when the search leaves, as it does", async () => {
    asked.q = undefined;
    const text = words(await screenOver(null));
    expect(text).toContain(fr.screens.add.emptyBodyNoRecent);
    expect(fr.screens.add.emptyBodyNoRecent).not.toMatch(/^La recherche part à la validation/);
  });
});

// A RESULT'S CARD SAYS WHETHER IT IS FOLLOWED OR ASKED FOR ALREADY: with either read failed it said neither, as if neither were.
describe("the add screen when what is already asked for could not be read", () => {
  it.each([
    ["follows", ["/api/v1/acquisition/followed", ""]],
    ["queue", ["/api/v1/acquisition/to-handle", ""]],
  ])("says so over its results (%s)", async (_read, queryKey) => {
    asked.q = "star";
    asked.addKind = "Tout";
    expect(await screenOver([page(2, 2)])).not.toContain('data-part="surface-error"');
    const html = await screenOver([page(2, 2)], queryKey);
    expect(html).toContain('data-part="surface-error/retry"');
    expect(words(html)).toContain("Star 1");
  });
});
