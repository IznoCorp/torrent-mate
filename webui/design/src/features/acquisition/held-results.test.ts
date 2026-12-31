// The held film of a search answer says what the server says of its replacement, while the answer stands.
//
// WHAT MAKES THIS NON-VACUOUS. The real cache holds a search of three results and an identifier's answer; the follows
// land as the live rules land them, and the server's by-id answer is the one source written. Without the reading, a
// replacement given up kept « asked » for as long as the search stood.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { SearchResult } from "./types";

const server = vi.hoisted(() => ({ replacing: false, quality: "1080p", asked: [] as string[], fails: false, rights: ["acquisition.quality.own"] }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: "ada", holds: (right: string) => server.rights.includes(right), holdsAny: () => true }),
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  read: async (_address: string, parameters: URLSearchParams) => {
    server.asked.push(parameters.get("id") ?? "");
    if (server.fails) throw new Error("no answer");
    return { results: [film(server.replacing, server.quality)] };
  },
}));

vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  store: { read: () => ({ state: {} }), touch: () => undefined, write: () => undefined },
}));

const { byIdKey } = await import("./by-id-search");
const { followHeldResults } = await import("./held-results");
const { followsQuery } = await import("./queries");
const { searchKey } = await import("./search-queries");

const film = (replacing: boolean, quality = "1080p") => ({
  title: "The Quiet Tin Orchard", kind: "movie", year: 2031, owned: true, followed: false, ids: { tmdb: 424242 },
  ownedCopy: { seedDuty: "none", seedOwedUntil: null, diskReadable: true, replacing, folders: [], quality },
}) as unknown as SearchResult;
const other = (title: string, tmdb: number) => ({ title, kind: "movie", year: 2030, owned: false, ids: { tmdb } }) as unknown as SearchResult;
const follow = (whose: string, ownQuality: string | null = "2160p") => ({
  title: "The Quiet Tin Orchard", kind: "movie", ids: { tmdb: 424242 }, status: "pending", replacing: true, ownQuality,
  requesters: [{ id: whose, name: whose }],
});

const TYPED = searchKey("orchard", undefined);
const NAMED = byIdKey({ provider: "TMDB", id: "424242" });
let client: QueryClient;
/** The typed search's titles, and what its film says; then what the identifier's says. */
const said = () => {
  const [page] = client.getQueryData<{ pages: { results: SearchResult[] }[] }>(TYPED)!.pages;
  return [page!.results.map((one) => one.title), page!.results[1]!.ownedCopy?.replacing,
    client.getQueryData<SearchResult[]>(NAMED)![0]!.ownedCopy?.replacing];
};
const ORDER = ["Before", "The Quiet Tin Orchard", "After"];
const land = async (follows: unknown[]) => {
  client.setQueryData(followsQuery().queryKey, follows);
  await new Promise((resolve) => setTimeout(resolve, 0));
};

describe("a held film of the « + » screen, while its answer stands", () => {
  beforeEach(() => {
    Object.assign(server, { replacing: false, quality: "1080p", asked: [], fails: false, rights: ["acquisition.quality.own"] });
    vi.stubGlobal("window", { location: { pathname: "/add", search: "" } });
    client = new QueryClient();
    followHeldResults(client);
  });
  const hold = (replacing: boolean) => {
    client.setQueryData(TYPED, { pages: [{ total: 3, results: [other("Before", 1), film(replacing), other("After", 2)] }], pageParams: [0] });
    client.setQueryData(NAMED, [film(replacing)]);
  };

  it("is read again alone once its replacement was given up, and moves nothing", async () => {
    hold(true);
    await land([]);
    expect(said()).toEqual([ORDER, false, false]);
    expect(server.asked).toEqual(["424242"]);
  });

  it("is read again once the account asked it, wherever it did", async () => {
    hold(false);
    server.replacing = true;
    await land([follow("ada")]);
    expect(said()).toEqual([ORDER, true, true]);
  });

  it("asks nothing for what another asked, nor where the follows say the same", async () => {
    hold(false);
    await land([follow("bea")]);
    await land([follow("ada", "1080p")]);
    hold(true);
    await land([follow("ada")]);
    expect(server.asked).toEqual([]);
  });

  it("keeps what it said when the read fails, and asks at the next move of the follows", async () => {
    hold(true);
    server.fails = true;
    await land([]);
    expect(said()).toEqual([ORDER, true, true]);
    server.fails = false;
    await land([]);
    expect(said()).toEqual([ORDER, false, false]);
  });
});
