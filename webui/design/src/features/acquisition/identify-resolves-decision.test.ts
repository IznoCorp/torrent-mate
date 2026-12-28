// An identification from the add screen, and a candidate picked on the arbitration, APPLY the choice (row 573).
//
// WHAT WAS WRONG. Both acts went through `POST /staging/media/{id}/continue` carrying a TITLE, which the
// server logs `http_v1.staging.choice_not_applied` and applies nothing: the folder's scrape asked again
// while the screen said « identifié ». The verb that applies an identity is `POST /decisions/{id}/resolve`.
//
// WHAT MAKES THIS NON-VACUOUS. The chain is run whole with the REAL queue and the REAL add verb: only the
// network (`send`) and the screen's plumbing are stubbed, so what is asserted is the request that leaves
// and the sentence said once it answered — never what a helper returns.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

const verbs = vi.hoisted(() => new Map<string, (value: string, element?: HTMLElement) => void>());
const sent = vi.hoisted(() => [] as { method: string; address: string; body: unknown }[]);
const answer = vi.hoisted(() => ({ refuse: false as boolean | object }));
// What the SERVER answers the decisions read with.
const server = vi.hoisted(() => ({ pending: [] as unknown[], settled: [] as unknown[] }));
const said = vi.hoisted(() => [] as string[]);
const state = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));

// THE SENTENCE IS ITS KEY: what is asserted is which sentence is said, not how fr.json words it.
vi.mock("i18next", () => ({ default: { t: (key: string) => key, exists: (key: string) => key.endsWith("decision.not_pending") } }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element?: HTMLElement) => void) => void verbs.set(name, act),
}));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  read: async () => ({ pending: server.pending, settled: server.settled }),
  send: async (method: string, address: string, body: unknown) => {
    sent.push({ method, address, body });
    if (answer.refuse) throw answer.refuse === true ? new Error("refused") : answer.refuse;
    return { ok: true };
  },
}));
vi.mock("../../lib/follow-key", () => ({ followKeyOfTitle: async () => "tvdb:1", followSegment: encodeURIComponent }));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: state.current }), touch: () => undefined, write: () => undefined },
}));
vi.mock("../../lib/navigation-entry", async (original) => ({
  ...(await original<typeof import("../../lib/navigation-entry")>()),
  entriesAbovePage: () => 0,
}));
vi.mock("./plex-verbs", () => ({ heldMatch: () => null, answerMatch: async () => undefined }));
vi.mock("./add-visit", () => ({ identifying: () => true, markAdded: () => undefined }));
vi.mock("./follow-verbs", () => ({ followVerbs: {} }));
vi.mock("./queries", () => ({ followActions: undefined }));
vi.mock("./search-queries", () => ({
  searchResults: () => ({
    results: [{ title: "Chernobyl", kind: "show", ids: { tvdb: 360893, tmdb: 87108 } }],
  }),
}));

const doors = await import("../../lib/shell-doors");
doors.fillToastDoor({ show: ({ message }: { message: string }) => void said.push(message) } as unknown as Parameters<
  typeof doors.fillToastDoor
>[0]);
doors.fillPanelDoor({ close: () => undefined } as unknown as Parameters<typeof doors.fillPanelDoor>[0]);
doors.fillBridgeDoor({ back: () => undefined, rewind: () => undefined } as unknown as Parameters<
  typeof doors.fillBridgeDoor
>[0]);
const { installQueueActions, queueKey, stagingKey } = await import("../../lib/queue");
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

beforeEach(() => {
  sent.length = 0;
  said.length = 0;
  answer.refuse = false;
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
        body: { provider: "tvdb", providerId: 360893, via: "search_override" },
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
    try {
      verbs.get("resolve")?.("Chernobyl", { dataset: { provider, providerId } } as unknown as HTMLElement);
      await vi.advanceTimersByTimeAsync(7_100);
    } finally {
      vi.useRealTimers();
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
        body: { provider: "tmdb", providerId: 87108, via: "pick" },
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
    try {
      verbs.get("resolve")?.("Chernobyl", { dataset: {} } as unknown as HTMLElement);
      await vi.advanceTimersByTimeAsync(7_100);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }

    expect(sent.map(({ address }) => address)).toEqual([`/api/v1/staging/media/${MEDIUM}/continue`]);
  });
});
