// A sheet with no backdrop draws its poster as an `<img>` under the hero background (row 641), and
// that picture keeps an arrival of its own: `cached → immediate`, `fetched → faded`. Without
// it the poster appeared with no entry at all (the hero's « appear, flash, reappear », operator,
// 2026-08-31). There is no DOM in this suite (no jsdom): the hero is the smallest fake `follow` reads,
// `Image` is stubbed. What the browser DRAWS (the cover above the `<img>`,
// `styles/base.css`) is measured by the Playwright run in the pull request's report.
import { afterEach, describe, expect, it, vi } from "vitest";
import { follow } from "./artwork-arrival";

/** What the image the module decodes reports: cached (`complete`) or to be fetched. */
const decoding = { complete: false, settle: undefined as undefined | (() => void) };

class FakeImage {
  src = "";
  get complete(): boolean {
    return decoding.complete;
  }
  decode(): Promise<void> {
    return new Promise((resolve) => {
      decoding.settle = resolve;
    });
  }
}

/** A hero background holding, as a child, an `<img>` of address `poster`. */
function hero(poster: string | null) {
  return {
    dataset: {} as DOMStringMap,
    querySelector: () => (poster === null ? null : { getAttribute: (name: string) => (name === "src" ? poster : null) }),
  };
}

describe("the hero background's arrival", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    decoding.complete = false;
    decoding.settle = undefined;
  });

  it("marks a cached poster `immediate`, the view transition already carrying it", () => {
    vi.stubGlobal("Image", FakeImage);
    decoding.complete = true;
    const node = hero("/poster.webp");
    follow(node);
    expect(node.dataset.arrival).toBe("immediate");
  });

  it("marks a fetched poster `faded` once it is decoded, and not before", async () => {
    vi.stubGlobal("Image", FakeImage);
    const node = hero("/poster.webp");
    follow(node);
    expect(node.dataset.arrival).toBeUndefined();
    decoding.settle?.();
    await Promise.resolve();
    await Promise.resolve();
    expect(node.dataset.arrival).toBe("faded");
  });

  it("marks nothing when the hero shows no file at all", () => {
    vi.stubGlobal("Image", FakeImage);
    const node = hero(null);
    follow(node);
    expect(node.dataset.arrival).toBeUndefined();
  });
});
