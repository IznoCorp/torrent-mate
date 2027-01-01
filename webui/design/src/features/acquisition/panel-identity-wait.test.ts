// A panel waiting for its medium's identity is drawn again once it lands, and never again and again.
//
// WHAT MAKES THIS NON-VACUOUS. The panel is open and its redraw runs the producer, as the host does. The wait is a
// listener of the cache, and a listener added while the cache tells its listeners is told of the same event: a redraw
// that added one from there never ended, and the page froze (« Voir le parcours » on a medium known by an IMDb id
// alone, 2026-12-28). The redraws are counted and stopped past a few, so that freeze fails here instead of hanging.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "../../lib/unit-words";
import { needsFor, producerFor, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { accountQuery } from "../../lib/account";
import { queueKey, stagingKey } from "../../lib/queue";
import { DECISIONS_QUERY } from "./decision-queries";
import { acquisitionStatusQuery, followsQuery, incompleteShowsQuery } from "./queries";

const world = vi.hoisted(() => ({
  client: undefined as unknown,
  shown: null as unknown,
  redraw: () => undefined as void,
}));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  get sharedQueryClient() {
    return world.client;
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: { isOpen: () => world.shown !== null, redraw: () => world.redraw() },
  screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "", panelDescriptor: world.shown } }) },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

await import("./panel-follow");

/** Past this many, a redraw does not settle. */
const TOO_MANY = 20;

let client: QueryClient;
let redraws: number;

/** Puts one card in « À traiter », known by the ids given. */
function hold(ids: Record<string, string> | null): void {
  client.setQueryData(queueKey(""), {
    takeable: [], inFlight: [], arrivals: [],
    blocked: [{
      title: "A Quiet Quarry", kind: "movie", ids, mediaId: "medium-1", journeyId: "journey-1", acquisitionId: null,
      failedStep: "scrape", ladder: [{ rung: "identified", state: "blocked", at: 1, reason: "step_error", resumes: "hand" }],
    }],
  });
}

/** Opens a panel once its reads have landed, as the host does, and draws it again whenever it is asked to. */
async function open(kind: string, subject: string): Promise<void> {
  await Promise.all(needsFor(kind, subject).map((need) => client.prefetchQuery(need)));
  const cache = { held: (key: readonly unknown[]) => client.getQueryData(key as unknown[]) } as unknown as PanelCache;
  const draw = () => (world.shown = producerFor(kind)?.(subject, cache) as PanelDescriptor | null);
  world.redraw = () => {
    redraws += 1;
    if (redraws > TOO_MANY) throw new Error("the panel is drawn again without end");
    draw();
  };
  expect(draw()).not.toBeNull();
}

afterEach(() => vi.unstubAllGlobals());

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  world.client = client;
  world.shown = null;
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ inLibrary: false, rows: 0, items: [] }), { headers: { "content-type": "application/json" } }));
  redraws = 0;
  client.setQueryData(incompleteShowsQuery.queryKey, []);
  client.setQueryData(acquisitionStatusQuery.queryKey, { nextSearch: null } as never);
  client.setQueryData(accountQuery.queryKey, {} as never);
  client.setQueryData(DECISIONS_QUERY.queryKey, { pending: [], settled: [] });
  client.setQueryData(stagingKey(""), { stuck: [], moving: [], settled: [] });
  client.setQueryData(followsQuery().queryKey, []);
});

describe("a panel open while another read lands", () => {
  it.each([
    ["an IMDb id alone", { imdb: "tt0000001" }],
    ["no provider at all", {}],
    ["no identity yet", null],
  ])("is not drawn again for a medium known by %s", async (_what, ids) => {
    hold(ids as Record<string, string> | null);
    await open("journey", "journey-1");

    client.setQueryData(["/api/v1/anything"], { at: 1 });
    client.setQueryData(["/api/v1/anything"], { at: 2 });

    expect(redraws).toBe(0);
  });
  it.each([
    ["one that opens its sheet", { tmdb: "900001" }],
    ["an IMDb id alone", { imdb: "tt0000001" }],
  ])("takes no identity from a library row that merely bears its title: %s", async (_what, ids) => {
    hold(null);
    await open("media", "Harbour Lights");

    client.setQueryData(["/api/v1/library/items", "", "all", "", false], {
      pages: [{ items: [{ title: "Harbour Lights", kind: "movie", ids, year: 2024 }] }],
    });
    client.setQueryData(["/api/v1/anything"], { at: 1 });

    expect(JSON.stringify(world.shown)).not.toContain(Object.values(ids)[0]);
  });
});
