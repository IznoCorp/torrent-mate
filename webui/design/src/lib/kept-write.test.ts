// A write said taken and held back for its « Annuler » is on disk from the tap, and is sent once whatever happens.
//
// WHAT MAKES THIS NON-VACUOUS. The real `keepWrite`, the real queue and the real held acts, over a recording `fetch`
// and a stand-in for the device's storage that outlives the modules: a page killed is modules thrown away with no
// event. Kept only when the page is hidden, the killed case sends nothing.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Envelope } from "../app/outbox-store";

const disk = vi.hoisted(() => new Map<string, Envelope>());
const lost = vi.hoisted(() => ({ deletes: false }));
const marks = new Map<string, string>();
vi.mock("../app/outbox-store", () => ({
  keep: async (envelope: Envelope) => { disk.set(envelope.key, envelope); return true; },
  waiting: async () => [...disk.values()],
  forget: async (key: string) => (lost.deletes ? new Promise(() => undefined) : void disk.delete(key)),
  forgetEverything: async () => disk.clear(),
}));

const RESOLVE = "/api/v1/decisions/7/resolve";
const WINDOW_MS = 7_000;
type Sent = { key: string | null; keepalive: boolean };
let sent: Sent[];
let answer: () => Promise<Response>;
const settle = () => vi.advanceTimersByTimeAsync(0);
const taken = () => Promise.resolve(new Response("{}", { status: 200 }));

/** Loads the application, as a page does: its modules hold nothing of the page before. */
async function load() {
  vi.resetModules();
  const [client, outbox, { createHeldActions, installHeldDeparture, sendHeldActs }] = await Promise.all([
    import("./query-client"), import("../app/outbox"), import("./held-actions")]);
  const listeners = new Map<string, () => void>();
  const page = { visibilityState: "visible" as DocumentVisibilityState, addEventListener: (name: string, run: () => void) => void listeners.set(name, run) };
  installHeldDeparture(page as never, { addEventListener: (name: string, run: () => void) => void listeners.set(name, run) } as never);
  const acts = createHeldActions(WINDOW_MS);
  return {
    ...client, ...outbox, sendHeldActs, acts,
    hide: () => { page.visibilityState = "hidden"; listeners.get("visibilitychange")?.(); },
    leave: () => listeners.get("pagehide")?.(),
  };
}

/** Chooses, as the arbitration does. */
async function choose(page: Awaited<ReturnType<typeof load>>, address = RESOLVE) {
  const write = await page.keepWrite("POST", address, { providerId: 334 }, WINDOW_MS);
  return page.acts.hold({
    key: "7", scope: "", drawAgain: () => undefined, putBack: () => undefined,
    send: async (leaving) => void await write.send(leaving).catch(() => undefined), drop: () => void write.drop(),
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  disk.clear();
  marks.clear();
  lost.deletes = false;
  sent = [];
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => marks.get(key) ?? null, setItem: (key: string, value: string) => void marks.set(key, value) });
  answer = taken;
  vi.stubGlobal("window", globalThis);
  vi.stubGlobal("addEventListener", () => undefined);
  vi.stubGlobal("fetch", async (_: string, options: RequestInit = {}) => {
    sent.push({ key: new Headers(options.headers).get("idempotency-key"), keepalive: options.keepalive === true });
    return answer();
  });
});
afterEach(() => {
  vi.clearAllTimers();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("a write held back for its undo", () => {
  // A DECISION'S CHOICE AND A LIBRARY MEDIUM'S wait out the same undo: an address the outbox refuses could be chosen
  // and never sent.
  it("is one of the two a candidate's choice makes", async () => {
    const page = await load();
    await choose(page, "/api/v1/library/identity");
    await vi.advanceTimersByTimeAsync(WINDOW_MS);
    expect(sent).toHaveLength(1);
  });

  it("is sent once its window has passed, and nothing is left of it", async () => {
    const page = await load();
    await choose(page);
    await page.departAll();
    expect([sent.length, page.outboxDepth(), disk.size]).toEqual([0, 0, 1]);

    await vi.advanceTimersByTimeAsync(WINDOW_MS);
    expect(sent).toHaveLength(1);
    expect(disk.size).toBe(0);
  });

  it("is sent at once when the page is hidden, by a request that outlives it, and never again", async () => {
    const page = await load();
    const undo = await choose(page);
    page.hide();
    page.leave();
    await settle();
    expect(sent).toEqual([{ key: expect.any(String), keepalive: true }]);
    expect(undo()).toBe(false);

    await vi.advanceTimersByTimeAsync(60_000);
    expect(sent).toHaveLength(1);
  });

  it("is sent at the next start when the page was killed with no event", async () => {
    await choose(await load());
    vi.clearAllTimers();
    const [kept] = disk.keys();

    const next = await load();
    next.installOutbox();
    await settle();
    expect(sent).toHaveLength(0); // its own page may still live, its « Annuler » with it
    await vi.advanceTimersByTimeAsync(WINDOW_MS + 3_000);
    expect(sent).toEqual([{ key: kept, keepalive: false }]);
    expect([disk.size, next.outboxDepth()]).toEqual([0, 0]);
  });

  it("keeps its key when the page left before the answer: the next start asks again until the first is done", async () => {
    const page = await load();
    await choose(page);
    answer = () => new Promise(() => undefined);
    page.leave();
    await settle();
    vi.clearAllTimers();

    const problem = { status: 409, title: "in progress", detail: "still running", code: "request.in_progress" };
    answer = () => Promise.resolve(new Response(JSON.stringify(problem), { status: 409 }));
    (await load()).installOutbox();
    await settle();
    answer = taken;
    await vi.advanceTimersByTimeAsync(2_000);

    expect(sent).toHaveLength(3);
    expect(new Set(sent.map((one) => one.key)).size).toBe(1);
    expect(disk.size).toBe(0);
  });

  it("waits for the network when there is none", async () => {
    const page = await load();
    await choose(page);
    answer = () => Promise.reject(new TypeError("Failed to fetch"));
    page.hide();
    await settle();
    expect([page.outboxDepth(), disk.size]).toEqual([1, 1]);

    answer = taken;
    await page.departAll();
    expect(sent).toHaveLength(2);
    expect(sent[1].key).toBe(sent[0].key);
    expect([page.outboxDepth(), disk.size]).toEqual([0, 0]);
  });

  it("undone, is never sent: neither by its page, hidden after, nor by the next start", async () => {
    const page = await load();
    expect((await choose(page))()).toBe(true);
    page.hide();
    await settle();
    (await load()).installOutbox();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(sent).toEqual([]);
  });

  it("undone by a page that did not live to write it, is never sent by the next one", async () => {
    const page = await load();
    const undo = await choose(page);
    lost.deletes = true;
    undo();
    await settle();
    lost.deletes = false;
    (await load()).installOutbox();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(sent).toEqual([]);
    expect(disk.size).toBe(0);
  });

  it("is asked again as soon as the next page starts, when the one that sent it was left", async () => {
    const page = await load();
    await choose(page);
    answer = () => new Promise(() => undefined);
    page.leave();
    await settle();
    vi.clearAllTimers();
    answer = taken;
    (await load()).installOutbox();
    await settle();
    expect(sent).toHaveLength(2);
    expect(disk.size).toBe(0);
  });

  it("replaced by a second choice, is never sent", async () => {
    const page = await load();
    await choose(page);
    await choose(page);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(sent).toHaveLength(1);
    expect(disk.size).toBe(0);
  });

  it("leaves before the session ends", async () => {
    const page = await load();
    await choose(page);
    await page.sendHeldActs();
    expect(sent).toHaveLength(1);
  });

  it("is refused where it destroys: a delay that ends unseen deletes nothing", async () => {
    const page = await load();
    await expect(page.keepWrite("DELETE", "/api/v1/accounts/3", undefined, WINDOW_MS)).rejects.toThrow("destroys");
    expect(disk.size).toBe(0);
  });
});
