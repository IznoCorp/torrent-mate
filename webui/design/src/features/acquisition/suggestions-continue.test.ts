// Découvrir goes on to the next page by the cursor the last one gave, one page at a time, and a re-read of the deck gives
// back as far as the reader had come.
//
// WHAT MAKES THIS NON-VACUOUS. The deck pages by twenty here as the server does; the list ended at the twentieth title
// under a header counting them all, because nothing told it more was held. The requests are counted: reading the whole
// deck at once is the other failure.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

const asked: (string | null)[] = [];
let refuse = false;
const PAGE = 20;
const DECK = 45;

vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  read: async (path: string, parameters?: URLSearchParams) => {
    if (!path.endsWith("/suggestions")) return [];
    const cursor = parameters?.get("cursor") ?? null;
    asked.push(cursor);
    if (refuse) throw new Error("refused");
    const from = Number(cursor ?? 0);
    const until = Math.min(DECK, from + PAGE);
    return {
      suggestions: Array.from({ length: until - from }, (_, i) => ({ id: `movie:tmdb:${from + i}`, title: `T${from + i}` })),
      nextCursor: until < DECK ? String(until) : null,
      source: "tmdb",
      ...(cursor === null ? { totals: { movies: DECK, shows: 0 } } : {}),
    };
  },
}));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: { sugGone: new Set() } }), touch: () => undefined, write: () => undefined },
  useUiState: () => ({}),
}));

// THE NAMESPACE, not its names: the lookups are bound when the cache is installed.
const deck = await import("./queries");
const { hasMoreSuggestions, installSuggestionsLookup, loadMoreSuggestions, suggestionsQuery } = deck;

describe("the deck's pages", () => {
  let client: QueryClient;
  const held = () => deck.suggestions?.().length;

  beforeEach(async () => {
    refuse = false;
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    // THE DECK IS ASKED FOR BY AN ACCOUNT THAT MAY.
    client.setQueryData(["/api/v1/auth/me"], { id: "a", forbiddenWrites: [], role: { kind: "admin", rights: [] } });
    installSuggestionsLookup(client);
    await vi.waitFor(() => expect(held()).toBe(PAGE));
    asked.length = 0;
  });

  it("asks one page at a time, until the count the header announces", async () => {
    expect(hasMoreSuggestions()).toBe(true);
    await loadMoreSuggestions();
    expect(asked).toEqual(["20"]);
    expect(held()).toBe(40);
    await loadMoreSuggestions();
    expect(held()).toBe(DECK);
    expect(hasMoreSuggestions()).toBe(false);
    expect(client.getQueryData<{ totals?: unknown }>(suggestionsQuery.queryKey)?.totals).toEqual({ movies: DECK, shows: 0 });
  });

  it("gives back as many cards as were held when the deck is read again", async () => {
    await loadMoreSuggestions();
    await client.refetchQueries({ queryKey: suggestionsQuery.queryKey });
    expect(held()).toBe(40);
  });

  it("keeps what is held when a page is refused, and can ask it again", async () => {
    refuse = true;
    await expect(loadMoreSuggestions()).rejects.toThrow();
    expect(held()).toBe(PAGE);
    expect(hasMoreSuggestions()).toBe(true);
    refuse = false;
    await loadMoreSuggestions();
    expect(held()).toBe(40);
  });
});
