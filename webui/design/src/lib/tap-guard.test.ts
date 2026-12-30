// A second tap never acts on what has just come under the finger (played on dev, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. The page is a stand-in whose control changes as a list closing up or a panel leaving
// changes it: without the guard every tap below is taken, so three taps on « Ajouter » asked for two films and a
// double « Marquer comme vu » marked a second one. The taps a person means are held to pass beside each refusal.
import { beforeEach, describe, expect, it } from "vitest";
import { CHAIN_MILLISECONDS, createTapGuard, SETTLE_MILLISECONDS, type Control } from "./tap-guard";

const page = { now: 0, control: null as Control | null, shown: "/discover" };
const AT = { x: 200, y: 600 };
const FIRST: Control = { element: "a", subject: "follow=First", owner: "First", acts: true };
const SECOND: Control = { element: "b", subject: "follow=Second", owner: "Second", acts: true };

/** A guard over the page above. */
const guard = () => createTapGuard({ controlAt: () => page.control, pageShown: () => page.shown, now: () => page.now });

beforeEach(() => {
  page.now = 10_000;
  page.control = FIRST;
  page.shown = "/discover";
});

describe("a tap where the last one landed", () => {
  it("is refused while another control has only just come there, and taken once the finger has rested", () => {
    const taps = guard();
    expect(taps.landed(AT)).toBe(true);
    page.control = SECOND;
    page.now += 50;
    taps.look();
    page.now += 100;
    expect(taps.landed(AT)).toBe(false);
    page.now += CHAIN_MILLISECONDS + 1;
    expect(taps.landed(AT)).toBe(true);
  });

  // « Marquer comme vu » tapped twice 500 ms apart marked two cards (dev, 2026-12-26).
  it.each([500, 600, 800, 990])("never acts on the medium that took the place of the one acted on, %i ms apart", (gap) => {
    const taps = guard();
    taps.landed(AT);
    page.control = SECOND;
    const taken = [gap, gap, gap].map((wait) => {
      page.now += 50;
      taps.look();
      page.now += wait - 50;
      return taps.landed(AT);
    });
    expect(taken).toEqual([false, false, false]);
  });

  it("is refused on the same button kept for the next medium of the list", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = { ...SECOND, element: FIRST.element };
    page.now += 50;
    taps.look();
    page.now += 500;
    expect(taps.landed(AT)).toBe(false);
  });

  it("is taken on a switch that names its other side after the first tap", () => {
    const taps = guard();
    page.control = { element: "switch", subject: "uploads=off", owner: "", acts: true };
    taps.landed(AT);
    page.control = { element: "switch", subject: "uploads=on", owner: "", acts: true };
    page.now += 50;
    taps.look();
    page.now += 550;
    expect(taps.landed(AT)).toBe(true);
  });

  it("is taken on what only shows something, once it has settled: the next card, the way back", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = { element: "card", subject: "panel=Second", owner: "Second", acts: false };
    page.now += 50;
    taps.look();
    page.now += 550;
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

  // « Relancer » left with its card, came back with it and dropped every tap for a second (dev, 2026-12-30).
  it("is taken at once on the same control come back to a place left empty, tapped meanwhile or not", () => {
    const taps = guard();
    taps.landed(AT);
    for (const tappedEmpty of [false, true]) {
      page.control = null;
      page.now += 1_500;
      taps.look();
      if (tappedEmpty) taps.landed(AT);
      page.control = { ...FIRST, element: `back ${tappedEmpty}` };
      page.now += 40;
      expect(taps.landed(AT)).toBe(true);
    }
  });

  it("is refused on it when another control stood there meanwhile, and starts no new wait", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = SECOND;
    page.now += 1_500;
    taps.look();
    page.control = { ...FIRST, element: "back" };
    page.now += 40;
    taps.look();
    page.now += 40;
    expect(taps.landed(AT)).toBe(false);
    page.now += 420;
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

// « Pas intéressé » tapped three times undid itself: the toast rose under the finger (dev, 2026-12-26).
describe("a message that appears over the page", () => {
  const undo: Control = { element: "undo", subject: "", owner: "", acts: true, inMessage: true };

  it.each([250, 500, 600, 800])("is never answered by the burst that made it appear, %i ms apart", (gap) => {
    const taps = guard();
    taps.landed(AT);
    page.control = undo;
    taps.messageAppears();
    const taken = [gap, gap, gap, gap].map((wait) => {
      page.now += 50;
      taps.look();
      page.now += wait - 50;
      return taps.landed(AT);
    });
    expect(taken).toEqual([false, false, false, false]);
  });

  it("refuses a tap meant for what it has just covered, and takes one made for it", () => {
    const taps = guard();
    page.control = undo;
    taps.messageAppears();
    page.now += SETTLE_MILLISECONDS - 1;
    expect(taps.landed(AT)).toBe(false);
    taps.letGo();
    page.now += 1;
    expect(taps.landed(AT)).toBe(true);
  });

  it("leaves the rest of the page alone", () => {
    const taps = guard();
    taps.messageAppears();
    page.now += 20;
    expect(taps.landed(AT)).toBe(true);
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

  it("waits for the layer that arrives, whatever it lands on", () => {
    const taps = guard();
    taps.layerMoves(300, true);
    page.now += 299;
    expect(taps.landed(AT)).toBe(false);
    page.now += 1;
    expect(taps.landed({ x: 60, y: 120 })).toBe(true);
  });
});

// Every tap was refused for the whole slide of a closing panel, without a word (dev, 2026-12-29).
describe("a tap while a layer leaves", () => {
  const ELSEWHERE = { x: 60, y: 120 };

  it.each([20, 150, 300, 440])("is taken on the page, %i ms after a panel's act closed it", (gap) => {
    const taps = guard();
    page.control = { ...FIRST, layer: "panelOpen" };
    taps.landed(AT);
    taps.layerMoves(450, false, "panelOpen");
    page.control = SECOND;
    page.now += gap;
    expect(taps.landed(ELSEWHERE)).toBe(true);
  });

  it("is refused on the layer itself, still on its way out", () => {
    const taps = guard();
    page.control = { ...SECOND, layer: "panelOpen" };
    taps.layerMoves(450, false, "panelOpen");
    page.now += 200;
    expect(taps.landed(ELSEWHERE)).toBe(false);
  });

  it("is refused where the last one landed, whatever it uncovered", () => {
    const taps = guard();
    page.control = { ...FIRST, layer: "panelOpen" };
    taps.landed(AT);
    taps.layerMoves(450, false, "panelOpen");
    page.control = null;
    page.now += 200;
    expect(taps.landed(AT)).toBe(false);
  });
});

// « Retirer le suivi » tapped again 800 ms later opened the Médiathèque, whose tab was under the panel (2026-12-29).
describe("a tap where an act has closed its layer", () => {
  const tab: Control = { element: "tab", subject: "to=/media", owner: "", acts: false };

  // 400 AND 800: « Valider » tapped twice opened the setting under the save bar (the sweep of 2026-12-29).
  it.each([400, 500, 800, 990])("never opens what the layer covered, %i ms later", (gap) => {
    const taps = guard();
    taps.landed(AT);
    taps.layerMoves(450, false);
    page.control = tab;
    page.now += 50;
    taps.look();
    page.now += gap - 50;
    expect(taps.landed(AT)).toBe(false);
  });

  it("is heard again a second after the closing, though a tap was refused meanwhile", () => {
    const taps = guard();
    taps.landed(AT);
    taps.layerMoves(450, false);
    page.control = tab;
    page.now += 800;
    expect(taps.landed(AT)).toBe(false);
    page.now += 500;
    expect(taps.landed(AT)).toBe(true);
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
    for (const [gap, taken] of [[150, false], [350, false], [400, false], [990, false], [1_010, true]] as const) {
      page.control = FIRST;
      const taps = guard();
      taps.landed(AT);
      taps.layerMoves(300, false);
      page.control = { ...SECOND, acts: false };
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
  const act = (name: string): Control => ({ element: `act ${name}`, subject: `add=${name}`, owner: "", acts: true });
  const card = (name: string): Control => ({ element: `card ${name}`, subject: `panel=${name}`, owner: name, acts: false });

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
    // THE NEXT CARD LIES UNDER THE ACT'S OWN PLACE: it is opened once what the panel uncovered may have been seen.
    for (const [control, opens, wait] of [[act("A"), true, 550], [card("B"), false, 1_000]] as const) {
      taps.layerMoves(450, opens);
      page.control = control;
      page.now += 50;
      taps.look();
      page.now += wait;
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
    page.control = { element: "confirm", subject: "confirm=A", owner: "", acts: true };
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

describe("what is drawn held", () => {
  /** What the guard says would refuse a tap at the last place, and for how long. */
  const drawn = (taps: ReturnType<typeof guard>) => {
    const refusing = taps.refusing();
    return refusing === null ? null : [refusing.control.subject, refusing.milliseconds];
  };

  // « Relancer » back where another card had been stood ready and dropped a tap for 450 ms (dev, 2026-12-30).
  it("is a control come back where another had been, until a tap on it is taken", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = SECOND;
    page.now += 50;
    taps.look();
    page.now += CHAIN_MILLISECONDS + 500;
    expect(drawn(taps)).toBeNull();
    page.control = { ...FIRST, element: "back" };
    expect(drawn(taps)).toEqual([FIRST.subject, SETTLE_MILLISECONDS]);
    page.now += SETTLE_MILLISECONDS - 1;
    expect(drawn(taps)).toEqual([FIRST.subject, 1]);
    page.now += 1;
    expect(drawn(taps)).toBeNull();
    expect(taps.landed(AT)).toBe(true);
  });

  it("is refused for as long as it is drawn, and no longer, on what took the place of what was acted on", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = SECOND;
    page.now += 50;
    const [, milliseconds] = drawn(taps) as [string, number];
    page.now += milliseconds - 1;
    expect(drawn(taps)).toEqual([SECOND.subject, 1]);
    page.now += 1;
    expect(drawn(taps)).toBeNull();
    expect(taps.landed(AT)).toBe(true);
  });

  it("is neither what only shows something, nor a panel's button its slide alone holds", () => {
    const taps = guard();
    taps.landed(AT);
    page.control = { ...SECOND, acts: false };
    page.now += 50;
    expect(drawn(taps)).toBeNull();

    page.now += CHAIN_MILLISECONDS + 500;
    page.control = { ...FIRST, acts: false };
    taps.landed(AT);
    taps.layerMoves(450, true);
    page.control = SECOND;
    page.now += 50;
    expect(drawn(taps)).toBeNull();
  });

  it("is what a message offers, until it takes a tap", () => {
    const taps = guard();
    expect(taps.messageRefuses()).toBe(0);
    taps.messageAppears();
    page.now += SETTLE_MILLISECONDS - 1;
    expect(taps.messageRefuses()).toBe(1);
    page.now += 1;
    expect(taps.messageRefuses()).toBe(0);
  });
});
