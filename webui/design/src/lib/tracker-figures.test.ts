import { describe, expect, it } from "vitest";
import { written } from "./byte-size";
import { ratioOf } from "./tracker-figures";
import { alertOf } from "../features/trackers/queries";
import type { Schemas } from "./contract-schemas";

type Figures = NonNullable<Schemas["Tracker"]["figures"]>;

const FIGURES: Figures = { ratio: 1.42, ratioInfinite: false, downloadedBytes: 1, uploadedBytes: 2, observedAt: 3, points: null };

/** A tracker with the given figures, every other fact quiet, an alert threshold of 1. */
function tracker(name: string, figures: Figures | null): Schemas["Tracker"] {
  return {
    name, figures, trend: figures === null ? null : "stable", alertThreshold: 1, releaseRatio: 1.1, brokenObligations: [], enabled: true,
    disabled: null, reachable: true, unreachableSince: null, ratioUnknownReason: null,
    crossSeed: { enabled: false, acceptsUploads: false, engineEnabled: true, active: 0, failed: 0, lastInjectedAt: null },
  };
}

describe("ratioOf — what an account's figures say of its ratio (K5-G6)", () => {
  it("is null for UNKNOWN, never a zero", () => {
    expect(ratioOf({ figures: null })).toBeNull();
  });

  it("is null when the tracker published volumes and no ratio", () => {
    expect(ratioOf({ figures: { ...FIGURES, ratio: null } })).toBeNull();
  });

  it("is infinite when the tracker says so, which is not unknown", () => {
    expect(ratioOf({ figures: { ...FIGURES, ratio: null, ratioInfinite: true } })).toBe(Number.POSITIVE_INFINITY);
    expect(written(Number.POSITIVE_INFINITY, 2)).toBe("∞");
  });

  it("is the ratio the tracker published", () => {
    expect(ratioOf({ figures: FIGURES })).toBe(1.42);
  });
});

describe("alertOf — a tracker is under its threshold only on a figure it published", () => {
  it("alerts a low ratio, and neither an UNKNOWN account nor an infinite one", () => {
    const alert = alertOf([
      tracker("low", { ...FIGURES, ratio: 0.5 }),
      tracker("unknown", null),
      tracker("volumes-only", { ...FIGURES, ratio: null }),
      tracker("infinite", { ...FIGURES, ratio: null, ratioInfinite: true }),
      tracker("fine", FIGURES),
    ], [], []);
    expect([...alert.under]).toEqual(["low"]);
  });
});
