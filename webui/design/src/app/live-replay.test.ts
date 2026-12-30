// A reconnect replays what the stream carried while the socket was down, and the reads those events
// refresh are asked again once each — not once per event (v1 counterpart of prod's refetch storm).
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** A socket the test drives: it records what was dialled, and says what the server says. */
class DrivenSocket extends EventTarget {
  static dialled: DrivenSocket[] = [];

  constructor(readonly url: string) {
    super();
    DrivenSocket.dialled.push(this);
  }

  say(frame: unknown): void {
    this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(frame) }));
  }

  drop(): void {
    this.dispatchEvent(Object.assign(new Event("close"), { code: 1006 }));
  }

  send(): void {}
  close(): void {}
}

const latest = (): DrivenSocket => DrivenSocket.dialled[DrivenSocket.dialled.length - 1];
const QUEUE = "/api/v1/acquisition/to-handle";
const STAGING = "/api/v1/staging/media";
const JOURNEYS = "/api/v1/acquisition/journeys";
const SUGGESTIONS = "/api/v1/acquisition/suggestions";
const ACCOUNT = "/api/v1/auth/me";
const BURST = 50;
/** The quiet a replay must keep before what it collected is asked (`REPLAY_QUIET_MS`). */
const QUIET = 250;

const hello = (head: string) => ({ type: "ws.hello", data: { build_commit: "dev", last_id: head } });
const event = (id: number, type: string) => ({ id: `${id}-0`, type, data: {} });

/** What the world holds: the reads on screen, in the order they were asked, and the stream. */
type World = {
  /** Every read asked, in order, each by its address. */
  asked: string[];
  /** How many times one read was asked. */
  count: (address: string) => number;
  /** Replays events 2..last the way the server does after a reconnect whose hello names `head`. */
  reconnect: (head: number) => Promise<void>;
  /** Says one frame on the newest socket, then lets the reads it started settle. */
  say: (frame: unknown) => Promise<void>;
  unsubscribe: () => void;
};

/**
 * Builds the page's reads, installs the relay and the live rules, delivers one event so a cursor is held,
 * and forgets what that cost.
 *
 * @param addresses The reads on screen.
 * @returns The world the cases drive.
 */
async function connected(addresses: string[]): Promise<World> {
  const { installRelay } = await import("../lib/relay");
  const { installLiveUpdates } = await import("./live-updates");
  const client = new QueryClient();
  const asked: string[] = [];
  const unsubscribers = addresses.map((address) =>
    new QueryObserver(client, {
      queryKey: [address],
      queryFn: () => {
        asked.push(address);
        return Promise.resolve("rows");
      },
      staleTime: Infinity,
    }).subscribe(() => {}),
  );
  await vi.advanceTimersByTimeAsync(0);
  installLiveUpdates(client);
  installRelay();
  latest().say(hello("1-0"));
  latest().say(event(1, "TunnelQueued"));
  await vi.advanceTimersByTimeAsync(0);
  asked.length = 0;
  return {
    asked,
    count: (address) => asked.filter((one) => one === address).length,
    reconnect: async (head) => {
      latest().drop();
      await vi.advanceTimersByTimeAsync(1000);
      latest().say(hello(`${head}-0`));
    },
    say: async (frame) => {
      latest().say(frame);
      await vi.advanceTimersByTimeAsync(0);
    },
    unsubscribe: () => unsubscribers.forEach((one) => one()),
  };
}

/** The read no event names: what a gap alone has read again. */
const SOFTWARE = "/api/v1/system/software";

// A PHONE ASLEEP PAST THE STREAM'S 10,000 ENTRIES, or a Redis that was down: what was missed cannot be replayed.
describe("events the stream can no longer give back", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    DrivenSocket.dialled = [];
    vi.stubGlobal("WebSocket", DrivenSocket);
    vi.stubGlobal("location", { protocol: "https:", host: "tm-design.invalid" });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("has every read asked again when the hello says so, and the next reconnection ask from the head", async () => {
    const world = await connected([QUEUE, ACCOUNT, SOFTWARE]);
    latest().drop();
    await vi.advanceTimersByTimeAsync(1000);
    latest().say({ type: "ws.hello", data: { build_commit: "dev", last_id: "900-0", gap: true } });
    await vi.advanceTimersByTimeAsync(QUIET);

    expect([...world.asked].sort()).toEqual([ACCOUNT, QUEUE, SOFTWARE].sort());
    latest().drop();
    await vi.advanceTimersByTimeAsync(1000);
    expect(latest().url).toContain("last_id=900-0");
    world.unsubscribe();
  });

  it("has every read asked again, once, when several processes say they dropped events", async () => {
    const world = await connected([QUEUE, ACCOUNT, SOFTWARE]);
    await world.say(event(2, "ws.gap"));
    await world.say(event(3, "ws.gap"));
    await vi.advanceTimersByTimeAsync(QUIET);

    expect([...world.asked].sort()).toEqual([ACCOUNT, QUEUE, SOFTWARE].sort());
    world.unsubscribe();
  });

  // A correction's proposals or a deletion's list, swapped under the confirmation that is checked against them.
  it("leaves what a confirmation is checked against as it was shown, at a gap", async () => {
    const shown = ["/api/v1/library/deletion-preview", "/api/v1/library/identity", "/api/v1/library/off-catalogue/7/correction"];
    const world = await connected([QUEUE, "/api/v1/config/files/ranking.json5", ...shown]);
    await world.say(event(2, "ws.gap"));
    await vi.advanceTimersByTimeAsync(QUIET);

    expect([...world.asked].sort()).toEqual([QUEUE, "/api/v1/config/files/ranking.json5"].sort());
    world.unsubscribe();
  });

  it("asks nothing again at a hello that says no gap", async () => {
    const world = await connected([QUEUE, ACCOUNT, SOFTWARE]);
    await world.reconnect(1);
    await vi.advanceTimersByTimeAsync(5000);

    expect(world.asked).toEqual([]);
    world.unsubscribe();
  });
});

describe("a reconnect replaying a burst of events", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    DrivenSocket.dialled = [];
    vi.stubGlobal("WebSocket", DrivenSocket);
    vi.stubGlobal("location", { protocol: "https:", host: "tm-design.invalid" });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("asks the same read again once, however many events the replay carries", async () => {
    const world = await connected([QUEUE]);
    await world.reconnect(BURST + 1);
    for (let one = 2; one <= BURST + 1; one += 1) latest().say(event(one, "TunnelQueued"));
    await vi.advanceTimersByTimeAsync(5000);

    expect(world.count(QUEUE)).toBe(1);
    world.unsubscribe();
  });

  it("asks every distinct read the replay named, each once", async () => {
    const world = await connected([QUEUE, STAGING, JOURNEYS, SUGGESTIONS, ACCOUNT]);
    await world.reconnect(30);
    for (let one = 2; one <= 30; one += 1) {
      const type = ["TunnelQueued", "SuggestionsChanged", "AccountRightsChanged"][one % 3];
      latest().say(event(one, type));
    }
    await vi.advanceTimersByTimeAsync(5000);

    for (const address of [QUEUE, STAGING, JOURNEYS, SUGGESTIONS, ACCOUNT]) {
      expect(world.count(address), address).toBe(1);
    }
    world.unsubscribe();
  });

  it("asks what the replay collected first, and the live event's reads a second later at most, without waiting for the quiet", async () => {
    const world = await connected([QUEUE, STAGING, JOURNEYS, ACCOUNT]);
    await world.reconnect(10);
    await world.say(event(2, "AccountRightsChanged"));
    await world.say(event(3, "TunnelQueued"));
    expect(world.asked).toEqual([]);

    // Past the head: live. No timer is advanced beyond the microtasks `say` lets run.
    await world.say(event(11, "TunnelQueued"));

    expect(world.asked[0]).toBe(ACCOUNT);
    expect(world.count(ACCOUNT)).toBe(1);
    // Asked once by the replay's settlement, once by the live event itself, spaced from it (`LIVE_EVERY_MS`).
    for (const address of [QUEUE, STAGING, JOURNEYS]) expect(world.count(address), address).toBe(1);
    await vi.advanceTimersByTimeAsync(1000);
    for (const address of [QUEUE, STAGING, JOURNEYS]) expect(world.count(address), address).toBe(2);
    world.unsubscribe();
  });

  it("asks a live event's reads at once when nothing is pending, after a replay has settled", async () => {
    const world = await connected([QUEUE]);
    await world.reconnect(5);
    for (let one = 2; one <= 5; one += 1) latest().say(event(one, "TunnelQueued"));
    await vi.advanceTimersByTimeAsync(QUIET);
    expect(world.count(QUEUE)).toBe(1);

    await vi.advanceTimersByTimeAsync(1000);
    await world.say(event(6, "TunnelQueued"));
    expect(world.count(QUEUE)).toBe(2);
    world.unsubscribe();
  });

  describe("the quiet that closes a replay", () => {
    it("holds the reads until 250 ms after the last replayed event, then asks them once", async () => {
      const world = await connected([QUEUE]);
      await world.reconnect(20);
      for (let one = 2; one <= 20; one += 1) latest().say(event(one, "TunnelQueued"));

      await vi.advanceTimersByTimeAsync(QUIET - 1);
      expect(world.count(QUEUE)).toBe(0);
      await vi.advanceTimersByTimeAsync(1);
      expect(world.count(QUEUE)).toBe(1);
      world.unsubscribe();
    });

    it("is started over by every replayed event", async () => {
      const world = await connected([QUEUE]);
      await world.reconnect(20);
      latest().say(event(2, "TunnelQueued"));
      await vi.advanceTimersByTimeAsync(QUIET - 50);
      latest().say(event(3, "TunnelQueued"));
      await vi.advanceTimersByTimeAsync(QUIET - 50);
      expect(world.count(QUEUE)).toBe(0);

      await vi.advanceTimersByTimeAsync(50);
      expect(world.count(QUEUE)).toBe(1);
      world.unsubscribe();
    });

    it("still closes when the server never sends the head the hello named", async () => {
      const world = await connected([QUEUE]);
      await world.reconnect(50);
      // The head entry is withheld from this account; the replay stops at 40 and nothing live follows.
      for (let one = 2; one <= 40; one += 1) latest().say(event(one, "TunnelQueued"));
      await vi.advanceTimersByTimeAsync(QUIET);

      expect(world.count(QUEUE)).toBe(1);
      world.unsubscribe();
    });
  });
});

describe("which events the relay says are a replay", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    DrivenSocket.dialled = [];
    vi.stubGlobal("WebSocket", DrivenSocket);
    vi.stubGlobal("location", { protocol: "https:", host: "tm-design.invalid" });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  /**
   * Installs the relay with two listeners and reports which events each saw, by id, and whether stamped.
   *
   * @returns The listeners' records.
   */
  async function listening(): Promise<{ first: [string, boolean][]; second: [string, boolean][] }> {
    const { installRelay } = await import("../lib/relay");
    const { subscribeToEvents } = await import("../lib/relay-events");
    const first: [string, boolean][] = [];
    const second: [string, boolean][] = [];
    subscribeToEvents((one) => first.push([one.id, one.replay === true]));
    subscribeToEvents((one) => second.push([one.id, one.replay === true]));
    installRelay();
    return { first, second };
  }

  it("stamps the events up to the head the hello named, the head included, and not the ones after", async () => {
    const seen = await listening();
    latest().say(hello("1-0"));
    latest().say(event(1, "X"));
    latest().drop();
    await vi.advanceTimersByTimeAsync(1000);
    seen.first.length = 0;
    seen.second.length = 0;

    latest().say(hello("4-0"));
    for (const one of [2, 3, 4, 5, 6]) latest().say(event(one, "X"));

    expect(seen.first).toEqual([["2-0", true], ["3-0", true], ["4-0", true], ["5-0", false], ["6-0", false]]);
    // Every listener sees every event once, stamped alike.
    expect(seen.second).toEqual(seen.first);
  });

  it("stamps nothing on a first connection, which holds no cursor and is told where the stream stands", async () => {
    const seen = await listening();
    latest().say(hello("4-0"));
    for (const one of [1, 2, 3]) latest().say(event(one, "X"));

    expect(seen.first.map(([, replay]) => replay)).toEqual([false, false, false]);
  });

  it("stamps nothing when the head is not newer than the cursor held", async () => {
    const seen = await listening();
    latest().say(hello("5-0"));
    latest().say(event(5, "X"));
    latest().drop();
    await vi.advanceTimersByTimeAsync(1000);
    seen.first.length = 0;

    // Nothing happened while the socket was down: the head is where the cursor already is, so there is
    // no replay to wait for, even for an event the stream hands over a second time.
    latest().say(hello("5-0"));
    latest().say(event(5, "X"));
    latest().say(event(6, "X"));

    expect(seen.first).toEqual([["5-0", false], ["6-0", false]]);
  });

  it("stamps nothing once the cursor is reset", async () => {
    const seen = await listening();
    const { resetCursor } = await import("../lib/relay-events");
    latest().say(hello("1-0"));
    latest().say(event(1, "X"));
    latest().drop();
    await vi.advanceTimersByTimeAsync(1000);
    latest().say(hello("9-0"));
    resetCursor();
    seen.first.length = 0;

    latest().say(event(2, "X"));

    expect(seen.first).toEqual([["2-0", false]]);
  });
});
