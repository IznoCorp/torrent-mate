// The bottom bar's published height: the drawn one, to the fraction. Rounded up, whatever stands on it
// leaves up to a pixel of the page showing between the two.
import { afterEach, describe, expect, it, vi } from "vitest";
import { publishBarHeight } from "./bar-height";

afterEach(() => vi.unstubAllGlobals());

describe("the bottom bar's height", () => {
  it("is published as measured, so nothing shows between the bar and what stands on it", () => {
    const written: Record<string, string> = {};
    vi.stubGlobal("document", {
      querySelector: () => ({ getBoundingClientRect: () => ({ height: 57.1875 }) }),
      documentElement: {
        style: {
          getPropertyValue: (name: string) => written[name] ?? "",
          setProperty: (name: string, value: string) => { written[name] = value; },
        },
      },
    });
    publishBarHeight(() => {});
    expect(written["--tm-bottom-bar-h"]).toBe("57.1875px");
  });
});
