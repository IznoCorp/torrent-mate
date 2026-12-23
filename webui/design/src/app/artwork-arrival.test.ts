// A sheet with no backdrop draws its poster as an `<img>` under the hero background (row 641), and
// that picture keeps the arrival the background had: `cached → immediate`, `fetched → faded`. Without
// it the poster appeared with no entry at all (the hero's « appear, flash, reappear », operator,
// 2026-08-31). There is no DOM in this suite (no jsdom): the hero is the smallest fake `follow` reads,
// `getComputedStyle` and `Image` are stubbed. What the browser DRAWS (the cover above the `<img>`,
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

/** A hero background carrying `backgroundImage` and, as a child, an `<img>` of address `poster`. */
function hero(backgroundImage: string, poster: string | null) {
  vi.stubGlobal("getComputedStyle", () => ({ backgroundImage }));
  return {
    dataset: {} as DOMStringMap,
    querySelector: (selector: string) =>
      selector === ":scope > img" && poster !== null ? { getAttribute: (name: string) => (name === "src" ? poster : null) } : null,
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
    const node = hero("none", "/poster.webp");
    follow(node);
    expect(node.dataset.arrival).toBe("immediate");
  });

  it("marks a fetched poster `faded` once it is decoded, and not before", async () => {
    vi.stubGlobal("Image", FakeImage);
    const node = hero("none", "/poster.webp");
    follow(node);
    expect(node.dataset.arrival).toBeUndefined();
    decoding.settle?.();
    await Promise.resolve();
    await Promise.resolve();
    expect(node.dataset.arrival).toBe("faded");
  });

  it("follows the backdrop's background first when the hero has one", () => {
    vi.stubGlobal("Image", FakeImage);
    decoding.complete = true;
    const node = hero('url("/hero.webp")', "/poster.webp");
    follow(node);
    expect(node.dataset.arrival).toBe("immediate");
  });

  it("marks nothing when the hero shows no file at all", () => {
    vi.stubGlobal("Image", FakeImage);
    const node = hero("none", null);
    follow(node);
    expect(node.dataset.arrival).toBeUndefined();
  });
});
