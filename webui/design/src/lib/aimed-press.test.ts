// A tap reaches what the finger landed on, though the page was drawn again before it lifted: one tap, one click.
//
// WHAT MAKES THIS NON-VACUOUS. The page is a list of controls with their places, drawn again between the landing and
// the lift; what is asserted is which control ran, and how many times.
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CLICK_WAIT_MILLISECONDS, createAimedPress, TAP_MILLISECONDS, type AimedPress } from "./aimed-press";
import type { Control } from "./tap-guard";

let drawn: { control: Control; y: number }[] = [];
let ran: string[] = [];
let press: AimedPress;

/** A control, as the guard reads one. */
const control = (subject: string, element: unknown = {}, owner = ""): Control => ({ element, subject, owner });

/** The browser's own click on a control, or on none. */
function browserClicks(on: Control | null): void {
  if (press.clicked(on) && on !== null) ran.push(on.subject);
}

beforeEach(() => {
  vi.useFakeTimers();
  ran = [];
  press = createAimedPress({
    placeOf: (one) => {
      const found = drawn.find((other) => other.control.element === one.element && other.control.owner === one.owner);
      return found === undefined ? null : { x: 0, y: found.y };
    },
    twinOf: (one) => {
      const same = drawn.filter((other) => one.subject !== "" && other.control.subject === one.subject);
      return same.length === 1 ? same[0].control : null;
    },
    click: (one) => void ran.push(one.subject),
    later: (run, milliseconds) => void setTimeout(run, milliseconds),
    now: () => Date.now(),
  });
});

const YEAR = control("journeyYear=x");
const REQUEUE = control("journeyRequeue=x");

describe("a tap on a page drawn again under the finger", () => {
  it("is left to the browser when nothing moved", () => {
    drawn = [{ control: YEAR, y: 100 }];
    press.landed(YEAR);
    press.lifted();
    browserClicks(YEAR);
    vi.runAllTimers();
    expect(ran).toEqual(["journeyYear=x"]);
  });

  it.each([
    ["moved away, and the click lands on nothing", [{ control: YEAR, y: 144 }], null],
    ["moved away, and another act took its place", [{ control: REQUEUE, y: 100 }, { control: YEAR, y: 144 }], REQUEUE],
    ["was drawn again", [{ control: control("journeyYear=x"), y: 144 }], null],
  ])("reaches the control pressed once: it %s", (_what, after, under) => {
    drawn = [{ control: YEAR, y: 100 }];
    press.landed(YEAR);
    drawn = after;
    press.lifted();
    browserClicks(under);
    vi.runAllTimers();
    expect(ran).toEqual(["journeyYear=x"]);
  });

  it("reaches it when the browser sends no click at all, and once when its click comes late", () => {
    drawn = [{ control: YEAR, y: 100 }];
    press.landed(YEAR);
    drawn = [{ control: control("journeyYear=x"), y: 100 }];
    press.lifted();
    vi.advanceTimersByTime(CLICK_WAIT_MILLISECONDS);
    browserClicks(drawn[0].control);
    expect(ran).toEqual(["journeyYear=x"]);
  });

  it("never runs what took its place once it stands nowhere", () => {
    drawn = [{ control: YEAR, y: 100 }];
    press.landed(YEAR);
    drawn = [{ control: REQUEUE, y: 100 }];
    press.lifted();
    browserClicks(REQUEUE);
    vi.runAllTimers();
    expect(ran).toEqual([]);
  });

  it("chooses none of two controls that say the same", () => {
    drawn = [{ control: YEAR, y: 100 }];
    press.landed(YEAR);
    drawn = [{ control: control("journeyYear=x"), y: 0 }, { control: control("journeyYear=x"), y: 50 }];
    press.lifted();
    vi.runAllTimers();
    expect(ran).toEqual([]);
  });

  it("lets a switch flip that names its other side by the time the finger lifts", () => {
    const element = {};
    drawn = [{ control: control("to=on", element), y: 100 }];
    press.landed(drawn[0].control);
    drawn = [{ control: control("to=off", element), y: 100 }];
    press.lifted();
    browserClicks(drawn[0].control);
    expect(ran).toEqual(["to=off"]);
  });
});

describe("a button kept for another medium", () => {
  it("does not act on the medium that took it", () => {
    const element = {};
    drawn = [{ control: control("seen\nFirst", element, "First"), y: 100 }];
    press.landed(drawn[0].control);
    drawn = [{ control: control("seen\nSecond", element, "Second"), y: 100 }];
    press.lifted();
    browserClicks(drawn[0].control);
    vi.runAllTimers();
    expect(ran).toEqual([]);
  });
});

describe("what is no tap", () => {
  it("clicks nothing when the pointer slid off a button that stayed", () => {
    drawn = [{ control: YEAR, y: 100 }];
    press.landed(YEAR);
    press.lifted();
    browserClicks(null);
    vi.runAllTimers();
    expect(ran).toEqual([]);
  });

  it.each([
    ["a control that stayed and got no click", () => undefined],
    ["a finger that travelled", () => { drawn = [{ control: YEAR, y: 144 }]; press.letGo(); }],
    ["a long press", () => { drawn = [{ control: YEAR, y: 144 }]; vi.advanceTimersByTime(TAP_MILLISECONDS); }],
  ])("clicks nothing: %s", (_what, meanwhile) => {
    drawn = [{ control: YEAR, y: 100 }];
    press.landed(YEAR);
    meanwhile();
    press.lifted();
    vi.runAllTimers();
    expect(ran).toEqual([]);
  });

  it("leaves a click that no finger began", () => {
    browserClicks(REQUEUE);
    expect(ran).toEqual(["journeyRequeue=x"]);
  });
});
