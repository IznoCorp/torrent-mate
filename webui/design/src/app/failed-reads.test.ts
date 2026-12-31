// A read that failed with no answer is asked again: the event that asked for it does not come twice.
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { reportCondition } from "../lib/relay-condition";
import { announce } from "../lib/relay-events";
import { FIRST_AGAIN_MS, installFailedReads } from "./failed-reads";
import { installLiveUpdates } from "./live-updates";

const QUEUE = ["/api/v1/acquisition/to-handle"];
const REFUSAL = { status: 403, title: "Forbidden", detail: "no" };
const BAD_GATEWAY = { status: 502, title: "Unreadable", detail: "a proxy's page" };

let failure: unknown;
let asked: number;
let stop: () => void;
let client: QueryClient;

/**
 * Opens a screen on the queue; every read of it fails while `failure` is set.
 *
 * @param held What the screen already shows; undefined for a first read.
 */
function open(held: string | undefined): void {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  if (held !== undefined) client.setQueryData(QUEUE, held);
  installFailedReads(client);
  installLiveUpdates(client);
  stop = new QueryObserver<string>(client, {
    queryKey: QUEUE,
    queryFn: async () => {
      asked += 1;
      if (failure !== null) throw failure;
      return "after";
    },
  }).subscribe(() => undefined);
}

beforeEach(() => {
  vi.useFakeTimers();
  asked = 0;
  failure = null;
  reportCondition({ condition: "connected" });
});

afterEach(() => {
  stop();
  vi.useRealTimers();
});

describe("a read an event asked for while the server was away", () => {
  it("is asked again as soon as the connection is back, with no other event", async () => {
    open("before");
    failure = new TypeError("Failed to fetch");
    announce({ id: "9-1", type: "TunnelBlocked", data: {} });
    await vi.advanceTimersByTimeAsync(1);
    expect(asked).toBe(1);
    reportCondition({ condition: "reconnecting" });
    failure = null;
    reportCondition({ condition: "connected" });
    await vi.advanceTimersByTimeAsync(1);
    expect(client.getQueryData(QUEUE)).toBe("after");
    expect(asked).toBe(2);
    await vi.advanceTimersByTimeAsync(120_000);
    expect(asked).toBe(2);
  });

  it.each([["the network cut", new TypeError("Failed to fetch")], ["a proxy's 502", BAD_GATEWAY]])(
    "is asked again by the clock when the socket outlived %s, further apart each time", async (_name, thrown) => {
      open("before");
      failure = thrown;
      announce({ id: `9-${String(thrown).length}1`, type: "TunnelBlocked", data: {} });
      await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS + 1);
      expect(asked).toBe(2);
      await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS);
      expect(asked).toBe(2);
      failure = null;
      await vi.advanceTimersByTimeAsync(FIRST_AGAIN_MS);
      expect(client.getQueryData(QUEUE)).toBe("after");
      expect(asked).toBe(3);
    });

  it("is not asked again when the server refused it", async () => {
    open("before");
    failure = REFUSAL;
    announce({ id: "9-5", type: "TunnelBlocked", data: {} });
    await vi.advanceTimersByTimeAsync(60_000);
    reportCondition({ condition: "reconnecting" });
    reportCondition({ condition: "connected" });
    await vi.advanceTimersByTimeAsync(1);
    expect(asked).toBe(1);
  });
});

describe("a screen whose first read got no answer", () => {
  it("keeps its error until the connection is back, then reads by itself", async () => {
    failure = new TypeError("Failed to fetch");
    open(undefined);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(asked).toBe(1);
    failure = null;
    reportCondition({ condition: "reconnecting" });
    reportCondition({ condition: "connected" });
    await vi.advanceTimersByTimeAsync(1);
    expect(client.getQueryData(QUEUE)).toBe("after");
  });
});
