// The follow panel says of a series' catalogue what its sheet says (row 786).
//
// WHAT MAKES THIS NON-VACUOUS. A followed series whose completeness and seasons reads list no season, and whose
// sheet lists two seasons of eight episodes: the panel said « le catalogue n'a pas encore été récupéré » while the
// media screen printed « Catalogue connu 2 saisons · 16 épisodes ». The facts are the real `followFacts` over a real
// query cache holding what the server served; the sheet is the entry the media screen reads (`mediaSheetQuery`).
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";

const held = vi.hoisted(() => ({
  client: undefined as unknown,
  shown: undefined as unknown,
  redraw: (() => undefined) as () => void,
  read: (async () => null) as (path: string) => Promise<unknown>,
}));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  get sharedQueryClient() {
    return held.client;
  },
  read: (path: string) => held.read(path),
}));
vi.mock("../../lib/shell-doors", () => ({
  panel: { isOpen: () => true, redraw: () => held.redraw() },
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: { panelDescriptor: held.shown, scen: "" } }) },
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-follow");
const { followFacts } = await import("./follow-facts");
const { followsQuery, incompleteShowsQuery } = await import("./queries");
const { queueKey } = await import("../../lib/queue");
const { membershipByRefQuery } = await import("../../lib/membership");
const { completenessQuery, seasonsQuery } = await import("../../lib/season-rows");
const { mediaSheetQuery } = await import("../../lib/media-sheet");

// An invented series, followed, that the library does not hold.
const SERIES = "Les Veilleurs du phare";
const TVDB = "424242";
const FOLLOW = { title: SERIES, kind: "show", status: "pending", year: "2031", ids: { tvdb: Number(TVDB) }, poster: null };
// What its sheet serves: the specials, and two seasons of eight episodes with no air date.
const SHEET = { seasons: [{ number: 0, episodes: 1, airDate: null }, { number: 1, episodes: 8, airDate: null },
  { number: 2, episodes: 8, airDate: null }] };
const SHEET_KEY = mediaSheetQuery("tvdb", TVDB, "show").queryKey;

const KNOWN = "Catalogue connu : 2 saisons · 16 épisodes. Le nombre d'épisodes diffusés n'est pas connu."; // french-ok: the rendered note
const RETIRED = "pas encore été récupéré"; // french-ok: the words the panel must not say

/** The cache as the layer left it: the follow, and the two season reads listing no season. */
function served(): QueryClient {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(followsQuery().queryKey, [FOLLOW]);
  client.setQueryData(membershipByRefQuery({ provider: "tvdb", providerId: TVDB }).queryKey, { inLibrary: false, kind: "show" });
  client.setQueryData(incompleteShowsQuery.queryKey, []);
  client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
  client.setQueryData(seasonsQuery("tvdb", TVDB, "show").queryKey, { seasons: [], owned: {}, aired: {} });
  client.setQueryData(completenessQuery(`tvdb:${TVDB}`).queryKey, { seasons: [] });
  return client;
}

/** The panel cache over the client. */
function cacheOf(client: QueryClient): PanelCache {
  return { held: (key) => client.getQueryData(key as unknown[]) as never };
}

/** Every word the panel draws about the series, as one string. */
function words(client: QueryClient): string {
  // A series' panel by its follow's key; a film's, set in its place, by its own.
  const key = client.getQueryData<{ ids: { tvdb?: number; tmdb?: number } }[]>(followsQuery().queryKey)?.[0]?.ids.tmdb === 8195
    ? "tmdb:8195" : `tvdb:${TVDB}`;
  const descriptor = producerFor("follow")?.(key, cacheOf(client));
  if (!descriptor) throw new Error("the follow panel has no descriptor");
  // THE PANEL ON SCREEN IS THIS ONE: a redraw is owed only to the address the shell shows.
  held.shown = { address: descriptor.address };
  return JSON.stringify(descriptor.blocs);
}

beforeEach(async () => {
  held.client = served();
  held.shown = undefined;
  held.redraw = vi.fn();
  held.read = vi.fn(async () => SHEET);
  await i18next.changeLanguage("fr");
});

describe("the facts of a series whose season reads list no season", () => {
  it("hold what its sheet's catalogue lists, the specials left out", () => {
    const client = held.client as QueryClient;
    client.setQueryData(SHEET_KEY, SHEET);
    expect(followFacts({ title: SERIES, own: () => true, identity: { ids: { tvdb: Number(TVDB) }, kind: "show" } }, cacheOf(client))?.catalogue).toEqual({ seasons: 2, episodes: 16 });
  });

  it("hold no catalogue while no sheet is held", () => {
    expect(followFacts({ title: SERIES, own: () => true, identity: { ids: { tvdb: Number(TVDB) }, kind: "show" } }, cacheOf(held.client as QueryClient))?.catalogue).toBeNull();
  });
});

describe("the follow panel of that series", () => {
  it("says the catalogue its sheet knows, and that the aired count is not known", () => {
    const client = held.client as QueryClient;
    client.setQueryData(SHEET_KEY, SHEET);
    const said = words(client);
    expect(said).toContain(KNOWN);
    expect(said).not.toContain(i18next.t("panels.follow.noSeasonData"));
  });

  it("never says the catalogue has not been retrieved, with or without a sheet", () => {
    const client = held.client as QueryClient;
    expect(words(client)).not.toContain(RETIRED);
    client.setQueryData(SHEET_KEY, SHEET);
    expect(words(client)).not.toContain(RETIRED);
  });

  it("keeps the rows' room while it reads, then says nothing is known where the read brought nothing or failed", async () => {
    for (const read of [async () => null, async () => { throw new Error("away"); }]) {
      const client = served();
      Object.assign(held, { client, read: vi.fn(read) });
      expect(words(client)).toContain('"saisonsAwaited"');
      expect(words(client)).not.toContain(i18next.t("panels.follow.noSeasonData"));
      await vi.waitFor(() => expect(held.redraw).toHaveBeenCalled());
      expect(words(client)).toContain(i18next.t("panels.follow.noSeasonData"));
      vi.mocked(held.redraw).mockClear();
    }
  });

  it("asks for the sheet it does not hold, once, and is drawn again with what it answers", async () => {
    const client = held.client as QueryClient;
    words(client);
    await vi.waitFor(() => expect(client.getQueryData(SHEET_KEY)).toEqual(SHEET));
    expect(held.read).toHaveBeenCalledTimes(1);
    expect(held.redraw).toHaveBeenCalledTimes(1);
    expect(words(client)).toContain(KNOWN);
    expect(held.read).toHaveBeenCalledTimes(1);
  });

  it("does not ask again for a sheet that answered nothing", async () => {
    held.read = vi.fn(async () => null);
    const client = held.client as QueryClient;
    words(client);
    await vi.waitFor(() => expect(client.getQueryState(SHEET_KEY)?.status).toBe("success"));
    words(client);
    words(client);
    expect(held.read).toHaveBeenCalledTimes(1);
  });

  it("does not ask again for a sheet whose read failed", async () => {
    held.read = vi.fn(async () => { throw new Error("away"); });
    const client = held.client as QueryClient;
    words(client);
    await vi.waitFor(() => expect(client.getQueryState(SHEET_KEY)?.status).toBe("error"));
    words(client);
    expect(held.read).toHaveBeenCalledTimes(1);
  });

  describe("whose follow is taken away while the panel is open", () => {
    const COMPLETENESS = completenessQuery(`tvdb:${TVDB}`).queryKey;
    const asks = () => vi.mocked(held.read).mock.calls.filter(([path]) => path.endsWith("/completeness")).length;
    /** What any other read of the screen does to the cache, several times a minute. */
    const others = async (client: QueryClient) => {
      for (let turn = 0; turn < 5; turn += 1) {
        client.setQueryData(["/api/v1/other"], turn);
        await new Promise((resume) => setTimeout(resume, 0));
      }
    };

    beforeEach(() => {
      held.read = vi.fn(async (path: string) => {
        if (path.endsWith("/completeness")) throw new Error("404");
        return SHEET;
      });
      (held.client as QueryClient).removeQueries({ queryKey: COMPLETENESS });
    });

    it("asks nothing more of it", async () => {
      const client = held.client as QueryClient;
      client.setQueryData(membershipByRefQuery({ provider: "tvdb", providerId: TVDB }).queryKey, { inLibrary: false, kind: "show" });
      const descriptor = producerFor("follow")?.(`tvdb:${TVDB}`, cacheOf(client));
      held.shown = { address: descriptor?.address };
      await vi.waitFor(() => expect(asks()).toBe(1));
      client.setQueryData(followsQuery().queryKey, []);
      await others(client);
      expect(asks()).toBe(1);
    });

    it("does not ask again, at each drawing, a read that has just failed", async () => {
      const client = held.client as QueryClient;
      words(client);
      await vi.waitFor(() => expect(client.getQueryState(COMPLETENESS)?.status).toBe("error"));
      await others(client);
      words(client);
      expect(asks()).toBe(1);
    });
  });

  it("asks for no sheet of a series whose seasons are listed", () => {
    const client = held.client as QueryClient;
    client.setQueryData(completenessQuery(`tvdb:${TVDB}`).queryKey, { seasons: [{ season: 1, total: 8, owned: 3 }] });
    words(client);
    expect(held.read).not.toHaveBeenCalled();
  });
});

describe("the follow panel of a film", () => {
  it("asks for no season and no completeness, however often it is drawn", async () => {
    const client = held.client as QueryClient;
    client.setQueryData(followsQuery().queryKey, [{ ...FOLLOW, kind: "movie", ids: { tmdb: 8195 } }]);
    client.setQueryData(membershipByRefQuery({ provider: "tmdb", providerId: "8195" }).queryKey, { inLibrary: false, kind: "movie" });
    words(client);
    words(client);
    await Promise.resolve();
    expect(held.read).not.toHaveBeenCalled();
    expect(followFacts({ title: SERIES, own: () => true, identity: { ids: { tvdb: Number(TVDB) }, kind: "show" } }, cacheOf(client))?.seasonsPending).toBe(false);
  });
});
