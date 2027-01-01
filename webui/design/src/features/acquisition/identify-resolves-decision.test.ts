// An identification from the add screen, and a candidate picked on the arbitration, APPLY the choice (row 573).
//
// WHAT WAS WRONG. Both acts went through `POST /staging/media/{id}/continue` carrying a TITLE, which the
// server logs `http_v1.staging.choice_not_applied` and applies nothing: the folder's scrape asked again
// while the screen said « identifié ». The verb that applies an identity is `POST /decisions/{id}/resolve`.
//
// WHAT MAKES THIS NON-VACUOUS. The chain is run whole with the REAL queue and the REAL add verb: only the
// network (`send`) and the screen's plumbing are stubbed, so what is asserted is the request that leaves
// and the sentence said once it answered — never what a helper returns.
import type { FolderIdentity, IdentityTarget } from "../../lib/library-identity";
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

const verbs = vi.hoisted(() => new Map<string, (value: string, element?: HTMLElement) => void>());
const sent = vi.hoisted(() => [] as { method: string; address: string; body: unknown }[]);
const answer = vi.hoisted(() => ({ refuse: false as boolean | object, body: { ok: true } as object }));
// What the SERVER answers the decisions read with.
const server = vi.hoisted(() => ({ pending: [] as unknown[], settled: [] as unknown[], fails: false as boolean | object }));
const said = vi.hoisted(() => [] as string[]);
// Whether the network takes no write: the outbox keeps it. And who hears what it kept leave.
const outbox = vi.hoisted(() => ({ keeps: false, heard: [] as ((left: Record<string, unknown>) => unknown)[] }));
// What became of the screens: the panel closed, the search left. And where the reader is.
const moves = vi.hoisted(() => ({ made: [] as string[], at: "/add" }));
const state = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));

// THE SENTENCE IS ITS KEY: what is asserted is which sentence is said, not how fr.json words it.
vi.mock("i18next", () => ({ default: { t: (key: string) => key, exists: (key: string) => key.endsWith("decision.not_pending") } }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element?: HTMLElement) => void) => void verbs.set(name, act),
}));
vi.mock("../../lib/query-client", () => {
  const send = async (method: string, address: string, body: unknown) => {
    sent.push({ method, address, body });
    if (outbox.keeps) return Symbol.for("test-held");
    if (answer.refuse) throw answer.refuse === true ? new Error("refused") : answer.refuse;
    return answer.body;
  };
  return {
  HELD: Symbol.for("test-held"),
  sharedQueryClient: undefined,
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  read: async () => {
    if (server.fails) throw server.fails === true ? new TypeError("network down") : server.fails;
    return { pending: server.pending, settled: server.settled };
  },
  send,
  keepWrite: async (method: string, address: string, body: unknown) => (
    { send: () => send(method, address, body), drop: async () => undefined }),
  onReplayed: (listener: (left: Record<string, unknown>) => unknown) => void outbox.heard.push(listener),
  };
});
// The decisions are read by rights (`decision-queries.ts`): the account is not this file's subject.
vi.mock("../../lib/account", () => ({ useRights: () => ({ known: true, holds: () => true, holdsAny: () => true }) }));
vi.mock("../../lib/follow-key", () => ({ followKeyOfTitle: async () => "tvdb:1", followSegment: encodeURIComponent }));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: state.current }), touch: () => undefined, write: () => undefined },
}));
vi.mock("../../lib/navigation-entry", async (original) => ({
  ...(await original<typeof import("../../lib/navigation-entry")>()),
  entriesAbovePage: () => 0,
}));
vi.mock("../../lib/navigate", () => ({ currentPathname: () => moves.at }));
vi.mock("./plex-verbs", () => ({ heldMatch: () => null, answerMatch: async () => undefined }));
vi.mock("./add-visit", () => ({ identifying: () => true, markAdded: () => undefined }));
vi.mock("./follow-verbs", () => ({ followVerbs: {} }));
vi.mock("./queries", () => ({ followActions: undefined }));
const SHOW = { title: "Chernobyl", kind: "show", ids: { tvdb: 360893, tmdb: 87108 } };
const found = vi.hoisted(() => ({ results: [] as unknown[] }));
vi.mock("./search-queries", () => ({ searchResults: () => found }));

const doors = await import("../../lib/shell-doors");
doors.fillToastDoor({ show: ({ message }: { message: string }) => void said.push(message) } as unknown as Parameters<
  typeof doors.fillToastDoor
>[0]);
doors.fillPanelDoor({ close: () => void moves.made.push("panel closed") } as unknown as Parameters<typeof doors.fillPanelDoor>[0]);
doors.fillBridgeDoor({ back: () => undefined, rewind: () => void moves.made.push("search left") } as unknown as Parameters<
  typeof doors.fillBridgeDoor
>[0]);
const { installQueueActions, queueKey, stagingKey } = await import("../../lib/queue");
const { installDecisionLookup } = await import("./decision-queries");
const { identityQuery } = await import("../../lib/library-identity");
await import("./add-verbs");
await import("./resolution-verbs");

const FOLDER = "Chernobyl.2019.S01.1080p";
const MEDIUM = "0123456789abcdef";
const DECISION = "decision-7";
const CARD = { title: FOLDER, mediaId: MEDIUM };

/** Lets the sends and the sentences that follow them settle. */
const settled = () => new Promise((resolve) => setTimeout(resolve, 20));

// A DECISION OFFERING TWO CANDIDATES OF ONE TITLE: two series with the same name, told apart by their ids.
const WAITING = {
  id: DECISION,
  folder: FOLDER,
  mediaId: MEDIUM,
  candidates: [
    { title: "Chernobyl", provider: "tvdb", id: 360893 },
    { title: "Chernobyl", provider: "tmdb", id: 87108 },
  ],
};

/**
 * The queue's cache with the stuck folder, and where the decisions stand.
 *
 * @param decisions `cached`: the decision is in the cache; `unloaded`: the cache never read the decisions and
 *   the server holds it; `none`: no decision waits, in the cache or on the server.
 * @returns The cache.
 */
function arrange(decisions: "cached" | "unloaded" | "none"): QueryClient {
  const client = new QueryClient();
  client.setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [], takeable: [] });
  client.setQueryData(stagingKey(""), { stuck: [CARD], moving: [], settled: [] });
  server.pending = decisions === "none" ? [] : [WAITING];
  if (decisions !== "unloaded") {
    client.setQueryData(["/api/v1/decisions/"], { pending: server.pending, settled: [] });
  }
  installQueueActions(client);
  return client;
}

// A FILED MEDIUM IN CORRECTION (« Corriger » on its library sheet): its decision and its card name NO staged
// medium, the folder left the staging; the journey is what both serve.
const LIBRARY_FOLDER = "/disk/films/Chernobyl (2019)";
const JOURNEY = "journey-of-the-correction";
const FILED_CARD = { title: "Chernobyl", mediaId: null, journeyId: JOURNEY };
const FILED = { ...WAITING, folder: LIBRARY_FOLDER, mediaId: null, journeyId: JOURNEY };

/** What its screen showed before the choice: the files that leave the folder, and their state. */
const SHOWN = {
  kind: "show", title: "Chernobyl", year: 2019, seen: "state-shown", candidates: [],
  folders: [{ path: LIBRARY_FOLDER, disk: "disk", files: [{ name: "tvshow.nfo", part: "sheet" }], standing: null }],
} as unknown as FolderIdentity;

/**
 * The queue's cache with a filed medium whose correction waits.
 *
 * @returns The cache.
 */
function arrangeFiled(): QueryClient {
  const client = new QueryClient();
  client.setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [FILED_CARD], takeable: [] });
  client.setQueryData(stagingKey(""), { stuck: [FILED_CARD], moving: [], settled: [] });
  server.pending = [FILED];
  client.setQueryData(["/api/v1/decisions/"], { pending: [FILED], settled: [] });
  client.setQueryData(identityQuery({ decisionId: DECISION }).queryKey, SHOWN);
  installQueueActions(client);
  installDecisionLookup(client);
  return client;
}

beforeEach(() => {
  found.results = [SHOW];
  server.fails = false;
  outbox.keeps = false;
  sent.length = 0;
  said.length = 0;
  Object.assign(moves, { made: [], at: "/add" });
  answer.refuse = false;
  answer.body = { ok: true };
  server.settled = [];
  state.current = { resolveTarget: FOLDER, resolveMedium: MEDIUM, page: "add" };
});

describe("an identification from the add screen", () => {
  it("resolves the pending decision with the result's ids, and says « identifié » once it answered", async () => {
    arrange("cached");

    verbs.get("add")?.("0");
    await settled();

    expect(sent).toEqual([
      {
        method: "POST",
        address: `/api/v1/decisions/${DECISION}/resolve`,
        body: { provider: "tvdb", providerId: 360893, via: "search_override", title: "Chernobyl" },
      },
    ]);
    expect(said.some((message) => message.endsWith("acquisition.identified"))).toBe(true);
  });

  it("says the refusal, not « identifié », when the layer refuses, and puts the folder back", async () => {
    const client = arrange("cached");
    answer.refuse = true;

    verbs.get("add")?.("0");
    await settled();

    expect(said.some((message) => message.endsWith("acquisition.identified"))).toBe(false);
    expect(said.some((message) => message.endsWith("acquisition.identifyRefused"))).toBe(true);
    expect(client.getQueryData<{ stuck: unknown[] }>(stagingKey(""))?.stuck).toEqual([CARD]);
  });

  // A refused correction left its search for the library's list, to start again from the sheet (dev, 2026-12-29).
  it("leaves the search once it is taken, never at the tap", async () => {
    arrange("cached");
    verbs.get("add")?.("0");
    expect(moves.made).toEqual([]);
    await settled();
    expect(moves.made).toEqual(["panel closed", "search left"]);
  });

  it("stays on the search where the layer refuses", async () => {
    arrange("cached");
    answer.refuse = true;
    verbs.get("add")?.("0");
    await settled();
    expect(moves.made).toEqual(["panel closed"]);
  });

  it("moves nobody who left the search while the layer answered", async () => {
    arrange("cached");
    verbs.get("add")?.("0");
    moves.at = "/media";
    await settled();
    expect(moves.made).toEqual([]);
  });

  it("only continues the folder where no decision waits on it", async () => {
    arrange("none");

    verbs.get("add")?.("0");
    await settled();

    expect(sent.map(({ address }) => address)).toEqual([`/api/v1/staging/media/${MEDIUM}/continue`]);
  });

  it("says it only continued, never « identifié », where no decision waits on the folder", async () => {
    arrange("none");

    verbs.get("add")?.("0");
    await settled();

    expect(said.some((message) => message.endsWith("acquisition.identified"))).toBe(false);
    expect(said.some((message) => message.endsWith("acquisition.continuedNotIdentified"))).toBe(true);
  });

  it("asks the server for the decisions when the cache never read them, and resolves what waits", async () => {
    arrange("unloaded");

    verbs.get("add")?.("0");
    await settled();

    expect(sent.map(({ address }) => address)).toEqual([`/api/v1/decisions/${DECISION}/resolve`]);
    expect(said.some((message) => message.endsWith("acquisition.identified"))).toBe(true);
  });
});

// The replay of 2026-12-28: « Associer » on a film over a show's folder said that no decision waited on it. TVDB numbers
// its films and its shows apart: 348598 names one of each.
describe("a result of the other kind than the folder's medium", () => {
  const FILM = { title: "Chernobyl: The Film", kind: "movie", ids: { tvdb: 360893 } };

  it.each([
    ["a film on a show's folder", "cached", "show", FILM, "folderHoldsShow"],
    ["a film TMDB names", "cached", "show", { ...FILM, ids: { tmdb: 12 } }, "folderHoldsShow"],
    ["a film, the decisions not read yet", "unloaded", "show", FILM, "folderHoldsShow"],
    ["a show on a film's folder", "cached", "movie", SHOW, "folderHoldsFilm"],
    ["a film TVDB alone names, on a film's folder", "cached", "movie", FILM, "filmWithoutTmdb"],
  ] as const)("sends nothing and says why: %s", async (_what, decisions, kind, result, sentence) => {
    const client = arrange(decisions);
    server.pending = [{ ...WAITING, kind }];
    if (decisions === "cached") client.setQueryData(["/api/v1/decisions/"], { pending: server.pending, settled: [] });
    found.results = [result];

    verbs.get("add")?.("0");
    await settled();

    expect(sent).toEqual([]);
    expect(said).toEqual([`verbs.acquisition.${sentence}`]);
    expect(client.getQueryData<{ stuck: unknown[] }>(stagingKey(""))?.stuck).toEqual([CARD]);
  });

  it("says it of a filed medium in correction too", async () => {
    const client = arrangeFiled();
    client.setQueryData(["/api/v1/decisions/"], { pending: [{ ...FILED, kind: "show" }], settled: [] });
    state.current = { resolveTarget: LIBRARY_FOLDER, resolveMedium: undefined, page: "add" };
    found.results = [FILM];

    verbs.get("add")?.("0");
    await settled();

    expect([sent, said]).toEqual([[], ["verbs.acquisition.folderHoldsShow"]]);
  });

  it("says that a result with no id cannot be associated, and leaves the folder where it is", async () => {
    const client = arrange("cached");
    found.results = [{ ...FILM, ids: {} }];

    verbs.get("add")?.("0");
    await settled();

    expect([sent, said]).toEqual([[], ["verbs.acquisition.resultWithoutId"]]);
    expect(client.getQueryData<{ stuck: unknown[] }>(stagingKey(""))?.stuck).toEqual([CARD]);
  });

  // Offline, « Associer » said that the server had refused, and nothing was kept.
  it.each([
    ["the network takes no write: it is kept, and said kept", true, "verbs.acquisition.held"],
    ["the network came back in between", false, "verbs.acquisition.decisionsUnread"],
  ])("sends the folder on when the decisions could not be read: %s", async (_what, keeps, sentence) => {
    const client = arrange("unloaded");
    client.setDefaultOptions({ queries: { retry: false } });
    server.fails = true;
    outbox.keeps = keeps;

    verbs.get("add")?.("0");
    await settled();

    expect(sent).toEqual([{
      method: "POST", address: `/api/v1/staging/media/${MEDIUM}/continue`, body: { outcome: "resolved", choice: "Chernobyl" },
    }]);
    expect(said).toEqual([sentence]);
  });

  it("says, once what was kept has left, that the choice is to be made again", () => {
    const left = { path: `/api/v1/staging/media/${MEDIUM}/continue`, body: { outcome: "resolved", choice: "Chernobyl" }, answer: { ok: true } };
    outbox.heard.forEach((hear) => hear(left));
    expect(said).toEqual(["verbs.acquisition.keptNotIdentified"]);
    outbox.heard.forEach((hear) => hear({ ...left, body: { outcome: "left" } }));
    outbox.heard.forEach((hear) => hear({ ...left, path: "/api/v1/decisions/7/resolve" }));
    outbox.heard.forEach((hear) => hear({ ...left, answer: undefined, failure: { status: 404 } }));
    expect(said).toHaveLength(1);
  });

  it("says the server's own refusal of the decisions read, and sends nothing", async () => {
    const client = arrange("unloaded");
    client.setDefaultOptions({ queries: { retry: false } });
    server.fails = { status: 500, title: "x", code: "internal", params: {} };

    verbs.get("add")?.("0");
    await settled();

    expect(sent).toEqual([]);
    expect(said).toHaveLength(1);
  });
});

describe("a folder left as it is", () => {
  it("is associated through the decision that was dismissed, never merely continued", async () => {
    arrange("none");
    server.settled = [{ ...WAITING, state: "dismissed" }];

    verbs.get("add")?.("0");
    await settled();

    expect(sent.map(({ address }) => address)).toEqual([`/api/v1/decisions/${DECISION}/resolve`]);
  });

  it("is not taken for a decision resolved already", async () => {
    arrange("none");
    server.settled = [{ ...WAITING, state: "resolved" }];

    verbs.get("add")?.("0");
    await settled();

    expect(sent.map(({ address }) => address)).toEqual([`/api/v1/staging/media/${MEDIUM}/continue`]);
  });
});

describe("a refusal", () => {
  it("is said with the server's reason", async () => {
    arrange("cached");
    answer.refuse = { status: 409, code: "decision.not_pending" };

    verbs.get("add")?.("0");
    await settled();

    expect(said).toEqual(["refusals.decision.not_pending"]);
  });
});

describe("a candidate picked on the arbitration", () => {
  /**
   * Taps a candidate's « Choisir » as the card draws it: its title in the value, its provider and id on the element.
   *
   * @param provider The candidate's provider.
   * @param providerId The candidate's id.
   */
  async function pickCandidate(provider: string, providerId: string): Promise<void> {
    vi.stubGlobal("window", globalThis);
    vi.useFakeTimers();
    vi.stubGlobal("window", globalThis);
    try {
      verbs.get("resolve")?.("Chernobyl", { dataset: { provider, providerId } } as unknown as HTMLElement);
      await vi.advanceTimersByTimeAsync(7_100);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
      vi.unstubAllGlobals();
    }
  }

  it("resolves with the candidate TAPPED when two candidates share a title, reached by a pick", async () => {
    arrange("cached");

    await pickCandidate("tmdb", "87108");

    expect(sent).toEqual([
      {
        method: "POST",
        address: `/api/v1/decisions/${DECISION}/resolve`,
        body: { provider: "tmdb", providerId: 87108, via: "pick", title: "Chernobyl" },
      },
    ]);
  });

  it("says the choice taken at the tap, and identified only once the server answered", async () => {
    arrange("cached");
    const atTheTap: string[] = [];
    const taps = pickCandidate("tmdb", "87108");
    atTheTap.push(...said);
    await taps;

    expect(atTheTap).toEqual(["verbs.acquisition.chosen"]);
    expect(said).toEqual(["verbs.acquisition.chosen", "verbs.acquisition.identified"]);
  });

  it("says why the server refused it", async () => {
    arrange("cached");
    answer.refuse = { status: 409, code: "decision.not_pending" };

    await pickCandidate("tmdb", "87108");

    expect(said).toEqual(["verbs.acquisition.chosen", "refusals.decision.not_pending"]);
  });

  it("only continues the folder when the tap carries no identity, never guessing one from the title", async () => {
    arrange("cached");
    vi.stubGlobal("window", globalThis);
    vi.useFakeTimers();
    vi.stubGlobal("window", globalThis);
    try {
      verbs.get("resolve")?.("Chernobyl", { dataset: {} } as unknown as HTMLElement);
      await vi.advanceTimersByTimeAsync(7_100);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
      vi.unstubAllGlobals();
    }

    expect(sent.map(({ address }) => address)).toEqual([`/api/v1/staging/media/${MEDIUM}/continue`]);
  });
});

// D2 of the replay of 2026-12-28: every pick on a filed medium said « le serveur a refusé », and no request had left.
describe("the correction of a filed medium, which no staged medium names", () => {
  // OPENED FROM ITS LIBRARY SHEET, on the folder the server returned; FROM « À TRAITER », on the card's title.
  it.each([
    ["the library folder", LIBRARY_FOLDER, undefined],
    ["the card's title", "Chernobyl", null],
  ])("sends the association found by hand to its decision, opened on %s", async (_from, target, medium) => {
    const client = arrangeFiled();
    // A card that names no staged medium still carries its journey, which is what its decision shares with it.
    state.current = { resolveTarget: target, resolveMedium: medium, resolveJourney: medium === null ? FILED.journeyId : undefined, page: "add" };

    verbs.get("add")?.("0");
    // THE CARD LEAVES AT THE TAP, as a staged folder's does.
    expect(client.getQueryData<{ stuck: unknown[] }>(stagingKey(""))?.stuck).toEqual([]);
    await settled();

    expect(sent).toEqual([{
      method: "POST",
      address: "/api/v1/library/identity",
      body: { decisionId: DECISION, provider: "tvdb", providerId: 360893, via: "search_override", title: "Chernobyl", seen: "state-shown" },
    }]);
    expect(said.at(-1)).toBe("verbs.acquisition.identified");
  });

  // THE CHOICE MOVES THEM: nothing leaves over files the reader was not shown.
  it("sends nothing while the files it moves have not been shown, and says so", async () => {
    const client = arrangeFiled();
    client.removeQueries({ queryKey: identityQuery({ decisionId: DECISION }).queryKey });
    state.current = { resolveTarget: LIBRARY_FOLDER, resolveMedium: undefined, page: "add" };

    verbs.get("add")?.("0");
    await settled();

    expect([sent, said]).toEqual([[], ["verbs.decision.filesUnseen"]]);
  });

  it.each([
    ["its sheet's medium", { ref: { provider: "tvdb", providerId: "1" }, kind: "show" }],
    ["its folder", { folder: LIBRARY_FOLDER }],
  ] as [string, IdentityTarget][])("corrects a medium no decision names, by %s", async (_by, target) => {
    const client = arrangeFiled();
    client.setQueryData(["/api/v1/decisions/"], { pending: [], settled: [] });
    client.setQueryData(identityQuery(target).queryKey, SHOWN);
    state.current = {
      resolveTarget: LIBRARY_FOLDER, resolveMedium: undefined, page: "add", resolveCorrection: { folder: LIBRARY_FOLDER, target },
    };

    verbs.get("add")?.("0");
    await settled();

    expect(sent).toEqual([{
      method: "POST", address: "/api/v1/library/identity",
      body: { ...target, provider: "tvdb", providerId: 360893, via: "search_override", title: "Chernobyl", seen: "state-shown" },
    }]);
    // READ AGAIN IF IT IS OPENED AGAIN: what was shown is no longer there.
    expect(client.getQueryData(identityQuery(target).queryKey)).toBeUndefined();
  });

  it("never says « identified » of a medium one of whose folders was left as it was", async () => {
    arrangeFiled();
    state.current = { resolveTarget: LIBRARY_FOLDER, resolveMedium: undefined, page: "add" };
    answer.body = { corrected: 1, folders: 2 };

    verbs.get("add")?.("0");
    await settled();

    expect(said).toEqual(["verbs.decision.partlyCorrected"]);
  });

  // Sent offline, or once its page was left, the same answer said « identifié » of the folder left as it was.
  it.each([
    [{ corrected: 1, folders: 2 }, "verbs.decision.partlyCorrected"],
    [{ corrected: 2, folders: 2 }, "verbs.acquisition.keptIdentified"],
  ])("says what a choice kept by the outbox came to: %o", async (reached, sentence) => {
    const left = {
      path: "/api/v1/library/identity", answer: reached,
      body: { provider: "tvdb", providerId: 360893, via: "search_override", title: "Chernobyl", seen: "state-shown" },
    };
    outbox.heard.forEach((hear) => hear(left));
    await settled();
    expect(said).toEqual([sentence]);
  });

  // The replay of 2026-12-29: « le scrape reprend » was said of a correction a run at work held back.
  it.each([
    ["a filed medium", { corrected: 1, folders: 1, queued: true }, arrangeFiled, LIBRARY_FOLDER],
    ["a staged one", { state: "resolved", queued: true }, () => arrange("cached"), FOLDER],
  ] as const)("says that the choice waits its turn, never that it resumes: %s", async (_what, body, opened, target) => {
    opened();
    state.current = { resolveTarget: target, resolveMedium: target === FOLDER ? MEDIUM : undefined, page: "add" };
    answer.body = body;

    verbs.get("add")?.("0");
    await settled();

    expect(said).toEqual(["acts.taken"]);
  });

  it("says that a choice kept by the outbox waits its turn", async () => {
    const left = {
      path: "/api/v1/library/identity", answer: { corrected: 1, folders: 1, queued: true },
      body: { provider: "tvdb", providerId: 360893, via: "search_override", title: "Chernobyl", seen: "state-shown" },
    };
    outbox.heard.forEach((hear) => hear(left));
    await settled();
    expect(said).toEqual(["verbs.acquisition.keptWaits"]);
  });

  it("puts the card back when the server refuses", async () => {
    const client = arrangeFiled();
    state.current = { resolveTarget: LIBRARY_FOLDER, resolveMedium: undefined, page: "add" };
    answer.refuse = true;

    verbs.get("add")?.("0");
    await settled();

    expect(sent).toHaveLength(1);
    expect(client.getQueryData<{ stuck: unknown[] }>(stagingKey(""))?.stuck).toEqual([FILED_CARD]);
  });

  it("sends the candidate picked, once its undo has passed", async () => {
    arrangeFiled();
    state.current = { resolveTarget: LIBRARY_FOLDER, resolveMedium: undefined, page: "add" };
    vi.useFakeTimers();
    vi.stubGlobal("window", globalThis);
    try {
      verbs.get("resolve")?.("Chernobyl", { dataset: { provider: "tmdb", providerId: "87108" } } as unknown as HTMLElement);
      expect(sent).toEqual([]);
      await vi.advanceTimersByTimeAsync(8000);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }

    expect(sent.map(({ address, body }) => [address, body])).toEqual([[
      "/api/v1/library/identity",
      { decisionId: DECISION, provider: "tmdb", providerId: 87108, via: "pick", title: "Chernobyl", seen: "state-shown" },
    ]]);
  });

  it("leaves it as it is by dismissing its decision", async () => {
    arrangeFiled();
    state.current = { resolveTarget: LIBRARY_FOLDER, resolveMedium: undefined, page: "add" };

    verbs.get("leave")?.(LIBRARY_FOLDER);
    await settled();

    expect(sent.map(({ address }) => address)).toEqual([`/api/v1/decisions/${DECISION}/dismiss`]);
    expect(said.at(-1)).toBe("verbs.acquisition.left");
  });
});
