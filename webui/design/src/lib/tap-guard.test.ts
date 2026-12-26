// A second tap never acts on what has just come under the finger (played on dev, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. The page is a stand-in whose control changes as a list closing up or a panel leaving
// changes it: without the guard every tap below is taken, so three taps on « Ajouter » asked for two films and a
// double « Marquer comme vu » marked a second one. The taps a person means are held to pass beside each refusal.
import { beforeEach, describe, expect, it } from "vitest";
import { CHAIN_MILLISECONDS, createTapGuard, SETTLE_MILLISECONDS, type Control } from "./tap-guard";

const page = { now: 0, control: null as Control | null, shown: "/discover" };
const AT = { x: 200, y: 600 };
const FIRST: Control = { element: "a", subject: "follow=First" };
const SECOND: Control = { element: "b", subject: "follow=Second" };

/** A guard over the page above. */
const guard = () => createTapGuard({ controlAt: () => page.control, pageShown: () => page.shown, now: () => page.now });

beforeEach(() => {
  page.now = 10_000;
  page.control = FIRST;
  page.shown = "/discover";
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
    taps.layerMoves(300, false);
    page.now += 299;
    expect(taps.landed(AT)).toBe(false);
    page.now += 1;
    expect(taps.landed({ x: 60, y: 120 })).toBe(true);
  });
});

describe("a tap where a layer has just brought a control", () => {
  it("is taken once the layer is still, though the control came with the last frame of its slide", () => {
    const taps = guard();
    taps.landed(AT);
    page.now += 2_000;
    taps.layerMoves(450, true);
    page.now += 440;
    expect(taps.landed({ x: 60, y: 120 })).toBe(false);
    taps.letGo();
    taps.landed(AT);
    page.now += 1_000;
    taps.layerMoves(450, true);
    page.control = SECOND;
    page.now += 480;
    taps.look();
    page.now += 20;
    expect(taps.landed(AT)).toBe(true);
  });

  it("is refused on what a dialog uncovered, though the dialog's shorter slide is over", () => {
    // « Couper l'accès » tapped twice opened the role's panel behind the closing confirmation (dev, 2026-12-26).
    for (const [gap, taken] of [[150, false], [350, false], [400, false], [460, true]] as const) {
      page.control = FIRST;
      const taps = guard();
      taps.landed(AT);
      taps.layerMoves(300, false);
      page.control = SECOND;
      page.now += 50;
      taps.look();
      page.now += gap - 50;
      expect(taps.landed(AT), `${gap} ms`).toBe(taken);
    }
  });

  it("is refused again while a burst goes on after the layer is still", () => {
    const taps = guard();
    taps.landed(AT);
    taps.layerMoves(450, false);
    page.control = SECOND;
    const taken = [400, 400, 400].map((gap) => {
      page.now += gap;
      taps.look();
      return taps.landed(AT);
    });
    expect(taken).toEqual([false, false, false]);
  });
});

describe("taps that keep coming at one place, slower than a slide", () => {
  // « Ajouter » at 600 ms asked for a second film at the third tap, for a third one at the fifth (2026-12-26).
  const act = (name: string): Control => ({ element: `act ${name}`, subject: `add=${name}` });
  const card = (name: string): Control => ({ element: `card ${name}`, subject: `panel=${name}` });

  /** A list whose cards open a panel under the finger, and whose panel's act closes it: what each tap does. */
  function burst(gaps: readonly number[], opens: "layer" | "page" | "addressed layer" = "layer") {
    const taps = guard();
    const written: string[] = [];
    const films = ["A", "B", "C", "D", "E", "F"];
    page.control = act("A");
    for (const gap of [0, ...gaps]) {
      const seenUntil = page.now + gap;
      while (page.now + 50 < seenUntil) {
        page.now += 50;
        taps.look();
      }
      page.now = seenUntil;
      if (!taps.landed(AT)) continue;
      if ((page.control?.subject ?? "").startsWith("add=")) {
        written.push(films.shift() ?? "");
        page.control = card(films[0]);
        if (opens === "page") taps.wentBack();
        else taps.layerMoves(450, false);
        if (opens !== "layer") page.shown = "/";
      } else {
        page.control = act(films[0]);
        if (opens !== "page") taps.layerMoves(450, true);
        if (opens !== "layer") page.shown = `/media/${films[0]}`;
      }
    }
    return { taps, written };
  }

  it.each([100, 180, 250, 400, 500, 600, 800, 990])("write once, for the first medium, %i ms apart", (gap) => {
    for (const count of [2, 3, 5]) expect(burst(Array(count - 1).fill(gap)).written, `${count} taps`).toEqual(["A"]);
  });

  it.each(["page", "addressed layer"] as const)("write once too where the card opens: %s", (opens) => {
    expect(burst([600, 600, 600, 600], opens).written).toEqual(["A"]);
  });

  it("are deliberate again after a pause", () => {
    expect(burst([600, 600, CHAIN_MILLISECONDS + 1]).written).toEqual(["A", "B"]);
  });

  it.each(["elsewhere", "after a scroll or a key"])("are deliberate again %s", (where) => {
    const { taps } = burst([600]);
    page.now += 500;
    if (where === "elsewhere") taps.landed({ x: 60, y: 120 });
    else taps.letGo();
    page.now += 500;
    expect(taps.landed(AT)).toBe(true);
  });

  it("open a card, act in it and open the next one: nothing had acted before the act", () => {
    const taps = guard();
    page.control = card("A");
    const taken = [taps.landed(AT)];
    for (const [control, opens] of [[act("A"), true], [card("B"), false]] as const) {
      taps.layerMoves(450, opens);
      page.control = control;
      page.now += 50;
      taps.look();
      page.now += 550;
      taken.push(taps.landed(AT));
    }
    expect(taken).toEqual([true, true, true]);
  });

  it("confirm in the dialog the act itself opened", () => {
    const taps = guard();
    page.control = act("A");
    taps.landed(AT);
    taps.layerMoves(450, false);
    taps.layerMoves(300, true);
    page.control = { element: "confirm", subject: "confirm=A" };
    page.now += 50;
    taps.look();
    page.now += 550;
    expect(taps.landed(AT)).toBe(true);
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
