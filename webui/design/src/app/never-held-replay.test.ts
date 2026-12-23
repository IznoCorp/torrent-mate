// A destroying write leaves now or not at all: never held, never replayed.
//
// WHAT MAKES THIS NON-VACUOUS. Driven through the real `send()`, the real outbox and the real
// departure, over a recording `fetch` and an in-memory stand-in for the outbox's IndexedDB. Each
// case is the one the defect shipped: a delete tapped with no answer from the network was kept,
// then sent days later at a boot, with no confirmation (product-intent § 1).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Envelope } from "./outbox-store";

const held = vi.hoisted(() => new Map<string, Envelope>());
// WHAT THE NOTICE'S LIST HOLDS AT THE MOMENT THE STORE IS ASKED TO FORGET: it fixes the order of the two.
const probe = vi.hoisted(() => ({ listed: (): number => -1, atForget: [] as number[] }));

// THE STORAGE IS NOT WHAT IS READ HERE: the stand-in document holds no IndexedDB.
vi.mock("./outbox-store", () => ({
  keep: async (envelope: Envelope) => {
    held.set(envelope.key, envelope);
    return true;
  },
  waiting: async () => [...held.values()].sort((left, right) => left.order - right.order),
  forget: async (key: string) => {
    probe.atForget.push(probe.listed());
    held.delete(key);
  },
  forgetEverything: async () => {
    held.clear();
  },
}));

type Sent = { method: string; path: string };

let sent: Sent[];
let networkUp: boolean;

beforeEach(() => {
  held.clear();
  probe.atForget = [];
  probe.listed = () => -1;
  sent = [];
  networkUp = false;
  vi.stubGlobal("window", { addEventListener: () => {} });
  vi.stubGlobal("addEventListener", () => {});
  vi.stubGlobal("fetch", async (path: string, options: RequestInit = {}) => {
    sent.push({ method: options.method ?? "GET", path });
    if (!networkUp) throw new TypeError("Failed to fetch");
    return new Response("{}", { status: 200, headers: { "content-type": "application/json" } });
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

/** An envelope as an earlier build left it on disk. */
function leftOnDisk(order: number, method: Envelope["method"], path: string, body?: unknown): Envelope {
  return { key: `k-${order}`, method, path, body, accepted: 1_700_000_000_000 + order, order };
}

describe("a destroying write with no answer from the network", () => {
  it("throws and holds nothing: library delete", async () => {
    const { send } = await import("../lib/query-client");
    await expect(send("DELETE", "/api/v1/library/items", { media: [{ provider: "tmdb", providerId: "1" }] }))
      .rejects.toThrow("Failed to fetch");
    expect(held.size).toBe(0);
  });
});

describe("a held envelope found at boot", () => {
  it("is dropped, not sent, and said once, when its operation is never held", async () => {
    held.set("k-1", leftOnDisk(1, "DELETE", "/api/v1/library/items", { media: [] }));
    const outbox = await import("./outbox");
    await import("../lib/query-client");
    await outbox.departAll();

    expect(sent).toEqual([]);
    expect(held.size).toBe(0);
    expect(outbox.unsentDepartures().map((one) => one.gesture)).toEqual(["screens.media.delete"]);
  });

  it("departs as before when its operation is held", async () => {
    held.set("k-1", leftOnDisk(1, "PUT", "/api/v1/acquisition/followed/tmdb-1/pause", { paused: true }));
    networkUp = true;
    const outbox = await import("./outbox");
    await import("../lib/query-client");
    await outbox.departAll();

    expect(sent).toEqual([{ method: "PUT", path: "/api/v1/acquisition/followed/tmdb-1/pause" }]);
    expect(outbox.unsentDepartures()).toEqual([]);
  });
});

describe("what a boot says of a write it dropped", () => {
  it("says it once: the envelope is gone from the store before it is said, and a second boot says nothing", async () => {
    held.set("k-1", leftOnDisk(1, "DELETE", "/api/v1/roles/friends"));
    const first = await import("./outbox");
    await import("../lib/query-client");
    await first.departAll();
    expect(first.unsentDepartures().map((one) => one.gesture)).toEqual(["screens.accounts.roleDelete.act"]);
    expect(held.size).toBe(0);

    // THE NEXT BOOT: a fresh document over the same store.
    vi.resetModules();
    sent = [];
    const second = await import("./outbox");
    await import("../lib/query-client");
    await second.departAll();

    expect(second.unsentDepartures()).toEqual([]);
    expect(sent).toEqual([]);
  });

  it("drops a held cross-seed cut and a title's exclusion, and departs an exclusion of one tracker", async () => {
    held.set("k-1", leftOnDisk(1, "POST", "/api/v1/torrents/abc/cross-seed/draupnirr.xyz/cut"));
    held.set("k-2", leftOnDisk(2, "PUT", "/api/v1/torrents/abc/cross-seed/exclusions", { tracker: null }));
    held.set("k-3", leftOnDisk(3, "PUT", "/api/v1/torrents/abc/cross-seed/exclusions", { tracker: "draupnirr.xyz" }));
    networkUp = true;
    const outbox = await import("./outbox");
    await import("../lib/query-client");
    await outbox.departAll();

    expect(sent.map((one) => `${one.method} ${one.path}`)).toEqual(["PUT /api/v1/torrents/abc/cross-seed/exclusions"]);
    expect(outbox.unsentDepartures()).toHaveLength(2);
  });
});

describe("the notice's list of what a boot dropped", () => {
  it("is filled only once the envelope is gone from the store", async () => {
    held.set("k-1", leftOnDisk(1, "DELETE", "/api/v1/library/items", { media: [] }));
    const outbox = await import("./outbox");
    await import("../lib/query-client");
    probe.listed = () => outbox.unsentDepartures().length;

    await outbox.departAll();

    // The store was asked to forget while the list was still empty, so a crash between the two says nothing.
    expect(probe.atForget).toEqual([0]);
    expect(outbox.unsentDepartures()).toHaveLength(1);
  });

  it("is cleared by « J'ai compris » (clearRefusedDepartures)", async () => {
    held.set("k-1", leftOnDisk(1, "DELETE", "/api/v1/library/items", { media: [] }));
    const outbox = await import("./outbox");
    await import("../lib/query-client");
    await outbox.departAll();
    expect(outbox.unsentDepartures()).toHaveLength(1);

    outbox.clearRefusedDepartures();

    expect(outbox.unsentDepartures()).toEqual([]);
  });

  it("is cleared by forgetOutbox, which a sign-out calls", async () => {
    held.set("k-1", leftOnDisk(1, "DELETE", "/api/v1/library/items", { media: [] }));
    const outbox = await import("./outbox");
    await import("../lib/query-client");
    await outbox.departAll();
    expect(outbox.unsentDepartures()).toHaveLength(1);

    await outbox.forgetOutbox();

    expect(outbox.unsentDepartures()).toEqual([]);
  });
});

describe("a secret and a kill an earlier build held", () => {
  it("drops both at boot, names the secret by its gesture and the kill by its address, and sends the other levers", async () => {
    held.set("k-1", leftOnDisk(1, "PUT", "/api/v1/config/secrets", { TMDB_API_KEY: "abc" }));
    held.set("k-2", leftOnDisk(2, "PUT", "/api/v1/config/secrets", { TMDB_API_KEY: "" }));
    held.set("k-3", leftOnDisk(3, "POST", "/api/v1/pipeline/kill", {}));
    held.set("k-4", leftOnDisk(4, "POST", "/api/v1/pipeline/pause", {}));
    networkUp = true;
    const outbox = await import("./outbox");
    await import("../lib/query-client");

    await outbox.departAll();

    expect(sent.map((one) => `${one.method} ${one.path}`)).toEqual(["POST /api/v1/pipeline/pause"]);
    expect(outbox.unsentDepartures().map((one) => one.gesture ?? one.address)).toEqual([
      "panels.secret.replace",
      "panels.secret.removeKey",
      "POST /api/v1/pipeline/kill",
    ]);
    // THE SECRET'S VALUE LEAVES BROWSER STORAGE WITH THE ENVELOPE.
    expect([...held.keys()]).toEqual([]);
  });
});
