// A dial's value the page does not offer is taken off the address on EVERY start, a reload included.
//
// The cold arrival already wrote the settled address; a start on an entry that carries its trail — a
// reload, a restored tab — returned before any write, so `/media?cat=westerns` reloaded drew the whole
// library under an address still naming a category nobody was looking at.
//
// WHAT MAKES THIS NON-VACUOUS. The real arrival and the real address table run; only the doors the boot
// writes through are stood in for, and the bridge's is the one read: the entry's own state, trail
// included, must come back with the address rewritten, and an address naming nothing unknown must be
// left exactly as it stands.
import { beforeEach, describe, expect, it, vi } from "vitest";

const written = vi.hoisted(() => ({ replaced: [] as Array<{ state: unknown; url: string | undefined }>, recorded: 0 }));
const ui = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));

vi.mock("../lib/shell-doors", () => ({
  bridge: {
    onBack: () => () => undefined,
    replace: (state: unknown, url?: string) => void written.replaced.push({ state, url }),
    record: () => void (written.recorded += 1),
  },
  redraw: () => undefined,
  resetLandingDial: () => undefined,
}));
vi.mock("../lib/store-access", () => ({ store: { read: () => ({ state: ui.state }) } }));
vi.mock("./addressed-panels", () => ({ reopenAddressedPanel: () => "done" }));
vi.mock("./entry", () => ({ entry: undefined, loadingDone: undefined }));
vi.mock("./layers", () => ({ onEngineBack: () => undefined }));
vi.mock("./page-switch", () => ({ walk: { driven: false, homeFloorExists: false, arrivalWithoutFloor: false } }));
vi.mock("./navigation", () => ({ NAVIGATION: [] }));
vi.mock("../features/library/sorting", () => ({ rememberedSort: () => ({}) }));

const { installArrival } = await import("./arrival");

/** The store the shell hands the arrival: it adopts a state and answers it. */
const store = {
  adoptState: (initial: Record<string, unknown>) => void (ui.state = initial),
  read: () => ({ state: ui.state }),
};

/** The entry a reload stands on: its trail, as the history kept it. */
const HELD = { tm: "nav", page: "lib", trail: [{ page: "acq", at: 1 }, { page: "lib", at: 2 }] };

/**
 * Starts the interface on an address.
 *
 * @param search The query the document opens on.
 * @param state The state of the entry it opens on: a held trail for a reload, null for a cold arrival.
 */
function startOn(search: string, state: unknown): void {
  vi.stubGlobal("location", { pathname: "/media", search });
  vi.stubGlobal("history", { state });
  vi.stubGlobal("window", {});
  installArrival(store as never);
}

beforeEach(() => {
  written.replaced = [];
  written.recorded = 0;
});

describe("a reload on an address naming a dial's value the page does not offer", () => {
  it("rewrites the address without it, on the entry it stands on, trail kept", () => {
    startOn("?cat=westerns&mode=list", HELD);

    expect(written.replaced).toEqual([{ state: HELD, url: "/media?mode=list" }]);
    expect(written.recorded).toBe(0);
  });

  it("keeps the panel the address names", () => {
    const own = { ...HELD, layer: "sheet" };
    startOn("?cat=westerns&panel=follow:tvdb:7", own);

    expect(written.replaced).toEqual([{ state: own, url: "/media?panel=follow%3Atvdb%3A7" }]);
  });

  it("writes nothing when the address names only what the page offers", () => {
    startOn("?cat=anim", HELD);

    expect(written.replaced).toEqual([]);
    expect(written.recorded).toBe(0);
  });
});
