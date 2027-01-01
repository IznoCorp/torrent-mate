// THE ACCOUNT OVER A SCREEN, on a desktop: a screen stands under the top bar (choice 1A), so the bar is not its
// background and the avatar answers a finger and a key. On a phone the screen covers the bar, which stays inert;
// under a panel or a confirmation it is background everywhere.
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("./layers", () => ({ closeLayers: () => undefined }));
vi.mock("./layer-presence", () => ({ setLayerOpen: () => undefined }));
vi.mock("../lib/shell-doors", () => ({ bridge: undefined }));
const held = vi.hoisted(() => ({ desktop: true }));
vi.mock("./rail", () => ({ isDesktop: () => held.desktop }));

/** An element answering the selectors it was built with. */
class Fake {
  attrs = new Set<string>(["data-open"]);
  isConnected = true;
  id = "";
  children: Fake[] = [];
  constructor(readonly answers: string[] = []) {}
  matches = (selector: string) => selector.split(",").some((one) => this.answers.includes(one.trim()));
  contains = (other: Fake) => other === this;
  setAttribute = (name: string) => void this.attrs.add(name);
  removeAttribute = (name: string) => void this.attrs.delete(name);
  hasAttribute = (name: string) => this.attrs.has(name);
  getClientRects = () => [];
  querySelectorAll = () => [];
  addEventListener = () => undefined;
  focus = () => undefined;
}

/** Opens one layer over the header and answers whether the header is left reachable. */
async function headerReachable(layerSelector: string): Promise<boolean> {
  vi.resetModules();
  const header = new Fake(['[data-part="shell/header"]']);
  const layer = new Fake([layerSelector]);
  const frame = new Fake();
  frame.children = [header, layer];
  vi.stubGlobal("document", {
    body: new Fake(), activeElement: null, addEventListener: () => undefined,
    querySelectorAll: (selector: string) => (selector === layerSelector ? [layer] : []),
    getElementById: (id: string) => (id === "device" ? frame : null),
  });
  vi.stubGlobal("HTMLElement", Fake);
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined }));
  vi.stubGlobal("MutationObserver", class { observe = () => undefined; });
  const { installFocusManager } = await import("./focus");
  installFocusManager();
  return !header.hasAttribute("inert");
}

afterEach(() => {
  vi.unstubAllGlobals();
  held.desktop = true;
});

describe("the top bar under a layer", () => {
  it("stays reachable over a screen on a desktop", async () => {
    expect(await headerReachable('[data-part="screen"]')).toBe(true);
  });

  it("is a screen's background on a phone", async () => {
    held.desktop = false;
    expect(await headerReachable('[data-part="screen"]')).toBe(false);
  });

  it("is a panel's and a confirmation's background on a desktop", async () => {
    expect(await headerReachable("#sheet")).toBe(false);
    expect(await headerReachable("#dlg")).toBe(false);
  });
});
