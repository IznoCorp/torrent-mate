// The staging verbs are addressed by the staged medium the card serves, never by its title (row 106).
//
// WHAT MAKES THIS NON-VACUOUS. On real data a card's `mediaId` is the folder's own opaque id and its
// title names nothing the server knows: a verb that addressed the title answered 404 on every card.
// The cards here carry a `mediaId` that differs from their title, and the address sent is read.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";

const sent: { method: string; address: string }[] = [];

// THE RUNNER'S OWN PROCESS, typed by what is used of it: the app's types carry no Node.
const runner = (globalThis as unknown as {
  process: { on: (event: string, listener: (reason: unknown) => void) => void; off: (event: string, listener: (reason: unknown) => void) => void };
}).process;

vi.mock("./query-client", () => ({
  HELD: Symbol.for("test-held"),
  isRequestFailure: () => false,
  send: async (method: string, address: string) => {
    sent.push({ method, address });
    return { ok: true };
  },
  read: async () => [],
}));
vi.mock("./follow-key", () => ({
  followKeyOfTitle: async () => "tvdb:1",
  followSegment: encodeURIComponent,
}));
vi.mock("./shell-doors", () => ({ toast: { show: () => undefined } }));
vi.mock("./store-access", () => ({ store: { read: () => ({ state: {} }), touch: () => undefined } }));

const { heldMediaIdOf, installQueueActions, queueKey, stagedMediaAddress, stagingKey } = await import("./queue");

const STAGED = { title: "Dune (2021)", mediaId: "0123456789abcdef" };
const UNSTAGED = { title: "Silo", mediaId: null };

describe("a staging verb's address", () => {
  let client: QueryClient;

  beforeEach(() => {
    sent.length = 0;
    client = new QueryClient();
    client.setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [UNSTAGED], takeable: [] });
    client.setQueryData(stagingKey(""), { stuck: [STAGED], moving: [], settled: [] });
    installQueueActions(client);
  });

  it("is the card's mediaId, read off the card", () => {
    expect(heldMediaIdOf(client, "", "Dune (2021)")).toBe("0123456789abcdef");
    expect(stagedMediaAddress("0123456789abcdef", "continue")).toBe("/api/v1/staging/media/0123456789abcdef/continue");
  });

  it("is none for a card no staged folder backs", () => {
    expect(heldMediaIdOf(client, "", "Silo")).toBeNull();
    expect(heldMediaIdOf(client, "", "Nobody")).toBeNull();
  });

  it("continues the staged medium by its id, never by its title", async () => {
    const actions = (await import("./queue")).queueActions;

    actions?.resolve("Dune (2021)");
    await new Promise((settle) => setTimeout(settle, 20));

    expect(sent).toEqual([{ method: "POST", address: "/api/v1/staging/media/0123456789abcdef/continue" }]);
  });

  it("sends nothing for a card no staged folder backs, and puts it back", async () => {
    const actions = (await import("./queue")).queueActions;
    // THE REFUSAL ESCAPES as every refused continue does (`deliver` rethrows): caught here, not asserted.
    const caught = () => undefined;
    runner.on("unhandledRejection", caught);

    actions?.resolve("Silo");
    await new Promise((settle) => setTimeout(settle, 20));
    runner.off("unhandledRejection", caught);

    expect(sent).toEqual([]);
    expect(client.getQueryData<{ blocked: unknown[] }>(queueKey(""))?.blocked).toEqual([UNSTAGED]);
  });
});
