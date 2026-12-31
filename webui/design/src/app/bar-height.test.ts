// The bottom bar's published height: the drawn one, to the fraction. Rounded up, whatever stands on it
// leaves up to a pixel of the page showing between the two.
import { afterEach, describe, expect, it, vi } from "vitest";
import { publishBarHeight, publishNoticeHeight, publishSaveBarHeight } from "./bar-height";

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

describe("the height the port reserves for the bottom slot's bar", () => {
  /**
   * A document holding the given bars, each by the selector that finds it.
   *
   * @param bars Each drawn bar's height, by `#savebar` or `[data-part="selection/bar"]`.
   * @returns What was written on the document element.
   */
  function documentWith(bars: Record<string, number>): Record<string, string> {
    const written: Record<string, string> = {};
    vi.stubGlobal("document", {
      // AS A BROWSER READS A SELECTOR LIST: the first bar any of its selectors names.
      querySelector: (selectors: string) => {
        const found = selectors.split(",").map((one) => one.trim()).find((one) => one in bars);
        return found === undefined ? null : { getBoundingClientRect: () => ({ height: bars[found] }) };
      },
      documentElement: {
        style: {
          getPropertyValue: (name: string) => written[name] ?? "",
          setProperty: (name: string, value: string) => { written[name] = value; },
        },
      },
    });
    return written;
  }

  it("is the selection bar's while the library selects: the tab bar is hidden and reserves nothing", () => {
    const written = documentWith({ '[data-part="selection/bar"]': 60.5 });
    publishSaveBarHeight();
    expect(written["--tm-save-bar-h"]).toBe("61px");
  });

  it("keeps the connection's notice its own room, given back once it says nothing", () => {
    const written = documentWith({});
    publishNoticeHeight({ getBoundingClientRect: () => ({ height: 57.3 }) } as HTMLElement);
    expect(written["--tm-notice-h"]).toBe("58px");
    publishNoticeHeight(null);
    expect(written["--tm-notice-h"]).toBe("0px");
  });

  it("is the save bar's over a page holding edits, and nothing once no bar is drawn", () => {
    const written = documentWith({ "#savebar": 48 });
    publishSaveBarHeight();
    expect(written["--tm-save-bar-h"]).toBe("48px");
    vi.stubGlobal("document", { ...document, querySelector: () => null });
    publishSaveBarHeight();
    expect(written["--tm-save-bar-h"]).toBe("0px");
  });
});
