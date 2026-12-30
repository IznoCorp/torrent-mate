// Every act that opens a sheet names its medium by provider, identifier and kind, never by its title.
//
// WHAT MAKES THIS NON-VACUOUS. Two films share one title and every list below holds both, the OTHER one first: the
// title alone was answered with that one, so « Voir la fiche » and the posters of the second opened the first one's
// sheet (BUGS.md, 2026-12-27). The attributes and targets are read off the real markups and producers, then handed to
// the real verb and the real door; the address reached is read off the navigation.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "../lib/unit-words";
import DOWNLOADS from "../mocks/seeds/downloads.json";
import type { Download } from "../features/trackers/queries";
import { producerFor, type PanelCache } from "../ui/panel/contract";

const world = vi.hoisted(() => ({
  client: undefined as unknown,
  went: [] as Record<string, unknown>[],
  verbs: new Map<string, (subject: string, cell?: HTMLElement) => unknown>(),
}));

vi.stubGlobal("location", { pathname: "/", search: "" });
vi.stubGlobal("window", { location: { pathname: "/", search: "" } });
vi.mock("@tanstack/react-router", async (importOriginal) => {
  const real = await importOriginal<typeof import("@tanstack/react-router")>();
  return { ...real, createBrowserHistory: () => real.createMemoryHistory({ initialEntries: ["/"] }) };
});
vi.mock("./layers", () => ({ announceEntries: vi.fn() }));
vi.mock("../lib/navigate", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/navigate")>()),
  go: (to: Record<string, unknown>) => void world.went.push(to),
}));
vi.mock("../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/verbs")>()),
  registerVerb: (name: string, act: (subject: string, cell?: HTMLElement) => unknown) => void world.verbs.set(name, act),
}));
vi.mock("../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/query-client")>()),
  get sharedQueryClient() {
    return world.client;
  },
}));
vi.mock("../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "", page: "acquisition" } }), write: () => undefined },
}));
vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const TITLE = "Invented Twin";
/** The film of that title every list holds first. */
const OTHER = { title: TITLE, kind: "movie", ids: { tmdb: 1001 }, poster: null };
/** The one tapped. */
const MINE = { title: TITLE, kind: "movie", ids: { tmdb: 2002 }, poster: null };
/** What the act must carry. */
const CARRIED = { provider: "tmdb", "provider-id": "2002", kind: "movie" };

const suggestion = (one: object) => ({ ...one, year: 2031, rating: null, why: { code: "similar_to_owned", titles: ["Another"], count: 1 }, posterHighDefinition: null });
const card = (one: object, id: string) => ({
  ...one, season: null, episode: null, journeyId: `tunnel-${id}`, acquisitionId: `wanted-${id}`, mediaId: null,
  ladder: [{ rung: "verified", state: "done", reason: null, at: 1 }],
});
const torrent = (one: object, infoHash: string) => ({ ...DOWNLOADS[0], crossSeed: null, ...one, infoHash }) as unknown as Download;

const { installScreenBridge } = await import("./history-bridge");
const { installMediaVerbs } = await import("../features/media/media-verbs");
const { mediumCardMarkup } = await import("../features/acquisition/card-markup");
const { suggestionTile, suggestionRow, deckCard } = await import("../features/acquisition/discover-cards");
const { followsQuery, incompleteShowsQuery, suggestionsQuery } = await import("../features/acquisition/queries");
const { queueKey, stagingKey } = await import("../lib/queue");
const { membershipByRefQuery } = await import("../lib/membership");
const { libraryCardMarkup } = await import("../features/library/card-markup");
const { torrentItemMarkup, torrentPanelAddress } = await import("../features/trackers/torrent-card");
const { downloadsKey, obligationsKey } = await import("../features/trackers/queries");
await import("../features/trackers/panel-torrent");
await import("../features/acquisition/panel-follow");
await import("../features/acquisition/panel-suggestion");

/** The cache the interface holds: both films in every list, the other one first. */
function cache(): PanelCache {
  const held = new QueryClient();
  world.client = held;
  const follow = (one: object) => ({ ...one, status: "up_to_date", year: 2031 });
  held.setQueryData(followsQuery().queryKey, [follow(OTHER), follow(MINE)] as never);
  held.setQueryData(suggestionsQuery.queryKey, { suggestions: [{ ...suggestion(OTHER), id: "a" }, { ...suggestion(MINE), id: "b" }], nextCursor: null } as never);
  held.setQueryData(queueKey(""), { takeable: [], inFlight: [], blocked: [], arrivals: [card(OTHER, "1"), card(MINE, "2")], outages: [] });
  held.setQueryData(stagingKey(""), { stuck: [], moving: [], settled: [] });
  held.setQueryData(incompleteShowsQuery.queryKey, []);
  held.setQueryData(downloadsKey, { available: true, downloads: [torrent(OTHER, "a1"), torrent(MINE, "b2")] });
  held.setQueryData(obligationsKey, []);
  for (const providerId of ["1001", "2002"]) {
    held.setQueryData(membershipByRefQuery({ provider: "tmdb", providerId }).queryKey, { inLibrary: true, kind: "movie" } as never);
  }
  return { held: (key: readonly unknown[]) => held.getQueryData(key as unknown[]) } as unknown as PanelCache;
}

/** The element of a markup that opens a sheet, as the verb reads it. */
function opener(markup: string): Record<string, string> {
  const tag = /<[a-z]+(?:\s+[\w:-]+(?:="[^"]*")?)*\s+data-mediasheet="[^"]*"(?:\s+[\w:-]+(?:="[^"]*")?)*/.exec(markup)?.[0];
  if (tag === undefined) throw new Error("nothing opens a sheet here");
  return Object.fromEntries([...tag.matchAll(/data-([a-z-]+)="([^"]*)"/g)].map(([, name, value]) => [name, value]));
}

/** The act of a panel that opens a sheet. */
function act(kind: string, subject: string): Record<string, string> {
  const found: Record<string, string>[] = [];
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) node.forEach(walk);
    else if (node !== null && typeof node === "object") {
      const { target } = node as { target?: Record<string, string> };
      if (target?.mediasheet !== undefined) found.push(target);
      Object.values(node).forEach(walk);
    }
  };
  walk(producerFor(kind)?.(subject, cache()));
  if (found.length === 0) throw new Error(`the panel ${kind}:${subject} opens no sheet`);
  return found[0];
}

/** Taps what carries these data. */
function tap(data: Record<string, string>): void {
  world.went.length = 0;
  world.verbs.get("mediasheet")?.(data.mediasheet, { getAttribute: (name: string) => data[name.replace(/^data-/, "")] ?? null } as never);
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  installScreenBridge();
  installMediaVerbs(new QueryClient());
  cache();
});

describe("an act that opens a sheet", () => {
  it.each<[string, () => Record<string, string>]>([
    ["a follow's panel", () => act("follow", "tmdb:2002")],
    ["a queue card's panel", () => act("journey", "tunnel-2")],
    ["a queue card's poster", () => opener(mediumCardMarkup(card(MINE, "2") as never))],
    ["a suggestion's panel", () => act("suggestion", "b")],
    ["a suggestion's row", () => opener(suggestionRow(suggestion(MINE) as never, 1))],
    ["a suggestion's tile", () => opener(suggestionTile(suggestion(MINE) as never, 1))],
    ["a suggestion's deck card", () => opener(deckCard(suggestion(MINE) as never, 1, 0))],
    ["a torrent's poster", () => opener(torrentItemMarkup(torrent(MINE, "b2"), undefined, false, () => undefined))],
    ["a torrent's panel", () => act("torrent", torrentPanelAddress(torrent(MINE, "b2")).slice("torrent:".length))],
    ["a library card", () => opener(libraryCardMarkup({ ...MINE, chip: undefined } as never))],
  ])("carries the medium's own identity from %s, and opens its sheet", (_, carrier) => {
    const data = carrier();
    expect(data).toMatchObject({ mediasheet: TITLE, ...CARRIED });
    tap(data);
    expect(world.went).toHaveLength(1);
    expect(world.went[0]).toMatchObject({ to: "/media/$provider/$id", params: { provider: "tmdb", id: "2002" }, search: { kind: "movie" } });
  });

  it("opens no guessed sheet where nothing identifies the medium: its own folder's resolution", () => {
    tap({ mediasheet: TITLE });
    expect(world.went).toHaveLength(1);
    expect(world.went[0]).toMatchObject({ to: "/resolution/$folder", params: { folder: TITLE } });
  });
});

describe("a card's own panel", () => {
  it("is named by the medium's identity where nothing else names it", () => {
    const bare = { ...card(MINE, "2"), journeyId: null, acquisitionId: null };
    expect(mediumCardMarkup(bare as never)).toContain('data-panel="media:movie:tmdb:2002"');
    expect(libraryCardMarkup({ ...MINE, chip: undefined } as never)).toContain('data-panel="media:movie:tmdb:2002"');
  });
});
