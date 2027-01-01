// The ring on a layer's entry control after a tap (dev pass 2026-12-22, N4), as behaviour: the
// focus manager marks the control it focuses `data-pointer-arrival` when the last input was a
// pointer, not after the keyboard or before any input, and takes the mark off when the control
// lets go. There is no DOM in this suite (no jsdom, hand-made fakes everywhere): the document is
// the smallest one `focus.ts` reads. What the browser DRAWS — the `[data-pointer-arrival]` rule of
// `styles/base.css` — cannot be read here (this suite turns CSS into an empty string) and is measured
// by the Playwright run in the pull request's report.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// `layers.ts` and the shell doors pull the whole engine in (a `window` at load): the manager only
// calls them to close a layer on Escape, which no test here presses.
vi.mock("./layers", () => ({ closeLayers: () => undefined }));
// What the message's placement reads (a CSS custom property on the root) has nothing to do with focus.
vi.mock("./layer-presence", () => ({ setLayerOpen: () => undefined }));
vi.mock("../lib/shell-doors", () => ({ bridge: undefined }));

type Handler = (event: { key?: string }) => void;

/** An element that remembers its attributes, its listeners and whether it was focused. */
class FakeElement {
  attrs = new Map<string, string>();
  listeners = new Map<string, Handler[]>();
  focused = false;
  isConnected = true;
  getClientRects = () => [{}];
  matches = () => false;
  setAttribute = (name: string, value: string) => void this.attrs.set(name, value);
  removeAttribute = (name: string) => void this.attrs.delete(name);
  hasAttribute = (name: string) => this.attrs.has(name);
  addEventListener = (type: string, handler: Handler) => {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), handler]);
  };
  focus = () => {
    this.focused = true;
  };
  /** Lets go of focus, as the browser does: the `blur` listeners run. */
  blur(): void {
    this.focused = false;
    const heard = this.listeners.get("blur") ?? [];
    this.listeners.set("blur", []);
    for (const handler of heard) handler({});
  }
}

/** A layer holding one control — « Retour » — that opens when `data-open` is set. */
class FakeLayer extends FakeElement {
  constructor(readonly entry: FakeElement) {
    super();
  }
  querySelectorAll = (selector: string) => (selector.includes("autofocus") ? [] : [this.entry]);
}

const stage = {
  handlers: new Map<string, Handler[]>(),
  mutation: undefined as undefined | (() => void),
  layer: undefined as unknown as FakeLayer,
  entry: undefined as unknown as FakeElement,
};

/** The reader's input, as the document hears it. */
function input(type: "pointerdown" | "keydown", key = "Tab"): void {
  for (const handler of stage.handlers.get(type) ?? []) handler({ key });
}

/** Opens the layer the way the interface does — `data-open` — and lets the observer run. */
function openLayer(): void {
  stage.layer.setAttribute("data-open", "");
  stage.mutation?.();
}

beforeEach(async () => {
  stage.handlers = new Map();
  stage.entry = new FakeElement();
  stage.layer = new FakeLayer(stage.entry);
  const body = new FakeElement();
  vi.stubGlobal("document", {
    body,
    activeElement: body,
    addEventListener: (type: string, handler: Handler) => {
      stage.handlers.set(type, [...(stage.handlers.get(type) ?? []), handler]);
    },
    querySelectorAll: (selector: string) => (selector === "#sheet" ? [stage.layer] : []),
    getElementById: () => null,
    documentElement: new FakeElement(),
  });
  vi.stubGlobal("HTMLElement", FakeElement);
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined }));
  vi.stubGlobal(
    "MutationObserver",
    class {
      constructor(callback: () => void) {
        stage.mutation = callback;
      }
      observe = () => undefined;
    },
  );
  // A fresh module per test: the last modality and the manager's stack are module state.
  vi.resetModules();
  const { installFocusManager } = await import("./focus");
  installFocusManager();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the entry control of a layer that opens", () => {
  it("wears the pointer mark after a pointer, and loses it when it lets go", () => {
    input("pointerdown");
    openLayer();

    expect(stage.entry.focused).toBe(true);
    expect(stage.entry.hasAttribute("data-pointer-arrival")).toBe(true);

    stage.entry.blur();
    expect(stage.entry.hasAttribute("data-pointer-arrival")).toBe(false);
  });

  it("wears no mark after the keyboard, so the ring stays", () => {
    input("keydown", "Enter");
    openLayer();

    expect(stage.entry.focused).toBe(true);
    expect(stage.entry.hasAttribute("data-pointer-arrival")).toBe(false);
  });

  it("wears the mark when nothing was pressed yet (a cold load), the focus still moving", () => {
    openLayer();

    expect(stage.entry.focused).toBe(true);
    expect(stage.entry.hasAttribute("data-pointer-arrival")).toBe(true);
  });

  it("follows the LAST input: a pointer, then a key, gets the ring", () => {
    input("pointerdown");
    input("keydown", "Tab");
    openLayer();

    expect(stage.entry.hasAttribute("data-pointer-arrival")).toBe(false);
  });
});

describe("a layer a tap opened", () => {
  /** Presses on a card, which the browser leaves unfocused. */
  function press(card: FakeElement): void {
    for (const handler of stage.handlers.get("pointerdown") ?? []) {
      handler({ target: { closest: () => card } } as never);
    }
  }

  /** Closes the layer the way the interface does. */
  function closeLayer(): void {
    stage.layer.removeAttribute("data-open");
    stage.mutation?.();
  }

  it("gives the focus back to what was pressed", () => {
    const card = new FakeElement();
    press(card);
    openLayer();
    closeLayer();

    expect(card.focused).toBe(true);
  });

  it("gives it to nothing pressed before a key opened the layer", () => {
    const card = new FakeElement();
    press(card);
    input("keydown", "/");
    openLayer();
    closeLayer();

    expect(card.focused).toBe(false);
  });
});
