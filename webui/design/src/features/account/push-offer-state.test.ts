// The offer of notifications comes once, to a device that can still be asked, over a page at rest.
import { beforeEach, describe, expect, it, vi } from "vitest";

const kept = new Map<string, string>();
let refused = false;
vi.stubGlobal("localStorage", {
  getItem: (key: string) => kept.get(key) ?? null,
  setItem: (key: string, value: string) => {
    if (refused) throw new Error("refused");
    kept.set(key, value);
  },
});

/** The module as a new opening of the application finds it. */
async function opening() {
  vi.resetModules();
  return import("./push-offer-state");
}

beforeEach(() => {
  kept.clear();
  refused = false;
});

describe("once for an account on a device", () => {
  it("stays made at the next opening, and says nothing of another account", async () => {
    const first = await opening();
    expect(first.wasOfferedPush("camille")).toBe(false);
    first.markPushOffered("camille");
    const next = await opening();
    expect(next.wasOfferedPush("camille")).toBe(true);
    expect(next.wasOfferedPush("dominique")).toBe(false);
    next.markPushOffered("dominique");
    expect((await opening()).wasOfferedPush("camille")).toBe(true);
  });

  it("is remembered for the page's life when the storage refuses it, and a spoilt mark is no mark", async () => {
    refused = true;
    const offer = await opening();
    offer.markPushOffered("camille");
    expect(offer.wasOfferedPush("camille")).toBe(true);
    refused = false;
    kept.set("tm-push-offered", "{");
    expect((await opening()).wasOfferedPush("camille")).toBe(false);
  });
});

describe("who can be asked", () => {
  it("is the installed application, on a permission never asked", async () => {
    const { canBeAsked } = await opening();
    expect(canBeAsked(true, "unasked")).toBe(true);
    expect(canBeAsked(false, "unasked")).toBe(false);
    for (const settled of ["granted", "denied", "unsupported"] as const) expect(canBeAsked(true, settled)).toBe(false);
  });
});

describe("a page at rest", () => {
  const page = (over: Record<string, unknown> = {}) => ({
    visibilityState: "visible", activeElement: null, getElementById: () => ({ hidden: true }), querySelector: () => null, ...over,
  }) as unknown as Document;

  it("has nothing over it and nothing being done", async () => {
    const { atRest } = await opening();
    expect(atRest({}, page())).toBe(true);
    for (const busy of ["panelOpen", "dialogOpen", "drawerOpen", "selMode"]) expect(atRest({ [busy]: true }, page())).toBe(false);
    expect(atRest({}, page({ visibilityState: "hidden" }))).toBe(false);
    expect(atRest({}, page({ getElementById: () => ({ hidden: false }) }))).toBe(false);
    expect(atRest({}, page({ querySelector: () => ({}) }))).toBe(false);
    expect(atRest({}, page({ activeElement: { matches: () => true } }))).toBe(false);
  });
});
