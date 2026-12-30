// An episode the catalogue gives no date: to come in a show that runs, aired in one that is over, and neither where
// nobody knows. « One-Punch Man » read « 12/12 », then E15 to E25 « date inconnue · à récupérer » (2026-12-30).
import { describe, expect, it } from "vitest";
import { notAiredState } from "./episode-states";

const TODAY = "2026-12-30";
const UNDATED = { number: 3, airDate: null };

describe("an episode with no date", () => {
  it("is announced while its show runs, and says nothing where the status is not known", () => {
    const show = { held: new Set([1]), missing: [2] };
    expect(notAiredState(UNDATED, TODAY, { ...show, status: "continuing" })).toBe("announced");
    expect(notAiredState(UNDATED, TODAY, { ...show, status: null })).toBe("unverified");
    // Ended, and not counted among what aired: an episode is still dated ahead.
    expect(notAiredState(UNDATED, TODAY, { ...show, status: "ended" })).toBe("unverified");
  });

  it("is left to what the library holds once it is held, or counted as missing by the server", () => {
    expect(notAiredState(UNDATED, TODAY, { held: new Set([3]), missing: [], status: "continuing" })).toBeNull();
    expect(notAiredState(UNDATED, TODAY, { held: null, missing: [3], status: "ended" })).toBeNull();
  });

  it("leaves the dated ones to their dates", () => {
    const show = { held: null, missing: undefined, status: null };
    expect(notAiredState({ number: 3, airDate: "2027-01-01" }, TODAY, show)).toBe("announced");
    expect(notAiredState({ number: 3, airDate: "2020-01-01" }, TODAY, show)).toBeNull();
  });
});
