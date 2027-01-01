import { describe, expect, it } from "vitest";
import { positionNow } from "./position";

const PLAYING = { state: "playing" as const, positionMs: 60_000, positionAt: 1000, durationMs: 100_000 };

describe("the bar between two reads", () => {
  it("moves on from where the server said, while it plays", () => {
    expect(positionNow(PLAYING, 1010)).toBe(70_000);
  });

  it("stands still while paused or loading", () => {
    expect(positionNow({ ...PLAYING, state: "paused" }, 1010)).toBe(60_000);
    expect(positionNow({ ...PLAYING, state: "buffering" }, 1010)).toBe(60_000);
  });

  it("never goes past the end, nor back before what was said", () => {
    expect(positionNow(PLAYING, 5000)).toBe(100_000);
    expect(positionNow(PLAYING, 900)).toBe(60_000);
  });

  it("moves with no end when the length is not known", () => {
    expect(positionNow({ ...PLAYING, durationMs: undefined }, 5000)).toBe(4_060_000);
  });
});
