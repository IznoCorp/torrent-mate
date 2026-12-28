// The event stream, simulated at the TRANSPORT (D-L10-3): a fake `WebSocket`, so the page opens
// its stream, greets and replays exactly as it does against the server
// (`docs/reference/event-bus.md` § The WebSocket protocol). `?last_id=` is an EXCLUSIVE lower bound:
// a client that reconnects having seen `3-0` is sent `4-0` onward and never `3-0` again.
//
// NOT ON THE DESIGN HOST. There the real v1 serves the stream, as it serves the
// operations that pass through (`passthrough.ts`): the browser's `WebSocket` is
// left in place, so the page opens that stream with the session's cookie, and
// what the still-mocked operations `emit` here reaches no socket.
import { log, nextIdentifier } from "./stream-server";
import { BUILD_COMMIT, isNewerCursor, HELLO_TYPE, type StreamEntry } from "./stream-protocol";

/** The sockets currently open, so an event reaches each of them. */
let open: MockSocket[] = [];
/** What the seam replaced, kept so nothing claims an uninstall it cannot do. */
let installed = false;

/**
 * The simulated socket, carrying only what a client may legitimately use.
 *
 * NOT A FULL `WebSocket`. It implements the surface the relay is allowed to
 * touch — the four events, `send`, `close`, `readyState`, `url` — and nothing
 * else. A fake that implemented more would invite a client to depend on more,
 * and the real socket is the one that has to answer in production.
 */
class MockSocket extends EventTarget {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  readonly url: string;
  readyState: number = MockSocket.CONNECTING;

  /**
   * Opens a simulated connection and runs the handshake.
   *
   * @param address What the client asked to connect to.
   */
  constructor(address: string | URL) {
    super();
    this.url = String(address);
    // A MACROTASK, so a client that attaches its listeners after construction
    // — which is every client, because `new WebSocket()` returns before a
    // listener can be added — is listening by the time the handshake runs.
    globalThis.setTimeout(() => this.handshake(), 0);
  }

  /**
   * Accepts the socket, greets, then replays.
   */
  private handshake(): void {
    this.readyState = MockSocket.OPEN;
    open.push(this);
    this.dispatchEvent(new Event("open"));
    const head = log.entries.at(-1)?.id ?? "0-0";
    this.push({ type: HELLO_TYPE, data: { build_commit: BUILD_COMMIT, last_id: head } });
    this.replay();
  }

  /**
   * Replays everything the client's cursor says it has not seen.
   *
   * The bound is EXCLUSIVE: a client that reconnects having seen `3-0` is sent
   * `4-0` onward and never `3-0` again.
   */
  private replay(): void {
    const cursor = new URL(this.url, globalThis.location.origin).searchParams.get("last_id");
    if (cursor === null) return;
    for (const entry of log.entries) {
      if (isNewerCursor(entry.id, cursor)) this.push(entry);
    }
  }

  /**
   * Delivers one frame to the client.
   *
   * @param payload What to deliver, serialised the way the server serialises it.
   */
  push(payload: unknown): void {
    if (this.readyState !== MockSocket.OPEN) return;
    this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(payload) }));
  }

  /** Takes the client's frame — its answer to a ping, which this server never sends. */
  send(): void {}

  /**
   * Closes the socket from the client's side.
   *
   * @param code The close code, defaulting to the clean one.
   * @param reason Why.
   */
  close(code = 1000, reason = ""): void {
    if (this.readyState === MockSocket.CLOSED) return;
    this.readyState = MockSocket.CLOSED;
    open = open.filter((socket) => socket !== this);
    // ONE TASK LATER, as a browser delivers it: `close` is never dispatched from inside `close()`.
    globalThis.setTimeout(() => {
      this.dispatchEvent(new CloseEvent("close", { code, reason, wasClean: code === 1000 }));
    }, 0);
  }
}

/**
 * Appends one event to the log and delivers it to whoever is connected.
 *
 * @param type The event class name, as the backend spells it.
 * @param data Its payload.
 * @returns The entry, with the cursor it was given.
 */
export function emit(type: string, data: Record<string, unknown> = {}): StreamEntry {
  const entry: StreamEntry = { id: nextIdentifier(), type, data };
  log.entries.push(entry);
  for (const socket of [...open]) socket.push(entry);
  return entry;
}

/**
 * Installs the fake transport in place of the browser's `WebSocket` — in every
 * build but the design host's, which opens the real stream.
 */
export function installMockStream(): void {
  if (installed || __DESIGN_HOST__) return;
  installed = true;
  globalThis.WebSocket = MockSocket as unknown as typeof WebSocket;
}
