// A LAYER CLOSED OVER ANOTHER gives the keyboard back inside the one that stays: the account's menu over a full-page
// screen, a confirmation over a panel. Left on the document's body, the next Tab started again from the skip link.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./layers", () => ({ closeLayers: () => undefined }));
vi.mock("./layer-presence", () => ({ setLayerOpen: () => undefined }));
vi.mock("../lib/shell-doors", () => ({ bridge: undefined }));
vi.mock("./rail", () => ({ isDesktop: () => true }));

const stage: { active: Fake | null; changed: () => void } = { active: null, changed: () => undefined };

/** An element answering the selectors it was built with, and holding the focus once it is given it. */
class Fake {
  attrs = new Set<string>();
  isConnected = true;
  children: Fake[] = [];
  constructor(readonly id = "", readonly answers: string[] = [], readonly controls: Fake[] = []) {}
  matches = (selector: string) => selector.split(",").some((one) => this.answers.includes(one.trim()));
  contains = (other: Fake) => other === this || this.controls.includes(other);
  parent: Fake | null = null;
  closest = (): Fake | null => (this.hasAttribute("inert") ? this : this.parent?.closest() ?? null);
  setAttribute = (name: string) => void this.attrs.add(name);
  removeAttribute = (name: string) => void this.attrs.delete(name);
  hasAttribute = (name: string) => this.attrs.has(name);
  getClientRects = () => [1];
  querySelectorAll = (selector: string) => (selector.startsWith("[autofocus]") ? [] : this.controls);
  addEventListener = () => undefined;
  focus = () => {
    stage.active = this;
  };
}

const body = new Fake("body");
let avatar: Fake;
let back: Fake;
let screen: Fake;
let sheet: Fake;

beforeEach(async () => {
  vi.resetModules();
  avatar = new Fake("avatar");
  back = new Fake("back");
  screen = new Fake("screen", ['[data-part="screen"]'], [back]);
  sheet = new Fake("sheet", ["#sheet"], [new Fake("action")]);
  sheet.controls[0].parent = sheet;
  const frame = new Fake();
  frame.children = [screen, sheet];
  stage.active = body;
  vi.stubGlobal("document", {
    body, get activeElement() { return stage.active; }, addEventListener: () => undefined,
    querySelectorAll: (selector: string) => [screen, sheet].filter((one) => one.matches(selector)),
    getElementById: (id: string) => (id === "device" ? frame : null),
  });
  vi.stubGlobal("HTMLElement", Fake);
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: () => undefined }));
  vi.stubGlobal("MutationObserver", class {
    constructor(changed: () => void) { stage.changed = changed; }
    observe = () => undefined;
  });
  const { installFocusManager } = await import("./focus");
  installFocusManager();
  screen.setAttribute("data-open");
  stage.changed();
  avatar.focus();
  sheet.setAttribute("data-open");
  stage.changed();
});

afterEach(() => vi.unstubAllGlobals());

/** Closes the sheet: the browser takes the focus off what it hides. */
function close(): void {
  sheet.removeAttribute("data-open");
  stage.active = body;
  stage.changed();
}

describe("the focus given back to the layer that stays", () => {
  it("goes to what opened the layer closed over it", () => {
    expect(stage.active?.id).toBe("action");
    close();
    expect(stage.active?.id).toBe("avatar");
  });

  it("goes to the staying layer's first control when what opened the other is gone", () => {
    avatar.isConnected = false;
    close();
    expect(stage.active?.id).toBe("back");
  });

  it("does so too when the browser has not yet taken the focus off the closed layer", () => {
    sheet.removeAttribute("data-open");
    stage.changed();
    expect(stage.active?.id).toBe("avatar");
  });

  it("leaves a reader who already moved where they are", () => {
    const elsewhere = new Fake("elsewhere");
    sheet.removeAttribute("data-open");
    elsewhere.focus();
    stage.changed();
    expect(stage.active?.id).toBe("elsewhere");
  });
});
