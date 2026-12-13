// The follow panel's pause act carries an icon like the acts beside it (row 154).
//
// WHAT MAKES THIS NON-VACUOUS. The icons door answers each name with the name itself, so the icon the
// act carries is read back by name: « pause » when the account's own pause is off (the act pauses),
// « play » when it is on (the act resumes). Both states are read, since the act is one object whose
// label and verb flip with the pause and an icon set on one branch only would leave the other bare.
import { describe, expect, it, vi } from "vitest";
import { NO_RIGHTS, type Rights } from "../../lib/rights";
import { pauseOffer } from "./acquisition-settings";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

// An account that holds every right, so its own pause counts.
const HOLDS: Rights = { ...NO_RIGHTS, holds: () => true };

describe("pauseOffer", () => {
  it("carries the pause icon while the account's own pause is off", () => {
    expect(pauseOffer({ title: "Severance", ownPaused: false, paused: false }, HOLDS).act.icone).toBe("pause");
  });

  it("carries the play icon while the account's own pause is on, the act then resumes", () => {
    expect(pauseOffer({ title: "Severance", ownPaused: true, paused: false }, HOLDS).act.icone).toBe("play");
  });
});
