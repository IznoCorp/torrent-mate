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
const leaving = vi.hoisted(() => ({ stops: [] as (() => void)[] }));
vi.mock("./drive", () => ({ onLeave: (stop: () => void) => void leaving.stops.push(stop) }));

const { createQueryClient } = await import("../lib/query-client");
const { queueKey, stagingKey } = await import("../lib/queue");
const { DECISIONS_QUERY } = await import("../features/acquisition/decision-queries");
const { ladderOf } = await import("./served-ids");
const { CancelledError } = await import("@tanstack/react-query");

describe("the journey sheet's id of a seed", () => {
  it("is refused where no card and no decision serves the seed", async () => {
    const cache = createQueryClient();
    cache.setQueryData(queueKey(""), { takeable: [], inFlight: [], blocked: [], arrivals: [] });
    cache.setQueryData(stagingKey(""), { stuck: [], moving: [], settled: [] });
    cache.setQueryData(DECISIONS_QUERY.queryKey, { pending: [], settled: [] });
    client.value = cache;
    await expect(ladderOf("Nobody")).rejects.toThrow("Nobody");
  });

  // persistence.py DRIVES THE STATES BACK TO BACK: a state left while its door reads is no seed missing — the next
  // state's reset cleared the world under it. Said as the cancellation its catch already absorbs (hold (j)).
  it("is a cancellation where the state that asked was left while it read", async () => {
    const cache = createQueryClient();
    cache.setQueryData(queueKey(""), { takeable: [], inFlight: [], blocked: [], arrivals: [] });
    cache.setQueryData(stagingKey(""), { stuck: [], moving: [], settled: [] });
    cache.setQueryData(DECISIONS_QUERY.queryKey, { pending: [], settled: [] });
    client.value = cache;
    leaving.stops = [];
    const asked = ladderOf("Silo|S03");
    for (const stop of leaving.stops) stop();
    await expect(asked).rejects.toBeInstanceOf(CancelledError);
  });
});
