// Découvrir's tab hands the note whether its deck is empty, and only an empty deck is told of an outage (row 916).
//
// WHAT THIS HOLDS THAT `source-note.test.tsx` CANNOT: the wiring. The note decides on the `deckEmpty` it is handed;
// only the tab can compute it from its own read. Handing it `true` always would say « Trakt n'a pas répondu » over a
// deck that still holds cards, and no test of the note alone falls. Same pattern as `surface-failure.test.tsx`.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { momentOf } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";

// WHAT EACH READ ANSWERS, per test: the deck's first page and the sources' last outcome.
const reads = vi.hoisted(() => ({
  suggestions: { suggestions: [] as unknown[], nextCursor: null, source: null as string | null } as
    { suggestions: unknown[]; nextCursor: null; source: string | null } | undefined,
  sources: [] as unknown[],
}));
vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: { queryKey: readonly unknown[] }) => ({
    isError: false,
    isPending: false,
    isFetching: false,
    isPlaceholderData: false,
    error: null,
    refetch: vi.fn(),
    data: options.queryKey[0] === "/api/v1/acquisition/recommendation-sources" ? reads.sources : reads.suggestions,
  }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));
// THE DISCOVER FEED WIRES A `resize` LISTENER when it is loaded, and this environment has no window.
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", sugMode: "list", sugGone: new Set<number>(), tmdb: true }),
  useStoreContent: () => 0,
}));

const UNREACHABLE_PART = 'data-part="discover/source-unreachable"';
const REFUSED_PART = 'data-part="discover/source-refused"';

/**
 * Renders the tab over a deck and the sources' outcome.
 *
 * @param cards How many cards the deck's first page holds.
 * @param outcome Trakt's last outcome.
 * @returns The tab's markup.
 */
async function drawn(cards: number, outcome: Schemas["RecommendationSource"]["outcome"]): Promise<string> {
  reads.suggestions = {
    suggestions: Array.from({ length: cards }, (_, i) => ({ position: i })),
    nextCursor: null,
    source: cards === 0 ? null : "trakt",
  };
  reads.sources = [{ provider: "trakt", outcome, httpStatus: outcome === "refused" ? 403 : null, at: 1_786_347_600 }];
  const { DiscoverTab } = await import("./discover-tab");
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(DiscoverTab)));
}

describe("an outage of the source, over the deck the tab reads", () => {
  it("is said over an empty deck", async () => {
    expect(await drawn(0, "unreachable")).toContain(UNREACHABLE_PART);
  });

  it("is not said over a deck that still holds cards", async () => {
    expect(await drawn(3, "unreachable")).not.toContain(UNREACHABLE_PART);
  });

  it("leaves a refusal standing over either deck: it is said whatever the deck holds", async () => {
    expect(await drawn(0, "refused")).toContain(REFUSED_PART);
    expect(await drawn(3, "refused")).toContain(REFUSED_PART);
  });
});

describe("the deck's feeder, as the tab hands it to the note (row 924)", () => {
  const AT = 1_786_347_600;

  /**
   * Renders the tab over a deck of three cards fed by `source`, Trakt refusing and TMDB answering.
   *
   * @param source The provider the read says fed the deck.
   * @returns The tab's markup, its apostrophes unescaped.
   */
  async function drawnFedBy(source: string): Promise<string> {
    reads.suggestions = { suggestions: [{ position: 0 }, { position: 1 }, { position: 2 }], nextCursor: null, source };
    reads.sources = [
      { provider: "trakt", outcome: "refused", httpStatus: 403, at: AT },
      { provider: "tmdb", outcome: "answered", httpStatus: null, at: AT },
    ];
    const { DiscoverTab } = await import("./discover-tab");
    await i18next.changeLanguage("fr");
    const html = renderToStaticMarkup(
      createElement(QueryClientProvider, { client: new QueryClient() }, createElement(DiscoverTab)),
    );
    return html.replaceAll("&#x27;", "'");
  }

  const values = () => ({ provider: "Trakt", time: momentOf(AT), others: i18next.t("settings.labels.tmdb") });

  it("says the other source fills the deck when the read says it fed it", async () => {
    const html = await drawnFedBy("tmdb");
    expect(html).toContain(i18next.t("discover.sourceRefusedOthers", values()));
  });

  it("does not when the read says the deck is the refusing source's own, though the other answered", async () => {
    const html = await drawnFedBy("trakt");
    expect(html).toContain(i18next.t("discover.sourceRefusedRestSeveral", values()));
    expect(html).not.toContain(i18next.t("discover.sourceRefusedOthers", values()));
  });
});

describe("the tab while its first page is out", () => {
  it("draws a loading sign, never a blank body", async () => {
    reads.suggestions = undefined;
    reads.sources = [];
    const { DiscoverTab } = await import("./discover-tab");
    const html = renderToStaticMarkup(
      createElement(QueryClientProvider, { client: new QueryClient() }, createElement(DiscoverTab)),
    );
    expect(html).toContain("skcard");
  });
});
