// A held write leaves under its owner's session or not at all.
//
// WHAT MAKES THIS NON-VACUOUS. The queue is on disk and outlives a session: a tab closed with a write waiting, then
// another person signing in on the same device, sent the first one's act in the second one's name at the next boot.
// Driven through the real `send()`, the real wiring and the real departure, over a `fetch` that records what left.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Envelope } from "./outbox-store";

const held = vi.hoisted(() => new Map<string, Envelope>());

// THE STORAGE IS NOT WHAT IS READ HERE: the stand-in document holds no IndexedDB.
vi.mock("./outbox-store", () => ({
  keep: async (envelope: Envelope) => { held.set(envelope.key, envelope); return true; },
  waiting: async () => [...held.values()],
  forget: async (key: string) => { held.delete(key); },
  forgetEverything: async () => { held.clear(); },
}));

const WRITE = "/api/v1/decisions/decision-1/reopen";
let sent: string[];
/** Whose session the server says it is; null while it does not answer. */
let holder: string | null;

beforeEach(async () => {
  vi.resetModules();
  held.clear();
  sent = [];
  holder = null;
  vi.stubGlobal("window", { addEventListener: () => {}, location: { href: "http://localhost/" } });
  vi.stubGlobal("addEventListener", () => {});
  vi.stubGlobal("fetch", async (address: string) => {
    if (holder === null) throw new TypeError("Failed to fetch");
    if (address.endsWith("/auth/me")) return new Response(JSON.stringify({ id: holder }), { status: 200 });
    sent.push(address);
    return new Response("{}", { status: 200 });
  });
  const { installSharedQueryClient, send, HELD } = await import("../lib/query-client");
  const client = new QueryClient();
  client.setQueryData(["/api/v1/auth/me"], { id: "account-1" });
  installSharedQueryClient(client);
  expect(await send("POST", WRITE, {})).toBe(HELD);
  (await import("./outbox-wiring")).installOutboxWiring(client);
  await new Promise((settled) => setTimeout(settled, 0));
});

afterEach(() => vi.unstubAllGlobals());

describe("a write held on a device several accounts use", () => {
  it("leaves once its owner is the one signed in", async () => {
    const { departAll, outboxDepth } = await import("./outbox");
    holder = "account-1";
    await departAll();
    expect(sent).toEqual([WRITE]);
    expect(outboxDepth()).toBe(0);
  });

  it("is dropped, never sent, under another account's session", async () => {
    const { departAll, outboxDepth, refusedDepartures, unsentDepartures } = await import("./outbox");
    holder = "account-2";
    await departAll();
    expect(sent).toEqual([]);
    expect(held.size).toBe(0);
    expect([outboxDepth(), refusedDepartures().length, unsentDepartures().length]).toEqual([0, 0, 0]);
  });

  it("stays while nobody can say who is signed in", async () => {
    const { departAll, departureStoppedBy } = await import("./outbox");
    await departAll();
    expect(held.size).toBe(1);
    expect(departureStoppedBy()).toBeInstanceOf(TypeError);
  });
});
