// The relay's cursor before any event: the hello names where the stream stands, so
// a socket that drops on a quiet server asks for what happened while it was down.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** A socket the test drives: it records what was dialled, and says what the server says. */
class DrivenSocket extends EventTarget {
  static dialled: DrivenSocket[] = [];
  readonly url: string;

  constructor(url: string) {
    super();
    this.url = url;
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

/** The newest socket the relay dialled. */
const latest = (): DrivenSocket => DrivenSocket.dialled[DrivenSocket.dialled.length - 1];

const hello = (lastId: string) => ({ type: "ws.hello", data: { build_commit: "dev", last_id: lastId } });

describe("a reconnection before any event", () => {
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

  it("asks for what came after the position the hello named, and keeps its own cursor once it has one", async () => {
    const { installRelay } = await import("./relay");
    installRelay();
    latest().say(hello("7-0"));
    latest().drop();
    await vi.advanceTimersByTimeAsync(1000);
    expect(latest().url).toBe("wss://tm-design.invalid/api/v1/events?last_id=7-0");

    // The server's head has moved on; the replay, not the hello, brings this client there.
    latest().say(hello("9-0"));
    latest().drop();
    await vi.advanceTimersByTimeAsync(1000);
    expect(latest().url).toBe("wss://tm-design.invalid/api/v1/events?last_id=7-0");
  });

  it("says the link is lost as soon as the browser is offline, and dials again when it is back", async () => {
    const network = new EventTarget();
    vi.stubGlobal("addEventListener", network.addEventListener.bind(network));
    const { installRelay } = await import("./relay");
    const { readCondition } = await import("./relay-condition");
    installRelay();
    latest().say(hello("7-0"));
    network.dispatchEvent(new Event("offline"));
    expect(readCondition().condition).toBe("lost");
    // NOTHING IS DIALLED meanwhile: the silence deadline of the socket let go is gone with it.
    await vi.advanceTimersByTimeAsync(120_000);
    expect(DrivenSocket.dialled).toHaveLength(1);
    network.dispatchEvent(new Event("online"));
    await vi.advanceTimersByTimeAsync(1000);
    expect(DrivenSocket.dialled).toHaveLength(2);
    latest().say(hello("7-0"));
    expect(readCondition().condition).toBe("connected");
  });

  it("says the link is lost from the first frame of a page opened with no network", async () => {
    vi.stubGlobal("navigator", { onLine: false });
    const { installRelay } = await import("./relay");
    const { readCondition } = await import("./relay-condition");
    installRelay();
    expect(readCondition().condition).toBe("lost");
  });

  it.each([true, false])("tells a sign-out asked for from a session that ended by itself (%s)", async (asked) => {
    const { installRelay, reconnectNow } = await import("./relay");
    const { readCondition } = await import("./relay-condition");
    const { beginSessionClosing } = await import("./session-closing");
    installRelay();
    latest().say(hello("7-0"));
    if (asked) beginSessionClosing();
    latest().dispatchEvent(Object.assign(new Event("close"), { code: 4401 }));
    expect(readCondition()).toMatchObject({ condition: "refused", signedOut: asked });
    reconnectNow();
    expect(readCondition()).toMatchObject({ condition: "connecting", signedOut: false });
  });
});
