// The releases screen's count line ends with « il y a 12 min »: the number and its unit never part, so a narrow
// screen never leaves « min » alone on a second line (control review r3, entry 1).
import { describe, expect, it } from "vitest";
import fr from "./fr.json";
import en from "./en.json";

const NO_BREAK_SPACE = " ";

describe("the age of the last search on the releases screen", () => {
  it("keeps its number and its unit together, in both languages", () => {
    expect(fr.screens.releases.sampleSearchAge).toContain(`12${NO_BREAK_SPACE}min`);
    expect(en.screens.releases.sampleSearchAge).toContain(`12${NO_BREAK_SPACE}min`);
  });
});
