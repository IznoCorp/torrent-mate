// A setting's value is called « stored » only when its file writes it (preprod reading, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. A tracker's « Ratio plancher » absent from `tracker.json5` was drawn
// « Valeur enregistrée 1,0 »: the catalogue served the default with nothing saying nobody wrote it. The
// server now says `written`, and the panel's label is read here for each answer.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { heldValueLabel } from "./panel-setting";

describe("what a setting's held value is called", () => {
  it("is a default where no file writes the key", () => {
    expect(heldValueLabel({ written: false })).toBe("panels.setting.defaultValue");
    expect(i18next.exists("panels.setting.defaultValue")).toBe(true);
  });

  it("is a stored value where the file writes it, and for a server that does not say", () => {
    expect(heldValueLabel({ written: true })).toBe("panels.setting.storedValue");
    expect(heldValueLabel({})).toBe("panels.setting.storedValue");
  });
});
