/**
 * Unit tests for {@link freshSince} — the cursor that hands each ring event
 * over once, including after the cursor event was evicted past the ring's cap.
 */

import { describe, expect, it } from "vitest";

import type { EventMessage } from "@/api/events";
import { freshSince } from "@/hooks/useFreshEvents";

/** An event with the given stream id. */
function ev(id: string): EventMessage {
  return { id, type: "StepCompleted", data: {} };
}

describe("freshSince", () => {
  it("hands over the whole ring when nothing was handled yet", () => {
    const ring = [ev("1-0"), ev("2-0")];

    expect(freshSince(ring, null)).toEqual(ring);
  });

  it("hands over the events after the cursor while it is still in the ring", () => {
    const cursor = ev("2-0");
    const ring = [ev("1-0"), cursor, ev("3-0"), ev("4-0")];

    expect(freshSince(ring, cursor).map((e) => e.id)).toEqual(["3-0", "4-0"]);
  });

  it("falls back to stream ids once the cursor was evicted from the ring", () => {
    // The ring kept only the newest events: the cursor « 5-0 » left it. The
    // events newer than it — and only those — are still new.
    const cursor = ev("5-0");
    const ring = [ev("4-1"), ev("5-0"), ev("5-1"), ev("12-0")];

    expect(freshSince(ring, cursor).map((e) => e.id)).toEqual(["5-1", "12-0"]);
  });

  it("hands over nothing when the evicted cursor is the newest event", () => {
    const cursor = ev("9-0");
    const ring = [ev("7-0"), ev("8-0"), ev("9-0")];

    expect(freshSince(ring, cursor)).toEqual([]);
  });
});
