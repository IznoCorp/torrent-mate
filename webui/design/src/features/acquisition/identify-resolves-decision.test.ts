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
const answer = vi.hoisted(() => ({ refuse: false }));
const said = vi.hoisted(() => [] as string[]);
const state = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));

// THE SENTENCE IS ITS KEY: what is asserted is which sentence is said, not how fr.json words it.
vi.mock("i18next", () => ({ default: { t: (key: string) => key, exists: () => false } }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string) => void) => void verbs.set(name, act),
}));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  isRequestFailure: () => false,
  read: async () => [],
  send: async (method: string, address: string, body: unknown) => {
    sent.push({ method, address, body });
    if (answer.refuse) throw new Error("refused");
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
vi.mock("./add-visit", () => ({ identifying: () => true, markAdded: () => undefined, forgetAdded: () => undefined }));
vi.mock("./follow-verbs", () => ({ followVerbs: {} }));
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

const FOLDER = "Chernobyl.2019.S01.1080p";
const MEDIUM = "0123456789abcdef";
const DECISION = "decision-7";
const CARD = { title: FOLDER, mediaId: MEDIUM };

/** Lets the sends and the sentences that follow them settle. */
const settled = () => new Promise((resolve) => setTimeout(resolve, 20));

/**
 * The queue's cache with the stuck folder and its pending decision.
 *
 * @param withDecision Whether a decision waits on the folder.
 * @returns The cache.
 */
function arrange(withDecision: boolean): QueryClient {
  const client = new QueryClient();
  client.setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [], takeable: [] });
  client.setQueryData(stagingKey(""), { stuck: [CARD], moving: [], settled: [] });
  client.setQueryData(["/api/v1/decisions/"], {
    pending: withDecision
      ? [{ id: DECISION, folder: FOLDER, mediaId: MEDIUM, candidates: [{ title: "Chernobyl", provider: "tvdb", id: 360893 }] }]
      : [],
    settled: [],
  });
  installQueueActions(client);
  return client;
}

beforeEach(() => {
  sent.length = 0;
  said.length = 0;
  answer.refuse = false;
  state.current = { resolveTarget: FOLDER, resolveMedium: MEDIUM, page: "add" };
});

describe("an identification from the add screen", () => {
  it("resolves the pending decision with the result's ids, and says « identifié » once it answered", async () => {
    arrange(true);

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
    const client = arrange(true);
    answer.refuse = true;

    verbs.get("add")?.("0");
    await settled();

    expect(said.some((message) => message.endsWith("acquisition.identified"))).toBe(false);
    expect(said.some((message) => message.endsWith("acquisition.identifyRefused"))).toBe(true);
    expect(client.getQueryData<{ stuck: unknown[] }>(stagingKey(""))?.stuck).toEqual([CARD]);
  });

  it("only continues the folder where no decision waits on it", async () => {
    arrange(false);

    verbs.get("add")?.("0");
    await settled();

    expect(sent.map(({ address }) => address)).toEqual([`/api/v1/staging/media/${MEDIUM}/continue`]);
  });
});

describe("a candidate picked on the arbitration", () => {
  it("resolves the decision with the candidate the title names, reached by a pick", async () => {
    arrange(true);
    vi.stubGlobal("window", globalThis);
    vi.useFakeTimers();
    try {
      (await import("../../lib/queue")).queueActions?.pick(FOLDER, "Chernobyl", MEDIUM);
      await vi.advanceTimersByTimeAsync(7_100);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }

    expect(sent).toEqual([
      {
        method: "POST",
        address: `/api/v1/decisions/${DECISION}/resolve`,
        body: { provider: "tvdb", providerId: 360893, via: "pick" },
      },
    ]);
  });
});
