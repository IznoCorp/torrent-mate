// « Ne plus attendre cet épisode »: drawn on a followed show's episode whose complete download is never filed, never on
// a film nor a one-off (their request ends by « Abandonner la demande ») nor on a card the triage does not leave; the
// confirmation sends `setEpisodeAside` to the follow's own key with the season and the episode, then reads the queue
// and the follows again — or says it is held, refused, or failed, and throws nothing.
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import { rightsOf, type Right } from "../../lib/rights";
import type { Schemas } from "../../lib/contract-schemas";

const opened: DialogDescriptor[] = [];
const said: string[] = [];
const invalidated: unknown[] = [];
const sent: { address: string; body: unknown }[] = [];
let closed = 0;
let refusal: unknown = null;
let answer: unknown;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  read: async () => [],
  send: async (method: string, address: string, body: unknown) => {
    sent.push({ address: `${method} ${address}`, body });
    if (refusal !== null) throw refusal;
    return answer;
  },
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  sharedQueryClient: {
    getQueriesData: () => [],
    invalidateQueries: async (filters: unknown) => void invalidated.push(filters),
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  panel: { close: () => void (closed += 1) },
  icons: { trash: "trash" },
}));
const verbs = new Map<string, (value: string, element: HTMLElement) => void>();
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => void verbs.set(name, act),
}));

const { episodeSetAsideAction, episodeSetAsideCardAct, setAsideUnit, setEpisodeAside } = await import("./episode-set-aside");
const { offeredActs } = await import("./act-rights");

/** The signed-in account. */
const ME = "me";

/** A followed show's episode whose download is complete and kept for seeding only: the card the act stands on. */
const LEFT_EPISODE = {
  journeyId: null,
  ids: { tvdb: 123 },
  kind: "show",
  season: 2,
  episode: 5,
  requesters: [{ id: ME, via: "follow" }],
  ladder: [
    { rung: "requested", state: "done" },
    { rung: "grabbed", state: "done" },
    { rung: "arrived", state: "waiting", reason: "kept_for_seeding" },
  ],
};

const ADDRESS = "POST /api/v1/acquisition/followed/tvdb%3A123/seasons/2/set-aside";

const account = (...rights: Right[]) =>
  rightsOf({
    id: ME,
    name: "me",
    email: "me@example.invalid",
    avatar: "",
    role: { id: "r", name: "r", kind: "ordinary", rights } as Schemas["Role"],
    signInKind: "plex",
    language: "en",
    forbiddenWrites: [],
  });

beforeEach(() => {
  opened.length = 0;
  said.length = 0;
  invalidated.length = 0;
  sent.length = 0;
  closed = 0;
  refusal = null;
  answer = { title: "Silo" };
});

describe("the card that offers the act", () => {
  it("is a followed show's episode the triage leaves: its key, its season and its episode", () => {
    expect(setAsideUnit(LEFT_EPISODE)).toEqual({ key: "tvdb:123", season: 2, episode: 5 });
  });

  it("sets a whole season aside for a season card", () => {
    expect(setAsideUnit({ ...LEFT_EPISODE, episode: null })).toEqual({ key: "tvdb:123", season: 2, episode: null });
  });

  it("is never a film, a one-off, nor a card the triage does not leave", () => {
    expect(setAsideUnit({ ...LEFT_EPISODE, kind: "movie" })).toBeNull();
    expect(setAsideUnit({ ...LEFT_EPISODE, requesters: [{ id: ME, via: "request" }] })).toBeNull();
    // A REMOVED FOLLOW HAS NOTHING TO SET ASIDE IN: the server finds no show to mark, and the request ends whole.
    expect(setAsideUnit({ ...LEFT_EPISODE, requesters: [{ id: ME, via: "followRemoved" }] })).toBeNull();
    expect(setAsideUnit({ ...LEFT_EPISODE, requesters: [{ id: ME, via: "requestRemoved" }] })).toBeNull();
    expect(setAsideUnit({ ...LEFT_EPISODE, ladder: [{ rung: "arrived", state: "now" }] })).toBeNull();
    expect(setAsideUnit({ ...LEFT_EPISODE, ids: null })).toBeNull();
  });

  it("wears its words on the foot and in the panel, and carries what the server is asked with", () => {
    const foot = episodeSetAsideCardAct(LEFT_EPISODE, "Silo");
    expect(foot?.label).toBe("Ne plus attendre cet épisode"); // french-ok: the catalogue's own words, asserted
    expect(foot?.attributes).toEqual({
      "data-episode-set-aside": "Silo",
      "data-follow-key": "tvdb:123",
      "data-set-aside-season": "2",
      "data-set-aside-episode": "5",
    });
    expect(episodeSetAsideAction(LEFT_EPISODE, "Silo")?.target).toEqual({
      "episode-set-aside": "Silo", "follow-key": "tvdb:123", "set-aside-season": "2", "set-aside-episode": "5",
    });
    expect(episodeSetAsideCardAct({ ...LEFT_EPISODE, kind: "movie" }, "Dune")).toBeUndefined();
  });

  it("is offered to a pilot of its own acquisition, never without the right", () => {
    const acts = [episodeSetAsideCardAct(LEFT_EPISODE, "Silo") ?? null];
    expect(offeredActs(acts, LEFT_EPISODE, account("acquisition.pilot.own"))).toEqual(acts);
    expect(offeredActs(acts, LEFT_EPISODE, account("acquisition.request"))).toEqual([]);
  });
});

describe("the tap", () => {
  it("opens a confirmation that names the episode and sends nothing", () => {
    const element = {
      dataset: { followKey: "tvdb:123", setAsideSeason: "2", setAsideEpisode: "5" },
    } as unknown as HTMLElement;
    verbs.get("episode-set-aside")?.("Silo", element);
    expect(opened).toHaveLength(1);
    expect(opened[0].heading).toBe("Ne plus attendre S02E05 de « Silo » ?"); // french-ok: the catalogue's own words, asserted
    expect(sent).toEqual([]);
  });
});

describe("the act", () => {
  const unit = { key: "tvdb:123", season: 2, episode: 5 };

  it("asks the server with the season and the episode, then says it and reads the queue and the follows again", async () => {
    // TAPPED IN AN OPEN PANEL, as the panel host counts it: the one the answer closes.
    (await import("../../lib/panel-opening")).panelOpened();
    await setEpisodeAside("Silo", unit);
    expect(sent).toEqual([{ address: ADDRESS, body: { episode: 5 } }]);
    expect(said).toEqual(["S02E05 de « Silo » n'est plus attendu : son torrent reste en partage, rien n'est supprimé."]); // french-ok: the catalogue's own words, asserted
    expect(invalidated).toEqual([
      { queryKey: ["/api/v1/acquisition/to-handle"] },
      { queryKey: ["/api/v1/acquisition/followed"] },
    ]);
    expect(closed).toBe(1);
  });

  it("says it is held when the outbox keeps it, and reads nothing again", async () => {
    answer = Symbol.for("test-held");
    await setEpisodeAside("Silo", unit);
    expect(said[0]).toContain("Hors connexion"); // french-ok: the catalogue's own words, asserted
    expect(invalidated).toEqual([]);
    expect(closed).toBe(0);
  });

  it("says a refusal, and a network that did not answer, each in its own words", async () => {
    refusal = { status: 403, code: "acquisition.not_requester" };
    await setEpisodeAside("Silo", unit);
    refusal = new Error("offline");
    await setEpisodeAside("Silo", unit);
    expect(said).toHaveLength(2);
    expect(said[1]).toContain("pas répondu"); // french-ok: the rendered words
    expect(closed).toBe(0);
  });

  it("refuses an act that carried no key, and sends nothing", async () => {
    await setEpisodeAside("Silo", null);
    expect(sent).toEqual([]);
    expect(said).toHaveLength(1);
  });
});
