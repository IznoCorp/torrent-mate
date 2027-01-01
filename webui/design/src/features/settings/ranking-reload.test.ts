// A conflict on the ranking: read again, the typed weights stay, and the version pinned is the one read.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SETTINGS_STATE } from "./state";

const file = vi.hoisted(() => ({ fails: false }));
vi.mock("../../lib/query-client", () => ({
  read: async () => {
    if (file.fails) throw new Error("offline");
    return {
      name: "ranking", digest: "moved",
      values: { ranking: { criteria: [{ field: "resolution", weight: 9 }, { field: "source", weight: 2 }] } },
    };
  },
}));

beforeEach(() => {
  file.fails = false;
  SETTINGS_STATE.digests.clear();
  SETTINGS_STATE.bases.clear();
  SETTINGS_STATE.digests.set("ranking", "read");
});

describe("the ranking read again after a conflict", () => {
  it("keeps the typed weights, and pins the version read", async () => {
    const { reloadRanking } = await import("./ranking-reload");
    expect(await reloadRanking(new QueryClient(), { resolution: "4", source: "2", gone: "1" }))
      .toEqual({ resolution: "4" });
    expect(SETTINGS_STATE.digests.get("ranking")).toBe("moved");
  });

  it("pins nothing when the file cannot be read", async () => {
    const { reloadRanking } = await import("./ranking-reload");
    file.fails = true;
    expect(await reloadRanking(new QueryClient(), { resolution: "4" })).toBeUndefined();
    expect(SETTINGS_STATE.digests.get("ranking")).toBe("read");
  });

  it("says the weight both changed, never one this person alone changed", async () => {
    const { changedWeight, weightBaseKey } = await import("./ranking-reload");
    SETTINGS_STATE.bases.set(weightBaseKey("ranking", "resolution"), 3);
    SETTINGS_STATE.bases.set(weightBaseKey("ranking", "source"), 2);
    expect(changedWeight("ranking", { field: "resolution", weight: 9 } as never, "4")).toBe(true);
    expect(changedWeight("ranking", { field: "source", weight: 2 } as never, "5")).toBe(false);
  });
});
