// A `data-panel` address opens the producer its kind names, and a kind nobody registered opens nothing
// (served-state P2, DESIGN § 3.2: no unknown kind falls to the follow panel).
//
// WHAT MAKES THIS NON-VACUOUS. The `panel` verb frame-verbs registers is driven as a tap drives it, and the
// producer it asks is recorded. Before P2 an unknown kind fell to `follow` with whatever followed the colon:
// restoring that fallback makes `bogus:x` produce `follow`, and the first test fails.
import { beforeEach, describe, expect, it, vi } from "vitest";

const verbs = vi.hoisted(() => new Map<string, (value: string, element?: unknown) => void>());
const produced = vi.hoisted(() => ({ calls: [] as [string, string][] }));

vi.mock("../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element?: unknown) => void) => void verbs.set(name, act),
}));
vi.mock("../lib/shell-doors", () => ({
  bridge: { back: () => undefined },
  fillAddressedPanelDoor: () => undefined,
  fillFollowLinkDoor: () => undefined,
  resetLandingDial: () => undefined,
  panel: { produce: (kind: string, subject: string) => void produced.calls.push([kind, subject]) },
  toast: undefined,
  redraw: () => undefined,
}));
vi.mock("../lib/store-access", () => ({ store: { read: () => ({ state: { page: "acq", scen: "" } }) } }));

// THE PAGE AND LAYER MODULES are the frame's other verbs: none of them is asked by an address.
vi.mock("./page-switch", () => ({
  recordArrivalInPage: () => undefined, switchPage: () => undefined, switchPageFromLayer: () => undefined,
}));
vi.mock("./layers", () => ({ hideLayers: () => undefined, registeredLayers: () => [] }));
vi.mock("./leave-confirm", () => ({ heldLeave: () => undefined }));
vi.mock("./navigation", () => ({ rowFor: () => undefined }));
vi.mock("./rail", () => ({ chooseRail: () => undefined, currentRail: () => undefined, isDesktop: () => true }));
vi.mock("./scroll-restoration", () => ({ holdLeavingOffset: () => undefined }));

await import("./frame-verbs");

/**
 * Taps an element carrying a `data-panel` address.
 *
 * @param address The address the element carries.
 */
function tapPanel(address: string): void {
  verbs.get("panel")?.(address);
}

beforeEach(() => {
  produced.calls = [];
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

describe("the panel an address names", () => {
  it("is none for a kind no producer answers, and the console says so", () => {
    tapPanel("bogus:x");
    expect(produced.calls).toEqual([]);
    expect(console.warn).toHaveBeenCalledWith(expect.stringContaining("no producer answers this kind"), "bogus:x");
  });

  it("is the staged folder's for `dossier:<mediaId>`", () => {
    tapPanel("dossier:0123456789abcdef");
    expect(produced.calls).toEqual([["dossier", "0123456789abcdef"]]);
  });

  it("is the medium's for `media:<title>`, never the follow producer", () => {
    tapPanel("media:Silo");
    expect(produced.calls).toEqual([["media", "Silo"]]);
  });
});
