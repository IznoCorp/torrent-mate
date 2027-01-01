// When the relay calls again after a drop: close to the server's return after a restart, never all pages in one
// instant, and not at all from a page nobody sees or a device with no network.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** A server that is away: every socket dialled closes on the next turn, and the time of each call is kept. */
class AwaySocket extends EventTarget {
  static calls: number[] = [];

  constructor() {
    super();
    AwaySocket.calls.push(Date.now());
    setTimeout(() => this.dispatchEvent(Object.assign(new Event("close"), { code: 1006 })), 0);
  }

  send(): void {}
  close(): void {}
}

/** What the page and the device say of themselves, and who listens to their changes. */
function surroundings() {
  const target = new EventTarget();
  const page = { visibilityState: "visible" };
  const device = { onLine: true };
  vi.stubGlobal("document", Object.assign(page, {
    addEventListener: target.addEventListener.bind(target),
    removeEventListener: target.removeEventListener.bind(target),
  }));
  vi.stubGlobal("navigator", device);
  vi.stubGlobal("addEventListener", target.addEventListener.bind(target));
  return { page, device, say: (type: string) => target.dispatchEvent(new Event(type)) };
}

/** The waits between one call and the next. */
const waits = (): number[] => AwaySocket.calls.slice(1).map((at, index) => at - AwaySocket.calls[index]);

describe("the calls to a server that is away", () => {
  let around: ReturnType<typeof surroundings>;

  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    AwaySocket.calls = [];
    vi.stubGlobal("WebSocket", AwaySocket);
    vi.stubGlobal("location", { protocol: "https:", host: "tm-design.invalid" });
    around = surroundings();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const start = async (): Promise<void> => (await import("./relay")).installRelay();

  it("come a second apart at most for the first 20 s, then further and further apart", async () => {
    await start();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(Math.max(...waits())).toBeLessThanOrEqual(1000);

    AwaySocket.calls = [Date.now()];
    await vi.advanceTimersByTimeAsync(60_000);
    const later = waits().slice(1);
    expect(Math.max(...later)).toBeGreaterThan(4000);
    expect(Math.max(...later)).toBeLessThanOrEqual(8000);
  });

  it("are not made at one instant by two pages that lost the server together", async () => {
    const chance = vi.spyOn(Math, "random").mockReturnValue(0);
    await start();
    await vi.advanceTimersByTimeAsync(5000);
    const early = waits();

    vi.resetModules();
    AwaySocket.calls = [];
    chance.mockReturnValue(0.99);
    await start();
    await vi.advanceTimersByTimeAsync(5000);

    expect(early[1]).not.toBe(waits()[1]);
  });

  it.each([
    ["a hidden page", () => { around.page.visibilityState = "hidden"; },
      () => { around.page.visibilityState = "visible"; around.say("visibilitychange"); }],
    ["a device with no network", () => { around.device.onLine = false; },
      () => { around.device.onLine = true; around.say("online"); }],
  ])("stop for %s, and start again close together when it is back", async (_name, leave, back) => {
    await start();
    await vi.advanceTimersByTimeAsync(30_000);
    leave();
    await vi.advanceTimersByTimeAsync(10_000);
    AwaySocket.calls = [];
    await vi.advanceTimersByTimeAsync(120_000);
    expect(AwaySocket.calls).toHaveLength(0);

    back();
    await vi.advanceTimersByTimeAsync(5000);
    expect(AwaySocket.calls.length).toBeGreaterThanOrEqual(5);
    expect(Math.max(...waits())).toBeLessThanOrEqual(1000);
  });
});
