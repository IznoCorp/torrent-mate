// A card named by a typed address is found in the boot's cache before the queue's actions are installed.
//
// WHAT MAKES THIS NON-VACUOUS. A cold reload of `?panel=journey:<id>` asks `servedCardWhere` while the shell has
// not yet installed the queue's actions: the function read only the client those install, answered « no card »,
// the panel's subject resolved to null, the membership of its title was never read, and the panel opened nothing
// (Lucky, round 1 of torrent-mate#1416). Here no actions are installed: only the shared client holds the queue.
import { describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";

const client = vi.hoisted(() => ({ value: undefined as unknown }));

vi.mock("./query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./query-client")>()),
  get sharedQueryClient() {
    return client.value;
  },
}));
vi.mock("./store-access", () => ({ store: { read: () => ({ state: { scen: "" } }) } }));
vi.mock("./shell-doors", () => ({ toast: undefined }));

const { heldRead, queueKey, servedCardWhere, stagingKey } = await import("./queue");

describe("the card a typed address names, at boot", () => {
  it("is read off the boot's cache before the queue's actions are installed", async () => {
    const held = new QueryClient();
    held.setQueryData(queueKey(""), {
      takeable: [], inFlight: [], arrivals: [],
      blocked: [{ title: "Lucky", journeyId: "tunnel-lucky", acquisitionId: "wanted-lucky", mediaId: null, ladder: [] }],
    });
    held.setQueryData(stagingKey(""), { stuck: [], moving: [], settled: [] });
    client.value = held;
    expect((await servedCardWhere((card) => card.journeyId === "tunnel-lucky"))?.title).toBe("Lucky");
  });

  it("reads any held answer off the boot's cache too — a decision's journey sheet reopened cold", async () => {
    const held = new QueryClient();
    held.setQueryData(["/api/v1/decisions/"], { pending: [], settled: [] });
    client.value = held;
    expect(await heldRead({ queryKey: ["/api/v1/decisions/"], queryFn: async () => null })).toEqual({ pending: [], settled: [] });
  });
});
