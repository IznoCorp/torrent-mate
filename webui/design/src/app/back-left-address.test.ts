// A move of the history is told with the address it left, whatever moved the history before it.
//
// WHAT MAKES THIS NON-VACUOUS. The REAL bridge over the router's own history: a screen that holds a change unsaved is
// asked about only when the Retour stepped off IT, and a jump that left it without asking must not have the next
// Retour of another page answer for it.
import { describe, expect, it, vi } from "vitest";

vi.stubGlobal("window", { location: { pathname: "/media", search: "" } });
vi.mock("@tanstack/react-router", async (importOriginal) => {
  const real = await importOriginal<typeof import("@tanstack/react-router")>();
  return { ...real, createBrowserHistory: () => real.createMemoryHistory({ initialEntries: ["/media"] }) };
});
vi.mock("./layers", () => ({ announceEntries: vi.fn() }));
vi.mock("../lib/navigate", () => ({ go: vi.fn() }));

const { installHistoryBridge } = await import("./history-bridge");
const doors = await import("../lib/shell-doors");

describe("a move of the history", () => {
  it("is told with the address it left, and never with one left before it by a jump", () => {
    installHistoryBridge();
    const told: string[][] = [];
    doors.bridge.onBack((_state, direction, left) => told.push([direction, left]));

    doors.bridge.record({}, "/acquisition?tab=all");
    doors.bridge.record({}, "/quality/tvdb:42");
    doors.bridge.back();
    doors.bridge.record({}, "/quality/tvdb:42");
    doors.bridge.rewind(2);
    doors.bridge.record({}, "/library");
    doors.bridge.back();

    expect(told).toEqual([["BACK", "/quality/tvdb:42"], ["GO", "/quality/tvdb:42"], ["BACK", "/library"]]);
  });
});
