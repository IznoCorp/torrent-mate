// THE SERVED DEV APP CARRIES NO MAQUETTE CONTROL (row 601, D-11).
//
// On tm-design the real server is behind the interface, so the maquette's two
// controls (design notes, « monde dense »), the welcome hint that points at them,
// and the second world's follows read are the harness's alone. Each case is run
// both ways, so « nothing » is a fact about the design host and not about a seam
// that never carries anything.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(() => {
  vi.resetModules();
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

describe("the maquette's controls", () => {
  it("are contributed to the drawer by the harness's own build", async () => {
    const { installHarnessPanel } = await import("./panel");
    const { drawerExtraGroups } = await import("../app/drawer-extras");
    vi.stubGlobal("document", { addEventListener: vi.fn(), documentElement: { classList: { contains: () => false } } });
    installHarnessPanel(false);
    vi.unstubAllGlobals();
    expect(drawerExtraGroups().flatMap((group) => group.entries.map((entry) => entry.id)))
      .toEqual(["notesBtn", "scenarioBtn"]);
  });

  it("are not, nor their welcome hint, on the design host", async () => {
    const { installHarnessPanel } = await import("./panel");
    const { drawerExtraGroups } = await import("../app/drawer-extras");
    const shown = vi.fn();
    vi.stubGlobal("__toast", { show: shown, read: () => undefined, hide: () => undefined });
    installHarnessPanel(true);
    vi.advanceTimersByTime(2000);
    vi.unstubAllGlobals();
    expect(drawerExtraGroups()).toEqual([]);
    expect(shown).not.toHaveBeenCalled();
  });
});

describe("the worlds the follows are read in", () => {
  it("are the real one and the dense one in the harness", async () => {
    const { followWorlds } = await import("../features/acquisition/queries");
    expect(followWorlds(false)).toEqual(["", "loaded"]);
  });

  it("are the real one alone on the design host: one call, no ?scenario=", async () => {
    const { followWorlds } = await import("../features/acquisition/queries");
    expect(followWorlds(true)).toEqual([""]);
  });
});
