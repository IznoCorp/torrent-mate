// A panel closed over another leaves the address of neither.
//
// WHAT MAKES THIS NON-VACUOUS. The REAL ladder over a history of three entries — the page, a tracker's panel, its
// threshold's setting — whose back is asked for and lands as the browser's does. Before the fix the second entry stood:
// `?panel=tracker:…` over a page with no panel (dev, 2026-12-27).
import { beforeEach, expect, it, vi } from "vitest";

const entries = vi.hoisted(() => ({ states: [] as unknown[], at: 0 }));
vi.stubGlobal("history", { get state() { return entries.states[entries.at]; } });

const reopened = vi.hoisted(() => [] as string[]);
vi.mock("../lib/shell-doors", () => ({
  bridge: { back: () => { entries.at -= 1; } },
  panel: {
    openOnCurrentEntry: (open: () => void) => open(),
    produce: (kind: string, subject: string) => void reopened.push(`${kind}:${subject}`),
  },
  redraw: () => undefined,
  toast: undefined,
}));
vi.mock("../lib/store-access", () => ({ store: { read: () => ({ state: { page: "trackers" } }), write: () => undefined } }));
vi.mock("./addressed-panels", () => ({ reopenAddressedPanel: () => undefined }));
vi.mock("./leave-confirm", () => ({ heldBack: () => false, heldScreen: () => false }));
vi.mock("./page-switch", () => ({ BACK_WINDOW: 0, recordPath: () => undefined, walk: { afterUnwind: null } }));

const { onEngineBack, registerLayer, unwindLayer } = await import("./layers");

let open = false;
registerLayer("sheet", {
  isOpen: () => open,
  close: (pop) => {
    open = false;
    if (!pop) unwindLayer("sheet");
  },
});

/** Hands the ladder the entry the last back landed on, as the browser does once it has. */
const land = () => onEngineBack(history.state, "BACK", "/trackers");

const sheet = (kind: string, subject: string) => ({ layer: "sheet", kind, subject, openedOn: "trackers" });

beforeEach(() => {
  entries.states = [{ tm: "nav", page: "trackers" }, sheet("tracker", "digitalcore"), sheet("setting", "tracker.json5:x")];
  entries.at = 2;
  open = true;
  reopened.length = 0;
});

it("unwinds both entries when the panel on top is closed by its own act", () => {
  open = false;
  unwindLayer("sheet");
  land();
  expect(entries.at).toBe(0);
  land();
  expect(entries.at).toBe(0);
  expect(reopened).toEqual([]);
});

it("still gives the first panel back on a Back", () => {
  entries.at = 1;
  land();
  expect(entries.at).toBe(1);
  expect(reopened).toEqual(["tracker:digitalcore"]);
});
