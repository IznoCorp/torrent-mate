// A preference may let « Remplacer » take a version lower than the one held: said before the tap, wherever it is.
import { describe, expect, it } from "vitest";
import { mayLower } from "./profile-override";

describe("what a title puts first, beside the copy in place", () => {
  it.each([
    [{ prefers: { resolution: "720p" as const } }, { resolution: "2160p", source: "BluRay" }, true],
    [{ prefers: { resolution: "2160p" as const } }, { resolution: "1080p" }, false],
    [{ prefers: { resolution: "1080p" as const } }, { resolution: "1080p" }, false],
    // ANOTHER SOURCE FIRST outweighs the resolution: a 720p BluRay goes before the 2160p WEB-DL held.
    [{ prefers: { source: "BluRay" as const } }, { resolution: "2160p", source: "WEB-DL" }, true],
    [{ prefers: { source: "BluRay" as const } }, { resolution: "2160p", source: "BluRay" }, false],
    [{ prefers: { codec: "x265" as const }, sources: ["BluRay" as const] }, { resolution: "2160p" }, false],
    [{ prefers: { resolution: "720p" as const } }, {}, false],
    [{ prefers: { resolution: "720p" as const } }, undefined, false],
  ])("%j over %j: %s", (override, copy, lowers) => {
    expect(mayLower(override, copy)).toBe(lowers);
  });
});
