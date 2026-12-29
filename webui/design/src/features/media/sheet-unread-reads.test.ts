// A read beside the medium's own that FAILED is said unread, with the way to read it again: the sheet answered « none »
// for it, and offered the act that goes with « none ».
//
// WHAT MAKES THIS NON-VACUOUS. The real screen, its blocks and its hooks, over a cache where the read named failed as
// the query library records it: the decisions (« no identification is recorded »), the follows (« inactif », « Suivre »
// over a followed show) and the queue (« Ajouter » over a running acquisition). The control reads all of them.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const DECISIONS = ["/api/v1/decisions/"];
const QUEUE = ["/api/v1/acquisition/to-handle", ""];
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

const account = vi.hoisted(() => ({ holds: true }));
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ provider: "tmdb", id: "424242" }) }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: (select: (content: unknown) => unknown) => select({ state: {}, version: 0 }) }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }) }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, id: "alice", holds: () => account.holds, holdsAny: () => account.holds }),
}));
vi.mock("./media-hero", () => ({ MediaHero: () => null }));
vi.mock("./media-cast", () => ({ MediaCast: () => null }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => read.sheet,
}));

/** What the medium's own read answers, held for the mock. */
const read = { sheet: landed(null) };
const film = (owned: boolean) => landed({ kind: "movie", title: "The Quiet Tin Orchard", year: 2031, owned, ids: { tmdb: 424242 } });

/** The refusal of a server that fails, and the one of an account without the right. */
const DOWN = { status: 500, title: "x", detail: "x", code: "internal", params: {} };
const FORBIDDEN = { status: 403, title: "x", detail: "x", code: "right.missing", params: {} };

/** A read whose first attempt failed, as the cache holds it. */
function failed(client: QueryClient, queryKey: string[], error: unknown): void {
  client.getQueryCache().build(client, { queryKey }).setState({ status: "error", error: error as Error, fetchFailureCount: 1, fetchFailureReason: error as Error });
}

/** The sheet, drawn with one read failed. */
async function sheet(unread: "decisions" | "queue" | "follows" | null, error: unknown = DOWN): Promise<string> {
  const { MediaScreen } = await import("./media-screen");
  const client = new QueryClient({ defaultOptions: { queries: { retryOnMount: false, staleTime: Infinity } } });
  client.setQueryData(DECISIONS, { pending: [], settled: [] });
  client.setQueryData(QUEUE, { takeable: [], inFlight: [], blocked: [], arrivals: [] });
  if (unread === "decisions" || unread === "queue") {
    const key = unread === "queue" ? QUEUE : DECISIONS;
    client.removeQueries({ queryKey: key });
    failed(client, key, error);
  }
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(MediaScreen, {
    readFollows: () => [], followsUnread: unread === "follows" ? { failure: error, retry: () => undefined } : null,
    crossSeed: () => null, followPauses: () => [], kind: "movie",
  }))).replace(/&#x27;/g, "'");
}

/** What the failed reads are named by, each surface once. */
const said = (html: string) => [...html.matchAll(/data-part="surface-error".*?<b>(.*?)<\/b>/g)].map(([, lead]) => lead);
const lead = (subject: string) => i18next.t("surfaces.error.lead", { subject: i18next.t(subject) });
const retries = (html: string) => (html.match(/data-part="surface-error\/retry"/g) ?? []).length;

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  account.holds = true;
  read.sheet = film(true);
});

describe("« Identification » when the decisions could not be read", () => {
  it("says so, with the way to read them again, and never that none is recorded", async () => {
    const html = await sheet("decisions");
    expect(html).not.toContain(i18next.t("surfaces.decision.none"));
    expect(said(html)).toEqual([lead("surfaces.decision.subject")]);
    expect(retries(html)).toBe(1);
    // THE CORRECTION NEEDS NONE OF THEM, nor do the sheet's other acts.
    expect(html).toContain('data-library-correct="movie:tmdb:424242"');
    expect(html).toContain("data-del=");
  });

  // THE BUTTON'S PLACE IS KEPT while the sheet is still read: coming late, it moved the acts under the finger.
  it("keeps the place of « Corriger » until the library has said whether it holds the medium", async () => {
    read.sheet = { ...landed({ kind: "movie", title: "The Quiet Tin Orchard", ids: { tmdb: 424242 } }), isPlaceholderData: true, isFetching: true } as unknown as UseQueryResult;
    const html = await sheet("decisions");
    expect(html).toContain('data-part="decision/correct-awaited"');
    expect(html).not.toContain("data-library-correct=");
  });

  it("still says that none is recorded once they are read", async () => {
    const html = await sheet(null);
    expect(html).toContain(i18next.t("surfaces.decision.none"));
    expect(said(html)).toEqual([]);
  });

  it("says nothing to an account the decisions are not served to", async () => {
    account.holds = false;
    expect(said(await sheet("decisions", FORBIDDEN))).toEqual([]);
  });
});

describe("a film the library does not hold", () => {
  beforeEach(() => { read.sheet = film(false); });

  it("is offered once everything it depends on is read", async () => {
    const html = await sheet(null);
    expect(html).toContain("data-follow=");
    expect(html).toContain(i18next.t("states.inactive"));
  });

  it("is neither said without an acquisition nor offered again when the queue could not be read", async () => {
    const html = await sheet("queue");
    expect(html).not.toContain("data-follow=");
    expect(said(html)).toEqual([lead("screens.media.requestsSubject")]);
    expect(retries(html)).toBe(1);
    expect(html).toMatch(new RegExp(`data-line="acquisition".*?${i18next.t("screens.media.unreadFeminine")}`));
  });

  it("is neither said « inactif » nor offered when the follows could not be read", async () => {
    const html = await sheet("follows");
    expect(html).not.toContain("data-follow=");
    expect(html).not.toContain(`>${i18next.t("states.inactive")}<`);
    expect(said(html)).toEqual([lead("screens.media.followsSubject")]);
    expect(retries(html)).toBe(1);
  });
});
