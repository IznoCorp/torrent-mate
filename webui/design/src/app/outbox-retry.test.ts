// An act kept while requests do not pass is tried again by itself, each time a little later, and never sent twice.
//
// WHAT MAKES THIS NON-VACUOUS. The real queue and the real `send`, over a recording `fetch` and a stand-in for the
// device's storage: no `online` event is ever fired, which is what the cut of 2026-12-29 did on dev, where a kept act
// left only once the page was loaded again.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryObserver } from "@tanstack/react-query";
import type { Envelope } from "./outbox-store";

const disk = vi.hoisted(() => new Map<string, Envelope>());
vi.mock("./outbox-store", () => ({
  keep: async (envelope: Envelope) => { disk.set(envelope.key, envelope); return true; },
  waiting: async () => [...disk.values()],
  forget: async (key: string) => void disk.delete(key),
  forgetEverything: async () => disk.clear(),
}));

const FOLLOWED = "/api/v1/acquisition/followed";
let asked: (string | null)[];
let passes: boolean;
let status: number;

/** Loads the application, as a page does. */
async function load() {
  vi.resetModules();
  const [client, outbox] = await Promise.all([import("../lib/query-client"), import("./outbox")]);
  outbox.installOutbox();
  await vi.advanceTimersByTimeAsync(0);
  return { ...client, ...outbox };
}

beforeEach(() => {
  vi.useFakeTimers();
  disk.clear();
  asked = [];
  passes = false;
  status = 200;
  vi.stubGlobal("window", globalThis);
  vi.stubGlobal("addEventListener", () => undefined);
  vi.stubGlobal("fetch", async (_: string, options: RequestInit = {}) => {
    asked.push(new Headers(options.headers).get("idempotency-key"));
    if (!passes) throw new TypeError("Failed to fetch");
    await new Promise((answered) => setTimeout(answered, 50));
    return new Response(status === 200 ? "{}" : JSON.stringify({ status, title: "refused", detail: "no", code: "follow.exists" }), { status });
  });
});
afterEach(() => {
  vi.clearAllTimers();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("a network that swallows a request, answering nothing and refusing nothing", () => {
  const REMOVED = "/api/v1/library/items";

  beforeEach(() => {
    // THE FAKE CLOCK DOES NOT MOVE the platform's own deadline: it is the same one, on that clock.
    vi.spyOn(AbortSignal, "timeout").mockImplementation((delay) => {
      const late = new AbortController();
      setTimeout(() => late.abort(new DOMException("late", "TimeoutError")), delay);
      return late.signal;
    });
    vi.stubGlobal("fetch", (_: string, options: RequestInit = {}) => {
      asked.push(new Headers(options.headers).get("idempotency-key"));
      return new Promise((answered, lost) => {
        if (passes) answered(new Response("{}", { status: 200 }));
        options.signal?.addEventListener("abort", () => lost(options.signal?.reason));
      });
    });
  });
  afterEach(() => void vi.restoreAllMocks());

  it("keeps the act past the deadline, and sends it once more under the same key", async () => {
    const page = await load();
    const sent = page.send("POST", FOLLOWED, {});
    await vi.advanceTimersByTimeAsync(page.ANSWER_DEADLINE_MS);
    expect(await sent).toBe(page.HELD);
    passes = true;
    await vi.advanceTimersByTimeAsync(120_000);
    expect(new Set(asked).size).toBe(1);
    expect([disk.size, page.outboxDepth()]).toEqual([0, 0]);
  });

  it("says a read unanswered past the deadline", async () => {
    const page = await load();
    const refused = vi.fn();
    void page.read("/api/v1/trackers").catch(refused);
    await vi.advanceTimersByTimeAsync(page.ANSWER_DEADLINE_MS);
    expect(refused).toHaveBeenCalledTimes(1);
  });

  it("gives up on no deletion, which may last and is never kept", async () => {
    const page = await load();
    const ended = vi.fn();
    void page.send("DELETE", REMOVED, {}).finally(ended).catch(() => undefined);
    await vi.advanceTimersByTimeAsync(page.ANSWER_DEADLINE_MS * 2);
    expect(ended).not.toHaveBeenCalled();
  });
});

describe("an act kept with no event of the network", () => {
  it("leaves by itself, once, and is said where nobody else says it", async () => {
    const page = await load();
    const said = vi.fn();
    page.setSayLeft(said);
    expect(await page.send("POST", FOLLOWED, {})).toBe(page.HELD);

    await vi.advanceTimersByTimeAsync(5_000);
    passes = true;
    const tried = asked.length;
    await vi.advanceTimersByTimeAsync(120_000);

    expect(asked).toHaveLength(tried + 1);
    expect(new Set(asked).size).toBe(1);
    expect([disk.size, page.outboxDepth(), said.mock.calls.length]).toEqual([0, 0, 1]);
  });

  it("is asked for less and less often while nothing passes", async () => {
    const page = await load();
    await page.send("POST", FOLLOWED, {});
    asked.length = 0;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(asked).toHaveLength(5); // after 2, 6, 14, 29 and 59 seconds
  });

  it("is no more asked for once refused", async () => {
    const page = await load();
    await page.send("POST", FOLLOWED, {});
    [passes, status] = [true, 409];
    await vi.advanceTimersByTimeAsync(3_000);
    const tried = asked.length;
    await vi.advanceTimersByTimeAsync(120_000);
    expect(asked).toHaveLength(tried);
    expect(page.refusedDepartures()).toHaveLength(1);
  });

  it("is sent by one tab alone, both trying it at once", async () => {
    let held: Promise<unknown> = Promise.resolve();
    vi.stubGlobal("navigator", { locks: {
      request: (_: string, run: () => Promise<unknown>) => (held = held.then(run)),
    } });
    const first = await load();
    await first.send("POST", FOLLOWED, {});
    asked.length = 0;
    passes = true;
    // The second tab starts while the act waits: it sends it at its start, as the first tries again.
    const [second] = await Promise.all([load(), first.departAll(), vi.advanceTimersByTimeAsync(200)]);
    await vi.advanceTimersByTimeAsync(120_000);
    expect(asked).toHaveLength(1);
    expect([first.outboxDepth(), second.outboxDepth()]).toEqual([0, 0]);
  });
});

describe("a first read under way when what it reads moves", () => {
  it("is read again once it lands: it holds what was true before", async () => {
    const page = await load();
    const client = page.createQueryClient();
    const answers: ((value: string) => void)[] = [];
    const reads = new QueryObserver(client, {
      queryKey: [FOLLOWED], queryFn: () => new Promise<string>((answer) => void answers.push(answer)),
    });
    const stop = reads.subscribe(() => undefined);
    void client.invalidateQueries({ queryKey: [FOLLOWED] });
    answers[0]("before");
    await vi.advanceTimersByTimeAsync(1);
    expect(answers).toHaveLength(2);
    answers[1]("after");
    await vi.advanceTimersByTimeAsync(1);
    expect(client.getQueryData([FOLLOWED])).toBe("after");
    expect(answers).toHaveLength(2);
    stop();
  });
});
