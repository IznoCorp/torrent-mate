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
const BURST = 50;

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
    const { installRelay } = await import("../lib/relay");
    const { installLiveUpdates } = await import("./live-updates");
    const client = new QueryClient();
    const queryFn = vi.fn(() => Promise.resolve("rows"));
    const observer = new QueryObserver(client, { queryKey: [QUEUE], queryFn, staleTime: Infinity });
    const unsubscribe = observer.subscribe(() => {});
    await vi.advanceTimersByTimeAsync(0);
    installLiveUpdates(client);
    installRelay();

    // Connected, one event delivered: the cursor is held, so a reconnect replays from it.
    latest().say({ type: "ws.hello", data: { build_commit: "dev", last_id: "1-0" } });
    latest().say({ id: "1-0", type: "TunnelQueued", data: {} });
    await vi.advanceTimersByTimeAsync(0);
    queryFn.mockClear();

    latest().drop();
    await vi.advanceTimersByTimeAsync(1000);
    latest().say({ type: "ws.hello", data: { build_commit: "dev", last_id: `${BURST + 1}-0` } });
    for (let one = 2; one <= BURST + 1; one += 1) {
      latest().say({ id: `${one}-0`, type: "TunnelQueued", data: {} });
    }
    await vi.advanceTimersByTimeAsync(5000);

    expect(queryFn).toHaveBeenCalledTimes(1);
    unsubscribe();
  });
});
