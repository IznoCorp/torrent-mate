// Two writes about one thing, made while the network is gone: the last one is what the server ends with.
//
// WHAT MAKES THIS NON-VACUOUS. The real `send()` and the real departure run over a stand-in server that applies each
// write as it arrives, so a write that overtakes the held one before it — and is then undone by it — leaves the server
// on the first value.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Envelope } from "./outbox-store";

const held = vi.hoisted(() => new Map<string, Envelope>());

// THE STORAGE IS NOT WHAT IS READ HERE: the stand-in document holds no IndexedDB.
vi.mock("./outbox-store", () => ({
  keep: async (envelope: Envelope) => {
    held.set(envelope.key, envelope);
    return true;
  },
  waiting: async () => [...held.values()].sort((left, right) => left.order - right.order),
  forget: async (key: string) => {
    held.delete(key);
  },
  forgetEverything: async () => {
    held.clear();
  },
}));

let offline: boolean;
let received: { method: string; path: string; body: unknown }[];

beforeEach(() => {
  held.clear();
  offline = true;
  received = [];
  vi.stubGlobal("window", { addEventListener: () => {} });
  vi.stubGlobal("fetch", async (path: string, options: RequestInit = {}) => {
    if (offline) throw new TypeError("Failed to fetch");
    received.push({
      method: options.method ?? "GET", path: path.replace("/api/v1", ""),
      body: options.body === undefined ? undefined : JSON.parse(options.body as string),
    });
    return new Response(null, { status: 204 });
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

/** The real `send()` and outbox. */
async function layer() {
  const { heldBody, send } = await import("../lib/query-client");
  return { heldBody, send, outbox: await import("./outbox") };
}

describe("two writes about one thing, the network gone", () => {
  it.each([
    ["PUT", "/api/v1/notifications/preferences/arrival", { enabled: false }, { enabled: true }],
    ["PUT", "/api/v1/accounts/a1/access", { signInAllowed: false }, { signInAllowed: true }],
    ["PATCH", "/api/v1/acquisition/followed/tvdb:1", { status: "disabled" }, { status: "up_to_date" }],
    ["PUT", "/api/v1/acquisition/followed/tvdb:1/pause", { paused: true }, { paused: false }],
    ["POST", "/api/v1/pipeline/watcher", { enabled: false }, { enabled: true }],
  ] as const)("keeps one entry of %s %s, the last value", async (method, path, first, last) => {
    const { send, outbox } = await layer();
    await send(method, path, first);
    await send(method, path, last);
    expect([...held.values()].map((one) => one.body)).toEqual([last]);
    expect(outbox.outboxDepth()).toBe(1);
    offline = false;
    await outbox.departAll();

    expect(received.map((one) => one.body)).toEqual([last]);
    expect(outbox.outboxDepth()).toBe(0);
  });

  it("keeps what the first one said of another field", async () => {
    const { heldBody, send } = await layer();
    await send("PATCH", "/api/v1/roles/r1", { name: "Friends" });
    await send("PATCH", "/api/v1/roles/r1", { rights: ["library.read"] });

    expect(await heldBody("PATCH", "/api/v1/roles/r1")).toEqual({ name: "Friends", rights: ["library.read"] });
  });

  it("keeps a title's first profile save under the second, which is made over it", async () => {
    const { outbox } = await layer();
    const { heldProfile, saveProfile } = await import("../lib/own-quality");
    const client = { refetchQueries: async () => undefined } as never;
    expect(await heldProfile("tvdb:1")).toBeUndefined();
    expect(await saveProfile(client, "tvdb:1", { floor: "1080p", override: { sources: ["BluRay"] } })).toEqual({ kind: "held" });
    // What the page draws and changes: read back, the override being written whole.
    const waiting = await heldProfile("tvdb:1");
    await saveProfile(client, "tvdb:1", { override: { ...waiting?.override, codecs: ["x264"] } });
    offline = false;
    await outbox.departAll();

    expect(received.map((one) => one.body)).toEqual([{ floor: "1080p", override: { sources: ["BluRay"], codecs: ["x264"] } }]);
  });

  it("sends an undo made once the network is back AFTER the act that still waits", async () => {
    const { send, outbox } = await layer();
    await send("POST", "/api/v1/pipeline/pause");
    await send("DELETE", "/api/v1/acquisition/followed/tvdb:1");
    offline = false;
    await send("POST", "/api/v1/pipeline/resume");
    await send("POST", "/api/v1/acquisition/followed/tvdb:1/restore");
    await outbox.departAll();

    const order = received.map((one) => `${one.method} ${one.path}`);
    expect(order.indexOf("POST /pipeline/pause")).toBeLessThan(order.indexOf("POST /pipeline/resume"));
    expect(order.indexOf("DELETE /acquisition/followed/tvdb:1"))
      .toBeLessThan(order.indexOf("POST /acquisition/followed/tvdb:1/restore"));
    expect(order).toHaveLength(4);
  });

  // A held write outlives its session: what it carries never leaves in the write of whoever signs in next.
  it("takes nothing over from another account's write", async () => {
    const { heldBody, send } = await layer();
    held.set("theirs", {
      key: "theirs", method: "PATCH", path: "/api/v1/roles/r1", body: { name: "Theirs" }, accepted: 1, order: 0, owner: "someone-else",
    });
    await send("PATCH", "/api/v1/roles/r1", { rights: ["library.read"] });

    expect([...held.values()].map((one) => one.body)).toEqual([{ name: "Theirs" }, { rights: ["library.read"] }]);
    expect(await heldBody("PATCH", "/api/v1/roles/r1")).toEqual({ rights: ["library.read"] });
  });

  it("leaves two different things apart", async () => {
    const { send, outbox } = await layer();
    await send("PUT", "/api/v1/notifications/preferences/arrival", { enabled: false });
    await send("PUT", "/api/v1/notifications/preferences/ratio", { enabled: false });

    expect(outbox.outboxDepth()).toBe(2);
  });
});

describe("what waits for the kept writes to leave", () => {
  it("is told once, and only when nothing is kept any more", async () => {
    const { send, outbox } = await layer();
    const { onceHeldSent } = await import("../lib/query-client");
    const told = vi.fn();
    await send("POST", "/api/v1/acquisition/followed", { title: "Matrix", kind: "movie" });
    onceHeldSent(told);
    await send("PATCH", "/api/v1/acquisition/followed/tvdb:1", { status: "disabled" });
    await outbox.departAll();
    expect(told).not.toHaveBeenCalled();

    offline = false;
    await outbox.departAll();
    expect(told).toHaveBeenCalledTimes(1);
  });
});
