// Row 866's invented films open a filled-in sheet: their posters are tappable, and audit R1 reads a poster that leads
// to no synopsis or no genres as a hollow sheet (CI red at 8a97f1d3a on the seven seed-only states).
import { afterEach, describe, expect, it } from "vitest";
import { poseInventedFlight, poseSeedOnlyTorrent } from "./handlers/posed-seed-only";
import { mockState, resetMockState } from "./state";

afterEach(resetMockState);

// An invented film and its invented provider number, as the named states pose them.
const TITLE = "Glass Harbour";
const TMDB = 9_866_001;

describe("the invented films of row 866", () => {
  it.each([
    ["in flight", poseInventedFlight],
    ["kept for seeding", poseSeedOnlyTorrent],
  ])("a film posed %s carries a filled-in sheet under its own provider number", (_, pose) => {
    pose(TITLE, TMDB);

    const sheet = mockState().inventedSheets[TITLE];
    expect(sheet).toMatchObject({ ids: { tmdb: String(TMDB) }, owned: false });
    expect(sheet?.overview).toBeTruthy();
    expect(sheet?.genres).not.toHaveLength(0);
  });

  it("is lifted by the next reset", () => {
    poseInventedFlight(TITLE, TMDB);
    resetMockState();

    expect(mockState().inventedSheets[TITLE]).toBeUndefined();
  });
});
