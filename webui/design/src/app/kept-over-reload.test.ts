// A filter typed then left survives the reload an update makes, once (read on dev, 2026-12-29).
//
// WHAT MAKES THIS NON-VACUOUS. « Ca » typed in « Filtrer par nom » and the field left, the page updated itself at once and
// came back with the whole list. The real update discipline reloads the page here and the real arrival opens it again:
// nothing but the browser is stood in for, and the opening with no update before it is the control.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ui = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));
vi.mock("../lib/shell-doors", async (original) => ({
  ...(await original<object>()),
  bridge: { onBack: () => () => undefined, replace: () => undefined, record: () => undefined, arrive: () => undefined },
  redraw: () => undefined, resetLandingDial: () => undefined, toast: undefined,
}));
vi.mock("../lib/store-access", async (original) => ({
  ...(await original<object>()), store: { read: () => ({ state: ui.state }), touch: () => undefined },
}));
vi.mock("./addressed-panels", () => ({ reopenAddressedPanel: () => "done" }));
vi.mock("./entry", () => ({ entry: undefined, loadingDone: undefined }));
vi.mock("./layers", () => ({ onEngineBack: () => undefined }));
vi.mock("./navigation", () => ({ NAVIGATION: [] }));

const TRAIL = { tm: "nav", page: "acq", trail: [{ page: "acq", at: 1 }] };
let kept: Map<string, string>;
let reload: ReturnType<typeof vi.fn>;

/** Opens the document on « Suivis », as the boot does. */
async function open(): Promise<void> {
  const { installArrival } = await import("./arrival");
  installArrival({ adoptState: (first: Record<string, unknown>) => void (ui.state = first), read: () => ({ state: ui.state }) } as never);
}

/** Lets the tab find that the host serves a newer build. */
async function update(): Promise<void> {
  const { installUpdateDiscipline } = await import("./worker-registration");
  installUpdateDiscipline();
  await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  vi.resetModules();
}

beforeEach(() => {
  vi.resetModules();
  kept = new Map();
  reload = vi.fn();
  const area = {
    getItem: (key: string) => kept.get(key) ?? null, setItem: (key: string, value: string) => void kept.set(key, value),
    removeItem: (key: string) => void kept.delete(key),
  };
  vi.stubGlobal("sessionStorage", area);
  vi.stubGlobal("location", { pathname: "/acquisition", search: "", reload });
  vi.stubGlobal("history", { state: TRAIL });
  vi.stubGlobal("window", { matchMedia: () => ({ matches: false }), name: "" });
  vi.stubGlobal("navigator", { userAgent: "x", platform: "x", maxTouchPoints: 0 });
  vi.stubGlobal("document", {
    addEventListener: () => undefined, visibilityState: "visible", activeElement: null, querySelector: () => null, querySelectorAll: () => [],
  });
  vi.stubGlobal("setInterval", () => 0);
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ build: "a-newer-build" }), { status: 200 }));
});
afterEach(() => vi.unstubAllGlobals());

describe("what a person set on the page", () => {
  it("is there after the reload of an update, and only after that one", async () => {
    await open();
    const set = { filter: "Ca", q: "Le", todoSearch: "Si", nowSearch: "Do", followMode: "grid", addKind: "Films", idProv: "IMDB" };
    Object.assign(ui.state, set);
    (await import("../features/settings/state")).SETTINGS_STATE.q = "ratio";
    await update();

    await open();
    expect(ui.state).toMatchObject(set);
    expect((await import("../features/settings/state")).SETTINGS_STATE.q).toBe("ratio");

    vi.resetModules();
    await open();
    expect(ui.state).toMatchObject({ filter: "", q: "", followMode: "list" });
  });

  it("is nothing on a page that kept what no version writes", async () => {
    kept.set("tm-kept-over-reload", "{");
    await open();
    expect(ui.state).toMatchObject({ filter: "", q: "" });
  });
});
