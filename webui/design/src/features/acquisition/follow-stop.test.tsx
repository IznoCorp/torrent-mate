// A follow is said the same way everywhere (the operator's rule, « one truth between screens »).
//
// A film stopped on a failed step said « à traiter » in « À traiter » and on its sheet, while its card in « Suivis » and
// its panel kept « En cours d'acquisition »: they read the follow's status alone, never the card the others read. Seen
// where it is said: the tab rendered over its real reads, and the panel's own producer.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";

const held = vi.hoisted(() => ({ client: undefined as unknown }));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  get sharedQueryClient() {
    return held.client;
  },
  read: async () => null,
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  panel: { isOpen: () => false, redraw: () => undefined },
  icons: new Proxy({}, { get: (_, name) => String(name) }),
}));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: { scen: "" } }) },
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: "tout", filter: "" }),
  useStoreContent: () => "",
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-follow");
const { FollowsTab } = await import("./follows-tab");
const { followsQuery, incompleteShowsQuery } = await import("./queries");
const { queueKey } = await import("../../lib/queue");
const { membershipByRefQuery, unidentifiedMembershipQuery } = await import("../../lib/membership");

// An invented film, followed, its download stopped on a failed step.
const TITLE = "Le Phare d'Orme";
const FOLLOW = {
  title: TITLE, kind: "movie", year: 2031, status: "acquiring", showStatus: null, addedAt: 1_700_000_000,
  nextAirDate: null, searches: 1, fresh: false, ids: { tmdb: 424242 }, poster: null,
};
const card = (rung: Record<string, unknown>, more: Record<string, unknown> = {}) => ({
  title: TITLE, kind: "movie", ids: FOLLOW.ids, ladder: [{ rung: "downloaded", state: "done" }, rung], ...more,
});
const STOPPED = card({ rung: "scraped", state: "blocked", reason: "step_error" }, { failedStep: "scrape" });
const MOVING = card({ rung: "scraped", state: "now" });
const PAUSED = card({ rung: "scraped", state: "waiting", reason: "pipeline_paused" });

const TODO = i18next.t("screens.acquisition.tabTodo", { lng: "fr" });
const ACQUIRING = i18next.t("screens.acquisition.status.acquiring", { lng: "fr" });

function served(queue: Record<string, unknown>): QueryClient {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  client.setQueryData(followsQuery("").queryKey, [FOLLOW]);
  client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [], ...queue });
  client.setQueryData(unidentifiedMembershipQuery().queryKey, { inLibrary: false, kind: "movie" });
  client.setQueryData(membershipByRefQuery({ provider: "tmdb", providerId: String(FOLLOW.ids.tmdb) }).queryKey,
    { inLibrary: false, kind: "movie" });
  client.setQueryData(incompleteShowsQuery.queryKey, []);
  held.client = client;
  return client;
}

/** The words of the card in « Suivis ». */
function cardWords(client: QueryClient): string {
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(FollowsTab)))
    .replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'");
}

/** The chip of the follow's panel. */
function panelChip(client: QueryClient): unknown {
  const cache: PanelCache = { held: (key) => client.getQueryData(key as unknown[]) as never };
  return producerFor("follow")?.(`tmdb:${FOLLOW.ids.tmdb}`, cache)?.puce;
}

describe("a follow whose journey waits for a person", () => {
  beforeEach(async () => { await i18next.changeLanguage("fr"); });

  it("says « à traiter » on its card and its panel, never that it is being acquired", () => {
    const client = served({ blocked: [STOPPED] });

    expect(cardWords(client)).toContain(TODO);
    expect(cardWords(client)).not.toContain(ACQUIRING);
    expect(panelChip(client)).toEqual(["warning", TODO]);
  });

  it("says it is being acquired while its journey moves", () => {
    const client = served({ inFlight: [MOVING] });

    expect(cardWords(client)).toContain(ACQUIRING);
    expect(panelChip(client)).toEqual(["info", ACQUIRING]);
  });

  it("says what holds it up on both, where the pipeline's pause does", () => {
    const client = served({ inFlight: [PAUSED] });
    const cause = i18next.t("surfaces.ladder.causeShort.pipeline_paused");

    expect(cardWords(client)).toContain(cause);
    expect(panelChip(client)).toEqual(["info", cause]);
  });
});
