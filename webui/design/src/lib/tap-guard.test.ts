// A second tap never acts on what has just come under the finger (played on dev, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. The page is a stand-in whose control changes as a list closing up or a panel leaving
// changes it: without the guard every tap below is taken, so three taps on « Ajouter » asked for two films and a
// double « Marquer comme vu » marked a second one. The taps a person means are held to pass beside each refusal.
import { beforeEach, describe, expect, it } from "vitest";
import { createTapGuard, SETTLE_MILLISECONDS, type Control } from "./tap-guard";

const page = { now: 0, control: null as Control | null };
const AT = { x: 200, y: 600 };
const FIRST: Control = { element: "a", subject: "follow=First" };
const SECOND: Control = { element: "b", subject: "follow=Second" };

/** A guard over the page above. */
const guard = () => createTapGuard({ controlAt: () => page.control, now: () => page.now });

beforeEach(() => {
  page.now = 10_000;
  page.control = FIRST;
});

describe("a tap where the last one landed", () => {
  it("is refused while another control has only just come there, and taken once it has settled", () => {
    const taps = guard();
    expect(taps.landed(AT)).toBe(true);
    page.control = SECOND;
    page.now += 50;
    taps.look();
    page.now += 100;
    expect(taps.landed(AT)).toBe(false);
    page.now += SETTLE_MILLISECONDS;
    expect(taps.landed(AT)).toBe(true);
  });

  it("refuses a whole burst, each refused tap starting the wait again", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = SECOND;
    const taken = [180, 180, 180, 180, 400].map((gap) => {
      page.now += gap;
      return taps.landed(AT);
    });
    expect(taken).toEqual([false, false, false, false, false]);
  });

  it("is taken at once on the same control, though it was drawn again", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = { element: "a drawn again", subject: FIRST.subject };
    page.now += 80;
    expect(taps.landed(AT)).toBe(true);
  });

  it("is told from the same element kept for another row", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = { element: FIRST.element, subject: "follow=Second" };
    page.now += 80;
    expect(taps.landed(AT)).toBe(false);
  });
});

describe("a tap somewhere else", () => {
  it("is taken at once when no layer moved", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = SECOND;
    page.now += 80;
    expect(taps.landed({ x: 60, y: 120 })).toBe(true);
  });

  it("waits for the layer that is moving, whatever it lands on", () => {
    const taps = guard();
    taps.layerMoves(300);
    page.now += 299;
    expect(taps.landed(AT)).toBe(false);
    page.now += 1;
    expect(taps.landed({ x: 60, y: 120 })).toBe(true);
  });
});

describe("a gesture that is no tap", () => {
  it("lets go of the last place: what a scroll brings under the finger is wanted there", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = SECOND;
    page.now += 80;
    taps.letGo();
    expect(taps.landed(AT)).toBe(true);
  });
});
