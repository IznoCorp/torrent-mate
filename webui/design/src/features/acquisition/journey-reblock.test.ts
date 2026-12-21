// A requeue whose step blocks again says so (row 529, D6).
//
// WHAT MAKES THIS NON-VACUOUS. « Relancer l'étape » answers 202 and the worker runs the step again two seconds
// later; when the step fails the same way the card goes back to what it was, and the screen showed nothing of
// the attempt. The watch is driven by the stream's own events through `announce`, and the card it re-reads is
// the one the test controls: a block whose time moved is « again », one whose time did not is a card nobody
// ran, and the events of a replay or of other kinds are no answer at all.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { announce, resetCursor } from "../../lib/relay-events";
import { watchForReblock } from "./journey-reblock";

let stopped: number | null;
let said: number;
let stop: () => void;

/** Lets a handler that awaits the re-read finish. */
const settle = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => {
  vi.useFakeTimers();
  resetCursor();
  stopped = 100;
  said = 0;
  stop = watchForReblock({ was: 100, reread: async () => stopped, said: () => (said += 1) });
});
afterEach(() => {
  stop();
  vi.useRealTimers();
});

describe("a requeue whose step blocks again", () => {
  it("says so when the card is blocked at a later time than before the ask", async () => {
    stopped = 130;
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(1);
  });

  it("says nothing of a block the card already held (another tunnel's event)", async () => {
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(0);
  });

  it("says nothing of a card that is no longer blocked", async () => {
    stopped = null;
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(0);
  });

  it("ignores a replayed event and an event of another kind", async () => {
    stopped = 130;
    announce({ id: "1-0", type: "TunnelBlocked", data: {}, replay: true });
    announce({ id: "1-1", type: "TunnelProgressed", data: {} });
    await settle();
    expect(said).toBe(0);
  });

  it("says it once, then stops listening", async () => {
    stopped = 130;
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    stopped = 160;
    announce({ id: "1-1", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(1);
  });

  it("stops listening when the tunnel ends, or when nothing came for two minutes", async () => {
    announce({ id: "1-0", type: "TunnelClosed", data: {} });
    stopped = 130;
    announce({ id: "1-1", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(0);

    const late = watchForReblock({ was: 100, reread: async () => 200, said: () => (said += 1) });
    await vi.advanceTimersByTimeAsync(121_000);
    announce({ id: "1-2", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(0);
    late();
  });
});
