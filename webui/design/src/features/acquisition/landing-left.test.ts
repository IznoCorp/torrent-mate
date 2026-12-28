// Row 781: a landing looks for its card for three seconds, the queue still answering — and stops looking
// the moment the reader leaves the tab.
//
// THE DEFECT: the look went on with no way to end it. A card of the same acquisition drawn on the tab he
// went to next was scrolled to, focused and ringed there — a gesture completing where he no longer was.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { landOnCard, staysOn } from "./landing";

const ACQUISITION = "acquisition-0781";

/** One card as the look finds it: what the landing writes on it and calls of it. */
function cardOf(acquisition: string) {
  return {
    dataset: { acquisition } as Record<string, string>,
    tabIndex: 0,
    scrollIntoView: vi.fn(),
    focus: vi.fn(),
  };
}

/** The cards the view draws, moved by each test, and how often the look read them. */
let drawn: ReturnType<typeof cardOf>[] = [];
const read = vi.fn(() => drawn);

beforeEach(() => {
  vi.useFakeTimers();
  drawn = [];
  read.mockClear();
  vi.stubGlobal("document", { querySelectorAll: read });
  vi.stubGlobal("window", { setTimeout: (run: () => void, after: number) => setTimeout(run, after) });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("a landing on one card", () => {
  it("lands on the card that stands for the acquisition named, where journeys share one", () => {
    const standing = cardOf("another");
    drawn = [standing];
    landOnCard(ACQUISITION, () => true, () => "another");
    vi.advanceTimersByTime(0);
    expect(standing.focus).toHaveBeenCalled();
  });

  it("lands on the card once the tab draws it, while the reader stays", () => {
    landOnCard(ACQUISITION, () => true);
    vi.advanceTimersByTime(250);
    const card = cardOf(ACQUISITION);
    drawn = [card];
    vi.advanceTimersByTime(250);

    expect(card.dataset.landed).toBe("");
    expect(card.scrollIntoView).toHaveBeenCalledTimes(1);
    expect(card.focus).toHaveBeenCalledTimes(1);
  });

  it("the poll produces nothing once the tab is left", () => {
    let there = true;
    landOnCard(ACQUISITION, () => there);
    vi.advanceTimersByTime(250);
    // HE LEAVES, and the tab he went to draws a card of the same acquisition.
    there = false;
    const card = cardOf(ACQUISITION);
    drawn = [card];
    const readBefore = read.mock.calls.length;
    vi.advanceTimersByTime(5000);

    expect(card.dataset.landed).toBeUndefined();
    expect(card.scrollIntoView).not.toHaveBeenCalled();
    expect(card.focus).not.toHaveBeenCalled();
    // AND IT STOPPED LOOKING: no read of the view after he left, no timer left behind.
    expect(read.mock.calls.length).toBe(readBefore);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("whether the reader is still where a landing put him", () => {
  it("is true on Acquisition under the tab the landing opened, and false elsewhere", () => {
    expect(staysOn({ page: "acq", acqTab: "todo" }, "todo")).toBe(true);
    expect(staysOn({ page: "acq", acqTab: "now" }, "todo")).toBe(false);
    expect(staysOn({ page: "lib", acqTab: "todo" }, "todo")).toBe(false);
  });
});
