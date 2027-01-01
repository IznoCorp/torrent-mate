// THE PANEL BESIDE ITS LIST takes no focus and leaves the page its own; a layer closed over the two gives the focus
// back to the row shown when what opened it is gone, never to the page, which would be ringed whole.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fillDockedDoor } from "../lib/docked-list";

vi.mock("./layers", () => ({ closeLayers: () => undefined }));
vi.mock("./layer-presence", () => ({ setLayerOpen: () => undefined }));
vi.mock("../lib/shell-doors", () => ({ bridge: undefined }));
vi.mock("./rail", () => ({ isDesktop: () => true }));

/** An element answering the selectors it was built with. */
class Fake {
  attrs = new Set<string>();
  isConnected = true;
  focused = false;
  children: Fake[] = [];
  constructor(readonly id = "", readonly answers: string[] = []) {}
  matches = (selector: string) => selector.split(",").some((one) => this.answers.includes(one.trim()));
  contains = (other: Fake) => other === this;
  setAttribute = (name: string) => void this.attrs.add(name);
  removeAttribute = (name: string) => void this.attrs.delete(name);
  hasAttribute = (name: string) => this.attrs.has(name);
  getClientRects = () => [];
  querySelectorAll = () => [];
  addEventListener = () => undefined;
  focus = () => {
    this.focused = true;
  };
}

const stage = { sheet: new Fake(), port: new Fake(), row: new Fake(), active: new Fake(), changed: () => undefined as void };

beforeEach(async () => {
  vi.resetModules();
  stage.sheet = new Fake("sheet", ["#sheet"]);
  stage.port = new Fake("port");
  stage.row = new Fake("row");
  stage.active = new Fake("opener");
  const frame = new Fake();
  frame.children = [stage.port, stage.sheet];
  vi.stubGlobal("document", {
    body: new Fake(), get activeElement() { return stage.active; }, addEventListener: () => undefined,
    querySelectorAll: (selector: string) => (selector === "#sheet" ? [stage.sheet] : []),
    getElementById: (id: string) => (id === "device" ? frame : id === "port" ? stage.port : null),
  });
  vi.stubGlobal("HTMLElement", Fake);
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: () => undefined }));
  vi.stubGlobal("MutationObserver", class {
    constructor(changed: () => void) { stage.changed = changed; }
    observe = () => undefined;
  });
  const { fillDockedDoor: fill } = await import("../lib/docked-list");
  fill({ chosenControl: () => stage.row } as never);
  stage.sheet.setAttribute("data-docked");
  const { installFocusManager } = await import("./focus");
  installFocusManager();
});

afterEach(() => {
  fillDockedDoor(null);
  vi.unstubAllGlobals();
});

describe("the focus beside a docked panel", () => {
  it("leaves both the page and the panel reachable, and moves nothing", () => {
    expect([stage.port.hasAttribute("inert"), stage.sheet.hasAttribute("inert")]).toEqual([false, false]);
    expect(stage.sheet.focused).toBe(false);
  });

  it("goes to the row shown when what opened the layer is gone", () => {
    stage.sheet.removeAttribute("data-docked");
    stage.sheet.setAttribute("data-open");
    stage.changed();
    stage.active.isConnected = false;
    stage.sheet.removeAttribute("data-open");
    stage.sheet.setAttribute("data-docked");
    stage.changed();
    expect([stage.row.focused, stage.port.focused]).toEqual([true, false]);
  });
});
