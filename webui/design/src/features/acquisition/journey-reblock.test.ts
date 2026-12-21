// A requeue whose step blocks again says so (row 529, D6).
//
// WHAT MAKES THIS NON-VACUOUS. « Relancer l'étape » answers 202 and the worker runs the step again two seconds
// later; when the step fails the same way the card goes back to what it was, and the screen showed nothing of
// the attempt. The watch is driven by the stream's own events through `announce`, and the card it re-reads is
// the one the test controls: a block dated after the ask is « again », one that is not is a card nobody ran, and
// the events of a replay or of other kinds are no answer at all. THE STREAM NAMES NO TUNNEL, so no event is read
// for whose it is: another tunnel's ending never ends the watch, and the card's own re-read is the only answer.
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
  stop = watchForReblock({ key: "j-1", after: 100, reread: async () => stopped, said: () => (said += 1) });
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

  it("is not ended by another tunnel's ending: the stream names no tunnel", async () => {
    announce({ id: "1-0", type: "TunnelClosed", data: {} });
    announce({ id: "1-1", type: "TunnelDone", data: {} });
    stopped = 130;
    announce({ id: "1-2", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(1);
  });

  it("answers nothing for a card carrying no date: nothing proves the block is a new one", async () => {
    stopped = null;
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(0);
  });

  it("is one watch per journey: a second ask replaces the first, and a re-block is said once", async () => {
    const second = watchForReblock({ key: "j-1", after: 100, reread: async () => stopped, said: () => (said += 1) });
    stopped = 130;
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(1);
    second();
  });

  it("keeps a watch per journey: another journey's ask does not replace it", async () => {
    let other = 0;
    const away = watchForReblock({ key: "j-2", after: 100, reread: async () => 130, said: () => (other += 1) });
    stopped = 130;
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(1);
    expect(other).toBe(1);
    away();
  });

  it("stops listening when nothing came for two minutes", async () => {
    await vi.advanceTimersByTimeAsync(121_000);
    stopped = 130;
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(said).toBe(0);
  });
});
