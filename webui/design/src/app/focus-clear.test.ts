// SHIFT AND TAB BRING A CONTROL BELOW THE TABS STUCK OVER ITS LIST, and nothing else moves the list.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { installFocusClear } from "./focus-clear";

/** The element a focus lands on, in a list whose tabs are 50 px tall and whose top is at 60 px. */
class Control {
  constructor(readonly top: number, readonly stuck = false) {}
  closest = (selector: string) => (selector === ".port" ? port : this.stuck ? this : null);
  getBoundingClientRect = () => ({ top: this.top });
}

const port = {
  scrollTop: 0,
  getBoundingClientRect: () => ({ top: 60 }),
  querySelector: (selector: string) => (selector.includes("view/tabs") ? { offsetHeight: 50 } : null),
};
const heard: Record<string, (event: object) => void> = {};

beforeEach(() => {
  port.scrollTop = 300;
  vi.stubGlobal("Element", Control);
  vi.stubGlobal("document", {
    addEventListener: (name: string, listener: (event: object) => void) => { heard[name] = listener; },
  });
  installFocusClear();
});

afterEach(() => vi.unstubAllGlobals());

describe("a control reached by keyboard", () => {
  it("is brought below what is stuck at the top of its list", () => {
    heard.keydown({ key: "Tab" });
    heard.focusin({ target: new Control(70) });
    expect(port.scrollTop).toBe(256);
  });

  it("moves nothing when it is in sight, or when it is one of the tabs", () => {
    heard.keydown({ key: "Tab" });
    heard.focusin({ target: new Control(114) });
    heard.focusin({ target: new Control(65, true) });
    expect(port.scrollTop).toBe(300);
  });

  it("moves nothing when the focus is given back at a closing, or taken by a tap", () => {
    heard.keydown({ key: "Tab" });
    heard.keydown({ key: "Escape" });
    heard.focusin({ target: new Control(70) });
    heard.keydown({ key: "Tab" });
    heard.pointerdown({});
    heard.focusin({ target: new Control(70) });
    expect(port.scrollTop).toBe(300);
  });
});
