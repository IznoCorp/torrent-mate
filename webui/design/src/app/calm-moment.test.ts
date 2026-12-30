// A page is never reloaded under the hand of a person who types, has a window open or an act under way.
//
// WHAT MAKES THIS NON-VACUOUS. A tab whose server had moved reloaded at its next check whatever the person was doing:
// the text typed, the window open and the answer awaited went with the page. Each case is posed through the door the
// application itself writes to, and the same page, calm, is the control.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { readCalm, whenCalm } from "./calm-moment";
import { setLayerOpen } from "./layer-presence";
import { fly, forgetFlights } from "../lib/acts-in-flight";
import { takeAct } from "../lib/act-taken";
import { fillPendingEditsDoor, type PendingEditsDoor } from "../lib/pending-edits-door";
import { forgetDraft, sayDrawn } from "../lib/screen-draft";
import { duringWrite } from "../lib/writes-under-way";

const SOURCES = import.meta.glob("../features/**/*.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

let focused: unknown;
/** What the page marks entered and not sent, and its fields of a new password. */
let unsent: unknown;
let passwords: { value: string }[];

/** A layer of the frame: a screen, whose address a reload comes back to, or a window over it. */
const layer = (part: string) => ({
  matches: (selector: string) => selector === `[data-part="${part}"]`, querySelector: () => null,
}) as unknown as Element;

beforeEach(() => {
  vi.useFakeTimers();
  focused = null;
  unsent = null;
  passwords = [{ value: "" }];
  const root = { style: { getPropertyValue: () => "", setProperty: () => undefined } };
  vi.stubGlobal("document", {
    querySelector: () => unsent, querySelectorAll: () => passwords,
    get activeElement() { return focused; }, getElementById: () => null, documentElement: root,
  });
});
afterEach(() => {
  setLayerOpen(null);
  forgetFlights();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("a calm moment", () => {
  it("is a page nobody is doing anything on — the control", () => {
    expect(readCalm()).toBe(true);
  });

  it("is not while a field is being typed in, and is on a button", () => {
    focused = { tagName: "INPUT", type: "text" };
    expect(readCalm()).toBe(false);
    focused = { tagName: "TEXTAREA" };
    expect(readCalm()).toBe(false);
    focused = { tagName: "INPUT", type: "checkbox" };
    expect(readCalm()).toBe(true);
    focused = { tagName: "BUTTON" };
    expect(readCalm()).toBe(true);
  });

  it("is not while a window is open, and is on a screen, which its address brings back", () => {
    setLayerOpen(layer("sheet"));
    expect(readCalm()).toBe(false);
    setLayerOpen(layer("screen"));
    expect(readCalm()).toBe(true);
  });

  it("is not while an act is under way", async () => {
    const end = takeAct("restart", null);
    expect(readCalm()).toBe(false);
    end?.();
    expect(readCalm()).toBe(true);

    let land = () => undefined as void;
    const flight = fly("role", "admin", () => new Promise<void>((done) => { land = done; }));
    expect(readCalm()).toBe(false);
    land();
    await flight;
    expect(readCalm()).toBe(true);

    const write = duringWrite(() => new Promise<void>((done) => { land = done; }));
    expect(readCalm()).toBe(false);
    land();
    await write;
    expect(readCalm()).toBe(true);
  });

  it("is not while something typed waits to be saved", () => {
    sayDrawn("/account/1", { nameKey: "x", waiting: 2 });
    expect(readCalm()).toBe(false);
    forgetDraft("/account/1");
    let waiting = 1;
    fillPendingEditsDoor({ waiting: () => waiting } as PendingEditsDoor);
    expect(readCalm()).toBe(false);
    waiting = 0;
    expect(readCalm()).toBe(true);
  });
});

describe("what a form of the page holds unsent", () => {
  it("holds the reload, a new password included", () => {
    unsent = {};
    expect(readCalm()).toBe(false);
    unsent = null;
    expect(readCalm()).toBe(true);
    passwords = [{ value: "" }, { value: "typed" }];
    expect(readCalm()).toBe(false);
  });

  it.each([
    "features/follow-rules/rule-screen.tsx", "features/acquisition/by-identifier.tsx",
    "features/maintenance/off-catalogue-form.tsx", "features/maintenance/quarantine.tsx",
    "features/library/selection-bar.tsx",
  ])("%s marks it", (file) => {
    expect(SOURCES[`../${file}`]).toContain("data-unsent={");
  });
});

describe("what waits for a calm moment", () => {
  it("is done at once on a calm page", () => {
    const act = vi.fn();
    whenCalm("reload", act);
    expect(act).toHaveBeenCalledTimes(1);
  });

  it("is done once the person has finished, and once only however many times it was asked", () => {
    const act = vi.fn();
    focused = { tagName: "INPUT", type: "search" };
    whenCalm("reload", act);
    whenCalm("reload", act);
    vi.advanceTimersByTime(60_000);
    expect(act).not.toHaveBeenCalled();
    focused = null;
    vi.advanceTimersByTime(5_000);
    expect(act).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(60_000);
    expect(act).toHaveBeenCalledTimes(1);
  });
});
