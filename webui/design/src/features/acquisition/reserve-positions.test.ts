// `sugGone` and `sugOrder` hold POSITIONS into the reserve, and a re-read of the deck moves them.
//
// WHAT MAKES THIS NON-VACUOUS. A re-read that drops a rejected card shifts every card after it by
// one: each case checks that the position held still names the SAME card, told by its id. The cache
// is a real one, so what is read is what the listener does with its events.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { accountQuery } from "../../lib/account";
import { followReserve, isReplaced, onReserveReplaced, remapPositions } from "./reserve-positions";
import i18next from "../../i18n";
import { headerSentence } from "./panel-discover-header";
import { installSuggestionsLookup, loadMoreSuggestions, suggestionsQuery } from "./queries";

const held = vi.hoisted(() => ({
  state: { sugGone: new Set<number>(), sugOrder: null as number[] | null },
}));

vi.mock("../../lib/store-access", () => ({
  store: {
    read: () => ({ state: held.state }),
    write: (patch: object) => void Object.assign(held.state, patch),
    touch: () => undefined,
  },
  useUiState: () => held.state,
}));

const page = (...ids: string[]) => ({ suggestions: ids.map((id) => ({ id })), nextCursor: null });
const spent = () => [...held.state.sugGone];

let redrawn = 0;
let client: QueryClient;

beforeEach(() => {
  held.state = { sugGone: new Set(), sugOrder: null };
  redrawn = 0;
  onReserveReplaced(() => void (redrawn += 1));
  client = new QueryClient();
});

afterEach(() => {
  client.clear();
  vi.unstubAllGlobals();
});

describe("a reserve replaced under the positions held", () => {
  it("is not replaced when it only grows at the end", () => {
    expect(isReplaced(["a", "b"], ["a", "b", "c"])).toBe(false);
    expect(isReplaced(["a", "b"], ["a", "b"])).toBe(false);
  });

  it("is replaced when a card leaves or moves", () => {
    expect(isReplaced(["a", "b", "c"], ["a", "c"])).toBe(true);
    expect(isReplaced(["a", "b"], ["b", "a"])).toBe(true);
    expect(isReplaced(["a", "b"], ["a"])).toBe(true);
  });

  it("keeps each spent position on the card it was spent on", () => {
    const moved = remapPositions(["a", "b", "c", "d"], ["b", "c", "d", "e"], new Set([0, 2]), null);
    expect([...moved.gone]).toEqual([1]);
    expect(moved.order).toBeNull();
  });

  it("keeps the order « Passer » arranged, and puts what arrived at its end", () => {
    const moved = remapPositions(["a", "b", "c"], ["b", "c", "d"], new Set(), [2, 0, 1]);
    expect(moved.order).toEqual([1, 0, 2]);
  });
});

describe("the reserve followed in the cache", () => {
  const KEY = ["/api/v1/acquisition/suggestions"];
  const read = (...ids: string[]) => client.setQueryData(KEY, page(...ids));

  beforeEach(() => followReserve(client, KEY));

  it("carries what is spent and the order onto the cards of a shorter page, then draws once", () => {
    read("a", "b", "c");
    const gone = held.state.sugGone;
    gone.add(2);
    held.state.sugOrder = [2, 0, 1];

    read("b", "c");

    expect(held.state.sugGone).toBe(gone);
    expect(spent()).toEqual([1]);
    expect(held.state.sugOrder).toEqual([1, 0]);
    expect(redrawn).toBe(1);
  });

  it("changes nothing when the reserve only grows", () => {
    read("a", "b");
    held.state.sugGone.add(1);

    read("a", "b", "c");

    expect(spent()).toEqual([1]);
    expect(redrawn).toBe(0);
  });

  it("puts a rejected card back where it stood once the reserve holds it again", () => {
    read("a", "b", "c", "d", "e");
    held.state.sugOrder = [0, 1, 2, 3, 4];
    // The first card, then the third, are rejected; the deck is read again without them.
    read("b", "c", "d", "e");
    read("b", "d", "e");
    expect(held.state.sugOrder).toEqual([0, 1, 2]);

    // Both undone: the server serves them again.
    read("a", "b", "c", "d", "e");

    expect(held.state.sugOrder).toEqual([0, 1, 2, 3, 4]);
  });

  it("puts it back on top of the pile « Passer » arranged, wherever the server serves it", () => {
    read("a", "b", "c", "d");
    held.state.sugOrder = [2, 3, 0, 1];
    read("a", "b", "d");

    read("a", "b", "c", "d");

    expect(held.state.sugOrder).toEqual([2, 3, 0, 1]);
  });

  it("carries the positions onto the page read after the query was evicted", () => {
    read("a", "b", "c");
    held.state.sugGone.add(0);

    client.removeQueries({ queryKey: KEY });
    read("b", "c");

    // « a » left the reserve: neither « b » nor « c » was ever rejected.
    expect(spent()).toEqual([]);
  });
});

describe("another account signing in on the same device", () => {
  const KEY = ["/api/v1/acquisition/suggestions"];
  const read = (...ids: string[]) => client.setQueryData(KEY, page(...ids));
  const signedIn = (id: string, name = id) => client.setQueryData(accountQuery.queryKey, { id, name });

  beforeEach(() => {
    followReserve(client, KEY);
    signedIn("account-a");
    read("a", "b", "c");
    // A rejects « a » and passes « b » to the back.
    held.state.sugGone.add(0);
    held.state.sugOrder = [0, 2, 1];
  });

  it.each(["the account first", "the deck first"])("sees every card the server gives it, %s", async (order) => {
    // The sign-out and the next landing: the cache is reset, then both are read again.
    await client.resetQueries();
    if (order === "the account first") signedIn("account-b");
    read("a", "b", "c");
    if (order === "the deck first") signedIn("account-b");

    expect(spent()).toEqual([]);
    expect(held.state.sugOrder).toBeNull();
    expect(redrawn).toBeGreaterThan(0);
  });

  it("keeps carrying the positions it writes itself", () => {
    signedIn("account-b");
    held.state.sugGone.add(2);

    read("b", "c");

    expect(spent()).toEqual([1]);
  });

  it("keeps the positions of the same account read again, even after a sign-out", async () => {
    await client.resetQueries();
    signedIn("account-a", "renamed");

    expect(spent()).toEqual([0]);
    expect(held.state.sugOrder).toEqual([0, 2, 1]);
    expect(redrawn).toBe(0);
  });
});

describe("the deck's lookup, as the boot installs it", () => {
  it("follows the reserve it publishes", () => {
    // The deck's own first read is left unanswered.
    vi.stubGlobal("fetch", () => new Promise(() => undefined));
    installSuggestionsLookup(client);
    client.setQueryData(suggestionsQuery.queryKey, page("a", "b", "c") as never);
    held.state.sugGone.add(2);

    client.setQueryData(suggestionsQuery.queryKey, page("b", "c") as never);

    expect(spent()).toEqual([1]);
  });
});

describe("the discover header across a re-read of the first page (row 939)", () => {
  const KEY = ["/api/v1/acquisition/suggestions"];
  type Kind = "movie" | "show";
  const card = (id: string, kind: Kind) => ({ id, kind });
  const said = (series: number, films: number) => {
    const say = (key: string, values: Record<string, unknown>) => i18next.t(`screens.acquisition.${key}`, values);
    return say("headerCount", { series: say("headerSeries", { count: series }), films: say("headerFilms", { count: films }) });
  };
  const header = () => headerSentence(client.getQueryData(KEY), held.state.sugGone);

  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    followReserve(client, KEY);
  });

  it("counts a rejection once: the re-read's totals leave it out, and the position held on it is forgotten", () => {
    client.setQueryData(KEY, {
      suggestions: [card("m1", "movie"), card("s1", "show"), card("m2", "movie")],
      nextCursor: null,
      totals: { movies: 10, shows: 5 },
    });
    held.state.sugGone.add(0);
    expect(header()).toBe(said(5, 9));

    // THE RE-READ the rejection's invalidation asks (`rejection-verb.ts`): the server leaves m1 out of the
    // cards and of the totals; the listener forgets the position held on it in the write's own task.
    client.setQueryData(KEY, {
      suggestions: [card("s1", "show"), card("m2", "movie")],
      nextCursor: null,
      totals: { movies: 9, shows: 5 },
    });

    expect(spent()).toEqual([]);
    expect(header()).toBe(said(5, 9));
  });

  it("keeps taking off a card passed, which the server still serves and counts", () => {
    client.setQueryData(KEY, {
      suggestions: [card("m1", "movie"), card("s1", "show"), card("m2", "movie")],
      nextCursor: null,
      totals: { movies: 10, shows: 5 },
    });
    held.state.sugGone.add(1);

    client.setQueryData(KEY, {
      suggestions: [card("m1", "movie"), card("m2", "movie"), card("s1", "show")],
      nextCursor: null,
      totals: { movies: 10, shows: 5 },
    });

    expect(spent()).toEqual([2]);
    expect(header()).toBe(said(4, 10));
  });
});

describe("the discover header across a load more (row 939)", () => {
  type Kind = "movie" | "show";
  const card = (id: string, kind: Kind) => ({ id, kind });
  const said = (series: number, films: number) => {
    const say = (key: string, values: Record<string, unknown>) => i18next.t(`screens.acquisition.${key}`, values);
    return say("headerCount", { series: say("headerSeries", { count: series }), films: say("headerFilms", { count: films }) });
  };

  it("keeps the first page's totals when a later page, which carries none, is appended", async () => {
    await i18next.changeLanguage("fr");
    // The deck's own first read is left unanswered; the first page is then published as it would have landed.
    vi.stubGlobal("fetch", () => new Promise(() => undefined));
    installSuggestionsLookup(client);
    client.setQueryData(suggestionsQuery.queryKey, {
      suggestions: [card("m1", "movie"), card("s1", "show")],
      nextCursor: "next",
      totals: { movies: 10, shows: 5 },
    } as never);
    // THE LATER PAGE CARRIES NO TOTALS: only the first page does.
    vi.stubGlobal("fetch", async () => Response.json({ suggestions: [card("m2", "movie")], nextCursor: null }));

    expect(await loadMoreSuggestions()).toBe(1);

    const page = client.getQueryData<Parameters<typeof headerSentence>[0]>(suggestionsQuery.queryKey);
    expect(page?.suggestions).toHaveLength(3);
    expect(page?.totals).toEqual({ movies: 10, shows: 5 });
    expect(headerSentence(page, new Set())).toBe(said(5, 10));
  });
});
