// A take names its card by the acquisition the act carried, never by a title two cards share (served-state P1).
//
// WHAT MAKES THIS NON-VACUOUS. Two media of one name wait to be taken — two films called « Lucky » — and
// the take of the second must leave the first where it was and address the grab by the follow's key it
// carried. A take that found its card again by title took both out of the queue, or the first.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";

const sent: string[] = [];

vi.mock("./query-client", () => ({
  HELD: Symbol.for("test-held"),
  isRequestFailure: () => false,
  send: async (method: string, path: string) => {
    sent.push(`${method} ${path}`);
    return {};
  },
  read: async () => [],
}));
vi.mock("./shell-doors", () => ({ toast: { show: () => undefined } }));
vi.mock("./store-access", () => ({ store: { read: () => ({ state: {} }), touch: () => undefined } }));

const { installQueueActions, queueKey } = await import("./queue");

const first = { title: "Lucky", acquisitionId: "wanted-1", ids: { tmdb: "11" } };
const second = { title: "Lucky", acquisitionId: "wanted-2", ids: { tmdb: "22" } };

describe("taking one of two media sharing a title", () => {
  let client: QueryClient;

  beforeEach(() => {
    sent.length = 0;
    client = new QueryClient();
    client.setQueryData(queueKey(""), { takeable: [first, second], blocked: [], inFlight: [], done: [] });
    installQueueActions(client);
  });

  it("takes that one out of the queue and grabs for its own follow", async () => {
    const { queueActions } = await import("./queue");
    queueActions?.take({ followKey: "tmdb:22", acquisitionId: "wanted-2" });
    const held = client.getQueryData<{ takeable: unknown[] }>(queueKey(""));
    expect(held?.takeable).toEqual([first]);
    await new Promise((settle) => setTimeout(settle, 20));
    expect(sent).toEqual(["POST /api/v1/acquisition/followed/tmdb%3A22/grab"]);
  });

  it("takes no card out when the act served no acquisition, and still grabs", async () => {
    const { queueActions } = await import("./queue");
    queueActions?.take({ followKey: "tmdb:22", acquisitionId: null });
    expect(client.getQueryData<{ takeable: unknown[] }>(queueKey(""))?.takeable).toEqual([first, second]);
    await new Promise((settle) => setTimeout(settle, 20));
    expect(sent).toEqual(["POST /api/v1/acquisition/followed/tmdb%3A22/grab"]);
  });
});
