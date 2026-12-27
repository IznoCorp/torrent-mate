// « Réaffecter… » carries an icon like the acts beside it (row 151).
//
// WHAT MAKES THIS NON-VACUOUS. The icons door answers each name with the name itself, so the icon the
// act carries is read back by name: it must be the shared set's person icon, and the same for both
// callers (the follow's panel and the card's journey sheet), which draw it through the one panel
// renderer — `icone` is the only thing that gives an act its left icon and its left-aligned label.
import { describe, expect, it, vi } from "vitest";
import { reassignAction } from "./reassign";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

describe("reassignAction", () => {
  it.each(["follow", "card"] as const)("carries the person icon on a %s", (kind) => {
    expect(reassignAction(kind, "tvdb:1", "show").icone).toBe("user");
  });
});
