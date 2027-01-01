// The bar's gesture: a finger slides it from where it is, a mouse points, and pulled far up it cancels.
import { describe, expect, it } from "vitest";

import { dragged, keyStep } from "./seek-gesture";

const HOLD = { mouse: false, x: 100, y: 500, from: 600, length: 3000, left: 20, width: 300, moved: false };

describe("a finger", () => {
  it("changes nothing under seven pixels", () => {
    expect(dragged(HOLD, 106, 500)).toEqual({ moved: false, target: null, cancel: false });
  });

  it("slides relatively, from where the playback was, not from where it touched", () => {
    expect(dragged(HOLD, 130, 500)).toEqual({ moved: true, target: 900, cancel: false });
    expect(dragged({ ...HOLD, moved: true }, 101, 500).target).toBe(610);
  });

  it("cancels when pulled up by more than ninety pixels", () => {
    expect(dragged(HOLD, 130, 409).cancel).toBe(true);
    expect(dragged(HOLD, 130, 411).cancel).toBe(false);
  });

  it("stays between the start and three short of the end", () => {
    expect(dragged(HOLD, -900, 500).target).toBe(0);
    expect(dragged(HOLD, 900, 500).target).toBe(2997);
  });
});

describe("a mouse", () => {
  it("points: the place under the pointer", () => {
    expect(dragged({ ...HOLD, mouse: true }, 170, 500).target).toBe(1500);
  });
});

describe("the keyboard", () => {
  it("steps back ten and forward thirty, within the medium", () => {
    expect(keyStep("ArrowLeft", 5, 100)).toBe(0);
    expect(keyStep("ArrowLeft", 50, 100)).toBe(40);
    expect(keyStep("ArrowRight", 90, 100)).toBe(97);
    expect(keyStep("Home", 90, 100)).toBe(0);
    expect(keyStep("Tab", 90, 100)).toBeNull();
  });
});
