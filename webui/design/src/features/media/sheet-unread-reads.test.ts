// A read beside the medium's own that FAILED is said unread, with the way to read it again: the sheet answered « none »
// for it, and offered the act that goes with « none ».
//
// WHAT MAKES THIS NON-VACUOUS. The real screen, its blocks and its hooks, over a cache where the read named failed as
// the query library records it: the decisions (« no identification is recorded »), the follows (« inactif », « Suivre »
// over a followed show) and the queue (« Ajouter » over a running acquisition). The control reads all of them. Each is
// drawn as it failed, then as it is READ AGAIN: the library then drops the error, and « none » came back at the tap on
// « Réessayer ». The follows go through the ROUTE, which is what hands them to the screen.
import { createElement, type ComponentType } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { queuedActsQuery } from "../../lib/queued-acts";

const DECISIONS = ["/api/v1/decisions/"];
const QUEUE = ["/api/v1/acquisition/to-handle", ""];
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

const account = vi.hoisted(() => ({ holds: (() => true) as (right: string) => boolean }));
vi.mock("@tanstack/react-router", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-router")>()),
  useParams: () => ({ provider: "tmdb", id: "424242" }),
}));
// THE ROUTE'S PARENT MOUNTS EVERY PAGE: the sheet needs none of them.
vi.mock("../../app/root-route", async () => ({ rootRoute: (await import("@tanstack/react-router")).createRootRoute() }));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: (select: (content: unknown) => unknown) => select({ state: {}, version: 0 }),
  useUiState: () => ({ scen: "" }),
}));
// The route is held to the library's right; what is drawn here is its screen.
vi.mock("../../app/screen-gate", () => ({ gatedScreen: (_page: unknown, Screen: unknown) => Screen }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }) }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, id: "alice", holds: account.holds, holdsAny: (rights: string[]) => rights.some(account.holds) }),
}));
// THE FOLLOWS' OWN DOOR reads the client of the application, which no test starts.
vi.mock("../acquisition/queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../acquisition/queries")>()),
  followActions: { all: () => read.follows },
}));
vi.mock("./media-hero", () => ({ MediaHero: () => null }));
vi.mock("./media-cast", () => ({ MediaCast: () => null }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => read.sheet,
  useMediaSeasons: () => read.seasons,
}));

/** What the medium's own read answers, held for the mock. */
const read = { sheet: landed(null), seasons: landed(undefined), follows: [] as unknown[] };
const film = (owned: boolean) => landed({ kind: "movie", title: "The Quiet Tin Orchard", year: 2031, owned, ids: { tmdb: 424242 } });

/** A show with one season: its second episode is not held, and its third not aired. */
const show = (owned: boolean) => landed({
  kind: "show", title: "The Quiet Tin Orchard", year: 2031, owned, ids: { tmdb: 424242 }, episodes: {},
  seasons: [{ number: 1, episodes: 2, airDate: "2020-01-01" }],
});
const SEASONS = landed({
  seasons: [{ number: 1 }], aired: { "1": 2 }, owned: { "1": [1] }, heldAired: { "1": 1 }, missing: { "1": [2] },
});

/** The refusal of a server that fails, and the one of an account without the right. */
const DOWN = { status: 500, title: "x", detail: "x", code: "internal", params: {} };
const FORBIDDEN = { status: 403, title: "x", detail: "x", code: "right.missing", params: {} };

/** The keys of the reads beside the sheet's own. */
const KEYS = {
  decisions: DECISIONS, queue: QUEUE, follows: ["/api/v1/acquisition/followed", ""], downloads: ["/api/v1/acquisition/downloads"],
  acts: queuedActsQuery.queryKey,
};
type Beside = keyof typeof KEYS;

/** The two ways a read that failed is met: as it failed, and as it is asked again. */
const WAYS = ["failed", "again"] as const;
type Way = (typeof WAYS)[number];

/** A read whose first attempt failed, as the cache holds it: until it is asked again, then until that answers. */
function failed(client: QueryClient, queryKey: string[], error: unknown, way: Way): void {
  client.removeQueries({ queryKey });
  client.getQueryCache().build(client, { queryKey }).setState(way === "again"
    ? { status: "pending", error: null, errorUpdateCount: 1, fetchStatus: "fetching" }
    : { status: "error", error: error as Error, errorUpdateCount: 1, fetchFailureCount: 1, fetchFailureReason: error as Error });
}

/** The sheet, drawn by its route with some reads failed. */
async function sheet(unread: Beside | Beside[] | null, error: unknown = DOWN, way: Way = "failed"): Promise<string> {
  const { mediaRoute } = await import("../../routes/media-sheet");
  vi.spyOn(mediaRoute, "useSearch").mockReturnValue({} as never);
  const client = new QueryClient({ defaultOptions: { queries: { retryOnMount: false, staleTime: Infinity } } });
  client.setQueryData(DECISIONS, { pending: [], settled: [] });
  client.setQueryData(QUEUE, { takeable: [], inFlight: [], blocked: [], arrivals: [] });
  client.setQueryData(KEYS.follows, read.follows);
  client.setQueryData(KEYS.downloads, { downloads: [] });
  client.setQueryData(KEYS.acts, { acts: [] });
  for (const one of unread === null ? [] : [unread].flat()) failed(client, KEYS[one], error, way);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(mediaRoute.options.component as ComponentType))).replace(/&#x27;/g, "'");
}

/** What the failed reads are named by, each surface once. */
const said = (html: string) => [...html.matchAll(/data-part="surface-error".*?<b>(.*?)<\/b>/g)].map(([, lead]) => lead);
const lead = (subject: string) => i18next.t("surfaces.error.lead", { subject: i18next.t(subject) });
const retries = (html: string) => (html.match(/data-part="surface-error\/retry"/g) ?? []).length;

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  account.holds = () => true;
  read.sheet = film(true);
  read.seasons = landed(undefined);
  read.follows = [];
});

describe("« Identification » when the decisions could not be read", () => {
  it.each(WAYS)("says so, with the way to read them again, and never that none is recorded (%s)", async (way) => {
    const html = await sheet("decisions", DOWN, way);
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
    account.holds = () => false;
    expect(said(await sheet("decisions", FORBIDDEN))).toEqual([]);
  });

  // « CORRIGER » ASKS ANOTHER RIGHT THAN THE DECISIONS: read again, they would be refused again.
  it.each(WAYS)("offers an account that corrects but does not read them no way to read them again (%s)", async (way) => {
    account.holds = (right) => !right.startsWith("acquisition.");
    const html = await sheet("decisions", FORBIDDEN, way);
    expect(said(html)).toEqual([]);
    expect(html).toContain(i18next.t("surfaces.decision.notYours"));
    expect(html).not.toContain(i18next.t("surfaces.decision.none"));
    expect(html).toContain('data-library-correct="movie:tmdb:424242"');
  });
});

describe("a film the library does not hold", () => {
  beforeEach(() => { read.sheet = film(false); });

  it("is offered once everything it depends on is read", async () => {
    const html = await sheet(null);
    expect(html).toContain("data-follow=");
    expect(html).toContain(i18next.t("states.inactive"));
  });

  it.each(WAYS)("is neither said without an acquisition nor offered again when the queue could not be read (%s)", async (way) => {
    const html = await sheet("queue", DOWN, way);
    expect(html).not.toContain("data-follow=");
    expect(said(html)).toEqual([lead("screens.media.requestsSubject")]);
    expect(retries(html)).toBe(1);
    expect(html).toMatch(new RegExp(`data-line="acquisition".*?${i18next.t("screens.media.unreadFeminine")}`));
  });

  it.each(WAYS)("is neither said « inactif » nor offered when the follows could not be read (%s)", async (way) => {
    const html = await sheet("follows", DOWN, way);
    expect(html).not.toContain("data-follow=");
    expect(html).not.toContain(`>${i18next.t("states.inactive")}<`);
    expect(said(html)).toEqual([lead("screens.media.followsSubject")]);
    expect(retries(html)).toBe(1);
  });
});

describe("a film the library holds", () => {
  it("is offered its replacement once the queue is read", async () => {
    expect(await sheet(null)).toContain("data-replacefilm=");
  });

  // ONE REPLACEMENT, JOINED BY WHO ASKS: refused only to who asks it already, and offered to no other who would be.
  it.each([
    ["to who already asks it, its card in its place", "alice", { ownQuality: "2160p" }, false],
    ["to who deletes from the library and asks it", "alice", { ownQuality: null }, false],
    ["though another asks it", "other", { ownQuality: null }, true],
  ])("is offered its replacement, or not, %s", async (_whose, requester, own, offered) => {
    read.follows = [{ title: "The Quiet Tin Orchard", kind: "movie", ids: { tmdb: 424242 }, status: "pending",
      replacing: true, requesters: [{ id: requester, name: "Ada" }], ...own }];
    expect((await sheet(null)).includes("data-replacefilm=")).toBe(offered);
  });

  it.each(WAYS)("is not offered another replacement when the queue could not be read (%s)", async (way) => {
    const html = await sheet("queue", DOWN, way);
    expect(html).not.toContain("data-replacefilm=");
    expect(html).toContain("data-del=");
  });

  it.each(WAYS)("says the freeleech of its release unread, never nothing, with the way to read it again (%s)", async (way) => {
    const html = await sheet("downloads", DOWN, way);
    expect(html).toMatch(new RegExp(`data-line="release-freeleech".*?${i18next.t("screens.media.unread")}`));
    expect(said(html)).toEqual([lead("screens.media.downloadsSubject")]);
  });

  it("says nothing of the freeleech when no entry of the film does", async () => {
    expect(await sheet(null)).not.toContain('data-line="release-freeleech"');
  });

  it.each(WAYS)("says that the requests waiting their turn could not be read (%s)", async (way) => {
    expect(said(await sheet("acts", DOWN, way))).toEqual([lead("acts.subject")]);
  });

  it("names everything it could not read once, in one surface", async () => {
    const html = await sheet(["follows", "queue"]);
    expect(said(html)).toEqual([i18next.t("surfaces.error.lead", {
      subject: `${i18next.t("screens.media.followsSubject")} et ${i18next.t("screens.media.requestsSubject")}`, // french-ok: the joined subjects as rendered
    })]);
    expect(retries(html)).toBe(1);
  });
});

describe("a show the library holds", () => {
  const seasonGrab = "data-grab-season=";
  beforeEach(() => { read.sheet = show(true); read.seasons = SEASONS; });

  it("is offered its follow and its missing season once everything is read", async () => {
    const html = await sheet(null);
    expect(html).toContain("data-follow=");
    expect(html).toContain(seasonGrab);
    expect(html).toContain('data-state="to_grab"');
  });

  it.each(WAYS)("is neither offered its follow nor a season, nor its episodes called « à récupérer », when the follows could not be read (%s)", async (way) => {
    const html = await sheet("follows", DOWN, way);
    expect(html).not.toContain("data-follow=");
    expect(html).not.toContain(seasonGrab);
    expect(html).not.toContain('data-state="to_grab"');
    expect(html).toContain('data-state="unverified"');
  });

  it.each(WAYS)("is offered no season when the queue could not be read: one may be under way (%s)", async (way) => {
    const html = await sheet("queue", DOWN, way);
    expect(html).not.toContain(seasonGrab);
    expect(html).toContain(i18next.t("screens.media.seasonWaitsForRead"));
    expect(html).toContain("data-follow=");
  });
});

describe("a show the library does not hold", () => {
  it.each(WAYS)("claims none of its episodes not held for good when the follows could not be read (%s)", async (way) => {
    read.sheet = { ...show(false), data: { ...(show(false).data as object), episodes: { "1": [{ number: 1, title: "x", airDate: "2020-01-01" }] } } } as unknown as UseQueryResult;
    read.seasons = SEASONS;
    expect(await sheet(null)).toContain('data-state="not_held"');
    expect(await sheet("follows", DOWN, way)).not.toContain('data-state="not_held"');
  });
});
