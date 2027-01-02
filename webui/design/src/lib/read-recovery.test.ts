// A service that comes back is seen with no reload and no tap.
//
// WHAT MAKES THIS NON-VACUOUS. Every read is asked once and never again by the cache (`retry: false`), and no event
// names a service that came back: cut, then given back on the built application, seventeen pages kept « Impossible de
// charger… » for good, and asked nothing.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "./query-client";
import { FIRST_AGAIN_MS, installReadRecovery, LONGEST_AGAIN_MS } from "./read-recovery";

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
  return { page, network: ear, heard };
}

/** A read over a service that can be cut, with what its screen is told at each change. */
function scene(refusal: unknown = DOWN) {
  const client = createQueryClient();
  const world = around();
  const stop = installReadRecovery(client, world);
  const service = { down: true, asked: 0 };
  const read = async () => {
    service.asked += 1;
    if (service.down) throw refusal;
    return "answered";
  };
  const told: string[] = [];
  client.getQueryCache().subscribe((event) => { if (event.type === "updated") told.push(event.query.state.status); });
  const open = () => client.prefetchQuery({ queryKey: KEY, queryFn: read });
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

  it.each([401, 403, 404, 409])("is not one refused by an answer, %i", async (status) => {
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

  it("stops when it is taken down", async () => {
    const { service, open, stop } = scene();
    await open();
    stop();
    await vi.advanceTimersByTimeAsync(LONGEST_AGAIN_MS * 3);
    expect(service.asked).toBe(1);
  });
});
