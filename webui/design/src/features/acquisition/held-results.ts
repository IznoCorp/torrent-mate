// A FILM THE LIBRARY HOLDS, KEPT TRUE in the answers of the « + » screen while they stand.
//
// NOTHING REFRESHES A SEARCH BY ITSELF (`lib/live-exemptions.ts`): read again under the person, it would move the
// results they are choosing from. But a replacement asked, given up or filed changes what one result says of the
// copy held (`SearchResult.ownedCopy`), and the page kept its own list of what it had asked: given up, the film still
// read « replacement asked ». So THE ONE RESULT is read again, by its identifier, and put back where it stands.
//
// WHAT SAYS IT MOVED IS THE FOLLOWS, which events already keep live: a result that does not say what they say is read
// again. The server's answer is what is written, never what was compared.
import type { InfiniteData, QueryClient } from "@tanstack/react-query";
import { hashKey } from "@tanstack/react-query";
import { heldRights } from "../../lib/account";
import { asksReplacement } from "../../lib/film-request";
import { currentPathname } from "../../lib/navigate";
import { panel } from "../../lib/shell-doors";
import { replacesHeld } from "./add-held";
import { askById, BY_ID } from "./by-id-search";
import { followedAlready } from "./followed-already";
import { followsQuery } from "./queries";
import { SEARCH } from "./search-queries";
import type { Follow, SearchResult, SearchResults } from "./types";

/** The screen that draws these results. */
const ADD_SCREEN = "/add";

/**
 * The TMDB id a film result carries: a film's identity is TMDB's.
 *
 * @param result A search result.
 * @returns The id, or undefined when the result carries none a request can send.
 */
export function filmId(result: SearchResult): number | undefined {
  const id = Number((result.ids as Record<string, unknown> | null | undefined)?.tmdb);
  return result.kind === "movie" && Number.isInteger(id) && id > 0 ? id : undefined;
}

/** Every held film of the answers kept, whichever search found it. */
function heldFilms(client: QueryClient): SearchResult[] {
  const typed = client.getQueriesData<InfiniteData<SearchResults>>({ queryKey: [SEARCH] })
    .flatMap(([, answer]) => answer?.pages.flatMap((page) => page.results) ?? []);
  const named = client.getQueriesData<readonly SearchResult[]>({ queryKey: [BY_ID] }).flatMap(([, answer]) => answer ?? []);
  return [...typed, ...named].filter((one) => replacesHeld(one) && one.ownedCopy !== undefined);
}

/**
 * Writes what the server says of the copy held of one film, in every answer that holds it, each result in its place.
 *
 * @param client The cache.
 * @param id The film's TMDB id.
 * @param said What the server says of it.
 */
export function patchHeld(
  client: QueryClient, id: number, said: (result: SearchResult) => Pick<SearchResult, "owned" | "ownedCopy">,
): void {
  const put = (one: SearchResult) => (filmId(one) === id ? { ...one, ...said(one) } : one);
  client.setQueriesData<InfiniteData<SearchResults>>({ queryKey: [SEARCH] }, (answer) => answer && {
    ...answer, pages: answer.pages.map((page) => ({ ...page, results: page.results.map(put) })),
  });
  client.setQueriesData<readonly SearchResult[]>({ queryKey: [BY_ID] }, (answer) => answer?.map(put));
  // THE RESULT'S PANEL IS DRAWN ONCE from the cache, where the page draws itself again.
  if (currentPathname() === ADD_SCREEN) panel?.redraw();
}

/**
 * Keeps the held films of the search answers on what the server says of them, from the start of the page.
 *
 * @param client The cache.
 */
export function followHeldResults(client: QueryClient): void {
  // ONE READ OF A FILM AT A TIME, and one more when the follows moved meanwhile: it may have been answered before.
  const reading = new Map<number, { again: boolean }>();
  const readAgain = async (id: number): Promise<void> => {
    const under = reading.get(id);
    if (under !== undefined) return void (under.again = true);
    const mine = { again: false };
    reading.set(id, mine);
    try {
      const film = (await askById({ provider: "TMDB", id: String(id) })).find((one) => filmId(one) === id);
      if (film !== undefined) patchHeld(client, id, () => ({ owned: film.owned, ownedCopy: film.ownedCopy }));
    } catch {
      // It keeps what it said: the next move of the follows asks again, and an act over it is answered by the server.
    } finally {
      reading.delete(id);
    }
    if (mine.again) compare();
  };
  const compare = (): void => {
    const follows = client.getQueryData<Follow[]>(followsQuery().queryKey);
    const rights = heldRights();
    if (follows === undefined || !rights.known) return;
    const moved = heldFilms(client).filter((one) =>
      asksReplacement(followedAlready(follows, one), rights, one.ownedCopy?.quality) !== one.ownedCopy?.replacing);
    for (const id of new Set(moved.map(filmId))) if (id !== undefined) void readAgain(id);
  };
  client.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.action.type !== "success") return;
    if (event.query.queryHash === hashKey(followsQuery().queryKey)) compare();
  });
}
