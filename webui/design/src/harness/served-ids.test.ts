// The harness's doors fail LOUDLY where a seed names nothing served (the auditor's round 2 on torrent-mate#1416,
// point 2): `ladderOf` answering "" let a state produce `ladder:` of nothing, and the state opened an empty sheet
// where it meant a seed's.
import { describe, expect, it, vi } from "vitest";

const client = vi.hoisted(() => ({ value: undefined as unknown }));

vi.mock("../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/query-client")>()),
  get sharedQueryClient() {
    return client.value;
  },
}));
vi.mock("../lib/store-access", () => ({ store: { read: () => ({ state: { scen: "" } }) } }));
vi.mock("../lib/shell-doors", () => ({ icons: new Proxy({}, { get: (_, name) => String(name) }) }));

const { createQueryClient } = await import("../lib/query-client");
const { queueKey, stagingKey } = await import("../lib/queue");
const { DECISIONS_QUERY } = await import("../features/acquisition/decision-queries");
const { ladderOf } = await import("./served-ids");

describe("the journey sheet's id of a seed", () => {
  it("is refused where no card and no decision serves the seed", async () => {
    const cache = createQueryClient();
    cache.setQueryData(queueKey(""), { takeable: [], inFlight: [], blocked: [], arrivals: [] });
    cache.setQueryData(stagingKey(""), { stuck: [], moving: [], settled: [] });
    cache.setQueryData(DECISIONS_QUERY.queryKey, { pending: [], settled: [] });
    client.value = cache;
    await expect(ladderOf("Nobody")).rejects.toThrow("Nobody");
  });
});
