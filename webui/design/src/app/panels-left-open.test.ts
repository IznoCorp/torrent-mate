// A panel left open says what the server says now, and closes once the account may no longer see its subject.
//
// WHAT MAKES THIS NON-VACUOUS. The panel host, the live rules, the cache and the producers are the real ones, and only
// the network answers for itself: a journey's panel kept « Téléchargement » and its buttons to the end of the filing,
// closed on nothing when the right to see it was withdrawn, and a suggestion's was addressed by a place in a list that
// moves (2026-12-30). A follow's, opened as its medium's, stayed with its title and « Acquis » over 0 of 46 episodes.
import { QueryObserver } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LIVE_EVERY_MS } from "../lib/live-rule";
import i18next from "../lib/unit-words";

vi.stubGlobal("location", { pathname: "/acquisition", search: "" });
vi.stubGlobal("document", { activeElement: null, addEventListener: () => undefined, querySelectorAll: () => [] });
vi.stubGlobal("window", {
  location: { pathname: "/acquisition", search: "" }, addEventListener: () => undefined,
  history: { state: null, length: 1, pushState: () => undefined, replaceState: () => undefined },
});
vi.mock("../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "", page: "acquisition" } }), write: () => undefined },
}));
vi.mock("./artwork-arrival", () => ({ installArtworkArrival: () => undefined }));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined }));
vi.mock("./page-switch", () => ({ walk: { driven: false } }));

type Rung = { rung: string; state: string; at: number };
const DOWNLOADING: Rung[] = [{ rung: "grabbed", state: "done", at: 1790000000 }, { rung: "downloaded", state: "now", at: 1790000001 }];
const FILED: Rung[] = [{ rung: "grabbed", state: "done", at: 1790000000 }, { rung: "shelved", state: "done", at: 1790000900 }];
const card = (ladder: Rung[], journeyId: string | null) => ({
  title: "An Invented Film", kind: "movie", ids: { tmdb: 41 }, poster: null, season: null, episode: null, journeyId,
  acquisitionId: "wanted-41", mediaId: "medium-41", requesters: [{ id: "b", name: "Somebody Else" }], ladder,
});
const suggestion = (id: string) => ({
  id, title: `Invented ${id}`, kind: "movie", ids: { tmdb: 1 }, year: 2031, rating: null, poster: null,
  why: { code: "similar_to_owned", titles: ["Another"], count: 1 },
});

const SHOW = { title: "An Invented Show", kind: "show", ids: { tvdb: 77 }, year: 2031, poster: null };
const FOLLOW = { ...SHOW, status: "to_grab", owned: 0, aired: 46, nextAirDate: null, searches: 0, showStatus: null,
  addedAt: 1_925_000_000, requesters: [{ id: "b", name: "Somebody Else" }] };
const ROSTER = { accounts: [{ id: "c", name: "A Third", email: "", signInKind: "local", role: { id: "r", name: "R", kind: "ordinary", rights: [] } }], roles: [] };

const server = { rights: [] as string[], followed: true, manages: true, ladder: DOWNLOADING, journeyId: "tunnel-41" as string | null, seen: true, suggestions: [suggestion("one"), suggestion("two")], down: false, accountAfter: 0 };

/** What the network answers: the queue and the journey cut by the reader's right, as the server cuts them. */
function served(address: string): { status: number; body: unknown } {
  if (server.down) return { status: 503, body: {} };
  if (address.includes("/acquisition/to-handle"))
    return { status: 200, body: { takeable: [], inFlight: server.seen ? [card(server.ladder, server.journeyId)] : [], blocked: [], arrivals: [], outages: [] } };
  if (address.includes("/acquisition/journeys"))
    return server.seen ? { status: 200, body: server.ladder }
      : { status: 400, body: { title: "unknown", detail: "", code: "request.invalid", params: { keys: ["journeyId"] } } };
  if (address.includes("/acquisition/followed/"))
    return server.followed ? { status: 200, body: { seasons: [{ number: 1, aired: 46, owned: 0, missing: [], onItsWay: [], airedEpisodes: [] }] } } : { status: 404, body: {} };
  if (address.includes("/acquisition/followed")) return { status: 200, body: server.followed ? [FOLLOW] : [] };
  if (address.includes("/acquisition/status")) return { status: 200, body: { nextSearch: null } };
  if (address.includes("/library/membership")) return { status: 200, body: { inLibrary: false, kind: null, ids: null } };
  if (address.includes("/seasons")) return { status: 200, body: { seasons: [], tally: { owned: 0, aired: 46 } } };
  if (address.includes("/api/v1/media/")) return { status: 200, body: { ...SHOW, seasons: [] } };
  if (address.endsWith("/api/v1/accounts"))
    return server.manages ? { status: 200, body: ROSTER } : { status: 403, body: { title: "", detail: "", code: "right.missing" } };
  if (address.includes("/staging/media")) return { status: 200, body: { stuck: [], moving: [], settled: [] } };
  if (address.includes("/decisions")) return { status: 200, body: { pending: [], settled: [] } };
  if (address.includes("/acquisition/suggestions")) return { status: 200, body: { suggestions: server.suggestions, nextCursor: null } };
  if (address.includes("/auth/me"))
    return { status: 200, body: { id: "a", name: "Reader", email: "", role: { id: "r", kind: "ordinary", rights: server.rights }, forbiddenWrites: [] } };
  if (address.includes("/api/v1/acts")) return { status: 200, body: { acts: [] } };
  return { status: 200, body: [] };
}
vi.stubGlobal("fetch", async (address: string) => {
  if (server.accountAfter > 0 && address.includes("/auth/me")) await new Promise((done) => setTimeout(done, server.accountAfter));
  const { status, body } = served(address);
  const answer = { ok: status < 400, status, json: async () => body, clone: () => answer, headers: new Headers() };
  return answer;
});

const { createQueryClient, installSharedQueryClient } = await import("../lib/query-client");
const { announce } = await import("../lib/relay-events");
const doors = await import("../lib/shell-doors");
const { installPanelHost } = await import("./panel-host");
const { installLiveUpdates } = await import("./live-updates");
const { createStore } = await import("./store");
const { registerProducer } = await import("../ui/panel/contract");
const { currentQueueQuery } = await import("../lib/queue");
await import("../features/acquisition/panel-journey");
await import("../features/acquisition/panel-suggestion");
await import("../features/acquisition/panel-follow");
await import("../features/acquisition/panel-journeys");
await import("../features/account/roster-panels");
const { accountQuery, accountsQuery, heldRights } = await import("../lib/account");

const said: string[] = [];
const store = createStore();
const client = createQueryClient();
installSharedQueryClient(client);
doors.fillBridgeDoor({ pushLayer: () => undefined } as never);
doors.fillToastDoor({ show: ({ message }: { message: string }) => void said.push(message) } as never);
installPanelHost(store, client);
installLiveUpdates(client);

let sequence = 0;
const tell = (type: string) => announce({ id: `1-${(sequence += 1)}`, type, data: {} });
const drawn = () => JSON.stringify(store.read().state.panelDescriptor);
const isOpen = () => store.read().state.panelOpen === true;
const settled = () => new Promise((done) => setTimeout(done, 30));

beforeEach(async () => {
  doors.panel.close();
  client.clear();
  Object.assign(server, { rights: [], followed: true, manages: true, ladder: DOWNLOADING, journeyId: "tunnel-41", seen: true, down: false, accountAfter: 0, suggestions: [suggestion("one"), suggestion("two")] });
  said.length = 0;
});

describe("a journey's panel left open", () => {
  it("climbs with its medium, and leaves the passed step's words", async () => {
    await doors.panel.produce("ladder", "wanted-41");
    const before = drawn();
    server.ladder = FILED;
    tell("TunnelProgressed");

    await vi.waitFor(() => expect(drawn()).not.toBe(before));
    expect(isOpen()).toBe(true);
  });

  it("follows a download no journey carries yet, whose steps are its card's", async () => {
    server.journeyId = null;
    await doors.panel.produce("ladder", "wanted-41");
    const before = drawn();
    server.ladder = FILED;
    tell("GrabSucceeded");

    // THE CASE BEFORE HAS JUST READ THE QUEUE: the next read waits for its second.
    await vi.waitFor(() => expect(drawn()).not.toBe(before), 3 * LIVE_EVERY_MS);
  });

  it("closes, and says so, once the account may no longer see its medium", async () => {
    await doors.panel.produce("ladder", "wanted-41");
    expect(isOpen()).toBe(true);
    server.seen = false;
    tell("AccountRightsChanged");

    await vi.waitFor(() => expect(isOpen()).toBe(false));
    expect(said).toEqual([i18next.t("navigation.panelWithdrawn")]);
  });

  // THE PAGE UNDER IT READS THE QUEUE TOO: the event's own read of it lands first, and the panel was said « no longer in
  // progress » (two runs of the played journeys, 2027-01-02).
  it("says that the right left, not that its medium did, when the account answers after the queue", async () => {
    const leave = new QueryObserver(client, currentQueueQuery() as never).subscribe(() => undefined);
    await doors.panel.produce("ladder", "wanted-41");
    // THE CASE BEFORE HAS JUST READ THE QUEUE: the event's read would wait, and land after the account.
    await new Promise((done) => setTimeout(done, LIVE_EVERY_MS));
    Object.assign(server, { seen: false, accountAfter: 100 });
    tell("AccountRightsChanged");

    await vi.waitFor(() => expect(isOpen()).toBe(false));
    await new Promise((done) => setTimeout(done, 300));
    leave();
    expect(said).toEqual([i18next.t("navigation.panelWithdrawn")]);
  });

  it("stays while its subject is still served, and while the server answers nothing", async () => {
    await doors.panel.produce("ladder", "wanted-41");
    tell("AccountRightsChanged");
    await settled();
    expect(isOpen()).toBe(true);
    server.down = true;
    tell("AccountRightsChanged");
    await settled();
    expect(isOpen()).toBe(true);
    expect(said).toEqual([]);
  });
});

describe("a panel left open over what a withdrawn right hides", () => {
  const closes = async () => {
    await vi.waitFor(() => expect(isOpen()).toBe(false));
    expect(said).toEqual([i18next.t("navigation.panelWithdrawn")]);
  };

  // THE SHEET STILL ANSWERS THE MEDIUM, so its panel could be drawn: only the follow is hidden.
  it.each([["media", "show:tvdb:77"], ["follow", "tvdb:77"]])("closes a follow's, opened as %s", async (kind, subject) => {
    await doors.panel.produce(kind, subject);
    expect(drawn()).toContain("follow:tvdb:77");
    server.followed = false;
    tell("AccountRightsChanged");
    await closes();
  });

  it("closes another's card's, and the list of its journeys", async () => {
    for (const [kind, subject] of [["media", "movie:tmdb:41"], ["journeys", "movie:tmdb:41"], ["acquisition", "wanted-41"]]) {
      Object.assign(server, { seen: true });
      said.length = 0;
      client.clear();
      await doors.panel.produce(kind, subject);
      expect(isOpen(), kind).toBe(true);
      server.seen = false;
      tell("AccountRightsChanged");
      await closes();
    }
  });

  it("closes an account's while « Comptes » is drawn under it", async () => {
    const leave = new QueryObserver(client, accountsQuery as never).subscribe(() => undefined);
    await doors.panel.produce("roster", "c");
    expect(isOpen()).toBe(true);
    server.manages = false;
    tell("AccountRightsChanged");
    await closes();
    leave();
  });

  it("leaves the panel of a medium that named nobody's request", async () => {
    server.followed = false;
    await doors.panel.produce("media", "show:tvdb:77");
    tell("AccountRightsChanged");
    await settled();
    expect(isOpen()).toBe(true);
  });

  it("says no state of a medium nothing says where it stands", async () => {
    server.followed = false;
    await doors.panel.produce("media", "show:tvdb:77");
    expect(drawn()).toContain(SHOW.title);
    expect((store.read().state.panelDescriptor as { puce: unknown }).puce).toBeNull();
  });
});

describe("what an open panel draws beyond its needs", () => {
  // THE SECOND READ IS KNOWN FROM THE FIRST ALONE, as a follow's seasons are from its row.
  const first = { queryKey: ["probe-first"], queryFn: async () => probe.first };
  const beyond = { queryKey: ["probe-beyond"], queryFn: async () => (probe.asked += 1, probe.beyond) };
  const probe = { first: "row" as string | null, beyond: "24", asked: 0 };
  registerProducer("probe", {
    produce: (_subject, cache) => {
      const row = cache.held<string>(first.queryKey);
      return row == null ? null : { titre: row, sous: String(cache.held(beyond.queryKey)), blocs: [] } as never;
    },
    needs: [first], followsEvents: true,
    alsoReads: (_subject, cache) => (cache.held(first.queryKey) == null ? [] : [beyond]),
  });
  beforeEach(async () => {
    Object.assign(probe, { first: "row", beyond: "24", asked: 0 });
    await client.fetchQuery(first);
    await client.fetchQuery(beyond);
    await doors.panel.produce("probe", "one");
    expect(drawn()).toContain("24");
    probe.beyond = "23";
  });

  it("is asked again when a right of the account moves, and drawn", async () => {
    tell("AccountRightsChanged");
    await vi.waitFor(() => expect(drawn()).toContain("23"));
  });

  it("is asked again once when an event marks it with its need", async () => {
    probe.asked = 0;
    void client.invalidateQueries({ queryKey: beyond.queryKey });
    void client.invalidateQueries({ queryKey: first.queryKey });
    await vi.waitFor(() => expect(drawn()).toContain("23"));
    expect(probe.asked).toBe(1);
  });
});

describe("a list read under other rights", () => {
  it("is asked again while drawn, and forgotten while no screen draws it", async () => {
    const key = currentQueueQuery().queryKey;
    server.seen = false;
    const watched = new QueryObserver<{ inFlight: unknown[] }>(client, currentQueueQuery() as never);
    const leave = watched.subscribe(() => undefined);
    await vi.waitFor(() => expect(watched.getCurrentResult().data?.inFlight).toHaveLength(0));
    server.seen = true;
    tell("AccountRightsChanged");
    await vi.waitFor(() => expect(watched.getCurrentResult().data?.inFlight).toHaveLength(1));
    leave();

    server.seen = false;
    tell("AccountRightsChanged");
    await settled();
    expect(client.getQueryData(key)).toBeUndefined();
  });
});

describe("a suggestion's panel left open", () => {
  it("keeps to its own title when the list moves under it", async () => {
    // ONLY WHO MAY ASK FOR A MEDIUM IS SERVED SUGGESTIONS.
    server.rights = ["acquisition.request"];
    await client.fetchQuery(accountQuery);
    await doors.panel.produce("suggestion", "two");
    server.suggestions = [suggestion("three"), suggestion("one"), suggestion("two")];
    tell("SuggestionsChanged");
    await settled();

    expect(drawn()).toContain("Invented two");
    expect(drawn()).not.toContain("Invented one");
  });
});

describe("the acts of a panel left open", () => {
  // A CHOICE BEING MADE, OR A FIELD BEING FILLED, is left alone by events: these panels went on offering what the
  // account could no longer do, and only the refusal of the tap said so (accounts play, 2026-12-31).
  const act = { type: "actions" as const, actions: [{ text: "Do it", target: { "do-it": "1" } }] };
  const kept = { type: "actions" as const, actions: [{ text: "See it", target: { "see-it": "1" } }] };
  const field = { value: "typed", defaultValue: "", closest: () => ({}), matches: (one: string) => one !== "select" };
  registerProducer("invented-choice", {
    followsEvents: false, because: "a test's choice",
    produce: () => ({ title: "Invented", blocs: heldRights().holds("library.delete") ? [act, kept] : [kept] }) as never,
  });

  it.each([["a choice stands", null], ["a field is being filled", field]])("go with the right, where %s", async (_where, focused) => {
    server.rights = ["library.delete"];
    await client.fetchQuery(accountQuery);
    await doors.panel.produce("invented-choice", "x");
    expect(drawn()).toContain("do-it");
    Object.assign(document, { activeElement: focused });
    server.rights = [];
    tell("AccountRightsChanged");

    await vi.waitFor(() => expect(drawn()).not.toContain("do-it"));
    expect(drawn()).toContain("see-it");
    expect(isOpen()).toBe(true);
    Object.assign(document, { activeElement: null });
  });

  it("leaves a choice alone while every act of it stands", async () => {
    await client.fetchQuery(accountQuery);
    await doors.panel.produce("invented-choice", "x");
    const before = store.read().state.panelDescriptor;
    server.rights = ["library.delete"];
    tell("AccountRightsChanged");
    await settled();

    expect(store.read().state.panelDescriptor).toBe(before);
  });
});
