// Which pages the frame draws the save bar over (C1).
//
// WHAT MAKES THIS NON-VACUOUS. Système's « Tunnels en parallèle › Régler » files a settings edit
// (`pipeline.json5`) exactly as Trackers' switches do, so the page holds edits: without it the
// edit waited unannounced until Réglages was opened. Maintenance files none and stays without one.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The pages the table names listen on the window as they load.
beforeEach(() => {
  vi.stubGlobal("window", { addEventListener: () => {}, removeEventListener: () => {} });
});
afterEach(() => vi.unstubAllGlobals());

describe("the pages that hold the settings' pending edits", () => {
  it.each(["cfg", "trackers", "sys"])("draws the save bar over %s", async (page) => {
    const { rowFor } = await import("./navigation");
    expect(rowFor(page)?.holdsEdits).toBe(true);
  });

  it("leaves Maintenance without one", async () => {
    const { rowFor } = await import("./navigation");
    expect(rowFor("maint")?.holdsEdits).not.toBe(true);
  });
});
