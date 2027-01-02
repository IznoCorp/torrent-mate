// A tap on a card opens its panel, whatever ids the other lists serve of the same medium and whatever its card was
// before (the independent reading of torrent-mate#1577).
//
// WHAT MAKES THIS NON-VACUOUS. Each case taps as the host does (`app/panel-host.ts`): the address is read off the
// card's own markup, the producer is asked, and where it has nothing the kind's needs are fetched through a real query
// client before it is asked again. No membership is seeded: a producer that reads one its needs never asked opens
// nothing.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "../../lib/unit-words";
import type { QueueCard } from "../../lib/engine-queue";
import { followsEvents, needsFor, producerFor, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { accountQuery } from "../../lib/account";
import { queueKey, stagingKey } from "../../lib/queue";
import { completenessQuery } from "../../lib/season-rows";
import { mediumCardMarkup } from "./card-markup";
import { DECISIONS_QUERY } from "./decision-queries";
import { acquisitionStatusQuery, followsQuery, incompleteShowsQuery } from "./queries";

const world = vi.hoisted(() => ({ client: undefined as unknown }));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  get sharedQueryClient() {
    return world.client;
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: { isOpen: () => false, redraw: () => undefined },
  screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

await import("./panel-follow");
const { libraryCardMarkup } = await import("../library/card-markup");

type Ids = Record<string, string | number> | null;

let client: QueryClient;
/** The memberships the server answers « held » to, as `provider:providerId`. */
let inLibrary: string[];

/**
 * Puts the library's listing, the queue's running cards and the follows in the cache, the listing first.
 *
 * @param rows The library's rows.
 * @param cards The cards in flight.
 * @param follows The follows.
 */
function hold(rows: unknown[], cards: unknown[] = [], follows: unknown[] = []): void {
  client.setQueryData(["/api/v1/library/items", "", "all", "", false], { pages: [{ items: rows }] });
  client.setQueryData(queueKey(""), { takeable: [], inFlight: cards, blocked: [], arrivals: [] });
  client.setQueryData(stagingKey(""), { stuck: [], moving: [], settled: [] });
  client.setQueryData(followsQuery().queryKey, follows);
}

/**
 * Opens what a card's body names, as the host does: what is held first, else once the kind's needs have landed.
 *
 * @param markup The card's markup.
 * @returns The address the body carries and the panel opened, null where nothing opens.
 */
async function tap(markup: string): Promise<{ address: string; panel: PanelDescriptor | null }> {
  // THE BODY'S, the last one written: a folder's side carries the same address.
  const address = [...markup.matchAll(/data-panel="([^"]*)"/g)].at(-1)?.[1] ?? "";
  const cut = address.indexOf(":");
  const [kind, subject] = [address.slice(0, cut), address.slice(cut + 1)];
  const cache = { held: (key: readonly unknown[]) => client.getQueryData(key as unknown[]) } as unknown as PanelCache;
  const ask = () => producerFor(kind)?.(subject, cache) ?? null;
  const at = ask();
  if (at !== null) return { address, panel: at };
  await Promise.all(needsFor(kind, subject).map((need) => client.prefetchQuery(need)));
  return { address, panel: ask() };
}

const libraryCard = (title: string, ids: Ids, kind = "show", year: number | null = null) => libraryCardMarkup({ title, ids, kind, year, chip: null });

/**
 * Every act target a descriptor carries.
 *
 * @param node The descriptor, or a part of one.
 * @returns The targets.
 */
function targets(node: unknown): Record<string, string>[] {
  if (node === null || typeof node !== "object") return [];
  const own = (node as { target?: Record<string, string> }).target;
  return [...(own === undefined ? [] : [own]), ...Object.values(node).flatMap(targets)];
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  world.client = client;
  inLibrary = [];
  client.setQueryData(incompleteShowsQuery.queryKey, []);
  client.setQueryData(acquisitionStatusQuery.queryKey, { nextSearch: null } as never);
  client.setQueryData(accountQuery.queryKey, {} as never);
  client.setQueryData(DECISIONS_QUERY.queryKey, { pending: [], settled: [] });
  vi.stubGlobal("fetch", async (asked: string | URL) => {
    const url = new URL(String(asked), "http://unit.test");
    const ref = `${url.searchParams.get("provider")}:${url.searchParams.get("providerId")}`;
    const answer = url.pathname.endsWith("/library/membership")
      ? { inLibrary: inLibrary.includes(ref), rows: 1, incomplete: false, ids: null, kind: "show" }
      : url.pathname.endsWith("/library/items") ? { items: [] } : null;
    return new Response(JSON.stringify(answer), {
      status: answer === null ? 404 : 200, headers: { "content-type": "application/json" },
    });
  });
});

afterEach(() => vi.unstubAllGlobals());

describe("a show the library serves with a TMDB id alone, another list with both ids", () => {
  const TITLE = "Harbour Lights";
  const both = { title: TITLE, kind: "show", ids: { tvdb: 7001, tmdb: 8001 }, poster: null };
  const row = { title: TITLE, kind: "show", ids: { tmdb: 8001, imdb: "tt9000001" }, year: 2024 };
  const running = {
    ...both, season: 1, episode: 2, journeyId: "tunnel-1", acquisitionId: "wanted-1", mediaId: null,
    ladder: [{ rung: "downloading", state: "current", reason: null, at: 1 }],
  };

  it.each([["the queue", true], ["the library", false]])("opens its panel, %s read first", async (_, queueFirst) => {
    inLibrary = ["tmdb:8001"];
    if (queueFirst) client.setQueryData(queueKey(""), {});
    hold([row], [running]);
    const { address, panel } = await tap(libraryCard(TITLE, row.ids));
    expect(address).toBe("media:show:tmdb:8001");
    expect(panel?.title).toBe(TITLE);
    // ITS ADDRESS IS THE ONE TAPPED, the one whose membership was asked: a reload reads the same medium.
    expect(panel?.address).toBe(address);
    // AND ITS SHEET THE ONE ITS POSTER OPENS.
    expect(targets(panel).find((target) => target.mediasheet !== undefined))
      .toMatchObject({ provider: "tmdb", "provider-id": "8001" });
    // THE RUNNING CARD IS ITS OWN, by the id they share: its journey is offered.
    expect(targets(panel).map((target) => target.journey)).toContain("wanted-1");
  });

  it("shows the follow that carries the same id beside another provider's", async () => {
    inLibrary = ["tmdb:8001"];
    hold([row], [], [{ ...both, status: "up_to_date", year: 2024 }]);
    expect((await tap(libraryCard(TITLE, row.ids))).panel?.address).toBe("follow:tvdb:7001");
  });
});

describe("a card identified after its panel was opened", () => {
  const card = (title: string, ids: Ids) => ({
    title, kind: "show", ids, poster: null, season: 1, episode: 1, journeyId: "tunnel-2", acquisitionId: "wanted-2",
    mediaId: null, ladder: [{ rung: "downloading", state: "current", reason: null, at: 1 }],
  }) as unknown as QueueCard;

  it.each([["the same title", "Quiet River"], ["another title", "Quiet River (2025)"]])("opens again under %s", async (_, after) => {
    const before = card("Quiet River", null);
    hold([], [before]);
    expect((await tap(mediumCardMarkup(before))).panel?.title).toBe("Quiet River");
    const identified = card(after, { tvdb: 7002 });
    hold([], [identified]);
    const { panel } = await tap(mediumCardMarkup(identified));
    expect(panel?.title).toBe(after);
    expect(targets(panel).some((target) => target.mediasheet !== undefined)).toBe(true);
  });
});

describe("a follow the library titles otherwise", () => {
  const row = { title: "Night Ferry (2026)", kind: "show", ids: { tvdb: 7003 }, year: 2026 };
  const follow = { title: "Night Ferry", kind: "show", ids: { tvdb: 7003 }, status: "up_to_date", year: 2026, poster: null };

  it("draws its seasons from the completeness held under the follow's own title", async () => {
    hold([row], [], [follow]);
    // WHERE THE SEASON BLOCK READS IT, and what a season's act invalidates.
    client.setQueryData(completenessQuery("tvdb:7003").queryKey,
      { seasons: [{ season: 1, total: 8, owned: 6, setAside: 2 }] } as never);
    const { panel } = await tap(libraryCard(row.title, row.ids));
    expect(panel?.blocs?.find((block) => block?.type === "saisons")).toMatchObject({ seasons: [[1, 8, 6]] });
  });

  it.each([["the follow's", "Night Ferry"], ["the library's", "Night Ferry (2026)"], ["another", "La Traversée"]])( // french-ok: an invented title
    "leads to the journey of the decision that chose its identity, under %s title", async (_, title) => {
      hold([row], [], [follow]);
      client.setQueryData(DECISIONS_QUERY.queryKey, {
        pending: [], settled: [{ title, folder: title, kind: "show", choice: { provider: "tvdb", id: 7003 },
          mediaId: null, journeyId: "tunnel-3", state: "resolved", at: 1 }],
      } as never);
      const { panel } = await tap(libraryCard(row.title, row.ids));
      expect(targets(panel).map((target) => target.journey)).toContain("tunnel-3");
    });

  it("takes no journey from a decision of another medium that bears its title", async () => {
    hold([row], [], [follow]);
    client.setQueryData(DECISIONS_QUERY.queryKey, {
      pending: [], settled: [{ title: "Night Ferry", folder: "/staging/Night Ferry", kind: "show",
        choice: { provider: "tvdb", id: 9999 }, mediaId: null, journeyId: "tunnel-9", state: "resolved", at: 1 }],
    } as never);
    const { panel } = await tap(libraryCard(row.title, row.ids));
    expect(targets(panel).map((target) => target.journey)).not.toContain("tunnel-9");
  });
});

// THE HOST DRAWS THEM AGAIN when an event moves a read they need (`app/panel-stale-read.test.ts` plays it): a verdict
// that landed under the open panel left it on « Vérification en cours ».
describe("a medium's panel left open", () => {
  // french-ok: panel ADDRESS kinds, contract values
  it.each(["follow", "media", "journey", "acquisition", "dossier"])("follows the server's events (%s)", (kind) => {
    expect(followsEvents(kind)).toBe(true);
  });
});

describe("a library row with neither a TVDB nor a TMDB id", () => {
  it.each<[string, Ids, string]>([
    ["an IMDb id alone", { imdb: "tt9000004" }, "dossier:movie:imdb:tt9000004"],
    ["no ids", null, "dossier:movie:1999:Paper Moon"],
  ])("opens its folder's panel: %s", async (_, ids, expected) => {
    hold([{ title: "Paper Moon", kind: "movie", ids, year: 1999 }]);
    const { address, panel } = await tap(libraryCard("Paper Moon", ids, "movie", 1999));
    // french-ok: a panel ADDRESS kind, a contract value
    expect(address).toBe(expected);
    expect(panel?.title).toBe("Paper Moon");
  });
});

describe("a title of a list whose place in the library nobody could read", () => {
  const listed = (state: string) => ({ items: [{
    title: "The Quiet Tin Orchard", kind: "movie", tmdbId: 9002, ids: { tmdb: 9002 }, year: 2031, poster: null, state,
  }] });
  const notes = async () => ((await tap('<a data-panel="media:movie:tmdb:9002"></a>')).panel?.blocs ?? [])
    .flatMap((block) => (block?.type === "note" ? [String(block.text)] : []));

  it.each([["unknown", true], ["none", false]] as const)("says so in its panel, its card being silent: %s", async (state, isSaid) => {
    hold([]);
    client.setQueryData(["/api/v1/people", "1", "titles"], { pages: [listed(state)] });
    expect((await notes()).includes(i18next.t("panels.follow.possessionUnknown"))).toBe(isSaid);
  });
});
