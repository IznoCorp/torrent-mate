// A rights state is named for what it shows, never for an environment.
//
// WHAT MAKES THIS NON-VACUOUS. The ceiling is a list of forbidden writes the instance's seed carries; no
// environment holds a partial list (row 424), so a state that says « preprod » in its id or its label
// describes a ceiling nothing has. Each state of the family is read for the word, and the family must hold
// states that exist (the control: a partial-ceiling state is among them).
import { describe, expect, it, vi } from "vitest";

vi.mock("../drive", () => ({ applyState: () => {}, onLeave: () => {} }));
vi.mock("../../app/frame-verbs", () => ({ openDrawer: () => {} }));

// An environment's name, in an id or a label: « preprod », « pre-prod », and the accented French spelling.
const ENVIRONMENT = /pr.?-?prod/i;

describe("the rights states", () => {
  it("name no environment in their id or their label", async () => {
    const { rightsStates } = await import("./rights");
    const states = rightsStates();
    expect(states.length).toBeGreaterThan(0);
    const named = states.filter(([id, label]) => ENVIRONMENT.test(id) || ENVIRONMENT.test(label)).map(([id]) => id);
    expect(named).toEqual([]);
  });

  it("keep a state for a partial list of forbidden writes", async () => {
    const { rightsStates } = await import("./rights");
    const ids = rightsStates().map(([id]) => id);
    expect(ids).toContain("ceiling-some");
    expect(ids).toContain("profile-ceiling-some");
  });
});
