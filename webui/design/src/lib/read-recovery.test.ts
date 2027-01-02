// A service that comes back is seen with no reload and no tap.
//
// WHAT MAKES THIS NON-VACUOUS. Every read is asked once and never again by the cache (`retry: false`), and no event
// names a service that came back: cut, then given back on the built application, seventeen pages kept « Impossible de
// charger… » for good, and asked nothing.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryObserver, type QueryClient } from "@tanstack/react-query";
import { createQueryClient } from "./query-client";
import { FIRST_AGAIN_MS, installReadRecovery, LONGEST_AGAIN_MS, SPREAD } from "./read-recovery";

const KEY = ["/api/v1/trackers"];
const DOWN = { status: 503, title: "down", detail: "down" };

/** The document and the window, moved by hand. */
function around() {
  const heard = new Map<string, () => void>();
  const ear = {
    addEventListener: (type: string, listener: () => void) => void heard.set(type, listener),
    removeEventListener: (type: string) => void heard.delete(type),
  };
  const page = { visibilityState: "visible", ...ear };
  const panel = new Set<string>();
  return { page, network: ear, heard, panel, inPanel: (hash: string) => panel.has(hash) };
}

/** A screen that draws a read, until it is left. */
async function look(client: QueryClient, queryKey: readonly string[], queryFn: () => Promise<unknown>) {
  const leave = new QueryObserver(client, { queryKey, queryFn }).subscribe(() => undefined);
  await vi.advanceTimersByTimeAsync(0);
  return leave;
}

/** A read over a service that can be cut, with what its screen is told at each change. */
function scene(refusal: unknown = DOWN, chance = 0) {
  const client = createQueryClient();
  const world = around();
  const stop = installReadRecovery(client, world, () => chance);
  const service = { down: true, asked: 0 };
  const read = async () => {
    service.asked += 1;
    if (service.down) throw refusal;
    return "answered";
  };
  const told: string[] = [];
  client.getQueryCache().subscribe((event) => { if (event.type === "updated") told.push(event.query.state.status); });
  const open = () => look(client, KEY, read);
  return { client, world, service, told, open, stop };
}

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe("a read an outage refused", () => {
  it("is answered by itself once the service is back", async () => {
    const { client, service, open } = scene();
    await open();
    expect(client.getQueryState(KEY)?.status).toBe("error");

    service.down = false;
    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS);

    expect(client.getQueryData(KEY)).toBe("answered");
    await vi.advanceTimersByTimeAsync(LONGEST_AGAIN_MS * 3);
    expect(service.asked, "answered, it is asked no more").toBe(3);
  });

  it("moves nothing on the screen while the service is still down, and asks less and less often", async () => {
    const { client, service, told, open } = scene();
    await open();
    told.length = 0;

    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS * (1 + 2 + 4) + LONGEST_AGAIN_MS * 2);

    expect(service.asked).toBe(1 + 3 + 2);
    expect(told).toEqual([]);
    expect(client.getQueryState(KEY)?.status).toBe("error");
  });

  it.each([new TypeError("Failed to fetch"), new DOMException("late", "TimeoutError"), { ...DOWN, status: 429 }])(
    "is one too with %s", async (refusal) => {
      const { client, service, open } = scene(refusal);
      await open();
      service.down = false;
      await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS);
      expect(client.getQueryData(KEY)).toBe("answered");
    });

  it.each([401, 403, 404, 409, 422])("is not one refused by an answer, %i", async (status) => {
    const { service, open } = scene({ ...DOWN, status });
    await open();
    await vi.advanceTimersByTimeAsync(LONGEST_AGAIN_MS * 3);
    expect(service.asked).toBe(1);
  });

  it("is asked at once when the network comes back, and when the screen is taken up again", async () => {
    const { client, world, service, open } = scene();
    await open();
    world.page.visibilityState = "hidden";
    await vi.advanceTimersByTimeAsync(LONGEST_AGAIN_MS * 3);
    expect(service.asked, "nothing is asked behind a hidden screen").toBe(1);

    world.page.visibilityState = "visible";
    world.heard.get("visibilitychange")?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(service.asked).toBe(2);

    service.down = false;
    world.heard.get("online")?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(client.getQueryData(KEY)).toBe("answered");
  });

  it("refreshes what stayed drawn from before the outage", async () => {
    const { client, service, open } = scene();
    service.down = false;
    await open();
    service.down = true;
    await client.refetchQueries({ queryKey: KEY });
    const before = client.getQueryState(KEY)?.dataUpdatedAt;
    expect(client.getQueryData(KEY)).toBe("answered");

    service.down = false;
    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS);

    expect(client.getQueryState(KEY)).toMatchObject({ status: "success" });
    expect(client.getQueryState(KEY)?.dataUpdatedAt).toBeGreaterThan(before ?? 0);
  });

  it("is asked at another moment by another page: a household does not ask all at once", async () => {
    const { service, open } = scene(DOWN, 1);
    await open();
    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS * (1 + SPREAD) - 1);
    expect(service.asked).toBe(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(service.asked).toBe(2);
  });

  it("is a search too, while it shows nothing; its results, once drawn, are not moved", async () => {
    const { client, service } = scene();
    const key = ["/api/v1/acquisition/search", "heat"];
    const search = async () => {
      service.asked += 1;
      if (service.down) throw DOWN;
      return ["a result"];
    };
    await look(client, key, search);
    service.down = false;
    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS);
    expect(client.getQueryData(key)).toEqual(["a result"]);

    service.down = true;
    await client.refetchQueries({ queryKey: key });
    const asked = service.asked;
    await vi.advanceTimersByTimeAsync(LONGEST_AGAIN_MS * 3);
    expect(service.asked).toBe(asked);
  });

  it("is left alone when nobody looks at it, and read afresh by the next screen that draws it", async () => {
    const { client, service, open } = scene();
    const leave = await open();
    leave();
    await vi.advanceTimersByTimeAsync(LONGEST_AGAIN_MS * 60);
    expect(service.asked, "an hour with nobody looking").toBe(1);
    service.down = false;
    await open();
    expect(client.getQueryData(KEY)).toBe("answered");
  });

  it("is asked again for the open panel, which holds it with no observer, and marked for it to read", async () => {
    const { client, world, service, open } = scene();
    (await open())();
    world.panel.add(JSON.stringify(KEY));
    service.down = false;
    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS);
    expect(service.asked).toBe(2);
    expect(client.getQueryState(KEY)?.isInvalidated, "`panel-stale-read.ts` asks it and draws the panel again").toBe(true);
  });

  it("stops when it is taken down", async () => {
    const { service, open, stop } = scene();
    await open();
    stop();
    await vi.advanceTimersByTimeAsync(LONGEST_AGAIN_MS * 3);
    expect(service.asked).toBe(1);
  });
});

describe("an answer that says a service is silent", () => {
  const SILENT: readonly (readonly [readonly string[], unknown, unknown])[] = [
    [["/api/v1/acquisition/downloads"], { clientAvailable: false, clientOff: false }, { clientAvailable: true, clientOff: false }],
    [["/api/v1/trackers/ratio-keeper"], { clientAvailable: false, clientOff: false }, { clientAvailable: true, clientOff: false }],
    [["/api/v1/trackers"], [{ reachable: false, unreachableSince: 1 }], [{ reachable: true, unreachableSince: null }]],
    [["/api/v1/playback/now"], { plex: "away" }, { plex: "heard" }],
    [["/api/v1/media", "tmdb", "949"], { providerRefusal: "provider.unavailable" }, {}],
    [["/api/v1/media", "tmdb", "949", "files"], { unread: 1 }, { unread: 0 }],
    [["/api/v1/maintenance/disks"], [{ state: "offline" }], [{ state: "room" }]],
    [["/api/v1/staging/quarantine"], { disksAway: ["a"] }, { disksAway: [] }],
  ];

  it.each(SILENT)("is asked again by itself until the service speaks, %s", async (key, silent, heard) => {
    const client = createQueryClient();
    const stop = installReadRecovery(client, around(), () => 0);
    let answer = silent;
    await look(client, key, async () => answer);

    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS);
    expect(client.getQueryData(key)).toEqual(silent);
    answer = heard;
    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS * 2);
    expect(client.getQueryData(key)).toEqual(heard);
    stop();
  });

  it("replaces the failure it follows: the server is back, the service is not yet", async () => {
    const client = createQueryClient();
    const stop = installReadRecovery(client, around(), () => 0);
    const key = ["/api/v1/playback/now"];
    let ask = async (): Promise<unknown> => { throw DOWN; };
    await look(client, key, () => ask());
    ask = async () => ({ plex: "away" });
    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS);
    expect(client.getQueryState(key)).toMatchObject({ status: "success", data: { plex: "away" } });

    ask = async () => ({ plex: "heard" });
    await vi.advanceTimersByTimeAsync(LONGEST_AGAIN_MS);
    expect(client.getQueryData(key)).toEqual({ plex: "heard" });
    stop();
  });

  it("is not one where the client was switched off", async () => {
    const client = createQueryClient();
    installReadRecovery(client, around(), () => 0);
    const ask = vi.fn(async () => ({ clientAvailable: false, clientOff: true }));
    await client.prefetchQuery({ queryKey: ["/api/v1/acquisition/downloads"], queryFn: ask });
    await vi.advanceTimersByTimeAsync(LONGEST_AGAIN_MS * 3);
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it("keeps its turn though events refresh it meanwhile", async () => {
    const client = createQueryClient();
    installReadRecovery(client, around(), () => 0);
    const key = ["/api/v1/acquisition/downloads"];
    const ask = vi.fn(async () => ({ clientAvailable: false, clientOff: false }));
    await look(client, key, ask);
    await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS - 1);
    await client.refetchQueries({ queryKey: key });
    expect(ask).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(ask).toHaveBeenCalledTimes(3);
  });
});
