// An empty Découvrir whose source refused our key, or did not answer, never says « Aucune suggestion pour le moment »
// (row 916).
//
// Trakt refused the key at every call and the deck read as if there were nothing to propose. The note above the deck
// says it (`./source-note`); the feed's empty mark under it says nothing, rather than contradict it.
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../lib/contract-schemas";
import { installSharedQueryClient } from "../../lib/query-client";
import { recommendationSourcesQuery } from "../../lib/recommendation-sources";
import { installSuggestionsLookup, suggestionsQuery } from "./queries";

// THE PHASE AND THE VIEW are the test's to set: the redraw on landing waits for a ready deck.
const ui = vi.hoisted(() => ({ phase: "ready", sugMode: "list", sugCount: 0 }));

// THE ROWS ARE DRAWN IN A REAL BROWSER'S TEST (`tests/app_e2e/test_lists_hold_still.py`): what matters here is what is asked.
const drawRows = vi.hoisted(() => vi.fn());
vi.mock("../../lib/keyed-rows", () => ({ drawKeyedRows: drawRows, LEAVING: "gone" }));

vi.mock("../../lib/store-access", () => ({
  store: {
    read: () => ({ state: { sugGone: new Set<number>(), sugOrder: [], ...ui } }),
    write: () => undefined,
    touch: () => undefined,
  },
  useUiState: () => ({ sugGone: new Set<number>(), sugOrder: null }),
}));

// THE FEED WIRES A RESIZE LISTENER WHEN IT LOADS: it is loaded once a window exists to hold it.
vi.hoisted(() => {
  (globalThis as { window?: unknown }).window = { addEventListener: () => undefined };
});
const { nothingLeftHTML, redrawFeed, sugFoot } = await import("./discover-feed");

let client: QueryClient;

/**
 * Publishes an empty first page and the sources' outcome, as the boot's cache would hold them.
 *
 * @param outcome Trakt's last outcome.
 */
function answered(outcome: Schemas["RecommendationSource"]["outcome"]): void {
  vi.stubGlobal("fetch", () => new Promise(() => undefined));
  // THE OUTCOME LANDING DRAWS THE FEED AGAIN, into a page this environment has none of: nothing to draw into.
  vi.stubGlobal("document", { querySelector: () => null });
  installSuggestionsLookup(client);
  installSharedQueryClient(client);
  client.setQueryData(suggestionsQuery.queryKey, { suggestions: [], nextCursor: null } as never);
  client.setQueryData(recommendationSourcesQuery.queryKey, [
    { provider: "trakt", outcome, httpStatus: outcome === "refused" ? 403 : null, at: 1_786_347_600 },
  ]);
}

beforeEach(() => {
  client = new QueryClient();
});

afterEach(() => {
  ui.phase = "ready";
  ui.sugMode = "list";
  ui.sugCount = 0;
  client.clear();
  vi.unstubAllGlobals();
});

describe("an empty mark already drawn before the outcome landed", () => {
  it("is cleared, with the sample's foot, once the refusal lands", () => {
    const list = { innerHTML: "" };
    drawRows.mockImplementation((box: { innerHTML: string }, rows: { markup: string }[]) => {
      box.innerHTML = rows.map((row) => row.markup).join("");
    });
    const foot = { innerHTML: "" };
    vi.stubGlobal("fetch", () => new Promise(() => undefined));
    vi.stubGlobal("document", { querySelector: (selector: string) => (selector === "#sugitems" ? list : selector === "#sugload" ? foot : null) });
    installSuggestionsLookup(client);
    installSharedQueryClient(client);
    client.setQueryData(suggestionsQuery.queryKey, { suggestions: [], nextCursor: null } as never);
    redrawFeed();
    expect(list.innerHTML).toContain(i18next.t("discover.emptyReserve"));

    client.setQueryData(recommendationSourcesQuery.queryKey, [
      { provider: "trakt", outcome: "refused", httpStatus: 403, at: 1_786_347_600 },
    ]);

    expect(list.innerHTML).toBe("");
    expect(foot.innerHTML).toBe("");
  });
});

describe("the outcome landing on the loading face", () => {
  it("leaves the skeletons of a slide view standing", () => {
    ui.phase = "loading";
    ui.sugMode = "deck";
    const body = { innerHTML: "<div data-skeleton></div>" };
    vi.stubGlobal("fetch", () => new Promise(() => undefined));
    vi.stubGlobal("document", { querySelector: (selector: string) => (selector === "#deckpile" ? body : null) });
    installSuggestionsLookup(client);
    installSharedQueryClient(client);

    client.setQueryData(recommendationSourcesQuery.queryKey, [
      { provider: "trakt", outcome: "refused", httpStatus: 403, at: 1_786_347_600 },
    ]);

    expect(body.innerHTML).toBe("<div data-skeleton></div>");
  });
});

describe("the empty reserve of a deck whose source failed", () => {
  it.each(["refused", "unreachable"] as const)("says nothing under the note when the source %s", (outcome) => {
    answered(outcome);

    expect(nothingLeftHTML()).toBe("");
  });

  it.each(["answered", "never_asked"] as const)("keeps the plain sentence when the source %s", (outcome) => {
    answered(outcome);

    expect(nothingLeftHTML()).toContain(i18next.t("discover.emptyReserve"));
  });

  it.each(["refused", "unreachable"] as const)(
    "keeps the plain sentence when Trakt %s and a second source answered (row 924)",
    (outcome) => {
      answered(outcome);
      client.setQueryData(recommendationSourcesQuery.queryKey, [
        { provider: "trakt", outcome, httpStatus: outcome === "refused" ? 403 : null, at: 1_786_347_600 },
        { provider: "tmdb", outcome: "answered", httpStatus: null, at: 1_786_347_600 },
      ]);

      expect(nothingLeftHTML()).toContain(i18next.t("discover.emptyReserve"));
    },
  );
});

describe("the sample's foot at the end of a reserve a failed source still left", () => {
  /**
   * Draws the foot of a reserve read to its end, under a source that failed alone.
   *
   * @param cards How many cards the reserve holds, all of them drawn.
   * @returns The foot's content.
   */
  function footAfter(cards: number): string {
    const foot = { innerHTML: "" };
    // READ TO ITS END BEFORE ANYTHING LANDS: a landing draws the feed again, and a feed not at its end arms a loader.
    ui.sugCount = cards;
    vi.stubGlobal("fetch", () => new Promise(() => undefined));
    vi.stubGlobal("document", { querySelector: (selector: string) => (selector === "#sugload" ? foot : null) });
    installSuggestionsLookup(client);
    installSharedQueryClient(client);
    client.setQueryData(suggestionsQuery.queryKey, {
      suggestions: Array.from({ length: cards }, (_, i) => ({ position: i })),
      nextCursor: null,
    } as never);
    client.setQueryData(recommendationSourcesQuery.queryKey, [
      { provider: "trakt", outcome: "refused", httpStatus: 403, at: 1_786_347_600 },
    ]);
    sugFoot();
    return foot.innerHTML;
  }

  it("stands over an older deck: the cards are there, the end mark says where they stop", () => {
    expect(footAfter(2)).toContain(i18next.t("discover.endOfReserve", { loaded: 2 }));
  });

  it("is left out over an empty reserve: the note says why it is empty, and no reserve ends", () => {
    expect(footAfter(0)).toBe("");
  });
});
