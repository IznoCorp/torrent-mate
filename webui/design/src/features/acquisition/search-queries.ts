// What the add screen asks the provider for.
//
// IT IS ITS OWN FILE because it is its own subject: the deck's reserve and the
// operator's follows answer « what should I take »; this answers « what exists
// under this name », which is a provider's question and not the queue's.
//
// THE SERVER PAGES AND FILTERS, the screen asks it to. The search read takes
// `kind`, `limit` and `offset`; asked with none of them it answered its first
// twenty of every kind, and the screen said « 20 résultats affichés sur 238 »
// with no way to the others while its Tout/Séries/Films switch sorted those
// twenty in the browser — « Films » over a first page of shows drew an empty
// list under a total of 238.
import { useInfiniteQuery, type InfiniteData, type QueryClient } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import { store } from "../../lib/store-access";
import type { SearchResults } from "./types";

/** The search read's address. */
export const SEARCH = "/api/v1/acquisition/search";

/** How many results one page asks for. */
export const SEARCH_PAGE = 20;

/** The kinds the search read can be restricted to. */
export type SearchKind = "movie" | "show";

// The switch's stored values (`state.addKind`) and the kind each asks the server for.
const KIND_ASKED: Record<string, SearchKind | undefined> = {
  Films: "movie",
  // french-ok: a state VALUE of `addKind`, written by the add screen's switch
  "Séries": "show",
};

/**
 * The kind the add screen's switch asks the server for.
 *
 * @param addKind The switch's stored value (`state.addKind`).
 * @returns `movie` or `show`; undefined for « Tout » and for a value the switch never wrote.
 */
export function kindAsked(addKind: unknown): SearchKind | undefined {
  return typeof addKind === "string" ? KIND_ASKED[addKind] : undefined;
}

/**
 * The cache key of one search: what was typed and the kind it is restricted to.
 *
 * @param query What is being searched for.
 * @param kind The kind asked, if any.
 * @returns The key.
 */
export function searchKey(query: string, kind: SearchKind | undefined): readonly unknown[] {
  return [SEARCH, query, kind ?? "all"];
}

/**
 * The parameters of one page of a search.
 *
 * @param query What is being searched for.
 * @param kind The kind asked, if any.
 * @param offset How many of the best-ranked results the page skips.
 * @returns The read's query string.
 */
export function searchParameters(query: string, kind: SearchKind | undefined, offset: number): URLSearchParams {
  const parameters = new URLSearchParams(query ? { query } : {});
  if (kind !== undefined) parameters.set("kind", kind);
  parameters.set("limit", String(SEARCH_PAGE));
  if (offset > 0) parameters.set("offset", String(offset));
  return parameters;
}

/**
 * Where the next page of a search starts.
 *
 * @param pages The pages read so far, in order.
 * @returns The offset to ask next; undefined once every result the providers hold is read, or
 *     when the last page came back empty (a total that moved must not ask forever).
 */
export function nextOffset(pages: readonly SearchResults[]): number | undefined {
  const last = pages[pages.length - 1];
  if (last === undefined || last.results.length === 0) return undefined;
  const read = pages.reduce((count, page) => count + page.results.length, 0);
  return read < last.total ? read : undefined;
}

/**
 * The pages of a search as one answer: every result read, under the last total served.
 *
 * @param pages The pages read so far, in order.
 * @returns The results in rank order, their count and the providers' total.
 */
export function gathered(pages: readonly SearchResults[] | undefined): SearchResults {
  const results = (pages ?? []).flatMap((page) => page.results);
  const last = pages?.[pages.length - 1];
  return { ...(last ?? {}), total: last?.total ?? 0, shown: results.length, results } as SearchResults;
}

/**
 * What a provider answers for one search, page after page.
 *
 * THE QUERY AND THE KIND ARE PART OF THE KEY, so typing or switching asks a
 * different question rather than overwriting the answer to the previous one.
 *
 * @param query What is being searched for.
 * @param kind The kind the search is restricted to, if any.
 * @returns The query; `data.pages` holds the pages read, `fetchNextPage` asks the next.
 */
export function useProviderSearch(query: string, kind: SearchKind | undefined) {
  return useInfiniteQuery({
    queryKey: searchKey(query, kind),
    initialPageParam: 0,
    queryFn: async ({ pageParam }) => read<SearchResults>(SEARCH, searchParameters(query, kind, pageParam)),
    getNextPageParam: (ignored, pages) => nextOffset(pages),
  });
}

/**
 * Publishes the current search results for the dying engine's « add » handler.
 *
 * It indexes into the results from a click handler that cannot await. Which
 * search is CURRENT is read off the address and the store, the same fields the
 * screen composes its own query from — two derivations of one question is what
 * §13 forbids.
 *
 * @param queryClient The cache the surface reads.
 */
export function installSearchLookup(queryClient: QueryClient): void {
  searchResults = () => {
    // THE ROUTER'S OWN `q` AND THE SWITCH'S OWN KIND, read the way the screen
    // reads them: here a second reading would have the « add » verb index into
    // a different result set from the one on screen.
    const asked = new URLSearchParams(window.location.search).get("q") ?? "";
    const kind = kindAsked(store.read().state.addKind);
    const held = queryClient.getQueryData(searchKey(asked, kind)) as InfiniteData<SearchResults> | undefined;
    return gathered(held?.pages);
  };
}

declare global {
  interface Window {
    /** What the current search turned up, read synchronously by the engine. */
    __searchResults?: () => SearchResults;
  }
}

/** What the current search turned up — filled at install. */
export let searchResults: Window["__searchResults"];
