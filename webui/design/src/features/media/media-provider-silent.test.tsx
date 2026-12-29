// A held medium's sheet over a provider that gave nothing: the library's facts and acts, and what is unread said so.
//
// WHAT MAKES THIS NON-VACUOUS. The real screen is rendered over a sheet carrying the refusal: drawn as answered, it said
// « le fournisseur n'en fournit pas » of a synopsis nobody could read, and nothing said the provider was down.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import "../../lib/unit-words";

const held = vi.hoisted(() => ({ sheet: {} as Record<string, unknown> }));

/** A read that has landed, as the query hooks report it. */
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ provider: "tmdb", id: "9101" }) }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => 0 }));
vi.mock("../../lib/engine-drawing", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/engine-drawing")>()),
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, holds: () => true, holdsAny: () => true }),
}));
vi.mock("./media-library-facts", () => ({ MediaLibraryFacts: () => null }));
vi.mock("../acquisition/decision-block", () => ({ DecisionBlock: () => null }));
vi.mock("../acquisition/decision-queries", () => ({ useDecisionsAwaited: () => false }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => landed(held.sheet),
  useMediaSeasons: () => landed(undefined),
  useFollowCompleteness: () => landed(undefined),
}));

/**
 * The screen of a held film whose provider gave nothing, for this reason.
 *
 * @param providerRefusal Why.
 * @returns Its markup and its text.
 */
async function screenOver(providerRefusal: string): Promise<{ html: string; text: string }> {
  held.sheet = {
    title: "Invented Film", kind: "movie", year: 2031, owned: true, ids: { tmdb: 9101 }, genres: [], cast: [],
    overview: null, director: null, creator: null, rating: null, runtime: null, status: null, trailer: null, providerRefusal,
  };
  const { MediaScreen } = await import("./media-screen");
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() },
    createElement(MediaScreen, { readFollows: () => [], followPauses: () => [], crossSeed: () => null })));
  return { html, text: html.replace(/<[^>]*>/g, "|").replace(/&#x27;/g, "'") };
}

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("a held film's sheet while its provider gives nothing", () => {
  it("keeps its title and its acts, says the provider does not answer, and offers to read again", async () => {
    const { html, text } = await screenOver("provider.unavailable");
    expect(text).toContain("Invented Film");
    expect(html).toContain("data-del=");
    expect(html).toContain("data-rescrape=");
    expect(text).toContain(fr.refusals.provider.unavailable);
    expect(html).toContain('data-part="surface-error/retry"');
    expect(text).not.toContain(fr.refusals.media.not_found);
  });

  it("says what the provider alone gives is unread, never that it gives none", async () => {
    const { text } = await screenOver("provider.key_refused");
    const said = fr.screens.media;
    expect(text).toContain(fr.refusals.provider.key_refused);
    for (const unread of [said.synopsisUnread, said.trailerUnread, said.castUnread, said.genresUnread]) expect(text).toContain(unread);
    for (const answered of [said.synopsisUnknown, said.noTrailer, said.castUnknown]) expect(text).not.toContain(answered);
  });

  it("says an identity its provider no longer knows in its own words, not that the library lost the film", async () => {
    const { html, text } = await screenOver("media.not_found");
    expect(text).toContain(fr.screens.media.providerUnknown);
    expect(text).not.toContain(fr.refusals.media.not_found);
    expect(html).toContain("data-del=");
  });
});
